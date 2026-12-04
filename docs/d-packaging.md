# D 的打包冒烟（onedir）

结论：**D 的依赖在 PyInstaller onedir 里是活的**。密钥存储、证书链、HTTPS 都实测通过。

## 怎么跑

```bat
.venv\Scripts\pyinstaller --noconfirm --onedir --console --name pack_probe ^
  --paths . --distpath dist --workpath build tools\pack_probe.py
dist\pack_probe\pack_probe.exe --https
```

`tools/pack_probe.py` 不进产品，只回答一个问题：打包之后这些还在不在。

## 2026-12-02 实测输出

```
entry ok 3.11.9
httpx 0.28.1
ca certs 58
keyring backend WinVaultKeyring
roundtrip ****cdef
cleaned True
https 401
```

- `ca certs 58` + `https 401`：证书链在冻结环境里可用，真的握了手（401 是没带密钥的预期结果）。
- `keyring backend WinVaultKeyring`：凭据后端不是靠 `importlib.metadata` 猜出来的，冻结后仍能解析——这一点最容易在打包时坏掉。
- `roundtrip ****cdef` → `cleaned True`：写入、读回、删除都成。
- 体积：onedir **20.7 MB**（只含 D 的依赖，没有 Qt）。

## 需要注意的三件事

1. **keyring 必须钉版本**。后端是靠 entry point 发现的，打包时若把元数据丢掉，用户会看到「无法访问系统的凭据存储」。升 keyring 之后要重跑这条冒烟。
2. **PySide6 不在这个包里**。整机打包是 A 的事，`collect_all PySide6` 之后体积会涨到几十 MB，D 这部分不受影响。
3. **构建产物不入库**：`build/`、`dist/`、`*.spec` 已在 `.gitignore`。

## 重跑条件

改了以下任一：`keyring` 版本、`httpx` 版本、Python 小版本、PyInstaller 大版本。
