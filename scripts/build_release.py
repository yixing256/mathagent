"""Validate a PyInstaller onedir tree and produce the Windows release ZIP."""

from __future__ import annotations

import argparse
import ast
import hashlib
import os
import re
import shutil
import struct
import sys
import zipfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Final

ROOT: Final[Path] = Path(__file__).resolve().parents[1]
DEFAULT_DIST_DIR: Final[Path] = ROOT / "dist"
DEFAULT_OUTPUT_DIR: Final[Path] = DEFAULT_DIST_DIR / "releases"
APP_DIRECTORY: Final[str] = "mathagent"
INTERNAL_DIRECTORY: Final[str] = "_internal"
EXECUTABLE_NAME: Final[str] = "mathagent.exe"
GUI_SUBSYSTEM: Final[int] = 2
PE32_MAGIC: Final[int] = 0x10B
PE32_PLUS_MAGIC: Final[int] = 0x20B
SEMVER_PATTERN: Final[re.Pattern[str]] = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
SCIENTIFIC_PACKAGES: Final[tuple[str, ...]] = ("numpy", "scipy", "sklearn")
FORBIDDEN_DIRECTORIES: Final[frozenset[str]] = frozenset(
    {"__pycache__", ".git", ".mypy_cache", ".pytest_cache", ".ruff_cache", "tests"}
)
FORBIDDEN_FILE_NAMES: Final[frozenset[str]] = frozenset({".env", "config.local.ini", "secrets"})
FORBIDDEN_SUFFIXES: Final[frozenset[str]] = frozenset({".log", ".py", ".pyc", ".pyo"})


class ReleaseError(ValueError):
    """Raised when an onedir build violates the release contract."""


@dataclass(frozen=True, slots=True)
class PeHeaders:
    """The PE fields used by the release contract."""

    subsystem: int
    section_names: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ReleaseArtifacts:
    """Paths and sizes produced by a successful release packaging run."""

    archive: Path
    checksums: Path
    archive_sha256: str
    uncompressed_bytes: int


def read_version(root: Path = ROOT) -> str:
    """Read the single version source without importing the application."""
    version_file = root / "mathagent" / "__version__.py"
    try:
        tree = ast.parse(version_file.read_text(encoding="utf-8"), filename=str(version_file))
    except OSError as error:
        raise ReleaseError(f"无法读取版本文件 {version_file}: {error}") from error
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if isinstance(target, ast.Name) and target.id == "__version__":
            try:
                value = ast.literal_eval(node.value)
            except (ValueError, SyntaxError) as error:
                raise ReleaseError(
                    "mathagent/__version__.py 的 __version__ 必须为字符串"
                ) from error
            if not isinstance(value, str) or SEMVER_PATTERN.fullmatch(value) is None:
                raise ReleaseError("MathAgent 版本必须是 MAJOR.MINOR.PATCH")
            return value
    raise ReleaseError("mathagent/__version__.py 缺少 __version__")


def _read_exact(stream: BinaryIO, size: int, *, field: str, source: Path) -> bytes:
    data = stream.read(size)
    if not isinstance(data, bytes) or len(data) != size:
        raise ReleaseError(f"{source}: PE 文件头不完整，无法读取 {field}")
    return data


def inspect_pe(path: Path) -> PeHeaders:
    """Parse the PE subsystem and section names using only the standard library."""
    try:
        with path.open("rb") as stream:
            dos_header = _read_exact(stream, 64, field="DOS header", source=path)
            if dos_header[:2] != b"MZ":
                raise ReleaseError(f"{path}: 不是有效的 Windows PE 文件")
            pe_offset = struct.unpack_from("<I", dos_header, 0x3C)[0]
            stream.seek(pe_offset)
            pe_signature = _read_exact(stream, 4, field="PE signature", source=path)
            if pe_signature != b"PE\0\0":
                raise ReleaseError(f"{path}: 缺少 PE 签名")
            coff_header = _read_exact(
                stream,
                20,
                field="COFF header",
                source=path,
            )
            section_count = struct.unpack_from("<H", coff_header, 2)[0]
            optional_size = struct.unpack_from("<H", coff_header, 16)[0]
            optional = _read_exact(
                stream,
                optional_size,
                field="optional header",
                source=path,
            )
            if len(optional) < 70:
                raise ReleaseError(f"{path}: PE optional header 过短")
            magic = struct.unpack_from("<H", optional, 0)[0]
            if magic not in (PE32_MAGIC, PE32_PLUS_MAGIC):
                raise ReleaseError(f"{path}: 不支持的 PE optional header 类型")
            subsystem = struct.unpack_from("<H", optional, 68)[0]
            section_table = _read_exact(
                stream,
                section_count * 40,
                field="section table",
                source=path,
            )
    except OSError as error:
        raise ReleaseError(f"{path}: 无法读取 PE 文件: {error}") from error

    section_names: list[str] = []
    for index in range(section_count):
        start = index * 40
        raw_name = section_table[start : start + 8].split(b"\0", 1)[0]
        section_names.append(raw_name.decode("ascii", errors="replace"))
    return PeHeaders(subsystem=subsystem, section_names=tuple(section_names))


