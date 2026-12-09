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

## D 接入层打包冒烟（2026-12-03）

`tools/pack_probe.py` 验的是底层件（证书、keyring 后端）；这一节验的是**接入层本身**——`mathagent.services.api` 被 PyInstaller 封进 exe 之后，适配器、流式解析、用量合并、记录落盘是否还完整。

```bat
.venv\Scripts\pyinstaller --noconfirm --onedir --console --name pack_smoke ^
    --paths . --distpath dist --workpath build tools\pack_smoke.py
.\dist\pack_smoke\pack_smoke.exe
```

脚本自己起一个本机 OpenAI 兼容 SSE 服务（不连外网、不读密钥），用真 httpx 连上去，跑一次 `ExplainService.explain()`。

| 指标 | 实测 |
| --- | --- |
| 退出码 | 0 |
| `frozen` | true（确实跑在打包产物里） |
| 状态 / 文字 | `ok`、「甲可以再做 1 批。」 |
| 用量 | input 40 / output 12 / total 52（分片与末帧合并正确） |
| 记录 | 1 条（挂在 run 上） |
| 解释耗时 | 505 ms |
| 冷启动 | 约 1.0 s（进程到退出） |
| onedir 体积 | 20.8 MB / 36 个文件 |

两点经验：

1. **输出用纯 ASCII**（`json.dumps(..., ensure_ascii=True)`、提示语英文）。Windows 控制台默认代码页是 936，中文经过管道会变乱码，看起来像程序坏了。
2. 测试脚本要能同时跑「源码模式」和「打包模式」：源码模式下 `frozen=false` 是正常的，判断只看业务结果，不看 `frozen` 真假。

这仍不是整包冒烟——A 的成品要带 PySide6 与 scipy，需要 `collect_all` 与 onedir 布局断言，那部分归 A。这里只保证「D 的东西进了 exe 还能用」。
