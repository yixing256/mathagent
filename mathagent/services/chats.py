"""Private conversations live outside portable project files and model exports."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from mathagent.ai.redact import redact
from mathagent.services._jsonio import atomic_write_text


def clean(text: str) -> str:
    text = re.sub(
        r"(?is)<(?:think|thinking|reasoning)>.*?(?:</(?:think|thinking|reasoning)>|$)", "", text
    )
    text = re.sub(r"(?i)(api[_ -]?key|password|token|密钥|密码)\s*[:=：]\s*\S+", r"\1 ****", text)
    return redact(text).strip()


@dataclass
class Thread:
    scope: tuple[str, str, str]
    key: str = field(default_factory=lambda: uuid4().hex)
    title: str = ""
    messages: list[tuple[str, str]] = field(default_factory=list)

    def add(self, role: str, text: str) -> None:
        message = clean(text)
        if message:
            if not self.title:
                self.title = message.splitlines()[0][:38]
            self.messages.append((role, message))

    def export(self, path: Path) -> None:
        if path.suffix.lower() != ".txt":
            raise ValueError("请选择 TXT 文件")
        atomic_write_text(
            path, self.title + "\n\n" + "\n\n".join(f"{r}\n{t}" for r, t in self.messages)
        )


@dataclass(frozen=True)
class Entry:
    scope: tuple[str, str, str]
    key: str
    title: str
    stamp: str


class Chats:
    def __init__(self, path: Path) -> None:
        self.path = path

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        db.executescript("""
        PRAGMA secure_delete=ON;
        CREATE TABLE IF NOT EXISTS sessions (
        id TEXT PRIMARY KEY, assistant TEXT, project TEXT, model TEXT,
        title TEXT, stamp TEXT);
        CREATE TABLE IF NOT EXISTS messages (
        session TEXT, pos INTEGER, role TEXT, body TEXT, PRIMARY KEY(session,pos));
        """)
        return db

    def save(self, item: Thread) -> None:
        if not item.messages:
            return
        with closing(self.connect()) as db, db:
            db.execute(
                """INSERT OR REPLACE INTO sessions VALUES
            (?,?,?,?,?,strftime('%Y-%m-%d %H:%M:%f','now','localtime'))""",
                (item.key, *item.scope, clean(item.title)),
            )
            # Messages are append-only. Avoid reprocessing the entire transcript
            # on every reply, especially after resuming a long conversation.
            start = db.execute(
                "SELECT COALESCE(MAX(pos)+1,0) FROM messages WHERE session=?", (item.key,)
            ).fetchone()[0]
            db.executemany(
                "INSERT INTO messages VALUES (?,?,?,?)",
                (
                    (item.key, i, r, clean(t))
                    for i, (r, t) in enumerate(item.messages[start:], start)
                ),
            )

    def rebind(self, previous: str, project: str) -> None:
        """Move all conversations from the temporary workspace on its first save."""
        if not previous or not project:
            raise ValueError("工程标识不能为空")
        with closing(self.connect()) as db, db:
            db.execute("UPDATE sessions SET project=? WHERE project=?", (project, previous))

    def listing(self, scope: tuple[str, str, str], query: str = "") -> list[tuple[str, str, str]]:
        with closing(self.connect()) as db:
            return list(
                db.execute(
                    """SELECT id,title,stamp FROM sessions WHERE
                assistant=? AND project=? AND model=? AND (instr(title,?) OR EXISTS
                (SELECT 1 FROM messages WHERE session=sessions.id AND instr(body,?)))
                ORDER BY stamp DESC,rowid DESC""",
                    (*scope, query, query),
                )
            )

    def archive(
        self, scope: tuple[str, str, str], query: str, stop: Callable[[], bool]
    ) -> list[Entry]:
        """Keep saved projects isolated. Unsaved workspaces have bare UUID hex IDs."""
        assistant, project, _ = scope
        temporary = bool(re.fullmatch("[0-9a-f]{32}", project))
        with closing(self.connect()) as db:
            db.set_progress_handler(lambda: int(stop()), 1000)
            rows = db.execute(
                """SELECT project,model,id,title,stamp FROM sessions WHERE assistant=?
                AND (project=? OR (? AND length(project)=32 AND project NOT GLOB '*[^0-9a-f]*'))
                AND (?='' OR instr(title,?) OR EXISTS
                (SELECT 1 FROM messages WHERE session=sessions.id AND instr(body,?)))
                ORDER BY stamp DESC,rowid DESC""",
                (assistant, project, temporary, query, query, query),
            )
            return [Entry((assistant, p, m), uid, title, stamp) for p, m, uid, title, stamp in rows]

    def load(self, scope: tuple[str, str, str], key: str) -> Thread:
        with closing(self.connect()) as db:
            row = db.execute(
                """SELECT title FROM sessions WHERE assistant=? AND project=?
                        AND model=? AND id=?""",
                (*scope, key),
            ).fetchone()
            if not row:
                raise ValueError("此对话不属于当前模型")
            return Thread(
                scope,
                key,
                row[0],
                list(
                    db.execute(
                        "SELECT role,body FROM messages WHERE session=? ORDER BY pos", (key,)
                    )
                ),
            )

    def delete(self, scope: tuple[str, str, str], key: str) -> None:
        with closing(self.connect()) as db, db:
            if db.execute(
                "DELETE FROM sessions WHERE assistant=? AND project=? AND model=? AND id=?",
                (*scope, key),
            ).rowcount:
                db.execute("DELETE FROM messages WHERE session=?", (key,))
