# MathAgent

MathAgent is a Windows desktop workbench for mathematical modelling,
optimization, reproducible run persistence, and result export.

The supported development platform is Windows 10/11 x64 with Python 3.11.
Install the project and run its checks from the repository root:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -q
```

Release builds use the PyInstaller onedir specification in
`packaging/mathagent.spec`. The complete `dist/mathagent/` directory is the
distributable artifact; individual files from that directory are not.

## 本地联调

在仓库根目录用 `.\.venv\Scripts\python.exe -m tools.reference_ui` 打开 D 组的 PySide6 参考窗口。它展示排产样例及 AI 解释。B 组正式工作台的入口和图标仍待交付。

C 的 `build_problem` 产物可以直接传给 `TaskManager.submit`。工程重开后，可用 `run_from_record(store.load_run(run_id))` 预览，再用 `ExplainService.explain_saved_run(store, run_id, request=preview)` 保存该次解释。预览对象由 `service.build_request(view)` 生成。
