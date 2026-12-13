"""Numerical oracles for dynamics, identified input boundaries and held-out rollouts."""

from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from mathagent.core.dynamic_types import DynamicModel, TimeResponse, transfer_plant
from mathagent.solvers import time_domain
from mathagent.solvers.time_domain import simulate


def first_order() -> DynamicModel:
    return DynamicModel(
        ((-0.5,),), (1.0,), (1.0,), (0.0,), 20.0, 22.0, 0.05, 200, (-5.0, 5.0), "step", (1.0,)
    )


def test_continuous_step_matches_analytic_solution() -> None:
    m = first_order()
    run = simulate(m)
    expected = 20 + 2 * (1 - np.exp(-0.5 * np.array(run.time)))
    np.testing.assert_allclose(run.output, expected, atol=2e-12, rtol=0)
    np.testing.assert_allclose(run.control, 1.0)
    assert TimeResponse.parse(run.document()) == run
    assert DynamicModel.parse(m.document()) == m
    assert run.scores["settling_time"] == pytest.approx(7.85)


def test_transfer_function_has_correct_order_and_dc_response() -> None:
    a, b, c = transfer_plant([6.0], [2.0, 6.0, 4.0])
    run = simulate(replace(first_order(), a=a, b=b, c=c, x0=(0.0, 0.0), steps=600))
    assert run.output[-1] == pytest.approx(21.5, abs=1e-8)


@pytest.mark.parametrize(
    ("num", "den"), [([1.0, 2.0], [1.0, 1.0]), ([1.0], [0.0, 1.0]), ([], [1.0, 2.0])]
)
def test_transfer_rejects_invalid(num: list[float], den: list[float]) -> None:
    with pytest.raises(ValueError):
        transfer_plant(num, den)


def test_pid_first_two_control_samples_and_actuator_limit() -> None:
    m = replace(first_order(), mode="pid", parameters=(0.5, 0.3, 0.1))
    run = simulate(m)
    assert run.control[0] == pytest.approx(1)
    dy = 2 * (1 - np.exp(-0.5 * m.dt))
    assert run.control[1] == pytest.approx(0.5 * (2 - dy) + 0.3 * 2 * m.dt - 0.1 * dy / m.dt)
    saturated = simulate(replace(m, limits=(0.0, 0.5)))
    assert max(saturated.control) == pytest.approx(0.5)
    assert "settling_time" not in saturated.scores


def test_lqr_scalar_discrete_integrator_matches_riccati() -> None:
    m = replace(
        first_order(),
        a=((0.0,),),
        dt=1.0,
        steps=24,
        output_bias=0.0,
        target=0.0,
        x0=(1.0,),
        mode="lqr",
        parameters=(1.0, 1.0),
    )
    r = simulate(m)
    gain = (np.sqrt(5) - 1) / 2
    assert r.gain == pytest.approx([gain])
    np.testing.assert_allclose(r.output, (1 - gain) ** np.arange(25), atol=1e-12)


def test_policy_training_generalizes_and_is_reproducible() -> None:
    # A damped mechanical stage; neither held-out starts nor scores enter the search.
    model = replace(
        first_order(),
        a=((0.0, 1.0), (-1.0, -0.3)),
        b=(0.0, 1.0),
        c=(1.0, 0.0),
        x0=(0.8, 0.0),
        output_bias=0.0,
        target=0.0,
        mode="train",
        parameters=(0.5, 0.04, 6.0),
        steps=70,
    )
    run = simulate(model)
    assert run == simulate(model)
    assert run.scores["validation_cost"] < 0.85 * run.scores["validation_before"]
    assert run.scores["train_cost"] < run.scores["train_before"]
    assert len(run.gain) == 2
    assert run.scores["train_seed"] != run.scores["validation_seed"]
    assert run.scores["train_episodes"] == 8 and run.scores["validation_episodes"] == 16


