"""Durable identities shared by the editor, history, data workspace and assistant."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import cast

from mathagent.core.contracts import JsonObject, new_id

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
            "model_revision": self.revision,
            "draft": self.source,
            "dataset": self.dataset,
            "data_version": self.version,
            "mapping": dict(self.mapping),
            "origin_run": self.origin,
            "extra": dict(self.extra),
        }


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

    def rename(self, key: str, name: str) -> None:
        name = name.strip()
        if not name or len(name) > 80 or any(c in name for c in "\n\r\t"):
            raise ValueError("名称须为 1 至 80 个字符")
        if any(m.key != key and m.name.casefold() == name.casefold() for m in self.models):
            raise ValueError("此模型名称已使用")
        next(m for m in self.models if m.key == key).name = name

    def data(self, key: str, version: int = 0) -> Dataset:
        for table in reversed(self.datasets):
            if table.key == key and (not version or table.version == version):
                return table
        raise ValueError("找不到引用的数据版本")

    def payload(self) -> JsonObject:
        return cast(JsonObject, asdict(self))

    @classmethod
    def parse(cls, value: JsonObject) -> Book:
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
            if (models and not book.current) or len({m.key for m in models}) != len(models):
                raise ValueError("工程的模型索引无效")
            if not isinstance(book.counters, dict) or any(
                k not in LABELS or type(v) is not int or v < 0 for k, v in book.counters.items()
            ):
                raise ValueError("工程编号无效")
            for m in models:
                if not isinstance(m.source, str) or not m.key or m.revision < 1:
                    raise ValueError("工程草稿损坏")
                book.rename(m.key, m.name)
                if m.dataset:
                    if not isinstance(m.mapping, dict) or m.mapping.get("kind") not in (
                        "fit",
                        "linear",
                        "dynamic",
                    ):
                        raise ValueError("字段映射损坏")
                    book.data(m.dataset, m.version)
            return book
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError("工程内容损坏或格式不受支持") from exc
