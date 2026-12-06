"""Shared, Qt-independent contracts for task execution and project persistence."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Final, Literal, TypeAlias
from uuid import uuid4

if TYPE_CHECKING:
    from mathagent.core.lp_types import Problem as LinearProblem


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


ObjectiveDirection = Literal["max", "min"]
ConstraintSense = Literal["<=", ">=", "=="]
MissingPolicy = Literal["error", "skip_row"]


@dataclass(frozen=True)
class FieldIssue:
    """一处可定位的数据问题。

    row 是文件物理行号（表头为第 1 行）；data_row 是数据行号（不含表头，
    整行空白不计），0 表示表头问题。message 里用数据行号，与用户数行的习惯一致。
    """

    row: int
    column: str
    message: str
    data_row: int = 0
    kind: Literal[
        "missing_value",
        "bad_number",
        "duplicate_column",
        "missing_column",
        "row_width",
        "duplicate_product",
        "empty_product",
    ] = "bad_number"


@dataclass(frozen=True)
class ImportSpec:
    """读表设置。预览与正式导入共用同一份 spec 与同一个读表函数。

    column_map：业务角色 -> 表内列名（如 "hours" -> "每批机时"）。
    missing_policy：缺值策略必须显式声明，禁止隐式填 0（11-role-core §3）。
    """

    encoding: str = "utf-8"
    delimiter: str = ","
    column_map: dict[str, str] = field(default_factory=dict)
    missing_policy: MissingPolicy = "error"


@dataclass(frozen=True)
class Variable:
    """一个决策变量。id 与产品绑定，行序变化不影响对应关系。"""

    id: str
    name: str
    unit: str
    lower: float | None = 0.0
    upper: float | None = None


@dataclass(frozen=True)
class Objective:
    """目标函数：direction + 系数 + 常数项（固定收入等必须保留）。"""

    direction: ObjectiveDirection
    coefficients: dict[str, float]
    constant: float = 0.0
    unit: str = ""


@dataclass(frozen=True)
class Constraint:
    """一条限制：coefficients · x  sense  rhs。"""

    name: str
    coefficients: dict[str, float]
    sense: ConstraintSense
    rhs: float
    unit: str = ""


@dataclass(frozen=True)
class Problem:
    """C 交给 E 的一道完整的题：变量、单位、目标、常数、每条限制和上下界。

    E 负责把它转成计算库的矩阵；求解后按变量 id（产品编号）返回答案。
    """

    name: str
    variables: tuple[Variable, ...]
    objective: Objective
    constraints: tuple[Constraint, ...]
    notes: tuple[str, ...] = ()

    def to_linear_problem(self) -> LinearProblem:
        """按产品 ID 对齐矩阵列，同时保留原题的单位、上下界与目标常数。"""
        import numpy as np

        from mathagent.core.lp_types import Constraint as LinearConstraint
        from mathagent.core.lp_types import Problem as LinearProblem
        from mathagent.core.lp_types import Variable as LinearVariable

        ids = [variable.id for variable in self.variables]
        known = set(ids)

        def coefficients(row: dict[str, float]) -> list[float]:
            unknown = row.keys() - known
            if unknown:
                raise ValueError(f"系数引用了未知产品: {', '.join(sorted(unknown))}")
            return [row.get(key, 0.0) for key in ids]

        rows = [coefficients(row.coefficients) for row in self.constraints]
        return LinearProblem(
            variables=tuple(LinearVariable(v.id, v.unit, v.lower, v.upper) for v in self.variables),
            objective=coefficients(self.objective.coefficients),
            matrix=np.asarray(rows, dtype=float).reshape(len(rows), len(ids)),
            constraints=tuple(
                LinearConstraint(row.name, "=" if row.sense == "==" else row.sense, row.unit)
                for row in self.constraints
            ),
            rhs=[row.rhs for row in self.constraints],
            direction=self.objective.direction,
            constant=self.objective.constant,
            objective_unit=self.objective.unit,
        )
