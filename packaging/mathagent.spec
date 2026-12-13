"""PyInstaller onedir release specification for MathAgent."""

# ruff: noqa: F821

from __future__ import annotations

import os
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Any

from PyInstaller.utils.hooks import collect_all

PROJECT_ROOT = Path(SPECPATH).resolve().parent
APP_NAME = "mathagent"


def _read_version() -> str:
    version_file = PROJECT_ROOT / "mathagent" / "__version__.py"
    namespace: dict[str, Any] = {}
    exec(compile(version_file.read_bytes(), str(version_file), "exec"), namespace)
    version = namespace.get("__version__")
    if not isinstance(version, str):
        raise SystemExit(f"无法从 {version_file} 读取 __version__")
    return version


def _version_tuple(version: str) -> tuple[int, int, int, int]:
    parts = version.split(".")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        raise SystemExit(f"MathAgent 版本必须是 SemVer 的 MAJOR.MINOR.PATCH：{version}")
    major, minor, patch = (int(part) for part in parts)
    if any(part > 65535 for part in (major, minor, patch)):
        raise SystemExit(f"Windows 版本资源字段超出范围：{version}")
    return major, minor, patch, 0


APP_VERSION = _read_version()
VERSION_PARTS = _version_tuple(APP_VERSION)
ENTRY_SCRIPT = PROJECT_ROOT / "packaging" / "entry.py"
ICON_PATH = PROJECT_ROOT / "resources" / "icons" / "mathagent.ico"
RESOURCE_PATH = PROJECT_ROOT / "resources"

missing = [
    str(path.relative_to(PROJECT_ROOT))
    for path in (ENTRY_SCRIPT, ICON_PATH, RESOURCE_PATH)
    if not path.exists()
]
if missing:
    raise SystemExit("发布入口或资源尚未由 UI 角色交付，拒绝生成不完整程序：" + ", ".join(missing))

datas: list[tuple[str, str]] = [(str(RESOURCE_PATH), "resources")]
# Only the reviewed public address list may ship. Never collect settings or credentials.
if os.environ.get("LOCALAPPDATA"):
    catalog = Path(os.environ["LOCALAPPDATA"]) / "MathAgent" / "official" / "provider-presets.json"
    if catalog.is_file():
        digest = sha256(catalog.read_bytes()).hexdigest()
        if digest != "b562fa608c83c1dc61b2a7758c66df293aa322987e51a036f987af04d43c5b14":
            raise SystemExit("供应商预设表与已核验的官方配置不一致，请检查发布输入。")
        datas.append((str(catalog), "resources"))
binaries: list[tuple[str, str]] = []
hiddenimports: list[str] = []

def _runtime_module(name: str) -> bool:
    return "tests" not in name.split(".")


for package in ("PySide6", "scipy", "numpy", "sklearn"):
    package_datas, package_binaries, package_hiddenimports = collect_all(
        package, include_py_files=False, filter_submodules=_runtime_module,
        exclude_datas=["**/tests/**", "**/__pycache__/**"],
    )
    datas.extend(package_datas)
    binaries.extend(package_binaries)
    hiddenimports.extend(package_hiddenimports)

binary_members = set(binaries)
datas = list(dict.fromkeys(item for item in datas if item not in binary_members))
binaries = list(dict.fromkeys(binaries))
hiddenimports = list(dict.fromkeys(hiddenimports))

EXCLUDES = [
    "tests",
    "matplotlib.tests",
    "tkinter",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PyQt5",
    "PyQt6",
]

analysis = Analysis(
    [str(ENTRY_SCRIPT)],
    pathex=[str(PROJECT_ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(analysis.pure)

version_file = PROJECT_ROOT / "build" / APP_NAME / "version_info.txt"
version_file.parent.mkdir(parents=True, exist_ok=True)
major, minor, patch, build = VERSION_PARTS
version_file.write_text(
    f"""VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({major}, {minor}, {patch}, {build}),
    prodvers=({major}, {minor}, {patch}, {build}),
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '040904B0',
        [
          StringStruct('CompanyName', 'MathAgent'),
          StringStruct('FileDescription', 'MathAgent'),
          StringStruct('FileVersion', '{APP_VERSION}'),
          StringStruct('InternalName', 'mathagent'),
          StringStruct('OriginalFilename', 'mathagent.exe'),
          StringStruct('ProductName', 'MathAgent'),
          StringStruct('ProductVersion', '{APP_VERSION}')
        ]
      )
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""",
    encoding="utf-8",
)

exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(ICON_PATH),
    version=str(version_file),
)

def _runtime_file(destination: str) -> bool:
    # Dependency hooks can reintroduce development files after collect_all.
    path = PurePosixPath(destination.replace("\\", "/").lower())
    return (
        "tests" not in path.parts
        and "__pycache__" not in path.parts
        and path.suffix not in {".py", ".pyc", ".pyo", ".log"}
        and not any("webengine" in part for part in path.parts)
    )


collection = COLLECT(
    exe,
    [item for item in analysis.binaries if _runtime_file(item[0])],
    [item for item in analysis.datas if _runtime_file(item[0])],
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_NAME,
)
