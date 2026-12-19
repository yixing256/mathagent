"""Durable identities shared by the editor, history, data workspace and assistant."""

from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
from typing import cast

from mathagent.core.contracts import JsonObject, JsonValue, new_id

LABELS = {
    "linear": "线性规划",
    "integer": "整数规划",
    "nonlinear": "非线性优化",
    "fit": "曲线拟合",
    "dynamic": "动态仿真",
    "blank": "模型",
}


def family(source: str) -> str:
    match = re.search(r"""(?m)^\s*kind\s*=\s*["'](\w+)["']""", source)
    return match[1] if match and match[1] in LABELS else "blank"


@dataclass(frozen=True)
class Dataset:
    name: str
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    version: int = 1
    key: str = field(default_factory=lambda: new_id("data"))
    note: str = "导入"
    types: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (
            not isinstance(self.key, str)
            or not self.key
            or type(self.version) is not int
            or not isinstance(self.name, str)
            or not isinstance(self.note, str)
            or not all(isinstance(c, str) for c in (*self.columns, *self.types))
        ):
            raise ValueError("数据版本信息损坏")
        if self.types and len(self.types) != len(self.columns):
            raise ValueError("数据类型与列数不匹配")
        if not self.name.strip() or not self.columns or not all(self.columns):
            raise ValueError("数据集名称和列名不能为空")
        if len(set(self.columns)) != len(self.columns):
            raise ValueError("列名重复，请修正表头")
        if self.version < 1 or not self.rows:
            raise ValueError("需要至少一行有效数据")
        for i, row in enumerate(self.rows, 1):
            if len(row) != len(self.columns) or any(not isinstance(v, str) for v in row):
                raise ValueError(f"第 {i} 行列数与表头不一致")


class RunSnapshot(dict[str, JsonValue]):
    """Carry immutable table data to the writer without repeating it in run JSON."""

    def __init__(self, fields: JsonObject, linked: Dataset | None) -> None:
        super().__init__(fields)
        self.linked = linked


@dataclass
class Draft:
    name: str
    source: str
    key: str = field(default_factory=lambda: new_id("model"))
    revision: int = 1
    dataset: str = ""
    version: int = 0
    mapping: dict[str, str] = field(default_factory=dict)
    origin: str = ""
    extra: JsonObject = field(default_factory=dict)

    def edit(self, source: str) -> None:
        if self.source != source:
            self.source = source
            self.revision += 1

    def snapshot(self) -> JsonObject:
        return {
            "model_id": self.key,
            "model_name": self.name,
            "model_revision": self.revision,
            "draft": self.source,
            "dataset": self.dataset,
            "data_version": self.version,
            "mapping": dict(self.mapping),
            "origin_run": self.origin,
            "extra": deepcopy(self.extra),
        }

    @classmethod
    def from_snapshot(cls, snap: JsonObject) -> Draft:
        return cls(
            name=cast(str, snap["model_name"]),
            source=cast(str, snap["draft"]),
            key=cast(str, snap["model_id"]),
            revision=cast(int, snap["model_revision"]),
            dataset=cast(str, snap["dataset"]),
            version=cast(int, snap["data_version"]),
            mapping=cast(dict[str, str], snap["mapping"]),
            origin=cast(str, snap["origin_run"]),
            extra=cast(JsonObject, snap["extra"]),
        )


