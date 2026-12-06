@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0.."

rem 开发态启动（交付给用户的是 dist\mathagent\mathagent.exe，不需 Python）
set "PYEXE=.venv-build\Scripts\python.exe"
if not exist "%PYEXE%" set "PYEXE=.venv\Scripts\python.exe"
if not exist "%PYEXE%" (
    echo [FAIL] 未找到干净 venv，请先执行 build_onedir.bat 的依赖安装步骤
    exit /b 1
)
"%PYEXE%" -m mathagent
