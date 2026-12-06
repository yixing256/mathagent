# -*- mode: python ; coding: utf-8 -*-
"""MathAgent onedir 打包规格（00-base.md §2 / 13-role-release.md §2）。

硬性约束：
- Analysis → PYZ → COLLECT，产物为 dist/mathagent/ 整个文件夹；
- collect_all 收齐 PySide6 / scipy / numpy / sklearn，datas/binaries/hiddenimports 合并；
- resources/qss 进 _internal/resources/qss，由 services.resources 运行期解析；
- console=False、upx=False、无 --onefile、无 Rust/PyO3 相关 hiddenimport；
- 版本号只从 mathagent/__version__.py 读取，不在此处另写一份。
"""

import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

SPEC_DIR = Path(SPECPATH).resolve()
ROOT = SPEC_DIR.parent
VERSION_SRC = (ROOT / "mathagent" / "__version__.py").read_text(encoding="utf-8")
VERSION = re.search(r'__version__\s*=\s*"([^"]+)"', VERSION_SRC).group(1)


def _collect(*names):
    datas, binaries, hidden = [], [], []
    for name in names:
        pkg_datas, pkg_binaries, pkg_hidden = collect_all(name)
        datas.extend(pkg_datas)
        binaries.extend(pkg_binaries)
        hidden.extend(pkg_hidden)
    # collect_all 会把同一 DLL（如 PySide6/concrt140.dll）同时收进 datas 与
    # binaries，目标路径重复。COLLECT 第二次覆盖时 Windows 会抛
    # PermissionError，导致 onedir 构建失败；动态库保留在 binaries 一份即可。
    binary_keys = {(src, dst) for src, dst in binaries}
    datas = [(src, dst) for src, dst in datas if (src, dst) not in binary_keys]
    return (
        list(dict.fromkeys(datas)),
        list(dict.fromkeys(binaries)),
        list(dict.fromkeys(hidden)),
    )


datas, binaries, hiddenimports = _collect("PySide6", "scipy", "numpy", "sklearn")
# 运行期资源：QSS 模板不写死绝对路径，打包后位于 _internal/resources/qss。
datas.append((str(ROOT / "resources" / "qss"), "resources/qss"))

print("[mathagent.spec] version=%s | onedir name=mathagent | console=False" % VERSION)

a = Analysis(
    [str(SPEC_DIR / "entry.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tests",
        "matplotlib.tests",
        "tkinter",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick",
        "PyQt5",
        "PyQt6",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="mathagent",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="mathagent",
)
