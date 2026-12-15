"""Single-file project format. All writes are serialized SQLite transactions."""

from __future__ import annotations

import os
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from mathagent.core.book import Book
from mathagent.core.contracts import JsonObject, ProjectManifest, RunRecord, new_id, utc_now
from mathagent.services._jsonio import dumps, loads, require_object
from mathagent.services.project_store import (
    ProjectExistsError,
    ProjectFormatError,
    ProjectStore,
    ProjectStoreError,
    RunExistsError,
    run_record_from_payload,
    run_record_to_payload,
)

FORMAT = 2


class ProjectFile(ProjectStore):
    """A handle owns an optimistic writer generation, never a cross-thread connection."""

    generation: int = 0
    workspace: Book | None = None

    @classmethod
    def new(cls, path: Path) -> ProjectFile:
        path = path.resolve()
        if path.suffix.lower() != ".mathagent":
            raise ValueError("工程扩展名应为 .mathagent")
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.touch(exist_ok=False)
        except FileExistsError as exc:
            raise ProjectExistsError("工程已存在，请打开或更换文件名") from exc
        now = utc_now()
        uid = new_id("project")
        try:
            with closing(sqlite3.connect(path)) as db, db:
                db.executescript("""
                    PRAGMA user_version=2;
                    CREATE TABLE project (
                        id TEXT PRIMARY KEY, name TEXT, created TEXT, updated TEXT,
                        selected TEXT, generation INTEGER, book TEXT);
                    CREATE TABLE runs (
                        id TEXT PRIMARY KEY, owner TEXT, stamp TEXT, payload TEXT);
                    CREATE INDEX by_owner ON runs(owner);
                """)
                db.execute(
                    "INSERT INTO project VALUES(?,?,?,?,NULL,0,?)",
                    (uid, path.stem, now, now, dumps(Book().payload())),
                )
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return cls(path, ProjectManifest(FORMAT, uid, path.stem, now, now))

    @classmethod
    def read(cls, path: Path) -> tuple[ProjectFile, Book]:
        path = path.resolve()
        if not path.is_file() or path.suffix.lower() != ".mathagent":
            raise ProjectFormatError("请选择新版 .mathagent 工程文件")
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                if db.execute("PRAGMA user_version").fetchone()[0] != FORMAT:
                    raise ProjectFormatError("不支持的工程格式版本")
                row = db.execute("SELECT * FROM project").fetchone()
                if not row or len(row) != 7 or not all(isinstance(s, str) for s in row[:4]):
                    raise ProjectFormatError("工程信息损坏")
                store = cls(path, ProjectManifest(FORMAT, *row[:4]))
                store.generation = int(row[5])
                book = Book.parse(require_object(loads(row[6]), field="book"))
                if row[4] and not db.execute("SELECT 1 FROM runs WHERE id=?", (row[4],)).fetchone():
                    raise ProjectFormatError("工程引用的运行不存在")
                return store, book
        except (sqlite3.Error, ValueError, TypeError) as exc:
            raise ProjectFormatError(f"无法打开工程，请核对格式或恢复备份。{exc}") from exc

    @contextmanager
    def connection(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        mode = "rw" if write else "ro"
        with closing(sqlite3.connect(self.directory.as_uri() + "?mode=" + mode, uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                row = db.execute("SELECT id,generation FROM project").fetchone()
                if not row or row[0] != self._project_id:
                    raise ProjectStoreError("文件已被替换，请重新打开")
                if write and row[1] != self.generation:
                    raise ProjectStoreError("工程已由另一窗口修改，请重新打开")
                yield db
                if write:
                    db.execute("UPDATE project SET generation=generation+1,updated=?", (utc_now(),))
                    db.commit()
                    self.generation += 1

    @property
    def manifest(self) -> ProjectManifest:
        with self.connection() as db:
            row = db.execute("SELECT id,name,created,updated,selected FROM project").fetchone()
            ids = tuple(x[0] for x in db.execute("SELECT id FROM runs ORDER BY rowid"))
            return ProjectManifest(FORMAT, row[0], row[1], row[2], row[3], row[4], ids)

    def save_book(self, book: Book) -> None:
        data = dumps(book.payload(), indent=None)
        with self.connection(True) as db:
            db.execute("UPDATE project SET book=?", (data,))

    def copy_to(self, path: Path) -> ProjectFile:
        path = path.resolve()
        if path.exists() or path.suffix.lower() != ".mathagent":
            raise ProjectExistsError("请选择新的 .mathagent 文件名")
        fd, raw = tempfile.mkstemp(dir=path.parent, suffix=".mathagent")
        os.close(fd)
        temp = Path(raw)
        try:
            with self.connection() as src, closing(sqlite3.connect(temp)) as dest:
                src.backup(dest)
                dest.execute("UPDATE project SET id=?,name=?", (new_id("project"), path.stem))
                dest.commit()
            self.read(temp)
            os.rename(temp, path)
            return self.read(path)[0]
        finally:
            temp.unlink(missing_ok=True)

    def _publish(self, record: RunRecord, expose: bool) -> RunRecord:
        snap = record.input_snapshot or {}
        with self.connection(True) as db:
            try:
                db.execute(
                    "INSERT INTO runs VALUES(?,?,?,?)",
                    (
                        record.run_id,
                        str(snap.get("model_id", "")),
                        record.created_at,
                        dumps(run_record_to_payload(record), indent=None),
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise RunExistsError("该次运行已经保存") from exc
            if self.workspace is not None:
                db.execute(
                    "UPDATE project SET book=?", (dumps(self.workspace.payload(), indent=None),)
                )
            if expose:
                db.execute("UPDATE project SET selected=?", (record.run_id,))
        return record

    def history(self) -> list[tuple[str, str, str]]:
        with self.connection() as db:
            return list(db.execute("SELECT owner,id,stamp FROM runs ORDER BY rowid"))

    def load_run(self, run_id: str) -> RunRecord:
        with self.connection() as db:
            row = db.execute("SELECT payload FROM runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            raise KeyError(run_id)
        record = run_record_from_payload(loads(row[0]))
        if record.run_id != run_id:
            raise ProjectFormatError("运行编号与记录不符")
        return record

    def append_explanation(self, run_id: str, explanation: JsonObject) -> RunRecord:
        raise ProjectStoreError("聊天记录仅保存在本机，请从助手导出")

    def set_current_run(self, run_id: str) -> ProjectManifest:
        result = self.manifest.with_current_run(run_id)
        with self.connection(True) as db:
            db.execute("UPDATE project SET selected=?", (run_id,))
        return result