@dataclass
class Book:
    models: list[Draft] = field(default_factory=list)
    datasets: list[Dataset] = field(default_factory=list)
    counters: dict[str, int] = field(default_factory=dict)
    active: str = ""
    pane: str = "studio"

    @property
    def current(self) -> Draft | None:
        return next((m for m in self.models if m.key == self.active), None)

    def add(self, source: str, kind: str = "") -> Draft:
        kind = kind or family(source)
        while True:
            self.counters[kind] = self.counters.get(kind, 0) + 1
            name = f"{LABELS[kind]} {self.counters[kind]}"
            if all(m.name != name for m in self.models):
                break
        item = Draft(name, source)
        self.models.append(item)
        self.active = item.key
        return item

    @staticmethod
    def _name(name: str) -> str:
        name = name.strip()
        if not name or len(name) > 80 or any(c in name for c in "\n\r\t"):
            raise ValueError("名称须为 1 至 80 个字符")
        return name

    def rename(self, key: str, name: str) -> None:
        name = self._name(name)
        if any(m.key != key and m.name.casefold() == name.casefold() for m in self.models):
            raise ValueError("此模型名称已使用")
        next(m for m in self.models if m.key == key).name = name

    def data(self, key: str, version: int = 0) -> Dataset:
        matches = (
            d for d in self.datasets if d.key == key and (not version or d.version == version)
        )
        table = max(matches, key=lambda d: d.version, default=None)
        if table is None:
            raise ValueError("找不到引用的数据版本")
        return table

    def freeze(self) -> Book:
        """Capture all editable state before handing it to a worker. Tables are immutable."""
        return replace(
            self,
            models=deepcopy(self.models),
            datasets=list(self.datasets),
            counters=dict(self.counters),
        )

    def run_snapshot(self, raw: JsonObject) -> JsonObject:
        m = self.current
        if not m:
            return deepcopy(raw)
        linked = self.data(m.dataset, m.version) if m.dataset else None
        return RunSnapshot({**deepcopy(raw), **m.snapshot()}, linked)

    def archive(self, draft: Draft) -> bool:
        """Keep a new model discoverable without overwriting a previously saved draft."""
        if any(m.key == draft.key for m in self.models):
            return False
        kind = family(draft.source)
        number = re.fullmatch(rf"{LABELS[kind]} (\d+)", draft.name)
        names = {m.name.casefold() for m in self.models}
        if draft.name.casefold() in names:
            # A different, unsaved rename may have released this name in the editor.
            base = draft.name
            index = 1
            while draft.name.casefold() in names:
                suffix = f" (运行 {index})"
                draft.name = base[: 80 - len(suffix)] + suffix
                index += 1
        self.counters[kind] = max(self.counters.get(kind, 0), int(number[1]) if number else 1)
        self.models.append(draft)
        if not self.active:
            self.active = draft.key
        return True

    def payload(self) -> JsonObject:
        return cast(JsonObject, asdict(self))

    @classmethod
    def parse(cls, value: JsonObject, *, versions: set[tuple[str, int]] | None = None) -> Book:
        from typing import Any

        raw = cast(dict[str, Any], value)
        try:
            models = [Draft(**m) for m in raw["models"]]
            datasets = [
                Dataset(
                    **{
                        **d,
                        "columns": tuple(d["columns"]),
                        "types": tuple(d.get("types", [])),
                        "rows": tuple(tuple(r) for r in d["rows"]),
                    }
                )
                for d in raw["datasets"]
            ]
            book = cls(models, datasets, raw["counters"], raw["active"], raw["pane"])
            book.validate(versions)
            return book
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError("工程内容损坏或格式不受支持") from exc

    def validate(self, versions: set[tuple[str, int]] | None = None) -> None:
        if (
            not isinstance(self.pane, str)
            or not isinstance(self.active, str)
            or (self.active and not self.current)
            or len({m.key for m in self.models}) != len(self.models)
        ):
            raise ValueError("工程的模型索引无效")
        if not isinstance(self.counters, dict) or any(
            k not in LABELS or type(v) is not int or v < 0 for k, v in self.counters.items()
        ):
            raise ValueError("工程编号无效")
        if versions is None:
            versions = {(t.key, t.version) for t in self.datasets}
            if len(versions) != len(self.datasets):
                raise ValueError("工程中的数据版本重复")
        names = set()
        for m in self.models:
            if (
                not isinstance(m.source, str)
                or not isinstance(m.name, str)
                or not isinstance(m.key, str)
                or not m.key
                or type(m.revision) is not int
                or m.revision < 1
                or not isinstance(m.dataset, str)
                or type(m.version) is not int
                or not isinstance(m.extra, dict)
                or not isinstance(m.origin, str)
                or not isinstance(m.mapping, dict)
                or not all(isinstance(v, str) for v in m.mapping.values())
            ):
                raise ValueError("工程草稿损坏")
            name = self._name(m.name).casefold()
            if name in names:
                raise ValueError("此模型名称已使用")
            names.add(name)
            if m.dataset:
                if m.mapping.get("kind") not in ("fit", "linear", "dynamic"):
                    raise ValueError("字段映射损坏")
                if (m.dataset, m.version) not in versions:
                    raise ValueError("找不到引用的数据版本")
            elif m.version:
                raise ValueError("数据版本缺少对应的数据集")