def _artifact_paths(app_dir: Path) -> Iterable[Path]:
    yield from sorted(app_dir.rglob("*"), key=lambda path: path.relative_to(app_dir).as_posix())


def _validate_artifacts(app_dir: Path) -> list[str]:
    errors: list[str] = []
    if not app_dir.is_dir():
        if app_dir.is_file():
            errors.append(f"{app_dir}: 这是单文件产物，明确禁止 onefile")
        else:
            errors.append(f"{app_dir}: onedir 程序目录不存在")
        return errors

    internal = app_dir / INTERNAL_DIRECTORY
    if not internal.is_dir():
        errors.append(f"{internal}: 缺少 PyInstaller 6 onedir 的 _internal 目录")

    executable = app_dir / EXECUTABLE_NAME
    if not executable.is_file():
        errors.append(f"{executable}: 主程序不存在")
    else:
        try:
            headers = inspect_pe(executable)
        except ReleaseError as error:
            errors.append(str(error))
        else:
            if headers.subsystem != GUI_SUBSYSTEM:
                errors.append(
                    f"{executable}: 必须是 Windows GUI 子系统，实际为 {headers.subsystem}"
                )
            upx_sections = [
                name for name in headers.section_names if name.upper().startswith("UPX")
            ]
            if upx_sections:
                errors.append(f"{executable}: 检测到 UPX 压缩节: {', '.join(upx_sections)}")

    qwindows = internal / "PySide6" / "plugins" / "platforms" / "qwindows.dll"
    if not qwindows.is_file():
        errors.append(f"{qwindows}: 缺少 Qt Windows 平台插件")
    for package in SCIENTIFIC_PACKAGES:
        package_dir = internal / package
        if not package_dir.is_dir():
            errors.append(f"{package_dir}: 缺少科学栈目录")
            continue
        binaries = [
            path
            for path in package_dir.rglob("*")
            if path.is_file() and path.suffix.lower() in {".dll", ".pyd"}
        ]
        if not binaries:
            errors.append(f"{package_dir}: 未发现科学栈的 DLL/PYD 二进制")

    for path in _artifact_paths(app_dir):
        relative = path.relative_to(app_dir)
        lowered_parts = tuple(part.lower() for part in relative.parts)
        if any(part in FORBIDDEN_DIRECTORIES for part in lowered_parts[:-1]):
            errors.append(f"{path}: 发布目录不能包含测试或缓存目录")
            continue
        if path.is_symlink():
            errors.append(f"{path}: 发布目录不能包含符号链接")
            continue
        if not path.is_file():
            continue
        file_name = path.name.lower()
        if file_name in FORBIDDEN_FILE_NAMES or file_name.startswith(".env."):
            errors.append(f"{path}: 发布目录不能包含本地配置或密钥")
        if path.suffix.lower() in FORBIDDEN_SUFFIXES:
            errors.append(f"{path}: 发布目录不能包含源码、字节码或日志")
        if path.suffix.lower() in {".dll", ".exe"}:
            try:
                headers = inspect_pe(path)
            except ReleaseError as error:
                errors.append(str(error))
                continue
            upx_sections = [
                name for name in headers.section_names if name.upper().startswith("UPX")
            ]
            if upx_sections:
                errors.append(f"{path}: 检测到 UPX 压缩节: {', '.join(upx_sections)}")
    return errors


