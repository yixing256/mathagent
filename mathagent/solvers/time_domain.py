"""Zero-order hold, discrete LQR and linear feedback training for SISO models.

At most n=8 states and T=20000 steps, O(n³ + T n²). Training uses up to four
states and 600 steps, with O(evaluations × episodes × T n²) seeded rollouts.
Infeasible equilibria, numerical failures and failed searches raise ValueError.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray
from scipy.linalg import expm, solve_discrete_are  # type: ignore[import-untyped]
from scipy.optimize import minimize  # type: ignore[import-untyped]

from mathagent.core.dynamic_types import DynamicModel, TimeResponse
from mathagent.core.tolerance import ATOL, RTOL

Array = NDArray[np.float64]


def _equilibrium(a: Array, b: Array, c: Array, reference: float) -> tuple[Array, float]:
    matrix = np.block([[a, b[:, None]], [c[None, :], np.zeros((1, 1))]])
    rhs = np.append(np.zeros(len(b)), reference)
    equilibrium = np.linalg.lstsq(matrix, rhs, rcond=None)[0]
    if not np.allclose(matrix @ equilibrium, rhs, atol=ATOL, rtol=RTOL):
        raise ValueError("给定目标没有稳态工作点")
    return equilibrium[:-1], float(equilibrium[-1])


def _train(
    m: DynamicModel, ad: Array, bd: Array, c: Array, xe: Array, ue: float, seed: int
) -> tuple[Array, dict[str, float]]:
    spread, penalty, gain_limit = m.parameters
    train_seed, validation_seed = seed + 31, seed + 73

    # Use disjoint, reproducible initial conditions; validation never enters the search.
    def scenarios(stream: int, count: int) -> Array:
        offsets = np.random.default_rng(stream).uniform(-spread, spread, (count, len(c)))
        return np.asarray(m.x0 + offsets, dtype=np.float64)

    training = scenarios(train_seed, 8)
    held_out = scenarios(validation_seed, 16)

    def loss(gain: Array, starts: Array) -> float:
        x = starts.copy()
        total = 0.0
        for _ in range(m.steps):
            u = np.clip(ue - (x - xe) @ gain, m.limits[0], m.limits[1])
            error = x @ c + m.output_bias - m.target
            total += float(np.mean(error**2 + penalty * (u - ue) ** 2))
            x = x @ ad.T + u[:, None] * bd
            if not np.isfinite(total) or not np.isfinite(x).all():
                return np.inf
        return total / m.steps

    initial = np.zeros(len(c))
    before = loss(initial, training)
    result = minimize(
        loss,
        initial,
        args=(training,),
        method="Powell",
        bounds=[(-gain_limit, gain_limit)] * len(c),
        options={"maxiter": 40, "maxfev": 400, "xtol": 1e-3, "ftol": 1e-4},
    )
    if not result.success or not np.isfinite(result.fun):
        raise ValueError(f"策略搜索未收敛，请调整控制惩罚或增益界。{result.message}")
    gain = np.asarray(result.x) if result.fun < before else initial
    train_cost, validation_cost = loss(gain, training), loss(gain, held_out)
    validation_before = loss(initial, held_out)
    if not np.isfinite([before, train_cost, validation_before, validation_cost]).all():
        raise ValueError("训练或独立评估的轨迹发散，请调整时域或策略范围")
    return gain, {
        "train_before": before,
        "train_cost": train_cost,
        "validation_cost": validation_cost,
        "validation_before": validation_before,
        "train_episodes": float(len(training)),
        "validation_episodes": float(len(held_out)),
        "train_seed": float(train_seed),
        "validation_seed": float(validation_seed),
        "evaluations": float(result.nfev),
    }


def simulate(model: DynamicModel, *, seed: int = 0) -> TimeResponse:
    """Simulate from x0, with reproducible independent train and validation streams."""
    m = DynamicModel.parse(model.document())
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError("随机种子须为 0 至 4294967295 之间的整数")
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            return _simulate(m, seed)
    except (OverflowError, FloatingPointError) as exc:
        raise ValueError("运算超出数值范围，请检查方程、控制参数和采样周期") from exc


def _simulate(m: DynamicModel, seed: int) -> TimeResponse:
    a, b, c, x = (np.asarray(v, dtype=float) for v in (m.a, m.b, m.c, m.x0))
    n = len(b)
    augmented = np.zeros((n + 1, n + 1))
    augmented[:n, :n], augmented[:n, n] = a, b
    transition = expm(augmented * m.dt)
    if not np.isfinite(transition).all():
        raise ValueError("离散化超出数值范围，请检查方程与采样周期")
    ad, bd = transition[:n, :n], transition[:n, n]
    gains = np.empty(0)
    xe, ue = np.zeros(n), 0.0
    scores: dict[str, float] = {}
    if m.mode in ("lqr", "train"):
        xe, ue = _equilibrium(a, b, c, m.target - m.output_bias)
        bounded = min(max(ue, m.limits[0]), m.limits[1])
        if not np.isclose(ue, bounded, atol=ATOL, rtol=RTOL):
            raise ValueError("目标工作点超出执行器范围")
        ue = bounded
        if m.mode == "lqr":
            q, r = np.diag(m.parameters[:-1]), m.parameters[-1]
            try:
                p = solve_discrete_are(ad, bd[:, None], q, np.array([[r]]))
            except np.linalg.LinAlgError as exc:
                raise ValueError("Riccati 方程无稳定解，请检查可稳定性和权重") from exc
            gains = (bd @ p @ ad) / (r + bd @ p @ bd)
        else:
            gains, scores = _train(m, ad, bd, c, xe, ue, seed)
    integral, previous = 0.0, float(c @ x + m.output_bias)
    output, control = [0.0] * (m.steps + 1), [0.0] * (m.steps + 1)
    for i in range(m.steps + 1):
        y = float(c @ x + m.output_bias)
        if not np.isfinite(y) or not np.isfinite(x).all():
            raise ValueError(f"轨迹在第 {i} 步超出数值范围")
        if m.mode == "step":
            command = m.parameters[0]
        elif m.mode == "pid":
            kp, ki, kd = m.parameters
            error = m.target - y
            change = ki * error * m.dt
            command = kp * error + integral - kd * (y - previous) / m.dt
            if not (
                (command >= m.limits[1] and change > 0) or (command <= m.limits[0] and change < 0)
            ):
                integral += change
            previous = y
        else:
            command = ue - float(gains @ (x - xe))
        if not np.isfinite(command):
            raise ValueError("控制量超出数值范围")
        u = min(max(command, m.limits[0]), m.limits[1])
        output[i], control[i] = y, u
        if i < m.steps:
            x = ad @ x + bd * u
    sign = 1 if m.target >= output[0] else -1
    scores.update(
        final_error=m.target - output[-1],
        peak=max(output),
        overshoot=max(0.0, max(sign * (y - m.target) for y in output)),
    )
    if not np.isfinite(list(scores.values())).all():
        raise ValueError("响应指标超出数值范围，请检查目标值与输出量纲")
    outside = [
        i for i, y in enumerate(output) if abs(y - m.target) > 0.02 * abs(m.target - output[0])
    ]
    if not outside or outside[-1] < m.steps:
        scores["settling_time"] = (outside[-1] + 1) * m.dt if outside else 0.0
    return TimeResponse(
        tuple(i * m.dt for i in range(m.steps + 1)),
        tuple(output),
        tuple(control),
        m.target,
        tuple(float(k) for k in gains),
        scores,
    )
