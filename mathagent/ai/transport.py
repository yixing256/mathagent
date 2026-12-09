"""ai/transport.py — httpx 封装：超时、重试、取消、流式读行。

超时按 00-base/12-role-ai：连接 10s、普通响应 120s、流式空闲 300s。
重试只对 rate_limit / network / 5xx，最多 2 次，退避 2s → 4s + 抖动；
流式已经吐过正文就不再重试（会产生重复内容）。
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterator, Mapping
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from .errors import LLMError, LLMErrorCode, from_status
from .redact import redact

CONNECT_TIMEOUT = 10.0  # 角色包 §5 定的是 10s，不改规则就按 10s 来
READ_TIMEOUT = 120.0
STREAM_IDLE_TIMEOUT = 300.0
MAX_RETRIES = 2
BASE_DELAYS = (2.0, 4.0)
RETRY_AFTER_CAP = 30.0  # 服务端说要等一小时，也不能真让用户干等
WAIT_STEP = 0.1  # 等待期间每隔这么久检查一次「用户是不是点了取消」


def _timeout(read: float) -> httpx.Timeout:
    return httpx.Timeout(connect=CONNECT_TIMEOUT, read=read, write=read, pool=CONNECT_TIMEOUT)


def retry_delay(attempt: int) -> float:
    base = BASE_DELAYS[min(attempt, len(BASE_DELAYS) - 1)]
    return base + random.uniform(0, 0.5)


@dataclass
class Transport:
    client: httpx.Client | None = None
    sleep: Callable[[float], None] = time.sleep
    _client: httpx.Client | None = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._client = self.client

    def close(self) -> None:
        if self._client is not None:
            self._client.close()

    def wait(
        self,
        delay: float,
        should_stop: Callable[[], bool] | None = None,
    ) -> None:
        """可中断的退避等待：分段睡眠，期间每次都能响应取消。"""
        remaining = max(0.0, delay)
        while remaining > 0:
            if should_stop is not None and should_stop():
                raise LLMError(LLMErrorCode.CANCELED, "stopped while waiting to retry")
            step = min(WAIT_STEP, remaining)
            self.sleep(step)
            remaining -= step
        if should_stop is not None and should_stop():
            raise LLMError(LLMErrorCode.CANCELED, "stopped while waiting to retry")

    # ---- 流式 ----
    def stream_lines(
        self,
        url: str,
        headers: Mapping[str, str],
        payload: Mapping[str, Any],
        timeout_s: float = STREAM_IDLE_TIMEOUT,
        should_stop: Callable[[], bool] | None = None,
    ) -> Iterator[str]:
        try:
            if self._client is None:
                # 每个同步工作线程拥有自己的事件循环，取消只影响本次 HTTP 请求。
                with asyncio.Runner() as runner:
                    lines = _network_lines(url, headers, payload, timeout_s)
                    try:
                        while True:
                            line = runner.run(_next_line(lines, should_stop))
                            if line is None:
                                return
                            if line:
                                yield line
                    finally:
                        runner.run(lines.aclose())

            with self._client.stream(
                "POST",
                url,
                headers=dict(headers),
                json=dict(payload),
                timeout=_timeout(timeout_s),
            ) as response:
                if response.status_code >= 400:
                    response.read()
                    raise _error_from_response(response)
                for line in response.iter_lines():
                    if should_stop is not None and should_stop():
                        raise LLMError(LLMErrorCode.CANCELED, "stopped by user")
                    if line:
                        yield line
        except httpx.ConnectTimeout as exc:
            # 端口写错就是这种：连都连不上，再重试只是再干等一个 10 秒
            raise LLMError(LLMErrorCode.NETWORK, f"connect timeout: {exc}", retry=False) from exc
        except httpx.TimeoutException as exc:
            raise LLMError(LLMErrorCode.NETWORK, f"stream idle timeout: {exc}") from exc
        except httpx.HTTPError as exc:
            # 连接阶段失败（DNS 解析不出来、端口不通、TCP 建不起来）一律不重试：
            # 地址/端口是用户手填的，再试两次只是让他多等 20 秒。读不到数据的
            # 抖动走上面的超时分支，那里才考虑重试。
            raise LLMError(
                LLMErrorCode.NETWORK,
                str(exc),
                retry=not _is_connect_failure(exc),
            ) from exc


async def _network_lines(
    url: str, headers: Mapping[str, str], payload: Mapping[str, Any], timeout_s: float
) -> AsyncGenerator[str, None]:
    async with (
        httpx.AsyncClient(follow_redirects=False) as client,
        client.stream(
            "POST", url, headers=dict(headers), json=dict(payload), timeout=_timeout(timeout_s)
        ) as response,
    ):
        if response.status_code >= 400:
            await response.aread()
            raise _error_from_response(response)
        async for line in response.aiter_lines():
            yield line


async def _next_line(
    lines: AsyncIterator[str], should_stop: Callable[[], bool] | None
) -> str | None:
    read = asyncio.ensure_future(anext(lines, None))
    try:
        while True:
            done, _ = await asyncio.wait((read,), timeout=WAIT_STEP)
            if should_stop is not None and should_stop():
                raise LLMError(LLMErrorCode.CANCELED, "stopped by user")
            if done:
                return read.result()
    finally:
        if not read.done():
            read.cancel()
        await asyncio.gather(read, return_exceptions=True)


def _is_connect_failure(exc: httpx.HTTPError) -> bool:
    """连接阶段就失败的，重试没有意义：地址或端口写错了，第三次也不会变对。

    DNS 解析失败也在这里面（它是 ConnectError 的一种），不需要单独判。
    """
    return isinstance(exc, httpx.ConnectError | httpx.ConnectTimeout)


def _error_from_response(response: httpx.Response) -> LLMError:
    """错误正文可能回显请求内容，先脱敏再进日志。"""
    try:
        body = response.text
    except httpx.HTTPError:
        body = ""
    error = from_status(response.status_code, redact(body[:2000]))
    error.retry_after = parse_retry_after(response.headers.get("retry-after"))
    return error


def parse_retry_after(value: str | None) -> float | None:
    """Retry-After 既可能是秒数，也可能是 HTTP 日期；解析不了就当没有。"""
    if not value:
        return None
    value = value.strip()
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        seconds = when.timestamp() - time.time()
    if seconds < 0:
        return 0.0
    return min(seconds, RETRY_AFTER_CAP)
