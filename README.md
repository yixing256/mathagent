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

在仓库根目录运行 `.\.venv\Scripts\python.exe -m mathagent` 打开 PySide6 工作台。可用「工程」菜单新建或打开工程目录，按运行编号查看结果和导出。AI 页使用已配置的模型服务，点击发送才提交当前摘要。D 组的独立参考窗口仍可通过 `-m tools.reference_ui` 启动。

C 的 `build_problem` 产物可以直接传给 `TaskManager.submit`。工程重开后，可用 `run_from_record(store.load_run(run_id))` 预览，再用 `ExplainService.explain_saved_run(store, run_id, request=preview)` 保存该次解释。预览对象由 `service.build_request(view)` 生成。
