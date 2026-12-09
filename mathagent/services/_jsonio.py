"""Strict JSON helpers used by the task and project services."""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Protocol, cast

from mathagent.core.contracts import JsonObject, JsonValue

_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class JsonFormatError(ValueError):
    """Raised when data cannot be represented by the project JSON contract."""


class ReplaceFile(Protocol):
    """Callable used to atomically publish a completed temporary file."""

    def __call__(self, source: Path, destination: Path) -> None: ...


def replace_file(source: Path, destination: Path) -> None:
    """Replace a file on the same volume using the platform's atomic primitive."""
    os.replace(source, destination)


def dumps(value: JsonValue, *, indent: int | None = 2) -> str:
    """Serialize JSON without allowing NaN, infinity, or implicit coercion."""
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            indent=indent,
            separators=(",", ":") if indent is None else None,
        )
    except (TypeError, ValueError) as error:
        raise JsonFormatError(f"无法编码为 JSON: {error}") from error


def _reject_constant(value: str) -> JsonValue:
    raise JsonFormatError(f"JSON 中不允许非有限数值: {value}")


def loads(text: str, *, source: str = "JSON") -> JsonValue:
    """Parse strict JSON and reject non-standard NaN and infinity constants."""
    try:
        parsed: object = json.loads(text, parse_constant=_reject_constant)
    except (json.JSONDecodeError, JsonFormatError) as error:
        raise JsonFormatError(f"{source} 不是有效 JSON: {error}") from error
    return cast(JsonValue, parsed)


def require_object(value: object, *, field: str) -> JsonObject:
    """Return a JSON object or raise a contextual format error."""
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise JsonFormatError(f"{field} 必须是 JSON 对象")
    return cast(JsonObject, value)


def safe_identifier(value: str, *, field: str) -> str:
    """Validate an identifier before using it as a portable file name."""
    if not _ID_PATTERN.fullmatch(value):
        raise ValueError(f"{field} 只能包含 ASCII 字母、数字、点、下划线和连字符")
    return value


def read_json(path: Path) -> JsonValue:
    """Read one UTF-8 JSON document."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise OSError(f"无法读取 {path}: {error}") from error
    return loads(text, source=str(path))


def read_json_object(path: Path) -> JsonObject:
    """Read one UTF-8 JSON object."""
    return require_object(read_json(path), field=str(path))


def _temporary_path(destination: Path) -> tuple[int, Path]:
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        suffix=".tmp",
        dir=destination.parent,
    )
    return descriptor, Path(name)


def atomic_write_text(
    destination: Path,
    text: str,
    *,
    replacer: ReplaceFile = replace_file,
    overwrite: bool = True,
    encoding: str = "utf-8",
) -> None:
    """Write UTF-8 text completely before atomically publishing it.

    Publish without replacement using Windows rename or a POSIX hard link.
    """
    descriptor, temporary = _temporary_path(destination)
    try:
        with os.fdopen(descriptor, "w", encoding=encoding, newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if overwrite:
            replacer(temporary, destination)
        elif os.name == "nt":
            # Windows rename atomically fails if the destination already exists.
            os.rename(temporary, destination)
        else:
            os.link(temporary, destination)
            temporary.unlink()
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def atomic_write_json(
    destination: Path,
    value: JsonValue,
    *,
    replacer: ReplaceFile = replace_file,
    indent: int | None = 2,
    overwrite: bool = True,
) -> None:
    """Write one UTF-8 JSON document using the atomic publication rule."""
    atomic_write_text(
        destination,
        f"{dumps(value, indent=indent)}\n",
        replacer=replacer,
        overwrite=overwrite,
    )