def validate_onedir(dist_dir: str | Path) -> Path:
    """Validate one PyInstaller onedir output and return its application directory."""
    root = Path(dist_dir)
    app_dir = root / APP_DIRECTORY
    standalone = root / EXECUTABLE_NAME
    if standalone.is_file() and not app_dir.exists():
        raise ReleaseError(f"{standalone}: 检测到 onefile 产物，必须改为 onedir")
    errors = _validate_artifacts(app_dir)
    if errors:
        raise ReleaseError("\n".join(errors))
    return app_dir


def _zip_info(name: str, *, directory: bool) -> zipfile.ZipInfo:
    suffix = "/" if directory else ""
    info = zipfile.ZipInfo(f"{name}{suffix}", date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = (0o755 if directory else 0o644) << 16
    info.create_system = 3
    return info


def _write_zip(app_dir: Path, archive: Path) -> int:
    uncompressed_bytes = 0
    with zipfile.ZipFile(
        archive,
        mode="w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=9,
        strict_timestamps=True,
    ) as bundle:
        bundle.writestr(_zip_info(APP_DIRECTORY, directory=True), b"")
        for path in _artifact_paths(app_dir):
            relative = path.relative_to(app_dir).as_posix()
            arcname = f"{APP_DIRECTORY}/{relative}"
            if path.is_dir():
                bundle.writestr(_zip_info(arcname, directory=True), b"")
                continue
            uncompressed_bytes += path.stat().st_size
            with (
                path.open("rb") as source,
                bundle.open(_zip_info(arcname, directory=False), mode="w") as target,
            ):
                shutil.copyfileobj(source, target, length=1024 * 1024)
    return uncompressed_bytes


def sha256_file(path: Path) -> str:
    """Return a lowercase SHA-256 digest for one file."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_release(
    *,
    dist_dir: str | Path = DEFAULT_DIST_DIR,
    output_dir: str | Path = DEFAULT_OUTPUT_DIR,
    force: bool = False,
    check_only: bool = False,
    version_root: Path = ROOT,
) -> ReleaseArtifacts | None:
    """Validate an onedir tree, then create its release archive and checksum."""
    app_dir = validate_onedir(dist_dir)
    version = read_version(version_root)
    if check_only:
        return None

    target_dir = Path(output_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    archive = target_dir / f"mathagent-{version}-win64.zip"
    checksums = target_dir / "SHA256SUMS.txt"
    if not force:
        existing = [path for path in (archive, checksums) if path.exists()]
        if existing:
            names = ", ".join(str(path) for path in existing)
            raise ReleaseError(f"发布文件已存在，使用 --force 才能覆盖: {names}")

    temporary_archive = target_dir / f".{archive.name}.tmp"
    temporary_checksums = target_dir / f".{checksums.name}.tmp"
    try:
        uncompressed_bytes = _write_zip(app_dir, temporary_archive)
        os.replace(temporary_archive, archive)
        digest = sha256_file(archive)
        temporary_checksums.write_text(
            f"{digest}  {archive.name}\n",
            encoding="utf-8",
            newline="\n",
        )
        os.replace(temporary_checksums, checksums)
    finally:
        temporary_archive.unlink(missing_ok=True)
        temporary_checksums.unlink(missing_ok=True)
    return ReleaseArtifacts(
        archive=archive,
        checksums=checksums,
        archive_sha256=digest,
        uncompressed_bytes=uncompressed_bytes,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist-dir", type=Path, default=DEFAULT_DIST_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--force", action="store_true", help="overwrite existing release files")
    parser.add_argument("--check-only", action="store_true", help="validate without creating a ZIP")
    args = parser.parse_args(argv)
    try:
        artifacts = build_release(
            dist_dir=args.dist_dir,
            output_dir=args.output_dir,
            force=args.force,
            check_only=args.check_only,
        )
    except ReleaseError as error:
        print("发布检查失败：", file=sys.stderr)
        for line in str(error).splitlines():
            print(f"  - {line}", file=sys.stderr)
        return 1
    if artifacts is None:
        print("release-check: ok")
        return 0
    print(f"release: {artifacts.archive} " f"({artifacts.uncompressed_bytes} bytes uncompressed)")
    print(f"sha256: {artifacts.archive_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
