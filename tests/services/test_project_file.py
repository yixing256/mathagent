import sqlite3
from dataclasses import replace

import pytest
from mathagent.core.book import Book, Dataset, family
from mathagent.services.export import ExportError, export_target
from mathagent.services.project_file import ProjectFile
from mathagent.services.project_store import (
    ProjectExistsError,
    ProjectFormatError,
    ProjectStoreError,
    RunExistsError,
)

from .helpers import profit_case


def test_portable_book(tmp_path):
    file = tmp_path / "电机 #1.mathagent"
    store = ProjectFile.new(file)
    book = Book()
    first = book.add("kind = 'dynamic'")
    linear = book.add("kind = 'linear'")
    second = book.add("kind = 'dynamic'")
    assert [m.name for m in book.models] == ["动态仿真 1", "线性规划 1", "动态仿真 2"]
    book.rename(first.key, "电机 PID")
    for name in ["", first.name, "0" * 81]:
        with pytest.raises(ValueError):
            book.rename(second.key, name)
    assert family("") == "blank"
    data = Dataset("实验", ("时间", "输出"), (("0", "1"),))
    updated = replace(data, version=2, rows=(("0", "2"),))
    book.datasets.extend([data, updated])
    assert book.data(data.key) == updated
    linear.version = 1
    linear.dataset = data.key
    linear.mapping = {"kind": "linear", "names": "时间"}
    case = profit_case()
    store.save_book(book)
    snap = linear.snapshot()
    one = store.save_run(case.problem, case.solution, task_id="a", input_snapshot=snap)
    linear.edit("新草稿")
    store.save_book(book)
    assert store.load_current_run() == one
    assert store.history()[0][:2] == (linear.key, one.run_id)
    assert store.verify_runs() == (one,)
    with pytest.raises(RunExistsError):
        store.save_run(case.problem, case.solution, task_id="a", run_id=one.run_id)
    with pytest.raises(ProjectStoreError):
        store.append_explanation(one.run_id, {})
    with pytest.raises(KeyError):
        store.load_run("x")
    with pytest.raises(ExportError):
        export_target(store, file)
    assert store.set_current_run(one.run_id).current_run_id == one.run_id
    copy = store.copy_to(tmp_path / "副本.mathagent")
    assert store.manifest.project_id != copy.manifest.project_id
    assert copy.load_run(one.run_id) == one
    with pytest.raises(ProjectExistsError):
        store.copy_to(file)
    file.unlink()
    saved, other = ProjectFile.read(copy.directory)
    assert other == book and other.current == second
    assert other.data(data.key, 1) == data
    saved.save_book(other)
    with pytest.raises(ProjectStoreError):
        copy.save_book(book)


def test_project_errors(tmp_path):
    path = tmp_path / "文件.mathagent"
    with pytest.raises(ValueError):
        ProjectFile.new(tmp_path / "a.json")
    with pytest.raises(ProjectFormatError):
        ProjectFile.read(path)
    store = ProjectFile.new(path)
    with pytest.raises(ProjectExistsError):
        ProjectFile.new(path)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE project SET id='different',selected='lost'")
    db.close()
    with pytest.raises(ProjectFormatError):
        ProjectFile.read(path)
    with pytest.raises(ProjectStoreError):
        store.save_book(Book())
    path.write_bytes(b"corrupt")
    with pytest.raises(ProjectFormatError):
        ProjectFile.read(path)
    for cols in [("x", "x"), ("",), ("a", "b")]:
        with pytest.raises(ValueError):
            Dataset("data", cols, (("1",),))
    with pytest.raises(ValueError):
        Dataset("data", ("x",), ())
    with pytest.raises(ValueError):
        Book.parse({})
    b = Book()
    b.add("x").dataset = "lost"
    with pytest.raises(ValueError):
        Book.parse(b.payload())
    b.active = "absent"
    with pytest.raises(ValueError):
        Book.parse(b.payload())
