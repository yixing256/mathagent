"""打包冒烟：onedir 里 httpx、证书链、凭据管理器是不是都还活着。

这个脚本不进产品，只用来回答一个问题：
「打包之后，D 的依赖在冻结环境里还能不能跑。」
"""

from __future__ import annotations

import ssl
import sys


def main() -> int:
    print("entry ok", sys.version.split()[0])

    import httpx

    print("httpx", httpx.__version__)

    ctx = ssl.create_default_context()
    print("ca certs", len(ctx.get_ca_certs()))

    from mathagent.ai.redact import mask_key
    from mathagent.ai.secure_store import KeyringStore, backend_name

    print("keyring backend", backend_name())

    store = KeyringStore()
    store.set("pack-probe", "sk-probe-0123456789abcdef")
    got = store.get("pack-probe") or ""
    print("roundtrip", mask_key(got) if got else "none")
    store.delete("pack-probe")
    print("cleaned", store.get("pack-probe") is None)

    if "--https" in sys.argv:
        # 证书 58 条不代表真能握手，真打一次才算数（不带密钥，只看状态码）。
        resp = httpx.get("https://api.deepseek.com/", timeout=15)
        print("https", resp.status_code)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
