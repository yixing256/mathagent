"""Crash-safe project persistence for inputs, runs, and the current run pointer."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

from mathagent.core.contracts import (
    TERMINAL_TASK_STATES,
    JsonObject,
    ProjectManifest,
    RunRecord,
    TaskState,
    new_id,
    utc_now,
)
from mathagent.services._jsonio import (
    JsonFormatError,
    ReplaceFile,
    atomic_write_json,
    dumps,
    read_json_object,
    replace_file,
    require_object,
    safe_identifier,
)
from mathagent.services.model_codec import (
    AnyOptions,
    AnySolution,
    Model,
    ModelCodecError,
    ModelInput,
    decode_model,
    decode_options,
    decode_solution,
    encode_model,
    encode_options,
    encode_solution,
)

PROJECT_SCHEMA_VERSION: Final[int] = 1
MANIFEST_FILENAME: Final[str] = "manifest.json"
RUNS_DIRECTORY: Final[str] = "runs"
PROJECT_LOCK_FILENAME: Final[str] = ".mathagent.lock"
PROJECT_KIND: Final[str] = "mathagent.project"
RUN_RECORD_KIND: Final[str] = "mathagent.run_record"


class ProjectStoreError(RuntimeError):
    """Base class for project persistence failures."""


class ProjectFormatError(ProjectStoreError, ValueError):
    """Raised when a manifest or run record violates the saved format."""


class ProjectExistsError(ProjectStoreError, FileExistsError):
    """Raised when creating a project would overwrite an existing manifest."""


class RunExistsError(ProjectStoreError, FileExistsError):
    """Raised when a run identifier has already been stored."""


@contextmanager
def _project_lock(directory: Path, *, write: bool) -> Iterator[None]:
    # Keep the lock file in place. Replacing it would let two handles lock
    # different files while they update the same manifest or run record.
    path = directory / PROJECT_LOCK_FILENAME
    try:
        handle = path.open("a+b" if write else "rb")
    except FileNotFoundError:
        if write:
            raise
        # Existing read-only projects predate the lock file. Their records
        # are published atomically and can be opened without creating files.
        yield
        return
    with handle:
        handle.seek(0)
        if sys.platform == "win32":
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK if write else msvcrt.LK_RLCK, 1)
        else:
            fcntl.flock(handle, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
        # Closing the handle releases the lock, including on exceptions.
        yield


def _required_text(payload: JsonObject, key: str, *, field: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise ProjectFormatError(f"{field}.{key} 必须是非空字符串")
    return value


def _optional_text(payload: JsonObject, key: str, *, field: str) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ProjectFormatError(f"{field}.{key} 必须是字符串或 null")
    return value


def _required_integer(payload: JsonObject, key: str, *, field: str) -> int:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProjectFormatError(f"{field}.{key} 必须是整数")
    return value


def _optional_object(
    payload: JsonObject,
    key: str,
    *,
    field: str,
) -> JsonObject | None:
    if key not in payload:
        raise ProjectFormatError(f"{field}.{key} 缺失")
    value = payload[key]
    if value is None:
        return None
    return require_object(value, field=f"{field}.{key}")


def manifest_to_payload(manifest: ProjectManifest) -> JsonObject:
    """Convert a manifest into the versioned on-disk representation."""
    return {
        "schema_version": manifest.schema_version,
        "kind": PROJECT_KIND,
        "project_id": manifest.project_id,
        "name": manifest.name,
        "created_at": manifest.created_at,
        "updated_at": manifest.updated_at,
        "current_run_id": manifest.current_run_id,
        "run_ids": list(manifest.run_ids),
    }


def manifest_from_payload(value: object) -> ProjectManifest:
    """Validate and reconstruct a project manifest."""
    payload = require_object(value, field="manifest")
    version = _required_integer(payload, "schema_version", field="manifest")
    if version != PROJECT_SCHEMA_VERSION:
        raise ProjectFormatError(f"不支持的工程版本: {version}")
    if payload.get("kind") != PROJECT_KIND:
        raise ProjectFormatError("manifest.kind 不匹配")
    project_id = safe_identifier(
        _required_text(payload, "project_id", field="manifest"),
        field="manifest.project_id",
    )
    run_ids_value = payload.get("run_ids")
    if not isinstance(run_ids_value, list):
        raise ProjectFormatError("manifest.run_ids 必须是数组")
    run_ids: list[str] = []
    for index, item in enumerate(run_ids_value):
        if not isinstance(item, str):
            raise ProjectFormatError(f"manifest.run_ids[{index}] 必须是字符串")
        run_id = safe_identifier(item, field=f"manifest.run_ids[{index}]")
        if run_id in run_ids:
            raise ProjectFormatError(f"manifest.run_ids 含重复 ID: {run_id}")
        run_ids.append(run_id)
    current_run_id = _optional_text(
        payload,
        "current_run_id",
        field="manifest",
    )
    if current_run_id is not None:
        safe_identifier(current_run_id, field="manifest.current_run_id")
        if current_run_id not in run_ids:
            raise ProjectFormatError("manifest.current_run_id 不在 run_ids 中")
    return ProjectManifest(
        schema_version=version,
        project_id=project_id,
        name=_required_text(payload, "name", field="manifest"),
        created_at=_required_text(payload, "created_at", field="manifest"),
        updated_at=_required_text(payload, "updated_at", field="manifest"),
        current_run_id=current_run_id,
        run_ids=tuple(run_ids),
    )


def run_record_to_payload(record: RunRecord) -> JsonObject:
    """Convert a run record into the versioned on-disk representation."""
    return {
        "schema_version": PROJECT_SCHEMA_VERSION,
        "kind": RUN_RECORD_KIND,
        "run_id": record.run_id,
        "task_id": record.task_id,
        "status": record.status,
        "created_at": record.created_at,
        "problem": record.problem,
        "solution": record.solution,
        "options": record.options,
        "input_snapshot": record.input_snapshot,
        "error": record.error,
        "explanations": list(record.explanations),
    }


def run_record_from_payload(value: object) -> RunRecord:
    """Validate and reconstruct one immutable run record."""
    payload = require_object(value, field="run record")
    version = _required_integer(payload, "schema_version", field="run record")
    if version != PROJECT_SCHEMA_VERSION:
        raise ProjectFormatError(f"不支持的运行记录版本: {version}")
    if payload.get("kind") != RUN_RECORD_KIND:
        raise ProjectFormatError("run record.kind 不匹配")
    status = _required_text(payload, "status", field="run record")
    try:
        task_state = TaskState(status)
    except ValueError as error:
        raise ProjectFormatError(f"未知运行状态: {status}") from error
    if task_state not in TERMINAL_TASK_STATES:
        raise ProjectFormatError(f"运行记录不能停在非终态: {status}")
    explanations_value = payload.get("explanations")
    if not isinstance(explanations_value, list):
        raise ProjectFormatError("run record.explanations 必须是数组")
    explanations = tuple(
        require_object(item, field=f"run record.explanations[{index}]")
        for index, item in enumerate(explanations_value)
    )
    return RunRecord(
        run_id=safe_identifier(
            _required_text(payload, "run_id", field="run record"),
            field="run record.run_id",
        ),
        task_id=safe_identifier(
            _required_text(payload, "task_id", field="run record"),
            field="run record.task_id",
        ),
        status=status,
        created_at=_required_text(payload, "created_at", field="run record"),
        problem=require_object(payload.get("problem"), field="run record.problem"),
        solution=_optional_object(payload, "solution", field="run record"),
        options=_optional_object(payload, "options", field="run record"),
        input_snapshot=_optional_object(payload, "input_snapshot", field="run record"),
        error=_optional_text(payload, "error", field="run record"),
        explanations=explanations,
    )


def _read_manifest(directory: Path) -> ProjectManifest:
    path = directory / MANIFEST_FILENAME
    try:
        return manifest_from_payload(read_json_object(path))
    except ProjectFormatError:
        raise
    except (JsonFormatError, OSError, ValueError) as error:
        raise ProjectFormatError(f"工程清单无效: {path}: {error}") from error


class ProjectStore:
    """Project history with immutable solver snapshots and appended explanations."""

    def __init__(
        self,
        directory: Path,
        manifest: ProjectManifest,
        *,
        manifest_replacer: ReplaceFile = replace_file,
    ) -> None:
        self._directory = directory.resolve()
        self._project_id = manifest.project_id
        self._manifest_replacer = manifest_replacer

    def _read_current_manifest(self) -> ProjectManifest:
        manifest = _read_manifest(self._directory)
        if manifest.project_id != self._project_id:
            raise ProjectStoreError("工程目录中的项目已被替换，请重新打开")
        return manifest

    @classmethod
    def create(
        cls,
        directory: str | Path,
        name: str,
        *,
        project_id: str | None = None,
        manifest_replacer: ReplaceFile = replace_file,
    ) -> ProjectStore:
        """Create a project in an empty or non-existent directory."""
        project_dir = Path(directory)
        project_dir.mkdir(parents=True, exist_ok=True)
        if not project_dir.is_dir():
            raise ProjectStoreError(f"工程路径不是文件夹: {project_dir}")
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("工程名称不能为空")
        created_at = utc_now()
        identifier = safe_identifier(
            project_id or new_id("project"),
            field="project_id",
        )
        manifest = ProjectManifest(
            schema_version=PROJECT_SCHEMA_VERSION,
            project_id=identifier,
            name=clean_name,
            created_at=created_at,
            updated_at=created_at,
        )
        manifest_path = project_dir / MANIFEST_FILENAME
        with _project_lock(project_dir, write=True):
            try:
                atomic_write_json(
                    manifest_path,
                    manifest_to_payload(manifest),
                    replacer=manifest_replacer,
                    overwrite=False,
                )
            except FileExistsError as error:
                raise ProjectExistsError(f"工程已存在: {manifest_path}") from error
            (project_dir / RUNS_DIRECTORY).mkdir(exist_ok=True)
        return cls(
            project_dir,
            manifest,
            manifest_replacer=manifest_replacer,
        )

    @classmethod
    def open(
        cls,
        directory: str | Path,
        *,
        manifest_replacer: ReplaceFile = replace_file,
    ) -> ProjectStore:
        """Open and validate an existing project directory."""
        project_dir = Path(directory)
        manifest_path = project_dir / MANIFEST_FILENAME
        if not manifest_path.is_file():
            raise ProjectFormatError(f"工程清单不存在: {manifest_path}")
        with _project_lock(project_dir, write=False):
            manifest = _read_manifest(project_dir)
        return cls(
            project_dir,
            manifest,
            manifest_replacer=manifest_replacer,
        )

    @property
    def directory(self) -> Path:
        return self._directory

    @property
    def manifest(self) -> ProjectManifest:
        with _project_lock(self._directory, write=False):
            return self._read_current_manifest()

    @property
    def run_ids(self) -> tuple[str, ...]:
        return self.manifest.run_ids

    def run_path(self, run_id: str) -> Path:
        """Return a validated path below this project's runs directory."""
        safe_identifier(run_id, field="run_id")
        return self._directory / RUNS_DIRECTORY / f"{run_id}.json"

    def save_run(
        self,
        problem: ModelInput,
        solution: AnySolution | None,
        *,
        task_id: str,
        run_id: str | None = None,
        options: AnyOptions | None = None,
        input_snapshot: JsonObject | None = None,
        status: TaskState | str = TaskState.SUCCEEDED,
        error: str | None = None,
        make_current: bool | None = None,
    ) -> RunRecord:
        """Persist a terminal run, then atomically expose it in the manifest."""
        try:
            task_state = status if isinstance(status, TaskState) else TaskState(status)
        except ValueError as status_error:
            raise ValueError(f"未知运行状态: {status}") from status_error
        if task_state not in TERMINAL_TASK_STATES:
            raise ValueError(f"运行记录不能写入非终态: {task_state.value}")
        if task_state is TaskState.SUCCEEDED and solution is None:
            raise ValueError("成功运行必须包含求解结果")
        if task_state is not TaskState.SUCCEEDED and solution is not None:
            raise ValueError("取消、超时或后台失败不应保存求解结果")
        safe_identifier(task_id, field="task_id")
        chosen_run_id = safe_identifier(run_id or new_id("run"), field="run_id")
        if input_snapshot is not None:
            dumps(input_snapshot, indent=None)
        record = RunRecord(
            run_id=chosen_run_id,
            task_id=task_id,
            status=task_state.value,
            created_at=utc_now(),
            problem=encode_model(problem),
            solution=None if solution is None else encode_solution(solution),
            options=encode_options(options),
            input_snapshot=input_snapshot,
            error=error,
        )
        expose = task_state is TaskState.SUCCEEDED if make_current is None else make_current
        return self._publish(record, expose)

    def _publish(self, record: RunRecord, expose: bool) -> RunRecord:
        chosen_run_id = record.run_id
        with _project_lock(self._directory, write=True):
            manifest = self._read_current_manifest()
            if chosen_run_id in manifest.run_ids:
                raise RunExistsError(f"运行已存在: {chosen_run_id}")
            run_path = self.run_path(chosen_run_id)
            try:
                atomic_write_json(
                    run_path,
                    run_record_to_payload(record),
                    overwrite=False,
                )
            except FileExistsError as caught:
                raise RunExistsError(f"运行已存在: {chosen_run_id}") from caught

            updated = manifest.with_run(chosen_run_id, make_current=expose)
            try:
                self._write_manifest(updated)
            except BaseException as manifest_error:
                try:
                    run_path.unlink(missing_ok=True)
                except OSError as cleanup_error:
                    manifest_error.add_note(
                        f"清单写入失败后未能删除孤儿运行文件 {run_path}: " f"{cleanup_error}"
                    )
                raise
        return record

    def load_run(self, run_id: str) -> RunRecord:
        """Load one run listed by the current manifest."""
        with _project_lock(self._directory, write=False):
            return self._read_run(run_id)

    def _read_run(self, run_id: str) -> RunRecord:
        run_path = self.run_path(run_id)
        if run_id not in self._read_current_manifest().run_ids:
            raise KeyError(f"工程中没有该运行: {run_id}")
        try:
            record = run_record_from_payload(read_json_object(run_path))
        except ProjectFormatError:
            raise
        except (JsonFormatError, OSError, ValueError) as format_error:
            raise ProjectFormatError(f"运行记录无效: {run_path}: {format_error}") from format_error
        if record.run_id != run_id:
            raise ProjectFormatError(f"运行文件名与记录 ID 不一致: {run_id} != {record.run_id}")
        return record

    def append_explanation(self, run_id: str, explanation: JsonObject) -> RunRecord:
        """Atomically append one explanation without changing the solver snapshot."""
        if explanation.get("run_id") != run_id:
            raise ValueError("解释的 run_id 与运行记录不匹配")
        with _project_lock(self._directory, write=True):
            record = self._read_run(run_id).with_explanation(explanation)
            atomic_write_json(self.run_path(run_id), run_record_to_payload(record))
            return record

    def load_problem(self, run_id: str) -> Model:
        record = self.load_run(run_id)
        try:
            return decode_model(record.problem)
        except ModelCodecError as format_error:
            raise ProjectFormatError(
                f"运行记录的模型无效: {run_id}: {format_error}"
            ) from format_error

    def load_options(self, run_id: str) -> AnyOptions | None:
        record = self.load_run(run_id)
        try:
            return decode_options(record.options)
        except ModelCodecError as format_error:
            raise ProjectFormatError(
                f"运行记录的选项无效: {run_id}: {format_error}"
            ) from format_error

    def load_solution(self, run_id: str) -> AnySolution | None:
        record = self.load_run(run_id)
        if record.solution is None:
            return None
        try:
            return decode_solution(record.solution)
        except ModelCodecError as format_error:
            raise ProjectFormatError(
                f"运行记录的结果无效: {run_id}: {format_error}"
            ) from format_error

    def load_current_run(self) -> RunRecord:
        current_run_id = self.manifest.current_run_id
        if current_run_id is None:
            raise KeyError("工程还没有当前运行")
        return self.load_run(current_run_id)

    def set_current_run(self, run_id: str) -> ProjectManifest:
        """Move the read-only current pointer without rewriting old runs."""
        safe_identifier(run_id, field="run_id")
        with _project_lock(self._directory, write=True):
            updated = self._read_current_manifest().with_current_run(run_id)
            self._write_manifest(updated)
            return updated

    def verify_runs(self) -> tuple[RunRecord, ...]:
        """Decode every listed run to detect truncated or incompatible files."""
        records: list[RunRecord] = []
        for run_id in self.run_ids:
            record = self.load_run(run_id)
            self.load_problem(run_id)
            self.load_options(run_id)
            self.load_solution(run_id)
            records.append(record)
        return tuple(records)

    def _write_manifest(self, manifest: ProjectManifest) -> None:
        atomic_write_json(
            self._directory / MANIFEST_FILENAME,
            manifest_to_payload(manifest),
            replacer=self._manifest_replacer,
        )
