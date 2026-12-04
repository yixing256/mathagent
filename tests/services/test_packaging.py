"""Static release-contract checks that do not require PyInstaller to be installed."""

from __future__ import annotations

import tomllib
from pathlib import Path

from mathagent.__version__ import __version__

ROOT = Path(__file__).resolve().parents[2]


def test_project_uses_one_source_for_the_version() -> None:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = config["project"]

    assert "version" not in project
    assert project["dynamic"] == ["version"]
    assert (
        config["tool"]["setuptools"]["dynamic"]["version"]["attr"]
        == "mathagent.__version__.__version__"
    )
    assert __version__.count(".") == 2


def test_pyinstaller_spec_is_onedir_and_excludes_unneeded_runtimes() -> None:
    spec = (ROOT / "packaging" / "mathagent.spec").read_text(encoding="utf-8")

    for line in (
        "analysis = Analysis(",
        "pyz = PYZ(analysis.pure)",
        "collection = COLLECT(",
        "name=APP_NAME",
        "console=False",
        "upx=False",
    ):
        assert line in spec

    for package in ("PySide6", "scipy", "numpy", "sklearn"):
        assert f'collect_all("{package}")' not in spec
        assert f'"{package}"' in spec

    for excluded in (
        "tests",
        "matplotlib.tests",
        "tkinter",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick",
        "PyQt5",
        "PyQt6",
    ):
        assert f'"{excluded}"' in spec

    assert "upx=True" not in spec
    assert "--onefile" not in spec
