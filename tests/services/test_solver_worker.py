"""Tests for the one-request solver worker protocol."""

from __future__ import annotations

import io
import json

import numpy as np
import pytest
from mathagent.core.lp_types import (
    Constraint,
    Metrics,
    Problem,
    Solution,
    SolveStatus,
    Variable,
)
from mathagent.services._jsonio import dumps, loads
from mathagent.services.model_codec import encode_model, encode_solution
from mathagent.services.solver_worker import WORKER_PROTOCOL_VERSION, run_worker


def _request(*, run_id: str = "run-worker") -> bytes:
    problem = Problem(
        variables=(Variable("x", lower=0, upper=10),),
        objective=np.array([1.0]),
        matrix=np.array([[1.0]]),
        constraints=(Constraint("下限", ">="),),
        rhs=np.array([1.0]),
        direction="min",
    )
    payload = {
        "schema_version": WORKER_PROTOCOL_VERSION,
        "task_id": "task-worker",
        "run_id": run_id,
        "problem": encode_model(problem),
        "options": None,
    }
    return f"{dumps(payload, indent=None)}\n".encode()


def _run(payload: bytes) -> tuple[int, str]:
    stdout = io.BytesIO()
    code = run_worker(io.BytesIO(payload), stdout)
    return code, stdout.getvalue().decode()


def test_worker_solves_and_returns_exactly_one_json_line() -> None:
    code, output = _run(_request())
    assert code == 0
    assert output.count("\n") == 1
    response = loads(output, source="worker response")
    assert isinstance(response, dict)
    assert response["type"] == "result"
    assert response["run_id"] == "run-worker"
    solution = response["solution"]
    assert isinstance(solution, dict)
    assert solution["solve_status"] == "optimal"
    assert solution["objective"] == pytest.approx(1.0)


def test_worker_reports_invalid_missing_run_id_as_protocol_error() -> None:
    code, output = _run(b'{"schema_version":1,"problem":null}')
    assert code == 0
    response = loads(output, source="worker response")
    assert isinstance(response, dict)
    assert response["type"] == "error"
    assert response["error"]["code"] == "invalid_request"


def test_worker_reports_malformed_json_without_traceback() -> None:
    code, output = _run(b"{not json")
    assert code == 0
    response = loads(output, source="worker response")
    assert isinstance(response, dict)
    assert response["type"] == "error"
    assert "不是有效 JSON" in response["error"]["message"]


def test_solver_stdout_cannot_corrupt_protocol(monkeypatch) -> None:
    solution = Solution(
        SolveStatus.OPTIMAL,
        Metrics(),
        values={"x": 1.0},
        objective=1.0,
    )

    def noisy_solve(problem, options):
        print(json.dumps({"noise": "must not reach stdout"}))
        return solution

    monkeypatch.setattr("mathagent.solvers.solve", noisy_solve)
    code, output = _run(_request())
    assert code == 0
    assert output.count("\n") == 1
    response = loads(output, source="worker response")
    assert isinstance(response, dict)
    assert response["type"] == "result"
    assert response["solution"] == encode_solution(solution)
