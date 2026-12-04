"""Shared, Qt-independent contracts for task execution and project persistence."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Final, TypeAlias
from uuid import uuid4

JsonScalar: TypeAlias = str | int | float | bool | None
JsonValue: TypeAlias = JsonScalar | list["JsonValue"] | dict[str, "JsonValue"]
JsonObject: TypeAlias = dict[str, JsonValue]


def utc_now() -> str:
    """Return a stable, timezone-aware timestamp for records and manifests."""
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def new_id(prefix: str) -> str:
    """Create a collision-resistant identifier with a readable prefix."""
    return f"{prefix}-{uuid4().hex}"


class TaskState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    STOPPING = "stopping"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"
    TIMED_OUT = "timed_out"


TERMINAL_TASK_STATES: Final[frozenset[TaskState]] = frozenset(
    {
        TaskState.SUCCEEDED,
        TaskState.FAILED,
        TaskState.CANCELED,
        TaskState.TIMED_OUT,
    }
)

ACTIVE_TASK_STATES: Final[frozenset[TaskState]] = frozenset(
    {TaskState.QUEUED, TaskState.RUNNING, TaskState.STOPPING}
)


class TaskEventKind(StrEnum):
    SUBMITTED = "submitted"
    STARTED = "started"
    STOP_REQUESTED = "stop_requested"
    TIMEOUT_REQUESTED = "timeout_requested"
    RESULT = "result"
    FAILED = "failed"
    CANCELED = "canceled"
    TIMED_OUT = "timed_out"


@dataclass(frozen=True, slots=True)
class TaskEvent:
    """One ordered fact about a background task.

    The terminal event is emitted exactly once. Consumers can use ``sequence``
    to reject stale delivery when an event bridge is asynchronous.
    """

    task_id: str
    run_id: str
    sequence: int
    kind: TaskEventKind
    state: TaskState
    timestamp: str
    message: str = ""
    solution: object | None = None


@dataclass(frozen=True, slots=True)
class TaskSnapshot:
    """Current task state plus the verified solver object, when available."""

    task_id: str
    run_id: str
    state: TaskState
    sequence: int
    submitted_at: str
    started_at: str | None = None
    finished_at: str | None = None
    cancel_requested: bool = False
    timed_out: bool = False
    error: str | None = None
    solution: object | None = None

    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL_TASK_STATES


@dataclass(frozen=True, slots=True)
class RunRecord:
    """Versioned, JSON-safe snapshot of one solver run.

    Problem, options and solution are encoded by ``services.model_codec`` before
    persistence. They are deliberately not arbitrary Python objects so opening
    a project never requires deserialising pickle data.
    """

    run_id: str
    task_id: str
    status: str
    created_at: str
    problem: JsonObject
    solution: JsonObject | None
    options: JsonObject | None = None
    input_snapshot: JsonObject | None = None
    error: str | None = None
    explanations: tuple[JsonObject, ...] = ()

    def with_explanation(self, explanation: JsonObject) -> RunRecord:
        return RunRecord(
            run_id=self.run_id,
            task_id=self.task_id,
            status=self.status,
            created_at=self.created_at,
            problem=self.problem,
            solution=self.solution,
            options=self.options,
            input_snapshot=self.input_snapshot,
            error=self.error,
            explanations=(*self.explanations, explanation),
        )


@dataclass(frozen=True, slots=True)
class ProjectManifest:
    """The only mutable pointer document in a project directory."""

    schema_version: int
    project_id: str
    name: str
    created_at: str
    updated_at: str
    current_run_id: str | None = None
    run_ids: tuple[str, ...] = field(default_factory=tuple)

    def with_run(self, run_id: str, *, make_current: bool) -> ProjectManifest:
        run_ids = self.run_ids if run_id in self.run_ids else (*self.run_ids, run_id)
        return ProjectManifest(
            schema_version=self.schema_version,
            project_id=self.project_id,
            name=self.name,
            created_at=self.created_at,
            updated_at=utc_now(),
            current_run_id=run_id if make_current else self.current_run_id,
            run_ids=run_ids,
        )

    def with_current_run(self, run_id: str) -> ProjectManifest:
        if run_id not in self.run_ids:
            raise ValueError(f"未知运行: {run_id}")
        return ProjectManifest(
            schema_version=self.schema_version,
            project_id=self.project_id,
            name=self.name,
            created_at=self.created_at,
            updated_at=utc_now(),
            current_run_id=run_id,
            run_ids=self.run_ids,
        )
