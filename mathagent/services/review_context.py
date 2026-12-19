"""Bounded, per-request context for the selected workbench surface."""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Mapping
from itertools import islice

from mathagent.core.book import Dataset, Draft
from mathagent.core.contracts import RunRecord
from mathagent.services.chats import clean

_PRIVATE = re.compile(
    r"(?i)api[ _-]?key|password|passwd|token|authorization|secret|"
    r"密钥|口令|密码|身份证|手机|电话|邮箱|^path$"
)


def compact(value: object, depth: int = 0) -> object:
    if isinstance(value, str):
        return clean(value)[:360]
    if isinstance(value, Mapping):
        if depth >= 6:
            return "已省略"
        result = {
            clean(str(k))[:80]: compact(v, depth + 1)
            for k, v in islice(value.items(), 32)
            if not _PRIVATE.search(str(k))
        }
        if len(value) > 32:
            result["字段总数"] = len(value)
        return result
    if isinstance(value, list | tuple):
        if depth >= 6:
            return "已省略"
        if len(value) > 16:
            return {
                "总数": len(value),
                "前段": compact(value[:8], depth + 1),
                "末段": compact(value[-2:], depth + 1),
            }
        return [compact(v, depth + 1) for v in value]
    return value


def table_preview(table: Dataset) -> dict[str, object]:
    visible = [i for i, name in enumerate(table.columns[:12]) if not _PRIVATE.search(name)]
    return {
        "总行数": len(table.rows),
        "总列数": len(table.columns),
        "列名": [table.columns[i] for i in visible],
        "前五行": [[row[i] for i in visible] for row in table.rows[:5]],
        "版本": table.version,
    }


def run_summary(record: RunRecord, key: str) -> dict[str, object]:
    snap = record.input_snapshot or {}
    if snap.get("model_id") != key:
        raise ValueError("运行记录与所选模型不匹配，请重新选择。")
    return {
        "运行修订": snap.get("model_revision"),
        "状态": record.status,
        "输入": record.problem,
        "结果": record.solution,
    }


def draft_summary(model: Draft) -> dict[str, object]:
    try:
        fields = tomllib.loads(model.source)
    except (ValueError, RecursionError):
        return {"提示": "当前文档格式不完整，请先校验模型。"}
    return {
        "模型": model.name,
        "草稿修订": model.revision,
        "参数": fields,
        "单位与约束": model.extra,
        "数据版本": model.version,
        "列映射": model.mapping,
    }


def encode_context(fields: dict[str, object]) -> str:
    """Bound each section independently so a long series cannot hide other fields."""
    sections: dict[str, object] = {}
    for key, value in fields.items():
        part = compact(value)
        if len(json.dumps(part, ensure_ascii=False)) > 6000:
            part = "内容过长，已省略。请缩小数据范围或使用已验证的工具调用。"
        sections[key] = part
    return json.dumps(sections, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
