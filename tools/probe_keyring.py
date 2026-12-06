"""tools/probe_keyring.py — 真机自检：这台机器能不能安全地存密钥。

只写一条 `mathagent-probe` 测试条目，读完立刻删掉，不碰真实 Key。
用途：用户报「保存了密钥但没生效」时，先跑这个确认存储层本身是好的。
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mathagent.ai.secure_store import (
    KeyringStore,
    backend_name,
    keyring_version,
)

PROBE_SERVICE = "mathagent"
PROBE_ACCOUNT = "mathagent-probe"
PROBE_SECRET = "sk-fake-fixture-value3210"


def cmdkey_targets() -> str:
    """把 cmdkey 的输出抓回来，证明凭据确实进了 Windows 凭据管理器。"""
    try:
        done = subprocess.run(
            ["cmdkey", "/list"], capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout or ""


def main() -> int:
    parser = argparse.ArgumentParser(description="keyring 真机往返自检")
    parser.add_argument("--keep", action="store_true", help="保留测试条目（排障用，默认删除）")
    args = parser.parse_args()

    print(f"keyring 版本：{keyring_version() or '未知'}")
    print(f"当前后端　：{backend_name()}")

    store = KeyringStore(service=PROBE_SERVICE)
    before = store.get(PROBE_ACCOUNT)
    print(f"写入前　　：{'已存在旧条目，先清掉' if before else '无同名条目'}")
    if before:
        store.delete(PROBE_ACCOUNT)

    store.set(PROBE_ACCOUNT, PROBE_SECRET)
    print("写入　　　：ok")

    listed = "mathagent" in cmdkey_targets().lower()
    print(f"系统的凭据列表里能看到它：{'是' if listed else '没抓到（不影响功能）'}")

    read_back = store.get(PROBE_ACCOUNT)
    ok = read_back == PROBE_SECRET
    print(f"读回　　　：{'一致' if ok else '不一致'}")
    print(f"读回值　　：{read_back[:3] + '***' if read_back else read_back}")

    if args.keep:
        print(f"保留条目　：{PROBE_ACCOUNT}（记得手动删）")
    else:
        store.delete(PROBE_ACCOUNT)
        print("删除后读回：", store.get(PROBE_ACCOUNT))

    print("结论　　　：", "存储层可用" if ok else "存储层有问题")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
