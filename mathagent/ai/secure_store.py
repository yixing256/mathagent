"""ai/secure_store.py — 密钥落在哪：环境变量优先，其次是 Windows 凭据管理器。

为什么不写在配置文件里：明文 Key 会随工程目录被复制、备份、误提交。
keyring 在依赖白名单里，Windows 上落到 WinVault（凭据管理器）。

对外三件事：读、写、删；出错一律转成 LLMError，界面只需要 user_message。
"""

from __future__ import annotations

import importlib.metadata
from typing import Any, Protocol

from .errors import LLMError, LLMErrorCode

SERVICE = "mathagent"


class SecretStore(Protocol):
    """最小接口：够设置页保存、够 client 取值即可。"""

    def get(self, account: str) -> str | None: ...

    def set(self, account: str, secret: str) -> None: ...

    def delete(self, account: str) -> None: ...


class MemoryStore:
    """测试与 CI 用；进程一退就没了，不会被误当成持久化方案。"""

    def __init__(self, initial: dict[str, str] | None = None):
        self._items = dict(initial or {})

    def get(self, account: str) -> str | None:
        return self._items.get(account)

    def set(self, account: str, secret: str) -> None:
        self._items[account] = secret

    def delete(self, account: str) -> None:
        self._items.pop(account, None)


class KeyringStore:
    """真机落盘。keyring 缺失或后端不可用时给出可读的失败，不裸抛。"""

    def __init__(self, service: str = SERVICE, keyring_module: Any | None = None):
        self.service = service
        self._keyring = keyring_module

    def _module(self) -> Any:
        if self._keyring is None:
            try:
                import keyring  # 延迟导入：CI 里没装也能跑纯逻辑测试
            except ImportError as exc:  # pragma: no cover - 依赖已进白名单
                raise _unavailable("本机没有安装凭据存储组件") from exc
            self._keyring = keyring
        return self._keyring

    def get(self, account: str) -> str | None:
        try:
            value = self._module().get_password(self.service, account)
        except Exception as exc:
            raise _unavailable(f"读取凭据失败：{exc}") from exc
        return value or None

    def set(self, account: str, secret: str) -> None:
        try:
            self._module().set_password(self.service, account, secret)
        except Exception as exc:
            raise _unavailable(f"保存凭据失败：{exc}") from exc

    def delete(self, account: str) -> None:
        try:
            self._module().delete_password(self.service, account)
        except Exception as exc:
            if type(exc).__name__ in ("PasswordDeleteError", "KeyringError"):
                return
            raise _unavailable(f"删除凭据失败：{exc}") from exc


class ChainStore:
    """按顺序找：环境变量（显式、可审计）→ 凭据管理器（用户保存的）。"""

    def __init__(self, stores: list[SecretStore]):
        self.stores = stores

    def get(self, account: str) -> str | None:
        for store in self.stores:
            value = store.get(account)
            if value:
                return value
        return None

    def set(self, account: str, secret: str) -> None:
        self.stores[-1].set(account, secret)

    def delete(self, account: str) -> None:
        self.stores[-1].delete(account)


def backend_name(keyring_module: Any | None = None) -> str:
    """设置页要显示「密钥保存在哪里」；只读探测，不写任何东西。"""
    module = keyring_module
    if module is None:
        try:
            import keyring
        except ImportError:  # pragma: no cover
            return "unavailable"
        module = keyring
    if module is None:  # pragma: no cover - 只为了类型收窄
        return "unavailable"
    try:
        backend = module.get_keyring()
    except Exception:
        return "unavailable"
    return str(type(backend).__name__)


def keyring_version() -> str:
    try:
        return importlib.metadata.version("keyring")
    except importlib.metadata.PackageNotFoundError:  # pragma: no cover
        return ""


def _unavailable(detail: str) -> LLMError:
    return LLMError(
        LLMErrorCode.AUTH,
        detail,
        user_message="无法访问系统的凭据存储，请改用环境变量配置密钥。",
    )
