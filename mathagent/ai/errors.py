"""ai/errors.py — 唯一的异常出口。

其它模块禁止 raise 裸 Exception；上层只看 code 与 user_message。
"""

from __future__ import annotations

from enum import Enum


class LLMErrorCode(str, Enum):
    AUTH = "auth"
    RATE_LIMIT = "rate_limit"
    INVALID_REQUEST = "invalid_request"
    CONTEXT_LENGTH = "context_length"
    CONTENT_FILTER = "content_filter"
    NETWORK = "network"
    PROTOCOL = "protocol"
    CANCELED = "canceled"
    UNKNOWN = "unknown"
    UNSUPPORTED_CAPABILITY = "unsupported_capability"  # 本地扩展：能力矩阵拒绝


_USER_MESSAGES: dict[LLMErrorCode, str] = {
    LLMErrorCode.AUTH: "密钥无效或已过期，请在设置中重新填写。",
    LLMErrorCode.RATE_LIMIT: "请求太频繁，已暂停，请稍后再试。",
    LLMErrorCode.INVALID_REQUEST: "请求参数不被该服务接受，请检查模型名称与设置。",
    LLMErrorCode.CONTEXT_LENGTH: "内容太长，超出了该模型的上下文上限，请缩短要解释的内容。",
    LLMErrorCode.CONTENT_FILTER: "服务拒绝了这段内容（内容过滤），请换一种说法。",
    LLMErrorCode.NETWORK: "连不上服务，请检查网络或服务地址。",
    LLMErrorCode.PROTOCOL: "服务返回了无法识别的内容，请确认接口类型是否选对。",
    LLMErrorCode.CANCELED: "已取消。",
    LLMErrorCode.UNKNOWN: "AI 服务出错，请稍后再试。",
    LLMErrorCode.UNSUPPORTED_CAPABILITY: "当前模型不支持这个功能。",
}

_RETRYABLE = {LLMErrorCode.RATE_LIMIT, LLMErrorCode.NETWORK}


class LLMError(Exception):
    def __init__(
        self,
        code: LLMErrorCode,
        detail: str = "",
        status: int | None = None,
        user_message: str | None = None,
        retry: bool | None = None,
        retry_after: float | None = None,
    ):
        self.code = code
        self._retry = retry
        self.retry_after = retry_after
        self.detail = detail
        self.status = status
        self.user_message = user_message or _USER_MESSAGES[code]
        super().__init__(detail or self.user_message)

    @property
    def retryable(self) -> bool:
        if self._retry is not None:
            return self._retry
        if self.status is not None and 500 <= self.status < 600:
            return True
        return self.code in _RETRYABLE

    def __str__(self) -> str:
        return f"[{self.code.value}] {self.detail or self.user_message}"


class UnsupportedCapability(LLMError):
    def __init__(self, capability: str, profile: str = "", known_unsupported: bool = True):
        self.capability = capability
        self.profile_name = profile
        where = f"（{profile}）" if profile else ""
        if known_unsupported:
            detail = f"capability {capability} unsupported{where}"
            message = f"当前模型不支持「{capability}」，请换一个模型或关闭该功能。"
        else:
            detail = f"capability {capability} unverified{where}"
            message = (
                f"还不能确认这个模型支持「{capability}」。"
                "先用 tools/run_live.py 测一次，或者关掉该功能。"
            )
        super().__init__(
            LLMErrorCode.UNSUPPORTED_CAPABILITY,
            detail,
            user_message=message,
        )


def from_status(status: int, body: str = "") -> LLMError:
    """HTTP 状态 → 错误分类。400/422 再按正文细分超长与内容过滤。"""
    text = body.lower()
    if status in (401, 403):
        return LLMError(LLMErrorCode.AUTH, body, status)
    if status == 429:
        return LLMError(LLMErrorCode.RATE_LIMIT, body, status)
    if 500 <= status < 600:
        # 5xx 先判：正文里可能恰好出现 safety / context 之类的词，
        # 不能因为这几个词就把一个可重试的服务故障改成不可重试。
        return LLMError(LLMErrorCode.UNKNOWN, body, status)
    if status == 413 or "context_length" in text or "too long" in text or "maximum context" in text:
        return LLMError(LLMErrorCode.CONTEXT_LENGTH, body, status)
    if "content_filter" in text or "content policy" in text or "safety" in text:
        return LLMError(LLMErrorCode.CONTENT_FILTER, body, status)
    if status in (400, 422):
        return LLMError(LLMErrorCode.INVALID_REQUEST, body, status)
    if status == 402:
        return LLMError(
            LLMErrorCode.AUTH,
            body,
            status,
            user_message="账户额度不足，请先充值或更换密钥。",
        )
    return LLMError(LLMErrorCode.PROTOCOL, body, status)
