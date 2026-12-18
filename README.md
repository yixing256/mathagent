# MathAgent

## 当前工作台

开发前按 [AGENTS.md](AGENTS.md) 阅读项目约束。用 `git status -sb` 和 `git log -1` 确认当前分支、工作区改动和提交，再查看 [产品范围](PRODUCT.md)、[界面设计](DESIGN.md) 和 [AI 能力矩阵](docs/ai-capability-live.md)。项目技能位于 `.agents/skills/`，包含 `mathagent-build`、`desktop-workbench-design` 和 `impeccable`。

- **启动源码**　双击 `packaging/run_dev.bat`，或在仓库根目录运行 `.\.venv\Scripts\python.exe -m mathagent`。[启动入口](mathagent/__main__.py) 创建 [WorkspaceWindow](mathagent/app/workspace_window.py)，[建模工作台](mathagent/app/views/studio.py) 负责搭建、源码和 AI 侧栏。
- **使用工作台**　首次启动进入空白专业编辑器。示例位于「更多 → 示例演示」。顶栏选择模型，供应商管理页设置协议与凭据。可编辑并运行线性规划、混合整数规划、非线性优化、公式拟合和动态仿真。
- **从空表建模**　在「线性表格」选择「新建空白表格」，设定变量数和约束数。双击填写各变量的名称、单位、上下界、目标系数，以及每条约束的关系、系数和右端项。点击「求解」。完整算例见 [0.1.0 使用说明](docs/releases/0.1.0.md)。
- **Windows 版**　在 [GitHub Releases](https://github.com/yixing256/mathagent/releases) 下载 `mathagent-0.1.0-win64.zip` 和 `SHA256SUMS.txt`。核对校验值后完整解压，双击 `mathagent/mathagent.exe`，保留同目录的 `_internal`。

## 开发环境

开发环境为 Windows 10/11 x64 和 Python 3.11。在仓库根目录执行以下命令安装项目并运行测试。

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -q
```

## 构建与验证

运行 `packaging/build_onedir.bat` 执行测试并按 [PyInstaller 配置](packaging/mathagent.spec) 打包。内置供应商预设的构建输入见 [AI 能力矩阵](docs/ai-capability-live.md)。交付完整的 `dist/mathagent/` 目录，保持 EXE 与 `_internal/` 在一起。以下命令检查目录并在新的输出目录中生成 ZIP 和 SHA256SUMS.txt。

```powershell
.\.venv\Scripts\python.exe scripts/build_release.py --check-only
.\.venv\Scripts\python.exe scripts/build_release.py --output-dir dist/releases-next
```

本机保留的 beta.1 验收材料包括 `build/flash-full.log`、`build/flash-coverage.json`、`build/flash-pyi.log`、`build/acceptance/flash-fixed/` 和 `build/acceptance/studio/frozen.json`。这些文件记录对应构建的测试、覆盖率、打包、界面和求解结果。早期评审与构建过程归档在本机 `build/history/`。后续变更请重新验证。

## 本地联调

可用「工程」菜单新建或打开工程目录，按运行编号查看结果和导出。

C 的 `build_problem` 产物可以直接传给 `TaskManager.submit`。工程重开后，可用 `run_from_record(store.load_run(run_id))` 预览，再用 `ExplainService.explain_saved_run(store, run_id, request=preview)` 保存该次解释。预览对象由 `service.build_request(view)` 生成。
