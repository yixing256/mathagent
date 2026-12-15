"""Single-file project format. All writes are serialized SQLite transactions."""

from __future__ import annotations

import os
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import closing, contextmanager, nullcontext
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from threading import Lock
from typing import cast
from weakref import WeakValueDictionary

from mathagent.core.book import Book, Dataset, Draft, RunSnapshot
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

FORMAT = 3


def _index(book: Book) -> str:
    """Only small, editable fields live in the project row."""
    return dumps(replace(book, datasets=[]).payload(), indent=None)


def _blocks(t: Dataset) -> Iterator[str]:
    step = min(4096, max(1, 32_768 // len(t.columns)))
    for i in range(0, len(t.rows), step):
        yield dumps([list(row) for row in t.rows[i : i + step]], indent=None)


def _rows(
    db: sqlite3.Connection, key: str, version: int, meta: str, checksum: str
) -> Iterator[tuple[str, ...]]:
    digest = sha256(meta.encode("utf-8"))
    parts = db.execute(
        "SELECT block,payload FROM data_blocks WHERE id=? AND version=? ORDER BY block",
        (key, version),
    )
    for i, (block, payload) in enumerate(parts):
        if block != i:
            raise ProjectFormatError("工程中的数据块缺失")
        digest.update(payload.encode("utf-8"))
        values = loads(payload, source="数据块")
        if not isinstance(values, list):
            raise ProjectFormatError("工程中的数据块格式错误")
        for row in values:
            if not isinstance(row, list):
                raise ProjectFormatError("工程中的数据行格式错误")
            yield tuple(cast(list[str], row))
    if digest.hexdigest() != checksum:
        raise ProjectFormatError("工程中的数据版本校验失败")


def _load_data(db: sqlite3.Connection) -> Iterator[Dataset]:
    for key, version, meta, checksum in db.execute(
        "SELECT id,version,meta,checksum FROM datasets ORDER BY position,rowid"
    ):
        info = require_object(loads(meta), field="数据集")
        yield Dataset(
            key=key,
            version=version,
            name=cast(str, info["name"]),
            columns=tuple(cast(list[str], info["columns"])),
            rows=tuple(_rows(db, key, version, meta, checksum)),
            note=cast(str, info["note"]),
            types=tuple(cast(list[str], info["types"])),
        )


class ProjectFile(ProjectStore):
    """A handle owns an optimistic writer generation, never a cross-thread connection."""

    def __init__(self, directory: Path, manifest: ProjectManifest) -> None:
        super().__init__(directory, manifest)
        self.generation = 0
        self._write_lock = Lock()
        self._known: WeakValueDictionary[tuple[str, int], Dataset] = WeakValueDictionary()

    @property
    def identity(self) -> str:
        return self._project_id

    @classmethod
    def new(cls, path: Path) -> ProjectFile:
        return cls.save_as(path, Book())

    @staticmethod
    def _create(db: sqlite3.Connection, uid: str, name: str) -> None:
        now = utc_now()
        db.executescript(f"""
            PRAGMA user_version={FORMAT};
            CREATE TABLE project (
                id TEXT PRIMARY KEY, name TEXT, created TEXT, updated TEXT,
                selected TEXT, generation INTEGER, book TEXT);
            CREATE TABLE runs (
                id TEXT PRIMARY KEY, owner TEXT, stamp TEXT, payload TEXT);
            CREATE INDEX by_owner ON runs(owner);
            CREATE TABLE datasets (
                id TEXT, version INTEGER, position INTEGER, meta TEXT, checksum TEXT,
                PRIMARY KEY(id, version));
            CREATE TABLE data_blocks (
                id TEXT, version INTEGER, block INTEGER, payload TEXT,
                PRIMARY KEY(id, version, block));
        """)
        db.execute(
            "INSERT INTO project VALUES(?,?,?,?,NULL,0,?)",
            (uid, name, now, now, _index(Book())),
        )

    @classmethod
    def read(cls, path: Path) -> tuple[ProjectFile, Book]:
        path = path.resolve()
        if not path.is_file() or path.suffix.lower() != ".mathagent":
            raise ProjectFormatError("请选择新版 .mathagent 工程文件")
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("BEGIN")
                if db.execute("PRAGMA user_version").fetchone()[0] != FORMAT:
                    raise ProjectFormatError("不支持的工程格式版本")
                row = db.execute("SELECT * FROM project").fetchone()
                if not row or len(row) != 7 or not all(isinstance(s, str) for s in row[:4]):
                    raise ProjectFormatError("工程信息损坏")
                store = cls(path, ProjectManifest(FORMAT, *row[:4]))
                store.generation = int(row[5])
                versions = set(db.execute("SELECT id,version FROM datasets"))
                book = Book.parse(require_object(loads(row[6]), field="book"), versions=versions)
                if book.datasets:
                    raise ProjectFormatError("数据版本索引损坏")
                book.datasets = list(_load_data(db))
                store._known.update({(t.key, t.version): t for t in book.datasets})
                if row[4] and not db.execute("SELECT 1 FROM runs WHERE id=?", (row[4],)).fetchone():
                    raise ProjectFormatError("工程引用的运行不存在")
                return store, book
        except (sqlite3.Error, ValueError, TypeError, KeyError, AttributeError) as exc:
            raise ProjectFormatError(f"无法打开工程，请核对格式或恢复备份。{exc}") from exc

    @contextmanager
    def connection(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        mode = "rw" if write else "ro"
        with (
            self._write_lock if write else nullcontext(),
            closing(sqlite3.connect(self.directory.as_uri() + "?mode=" + mode, uri=True)) as db,
        ):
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

    def _ensure_data(self, db: sqlite3.Connection, t: Dataset, position: int) -> None:
        """Append immutable blocks once, even if many runs point to the same version."""
        key = (t.key, t.version)
        if self._known.get(key) is t:
            return
        found = db.execute("SELECT checksum FROM datasets WHERE id=? AND version=?", key).fetchone()
        meta = dumps(
            {"name": t.name, "columns": list(t.columns), "note": t.note, "types": list(t.types)},
            indent=None,
        )
        digest = sha256(meta.encode("utf-8"))
        for block, raw in enumerate(_blocks(t)):
            digest.update(raw.encode("utf-8"))
            if not found:
                db.execute("INSERT INTO data_blocks VALUES(?,?,?,?)", (*key, block, raw))
        if not found:
            db.execute(
                "INSERT INTO datasets VALUES(?,?,?,?,?)",
                (*key, position, meta, digest.hexdigest()),
            )
        elif found[0] != digest.hexdigest():
            raise ProjectStoreError("数据版本已归档，修改后请创建新版本")

    def save_book(self, book: Book) -> None:
        book.validate()
        data = _index(book)
        with self.connection(True) as db:
            owners = {
                row[0] for row in db.execute("SELECT DISTINCT owner FROM runs WHERE owner<>''")
            }
            if owners.difference(m.key for m in book.models):
                raise ProjectStoreError("工程缺少已有运行的模型，请重新打开")
            for i, t in enumerate(book.datasets):
                self._ensure_data(db, t, i)
                db.execute(
                    "UPDATE datasets SET position=? WHERE id=? AND version=? AND position<>?",
                    (i, t.key, t.version, i),
                )
            db.execute("UPDATE project SET book=?", (data,))
        self._known.update({(t.key, t.version): t for t in book.datasets})

    def copy_to(self, path: Path) -> ProjectFile:
        return self.save_as(path, None, self)

    @classmethod
    def save_as(
        cls, path: Path, book: Book | None, source: ProjectFile | None = None
    ) -> ProjectFile:
        """Publish the entire new file or leave the destination untouched."""
        path = path.resolve()
        if path.suffix.lower() != ".mathagent":
            raise ValueError("工程扩展名应为 .mathagent")
        if path.exists():
            raise ProjectExistsError("请选择新的 .mathagent 文件名")
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, raw = tempfile.mkstemp(dir=path.parent, suffix=".mathagent")
        os.close(fd)
        temp = Path(raw)
        try:
            uid = new_id("project")
            with closing(sqlite3.connect(temp)) as dest, dest:
                dest.execute("PRAGMA trusted_schema=OFF")
                if source:
                    with source._write_lock, source.connection() as src:
                        generation = src.execute("SELECT generation FROM project").fetchone()[0]
                        if generation != source.generation:
                            raise ProjectStoreError("工程已由另一窗口修改，请重新打开")
                        src.backup(dest)
                        cached = dict(source._known)
                    dest.execute("UPDATE project SET id=?,name=?,generation=0", (uid, path.stem))
                else:
                    cls._create(dest, uid, path.stem)
                created, updated = dest.execute("SELECT created,updated FROM project").fetchone()
            target = cls(temp, ProjectManifest(FORMAT, uid, path.stem, created, updated))
            if source:
                target._known.update(cached)
            if book is not None:
                target.save_book(book)
            if os.name == "nt":
                os.rename(temp, path)
            else:
                os.link(temp, path)
            target._directory = path
            return target
        finally:
            temp.unlink(missing_ok=True)

    def _publish(self, record: RunRecord, expose: bool) -> RunRecord:
        snap = record.input_snapshot or {}
        linked = snap.linked if isinstance(snap, RunSnapshot) else None
        if isinstance(snap, RunSnapshot):
            record = replace(record, input_snapshot=dict(snap))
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
            if snap.get("model_id"):
                draft = Draft.from_snapshot(snap)
                versions = set(db.execute("SELECT id, version FROM datasets"))
                if linked:
                    if (draft.dataset, draft.version) != (linked.key, linked.version):
                        raise ProjectStoreError("数据版本与运行快照不一致")
                    self._ensure_data(db, linked, len(versions))
                    versions.add((linked.key, linked.version))
                Book(models=[draft]).validate(versions)
                raw = db.execute("SELECT book FROM project").fetchone()[0]
                saved = Book.parse(require_object(loads(raw), field="book"), versions=versions)
                if saved.archive(draft):
                    db.execute("UPDATE project SET book=?", (_index(saved),))
            if expose:
                db.execute("UPDATE project SET selected=?", (record.run_id,))
        if linked:
            self._known[linked.key, linked.version] = linked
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
