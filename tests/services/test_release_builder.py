"""Tests for onedir validation, ZIP creation, and SHA-256 publication."""

from __future__ import annotations

import hashlib
import struct
import zipfile
from pathlib import Path

import pytest
from scripts.build_release import ReleaseError, build_release, validate_onedir

PE_OFFSET = 0x80
OPTIONAL_HEADER_SIZE = 0x70


def _write_fake_pe(
    path: Path,
    *,
    subsystem: int = 2,
    sections: tuple[str, ...] = (".text", ".data"),
) -> None:
    section_table_size = len(sections) * 40
    data = bytearray(PE_OFFSET + 24 + OPTIONAL_HEADER_SIZE + section_table_size)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, PE_OFFSET)
    data[PE_OFFSET : PE_OFFSET + 4] = b"PE\0\0"
    coff_offset = PE_OFFSET + 4
    struct.pack_into("<H", data, coff_offset, 0x8664)
    struct.pack_into("<H", data, coff_offset + 2, len(sections))
    struct.pack_into("<H", data, coff_offset + 16, OPTIONAL_HEADER_SIZE)
    optional_offset = coff_offset + 20
    struct.pack_into("<H", data, optional_offset, 0x20B)
    struct.pack_into("<H", data, optional_offset + 68, subsystem)
    section_offset = optional_offset + OPTIONAL_HEADER_SIZE
    for index, name in enumerate(sections):
        start = section_offset + index * 40
        encoded = name.encode("ascii")[:8]
        data[start : start + len(encoded)] = encoded
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _make_onedir(
    tmp_path: Path,
    *,
    subsystem: int = 2,
    exe_sections: tuple[str, ...] = (".text", ".data"),
) -> tuple[Path, Path]:
    dist = tmp_path / "dist"
    app = dist / "mathagent"
    internal = app / "_internal"
    _write_fake_pe(app / "mathagent.exe", subsystem=subsystem, sections=exe_sections)
    _write_fake_pe(internal / "PySide6" / "Qt6Core.dll")
    _write_fake_pe(internal / "PySide6" / "plugins" / "platforms" / "qwindows.dll")
    _write_fake_pe(internal / "numpy" / "core" / "_multiarray_umath.pyd")
    _write_fake_pe(internal / "scipy" / "linalg" / "_fblas.pyd")
    _write_fake_pe(internal / "sklearn" / "utils" / "_isfinite.pyd")
    return dist, app


def _version_root(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    package = root / "mathagent"
    package.mkdir(parents=True)
    (package / "__version__.py").write_text(
        '__version__ = "1.2.3"\n',
        encoding="utf-8",
    )
    return root


def test_valid_onedir_builds_whole_folder_zip_and_checksum(tmp_path: Path) -> None:
    dist, app = _make_onedir(tmp_path)
    assert validate_onedir(dist) == app

    artifacts = build_release(
        dist_dir=dist,
        output_dir=tmp_path / "release",
        version_root=_version_root(tmp_path),
    )
    assert artifacts is not None
    assert artifacts.archive.name == "mathagent-1.2.3-win64.zip"
    assert artifacts.archive.is_file()
    assert artifacts.uncompressed_bytes > 0
    digest = hashlib.sha256(artifacts.archive.read_bytes()).hexdigest()
    assert artifacts.archive_sha256 == digest
    assert artifacts.checksums.read_text(encoding="utf-8") == (
        f"{digest}  mathagent-1.2.3-win64.zip\n"
    )

    with zipfile.ZipFile(artifacts.archive) as bundle:
        names = set(bundle.namelist())
    assert "mathagent/" in names
    assert "mathagent/mathagent.exe" in names
    assert "mathagent/_internal/PySide6/plugins/platforms/qwindows.dll" in names
    assert "mathagent/_internal/numpy/core/_multiarray_umath.pyd" in names


def test_check_only_validates_without_creating_release_files(tmp_path: Path) -> None:
    dist, _app = _make_onedir(tmp_path)
    output = tmp_path / "release"
    assert (
        build_release(
            dist_dir=dist,
            output_dir=output,
            version_root=_version_root(tmp_path),
            check_only=True,
        )
        is None
    )
    assert not output.exists()


def test_onefile_output_is_rejected(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    _write_fake_pe(dist / "mathagent.exe")
    with pytest.raises(ReleaseError, match="onefile"):
        validate_onedir(dist)


def test_console_executable_is_rejected(tmp_path: Path) -> None:
    dist, _app = _make_onedir(tmp_path, subsystem=3)
    with pytest.raises(ReleaseError, match="GUI"):
        validate_onedir(dist)


def test_upx_sections_are_rejected(tmp_path: Path) -> None:
    dist, _app = _make_onedir(tmp_path, exe_sections=("UPX0", "UPX1"))
    with pytest.raises(ReleaseError, match="UPX"):
        validate_onedir(dist)


def test_missing_qt_plugin_and_scientific_binary_are_rejected(tmp_path: Path) -> None:
    dist, app = _make_onedir(tmp_path)
    (app / "_internal" / "PySide6" / "plugins" / "platforms" / "qwindows.dll").unlink()
    with pytest.raises(ReleaseError, match="qwindows"):
        validate_onedir(dist)

    dist, app = _make_onedir(tmp_path / "second")
    for path in (app / "_internal" / "numpy").rglob("*"):
        if path.is_file():
            path.unlink()
    with pytest.raises(ReleaseError, match="numpy"):
        validate_onedir(dist)


def test_local_credentials_are_rejected(tmp_path: Path) -> None:
    dist, app = _make_onedir(tmp_path)
    (app / ".env").write_text("TOKEN=not-for-release", encoding="utf-8")
    with pytest.raises(ReleaseError, match="本地配置"):
        validate_onedir(dist)
