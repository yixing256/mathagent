"""Acceptance cases for draft saves and independent, immutable run history."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from mathagent.core.book import Book, Dataset
from mathagent.services.project_file import ProjectFile
from mathagent.services.project_store import (
    ProjectExistsError,
    ProjectFormatError,
    ProjectStoreError,
)

from .helpers import profit_case


def publish(store, snap):
    case = profit_case()
    return store.save_run(case.problem, case.solution, task_id="solver", input_snapshot=snap)


def test_save_at_home_and_reject_invalid_save(tmp_path):
    store = ProjectFile.new(tmp_path / "首页.mathagent")
    book = Book()
    book.add("kind = 'linear'")
    book.active = ""
    store.save_book(book)
    assert ProjectFile.read(store.directory)[1] == book
    book.active = "missing"
    with pytest.raises(ValueError, match="索引"):
        store.save_book(book)
    assert ProjectFile.read(store.directory)[1].active == ""


def test_running_b_does_not_save_edits_to_a_or_b(tmp_path):
    store = ProjectFile.new(tmp_path / "保留运行.mathagent")
    book = Book()
    first = book.add("kind = 'linear'")
    second = book.add("kind = 'dynamic'")
    store.save_book(book)
    first.edit("未保存的 A")
    second.edit("提交时的 B")
    store.workspace = book  # Expose the old failure even when tested without a window.
    snap = second.snapshot()
    second.edit("运行期间的 B")
    run = publish(store, snap)
    reopened, saved = ProjectFile.read(store.directory)
    assert [m.source for m in saved.models] == ["kind = 'linear'", "kind = 'dynamic'"]
    assert reopened.load_current_run() == run
    assert run.input_snapshot["draft"] == "提交时的 B"
    assert run.input_snapshot["model_name"] == second.name


def test_bound_data_is_captured_without_other_drafts(tmp_path):
    store = ProjectFile.new(tmp_path / "首次运行.mathagent")
    book = Book()
    book.add("kind = 'dynamic'")
    m = book.add("kind = 'dynamic'")
    m.extra = {"settings": ["original"]}
    t = Dataset("输入", ("Kp",), (("1",),))
    t2 = replace(t, version=2, rows=(("2",),))
    t3 = replace(t, version=3, rows=(("3",),))
    book.datasets.extend([t, t2, t3])
    m.dataset, m.version, m.mapping = t.key, 2, {"kind": "dynamic", "Kp": "Kp"}
    raw = {"nested": [1]}
    snap = book.run_snapshot(raw)
    m.version = 3
    m.name = "新名字"
    m.mapping["Kp"] = "其他列"
    m.extra["settings"][0] = "changed"
    raw["nested"].append(2)
    run = publish(store, snap)
    assert run.input_snapshot["nested"] == [1]
    assert "rows" not in run.input_snapshot
    reopened, saved = ProjectFile.read(store.directory)
    assert len(saved.models) == 1 and saved.models[0].key == m.key
    assert saved.models[0].name == "动态仿真 2"
    assert saved.models[0].extra == {"settings": ["original"]}
    assert saved.models[0].mapping["Kp"] == "Kp"
    assert saved.datasets == [t2]
    assert saved.add(m.source).name == "动态仿真 3"
    assert reopened.load_run(run.run_id) == run
    store.save_book(book)
    assert ProjectFile.read(store.directory)[1] == book


def test_frozen_save_as_is_atomic_and_never_overwrites(tmp_path):
    first = tmp_path / "原件.mathagent"
    new = tmp_path / "副本.mathagent"
    book = Book()
    model = book.add("kind = 'linear'")
    data = Dataset("实验", ("原值",), (("5",),))
    book.datasets.append(data)
    frozen = book.freeze()
    assert frozen.datasets[0] is data
    model.edit("新内容")
    store = ProjectFile.save_as(first, frozen)
    assert ProjectFile.read(first)[1] == frozen
    run = publish(store, model.snapshot())
    with pytest.raises(ProjectExistsError):
        ProjectFile.save_as(first, book, store)
    book.active = "absent"
    with pytest.raises(ValueError):
        ProjectFile.save_as(new, book, store)
    assert not new.exists()
    book.active = model.key
    copy = ProjectFile.save_as(new, book, store)
    assert copy.identity != store.identity and copy.load_current_run() == run
    assert ProjectFile.read(new)[1] == book
    assert ProjectFile.read(first)[1] == frozen
    assert sorted(tmp_path.iterdir()) == sorted([new, first])


def test_run_version_collision_rolls_back_entire_transaction(tmp_path):
    store = ProjectFile.new(tmp_path / "数据冲突.mathagent")
    book = Book()
    m = book.add("kind = 'linear'")
    t = Dataset("上界", ("列",), (("1",),))
    book.datasets = [t]
    store.save_book(book)
    original = publish(store, book.run_snapshot({}))
    m.dataset, m.version, m.mapping = t.key, 1, {"kind": "linear"}
    book.datasets = [replace(t, rows=(("2",),))]
    gen = store.generation
    with pytest.raises(ProjectStoreError, match="版本"):
        publish(store, book.run_snapshot({}))
    assert store.generation == gen
    assert store.run_ids == (original.run_id,)
    assert store.load_current_run() == original
    assert ProjectFile.read(store.directory)[1].datasets == [t]


def test_corrupt_or_missing_data_blocks_fail_to_open(tmp_path):
    path = tmp_path / "损坏.mathagent"
    table = Dataset("大数据", ("x",), tuple((str(i),) for i in range(20_000)))
    book = Book(datasets=[table])
    ProjectFile.save_as(path, book)
    assert ProjectFile.read(path)[1] == book
    db = sqlite3.connect(path)
    try:
        with db:
            assert db.execute("SELECT count(*) FROM data_blocks").fetchone()[0] > 1
            db.execute("DELETE FROM data_blocks WHERE block=1")
    finally:
        db.close()
    with pytest.raises(ProjectFormatError, match="数据"):
        ProjectFile.read(path)


def test_existing_model_new_data_run_preserves_saved_link(tmp_path):
    book = Book()
    table = Dataset("输入", ("x",), (("1",),))
    m = book.add("kind = 'fit'")
    m.dataset, m.version, m.mapping = table.key, 1, {"kind": "fit", "x": "x"}
    book.datasets.append(table)
    store = ProjectFile.save_as(tmp_path / "拟合.mathagent", book)
    changed = replace(table, version=2, rows=(("2",),))
    book.datasets.extend([changed, replace(changed, version=3)])
    m.version = 2
    m.edit("kind = 'fit'\n# 使用新数据")
    record = publish(store, book.run_snapshot({}))
    publish(store, book.run_snapshot({}))
    reopened, saved = ProjectFile.read(store.directory)
    assert saved.current.version == 1 and saved.current.source == "kind = 'fit'"
    assert saved.datasets == [table, changed]
    assert reopened.load_run(record.run_id).input_snapshot["data_version"] == 2
    with reopened.connection() as db:
        assert db.execute("SELECT count(*) FROM data_blocks").fetchone()[0] == 2
    with pytest.raises(ProjectStoreError, match="模型"):
        reopened.save_book(Book())


def test_partial_write_failure_does_not_cache_rolled_back_data(tmp_path, monkeypatch):
    from mathagent.services import project_file

    store = ProjectFile.new(tmp_path / "故障恢复.mathagent")
    t = Dataset("输入", ("x",), (("1",),))
    book = Book(datasets=[t])
    m = book.add("kind = 'fit'")
    m.dataset, m.version, m.mapping = t.key, 1, {"kind": "fit"}
    snap = book.run_snapshot({})

    def fail(table):
        yield '[["1"]]'
        raise OSError("模拟写盘失败")

    with monkeypatch.context() as patch:
        patch.setattr(project_file, "_blocks", fail)
        with pytest.raises(OSError, match="模拟写盘失败"):
            publish(store, snap)
    assert store.run_ids == ()
    assert ProjectFile.read(store.directory)[1] == Book()
    assert publish(store, snap) == store.load_current_run()
    assert ProjectFile.read(store.directory)[1] == book


def test_writers_serialize_on_one_handle_and_detect_stale_copies(tmp_path):
    book = Book()
    model = book.add("kind = 'fit'")
    store = ProjectFile.save_as(tmp_path / "并发.mathagent", book)
    stale, _ = ProjectFile.read(store.directory)
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = []
        for i in range(8):
            model.edit(f"kind = 'fit'\n# {i}")
            futures.append(pool.submit(publish, store, book.run_snapshot({})))
            futures.append(pool.submit(store.save_book, book.freeze()))
        for future in futures:
            future.result()
    assert len(ProjectFile.read(store.directory)[0].run_ids) == 8
    copy = tmp_path / "副本.mathagent"
    with pytest.raises(ProjectStoreError, match="另一窗口"):
        ProjectFile.save_as(copy, book, stale)
    assert not copy.exists()


def test_name_reused_after_uncommitted_rename_does_not_corrupt_saved_book(tmp_path):
    book = Book()
    prior = book.add("kind = 'fit'")
    store = ProjectFile.save_as(tmp_path / "命名.mathagent", book)
    original = prior.name
    book.rename(prior.key, "更名")
    newer = book.add("kind = 'linear'")
    book.rename(newer.key, original)
    run = publish(store, book.run_snapshot({}))
    reopened, saved = ProjectFile.read(store.directory)
    assert saved.models[0].name == original
    assert saved.models[1].name != original and saved.models[1].key == newer.key
    assert reopened.load_run(run.run_id).input_snapshot["model_name"] == original
