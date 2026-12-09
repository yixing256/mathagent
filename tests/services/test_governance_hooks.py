"""Positive and negative tests for the A-owned repository checks."""

from __future__ import annotations

from pathlib import Path

from scripts.hooks import (
    agents_pack_guard,
    secret_regex,
    spec_guard,
    whitelist_check,
)


def test_secret_regex_allows_placeholders_and_rejects_literal(
    tmp_path: Path,
    capsys,
) -> None:
    allowed = tmp_path / "allowed.py"
    allowed.write_text(
        'api_key = "placeholder-not-a-real-credential"\n',
        encoding="utf-8",
    )
    rejected = tmp_path / "rejected.py"
    rejected.write_text(
        'api_key = "' + "Q" * 24 + '"\n',
        encoding="utf-8",
    )

    assert secret_regex.scan_file(allowed) == []
    assert secret_regex.main([str(allowed)]) == 0
    assert secret_regex.main([str(rejected)]) == 1
    assert "credential literal" in capsys.readouterr().err


def test_whitelist_check_accepts_approved_imports_and_versions(
    tmp_path: Path,
) -> None:
    whitelist = tmp_path / "whitelist.toml"
    whitelist.write_text(
        """
[runtime]
dependencies = ["numpy>=1.26,<2.1"]
[build]
dependencies = ["pyinstaller>=6.6,<6.12"]
[dev]
dependencies = ["pytest>=8,<9"]
""",
        encoding="utf-8",
    )
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        """
[project]
name = "fixture"
version = "1.0.0"
dependencies = ["numpy>=1.26,<2.1"]
[project.optional-dependencies]
build = ["pyinstaller>=6.6,<6.12"]
dev = ["pytest>=8,<9"]
""",
        encoding="utf-8",
    )
    source = tmp_path / "good.py"
    source.write_text("import numpy\nfrom scipy import optimize\n", encoding="utf-8")

    # scipy is imported but absent from this deliberately small runtime allowlist.
    errors = whitelist_check.check_dependencies(
        whitelist_path=whitelist,
        pyproject_path=pyproject,
        source_paths=(str(source),),
    )
    assert any("scipy" in error for error in errors)

    source.write_text("import numpy\n", encoding="utf-8")
    assert (
        whitelist_check.check_dependencies(
            whitelist_path=whitelist,
            pyproject_path=pyproject,
            source_paths=(str(source),),
        )
        == []
    )


def test_whitelist_check_rejects_unbounded_and_unapproved_dependencies(
    tmp_path: Path,
) -> None:
    whitelist = tmp_path / "whitelist.toml"
    whitelist.write_text(
        """
[runtime]
dependencies = ["numpy>=1.26,<2.1"]
[build]
dependencies = ["pyinstaller>=6.6,<6.12"]
[dev]
dependencies = ["pytest>=8,<9"]
""",
        encoding="utf-8",
    )
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        """
[project]
name = "fixture"
version = "1.0.0"
dependencies = ["numpy>=1.26"]
[project.optional-dependencies]
dev = ["pytest>=8,<9", "requests>=2,<3"]
""",
        encoding="utf-8",
    )

    errors = whitelist_check.check_dependencies(
        whitelist_path=whitelist,
        pyproject_path=pyproject,
        source_paths=(),
    )
    assert any("下限和上限" in error for error in errors)
    assert any("requests" in error for error in errors)


def test_whitelist_prefers_governed_file_and_reads_plain_template(
    tmp_path: Path,
    monkeypatch,
) -> None:
    governed = tmp_path / "dependency-whitelist.txt"
    governed.write_text(
        """
[runtime]
numpy>=1.26,<2.1
[build]
pyinstaller>=6.6,<6.12
[dev]
pytest>=8,<9
""",
        encoding="utf-8",
    )
    local = tmp_path / "local.toml"
    local.write_text(
        """
[runtime]
dependencies = []
[build]
dependencies = []
[dev]
dependencies = []
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(whitelist_check, "GOVERNED_WHITELIST", governed)
    monkeypatch.setattr(whitelist_check, "LOCAL_WHITELIST", local)

    loaded = whitelist_check.load_whitelist(
        whitelist_check.GOVERNED_WHITELIST
        if whitelist_check.GOVERNED_WHITELIST.is_file()
        else whitelist_check.LOCAL_WHITELIST
    )
    assert loaded["runtime"] == {"numpy"}
    assert loaded["build"] == {"pyinstaller"}
    assert loaded["dev"] == {"pytest"}


def _valid_spec() -> str:
    return """
analysis = Analysis(["app/main_window.py"])
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    console=False,
    upx=False,
)
collection = COLLECT(exe, analysis.binaries, analysis.datas, upx=False)
collect_all("PySide6")
collect_all("scipy")
collect_all("numpy")
collect_all("sklearn")
"""


def test_spec_guard_accepts_onedir_and_rejects_release_violations(
    tmp_path: Path,
) -> None:
    assert spec_guard.validate_spec_text(_valid_spec()) == []

    for old, new, expected in (
        ("console=False", "console=True", "console"),
        ("upx=False", "upx=True", "UPX"),
        ("collection = COLLECT", "# --onefile\ncollection = COLLECT", "onefile"),
    ):
        assert expected in "\n".join(spec_guard.validate_spec_text(_valid_spec().replace(old, new)))

    valid_path = tmp_path / "valid.spec"
    valid_path.write_text(_valid_spec(), encoding="utf-8")
    assert spec_guard.main([str(valid_path)]) == 0


def test_spec_guard_accepts_constant_package_loop() -> None:
    explicit = """collect_all("PySide6")
collect_all("scipy")
collect_all("numpy")
collect_all("sklearn")
"""
    looped = """for package in ("PySide6", "scipy", "numpy", "sklearn"):
    package_datas, package_binaries, package_hiddenimports = collect_all(package)
"""
    assert spec_guard.validate_spec_text(_valid_spec().replace(explicit, looped)) == []

    checked_in = Path(__file__).resolve().parents[2] / "packaging" / "mathagent.spec"
    assert spec_guard.check_paths([str(checked_in)]) == []


def test_agents_pack_guard_keeps_governance_changes_separate() -> None:
    governance_only = ["docs/agents/13-role-release.md"]
    mixed = ["docs/agents/13-role-release.md", "mathagent/services/tasks.py"]

    assert agents_pack_guard.validate_change_set(governance_only) == []
    errors = agents_pack_guard.validate_change_set(mixed)
    assert errors
    assert any("docs/agents/13-role-release.md" in line for line in errors)
    assert any("mathagent/services/tasks.py" in line for line in errors)