def test_held_out_cost_can_be_reproduced_without_optimizer() -> None:
    model = replace(first_order(), mode="train", parameters=(0.3, 0.2, 4.0), steps=30)
    run = simulate(model, seed=184)
    scores = run.scores
    rng = np.random.default_rng(int(scores["validation_seed"]))
    states = rng.uniform(-0.3, 0.3, size=16)
    total = 0.0
    decay = np.exp(-0.5 * model.dt)
    for _ in range(model.steps):
        # x' = -x/2 + u, equilibrium (x, u) = (2, 1).
        u = np.clip(1 - run.gain[0] * (states - 2), -5, 5)
        total += float(np.mean((states - 2) ** 2 + 0.2 * (u - 1) ** 2))
        states = decay * states + 2 * (1 - decay) * u
    assert scores["validation_cost"] == pytest.approx(total / model.steps)
    assert scores["train_seed"] != simulate(model).scores["train_seed"]


def test_training_fails_if_search_does_not_converge(monkeypatch: pytest.MonkeyPatch) -> None:
    failure = SimpleNamespace(success=False, message="budget exhausted")
    monkeypatch.setattr(time_domain, "minimize", lambda *args, **kwargs: failure)
    with pytest.raises(ValueError, match="未收敛"):
        simulate(replace(first_order(), mode="train", parameters=(0.5, 0.1, 2.0)))


def test_lqr_actuator_at_numerical_boundary() -> None:
    model = replace(first_order(), mode="lqr", parameters=(1.0, 1.0), limits=(0.0, 1.0))
    run = simulate(model)
    assert max(run.control) == pytest.approx(1)
    assert run.output[-1] == pytest.approx(22 - 2 * np.exp(-5))


def test_numerical_overflow_rejected() -> None:
    with pytest.raises(ValueError, match="数值范围"):
        simulate(replace(first_order(), a=((1000.0,),), dt=2.0))


@pytest.mark.parametrize("seed", [-1, 2**32, True])
def test_invalid_seed_rejected(seed: int) -> None:
    with pytest.raises(ValueError, match="种子"):
        simulate(first_order(), seed=seed)


def test_unstabilizable_lqr_rejected() -> None:
    model = replace(
        first_order(), a=((1.0,),), b=(0.0,), target=20.0, mode="lqr", parameters=(1.0, 1.0)
    )
    with pytest.raises(ValueError, match="Riccati"):
        simulate(model)


def test_dynamic_contract_rejects_non_document() -> None:
    with pytest.raises(ValueError, match="字段"):
        DynamicModel.parse([])
    model = first_order().document()
    model["a"] = []
    with pytest.raises(ValueError, match="方阵"):
        DynamicModel.parse(model)
    with pytest.raises(ValueError, match="策略训练"):
        simulate(replace(first_order(), mode="train", parameters=(0.0, 0.1, 5.0)))


@pytest.mark.parametrize(
    ("field", "value"),
    [("time", []), ("gain", [0.0] * 9), ("scores", {2: 1.0}), ("scores", [])],
)
def test_response_rejects_invalid_metadata(field: str, value: object) -> None:
    document: dict[str, object] = dict(simulate(first_order()).document())
    document[field] = value
    with pytest.raises(ValueError):
        TimeResponse.parse(document)


def test_response_rejects_wrong_schema() -> None:
    with pytest.raises(ValueError, match="字段"):
        TimeResponse.parse([])


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("a", [[1, 2]]),
        ("b", [True]),
        ("target", 10**400),
        ("dt", 0),
        ("steps", 20001),
        ("mode", "unknown"),
        ("limits", [1, 0]),
        ("output_bias", float("nan")),
    ],
)
def test_invalid_documents(key: str, value: object) -> None:
    doc: dict[str, object] = dict(first_order().document())
    doc[key] = value
    with pytest.raises(ValueError):
        DynamicModel.parse(doc)


def test_infeasible_lqr_and_bad_cost_are_explicit() -> None:
    with pytest.raises(ValueError, match="超出执行器"):
        simulate(replace(first_order(), mode="lqr", parameters=(1.0, 1.0), target=120.0))
    with pytest.raises(ValueError, match="Q"):
        simulate(replace(first_order(), mode="lqr", parameters=(-1.0, 1.0)))
    with pytest.raises(ValueError, match="稳态"):
        simulate(replace(first_order(), mode="lqr", parameters=(1.0, 1.0), c=(0.0,)))


def test_bad_trajectory_refused() -> None:
    doc = simulate(first_order()).document()
    doc["time"] = [0, 0, 1]
    with pytest.raises(ValueError, match="递增"):
        TimeResponse.parse(doc)
