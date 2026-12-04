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
