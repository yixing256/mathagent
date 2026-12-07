@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0.."

rem 干净 venv：优先 .venv-build（21-sop-release.md），其次 .venv（仓库已忽略）
set "PYEXE=.venv-build\Scripts\python.exe"
if not exist "%PYEXE%" set "PYEXE=.venv\Scripts\python.exe"
if not exist "%PYEXE%" (
    echo [FAIL] 未找到干净 venv，请先执行：py -3.11 -m venv .venv ^&^& .venv\Scripts\python.exe -m pip install -e ".[dev]"
    exit /b 1
)

echo [1/3] 确认 PySide6 来自 venv 且版本符合白名单
"%PYEXE%" -c "import PySide6,sys;print('  PySide6',PySide6.__version__,'|',sys.executable)" || goto :fail

echo [2/3] pytest 全绿后才允许打包（13-role-release.md 3）
"%PYEXE%" -m pytest -q || goto :fail

echo [3/3] PyInstaller onedir（禁止 --onefile / UPX / console=True）
for %%i in ("%PYEXE%") do set "BINDIR=%%~dpi"
"%BINDIR%pyinstaller.exe" --clean --noconfirm packaging/mathagent.spec || goto :fail

if not exist "dist\mathagent\mathagent.exe" (
    echo [FAIL] 未生成 dist\mathagent\mathagent.exe
    exit /b 1
)
echo [OK] 成品：dist\mathagent\mathagent.exe （双击运行，勿单独拷贝 exe）
exit /b 0

:fail
echo [FAIL] 构建中止，详见上方输出
exit /b 1
