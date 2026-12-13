"""Isolated numerical worker with a strict JSON stdin/stdout protocol.

The parent process owns cancellation and wall-clock termination. This process
only validates one request, calls E's synchronous ``solve`` entry point, and
emits exactly one JSON response line.
"""

from __future__ import annotations

import io
import sys
from contextlib import redirect_stdout
from typing import BinaryIO, Final, cast

from mathagent.core.contracts import JsonObject
from mathagent.services._jsonio import (
    JsonFormatError,
    dumps,
    loads,
    require_object,
    safe_identifier,
)
from mathagent.services.model_codec import (
    AnyOptions,
    Model,
    ModelCodecError,
    decode_model,
    decode_options,
    encode_solution,
)

WORKER_PROTOCOL_VERSION: Final[int] = 1
MAX_REQUEST_BYTES: Final[int] = 128 * 1024 * 1024


class WorkerProtocolError(ValueError):
    """Raised when the parent sends a malformed worker request."""


def _required_text(mapping: JsonObject, key: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str):
        raise WorkerProtocolError(f"请求字段 {key} 必须是字符串")
    return value


def _required_integer(mapping: JsonObject, key: str) -> int:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise WorkerProtocolError(f"请求字段 {key} 必须是整数")
    return value


def _decode_request(payload: object) -> tuple[str, Model, AnyOptions | None]:
    request = require_object(payload, field="worker request")
    version = _required_integer(request, "schema_version")
    if version != WORKER_PROTOCOL_VERSION:
        raise WorkerProtocolError(f"不支持的 worker 协议版本: {version}")
    try:
        run_id = safe_identifier(_required_text(request, "run_id"), field="run_id")
    except ValueError as error:
        raise WorkerProtocolError(str(error)) from error
    problem_value = request.get("problem")
    if problem_value is None:
        raise WorkerProtocolError("请求缺少 problem")
    options_value = request.get("options")
    try:
        problem = decode_model(problem_value)
        options = decode_options(options_value)
    except ModelCodecError as error:
        raise WorkerProtocolError(str(error)) from error
    return run_id, problem, options


def _error_response(run_id: str, code: str, message: str) -> JsonObject:
    return {
        "schema_version": WORKER_PROTOCOL_VERSION,
        "type": "error",
        "run_id": run_id,
        "error": {
            "code": code,
            "message": message[:2000],
        },
    }


def _result_response(run_id: str, solution: object) -> JsonObject:
    from mathagent.core.dynamic_types import TimeResponse
    from mathagent.core.fit_types import FitSolution
    from mathagent.core.lp_types import Solution
    from mathagent.core.mip_types import MixedIntegerSolution
    from mathagent.core.nonlinear_types import NonlinearSolution

    if not isinstance(
        solution,
        Solution | MixedIntegerSolution | NonlinearSolution | FitSolution | TimeResponse,
    ):
        raise TypeError(f"求解器返回了不支持的结果类型: {type(solution).__name__}")
    return {
        "schema_version": WORKER_PROTOCOL_VERSION,
        "type": "result",
        "run_id": run_id,
        "solution": encode_solution(solution),
    }


def _write_response(stdout: BinaryIO, response: JsonObject) -> None:
    encoded = f"{dumps(response, indent=None)}\n".encode()
    stdout.write(encoded)
    stdout.flush()


def run_worker(stdin: BinaryIO, stdout: BinaryIO) -> int:
    """Execute one request and return a process code after writing one response."""
    run_id = ""
    try:
        raw = stdin.read(MAX_REQUEST_BYTES + 1)
        if len(raw) > MAX_REQUEST_BYTES:
            raise WorkerProtocolError("worker 请求超过 128 MiB 上限")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as error:
            raise WorkerProtocolError("worker 请求不是 UTF-8") from error
        payload = loads(text, source="worker request")
        if isinstance(payload, dict):
            possible_run_id = payload.get("run_id")
            if isinstance(possible_run_id, str):
                run_id = possible_run_id
        run_id, problem, options = _decode_request(payload)
    except (
        JsonFormatError,
        ModelCodecError,
        OSError,
        UnicodeError,
        WorkerProtocolError,
    ) as error:
        _write_response(
            stdout,
            _error_response(run_id, "invalid_request", str(error)),
        )
        return 0

    try:
        from mathagent.solvers import solve

        # Solver libraries must not corrupt the one-line JSON protocol.
        with redirect_stdout(io.StringIO()):
            solution = solve(problem, options)
        response = _result_response(run_id, solution)
    except Exception as error:
        _write_response(
            stdout,
            _error_response(
                run_id,
                "solver_error",
                f"{type(error).__name__}: {error}",
            ),
        )
        return 0

    _write_response(stdout, response)
    return 0


def main() -> int:
    return run_worker(cast(BinaryIO, sys.stdin.buffer), cast(BinaryIO, sys.stdout.buffer))


if __name__ == "__main__":
    raise SystemExit(main())
