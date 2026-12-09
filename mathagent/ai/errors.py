"""ai/errors.py — 唯一的异常出口。

其它模块禁止 raise 裸 Exception；上层只看 code 与 user_message。
"""

from __future__ import annotations

from enum import Enum

from .redact import redact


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


_CAPABILITY_LABELS: dict[str, str] = {
    "vision": "看图",
    "tools": "工具调用",
    "json_mode": "JSON 输出",
    "thinking": "思考过程",
    "usage": "用量统计",
    "max_tokens": "长度上限",
    "stop": "停止词",
    "stream": "流式输出",
}


def capability_label(name: str) -> str:
    """能力名给用户看的时候说中文；没登记的原样返回，不猜。"""
    return _CAPABILITY_LABELS.get(name, name)


_USER_MESSAGES: dict[LLMErrorCode, str] = {
    LLMErrorCode.AUTH: "密钥不对或已经失效。请到设置里重新填一次。",
    LLMErrorCode.RATE_LIMIT: "服务有点忙，请求被限流了。等几秒再点一次。",
    LLMErrorCode.INVALID_REQUEST: (
        "这个服务不接受当前的请求，多半是模型名写错或接口类型选错。请检查设置里的「模型」和「接口类型」。"
    ),
    LLMErrorCode.CONTEXT_LENGTH: (
        "要解释的内容太长，超过了模型一次能读的上限。请少选几行，或换一个上下文更大的模型。"
    ),
    LLMErrorCode.CONTENT_FILTER: (
        "服务判定这段内容不适合处理（内容过滤），拒绝了。换个问法或换一个模型试试。"
    ),
    LLMErrorCode.NETWORK: (
        "连不上服务。请检查网络，以及设置里的服务地址是否写对"
        "（一般形如 https://api.xxx.com，不要带后面的路径）。"
    ),
    LLMErrorCode.PROTOCOL: (
        "服务返回的内容看不懂，通常是接口类型选错了。"
        "请确认「OpenAI 兼容」和「Anthropic 兼容」选对了没有。"
    ),
    LLMErrorCode.CANCELED: "已取消。",
    LLMErrorCode.UNKNOWN: (
        "服务端出错了，不是你的操作问题。过一会儿再试一次；反复失败就换个模型。"
    ),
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
        self.detail = redact(detail)
        self.status = status
        self.user_message = user_message or _USER_MESSAGES[code]
        super().__init__(self.detail or self.user_message)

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
        label = capability_label(capability)
        if known_unsupported:
            detail = f"capability {capability} unsupported{where}"
            message = f"当前模型不支持「{label}」，请换一个模型或关掉这个功能。"
        else:
            detail = f"capability {capability} unverified{where}"
            message = (
                f"还不能确认这个模型支持「{label}」。"
                "可以先在设置里点一次「保存密钥」试试，或者关掉这个功能。"
            )
        super().__init__(
            # 能力拒绝不新增错误码：角色包 §5 的九类之外不许扩，
            # 这里归到 invalid_request，靠这个异常类型和文案让上层区分。
            LLMErrorCode.INVALID_REQUEST,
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
