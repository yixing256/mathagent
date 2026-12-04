"""ai/redact.py — 日志脱敏：密钥只留后四位，手机号与超长 token 一律遮掉。"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

_SK = re.compile(r"(sk|ak|key|token)[-_][A-Za-z0-9_\-]{12,}", re.IGNORECASE)
_BEARER = re.compile(r"(Bearer\s+)([A-Za-z0-9._\-]{8,})", re.IGNORECASE)
_HEXISH = re.compile(r"\b[A-Fa-f0-9]{32,}\b")
_PHONE = re.compile(r"(?<!\d)(1[3-9]\d{9})(?!\d)")


def mask_key(key: str, keep: int = 4) -> str:
    if not key:
        return ""
    if len(key) <= keep:
        return "*" * len(key)
    return "*" * 4 + key[-keep:]


def redact(text: str) -> str:
    if not text:
        return ""
    out = _BEARER.sub(lambda m: m.group(1) + "****", text)
    out = _SK.sub(lambda m: m.group(1) + "-****", out)
    out = _HEXISH.sub("****", out)
    out = _PHONE.sub(lambda m: m.group(1)[:3] + "****" + m.group(1)[-4:], out)
    return out


def redact_mapping(data: Mapping[str, Any]) -> dict[str, Any]:
    """请求头/请求体打日志前过一遍；键名像密钥的直接替换。"""
    result: dict[str, Any] = {}
    for key, value in data.items():
        lowered = key.lower()
        if any(word in lowered for word in ("key", "token", "secret", "password", "authorization")):
            result[key] = "****"
        elif isinstance(value, Mapping):
            result[key] = redact_mapping(value)
        elif isinstance(value, list | tuple):
            result[key] = [
                redact_mapping(v)
                if isinstance(v, Mapping)
                else redact(v)
                if isinstance(v, str)
                else v
                for v in value
            ]
        elif isinstance(value, str):
            result[key] = redact(value)
        else:
            result[key] = value
    return result
