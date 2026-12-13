"""Regression checks for worksheet edits and document interchange."""

import pytest
from mathagent.services.model_script import EXAMPLES, parse_script
from mathagent.services.model_templates.blueprint import (
    CONTROLLERS,
    FORMULAS,
    PLANTS,
    new_blueprint,
    read_blueprint,
)


@pytest.mark.parametrize("source", EXAMPLES.values(), ids=EXAMPLES.keys())
def test_worksheet_round_trip(source):
    converted = read_blueprint(source).source()
    assert parse_script(converted).model == parse_script(source).model
    assert all(comment in converted for comment in source.splitlines() if comment.startswith("#"))


def test_variable_edits_keep_columns_aligned():
    sheet = new_blueprint("linear")
    sheet.add_variable("整数")
    sheet.add_variable("二元")
    sheet.constraints[0][0] = "4, 5, 6"
    sheet.remove_variable(1)
    sheet.variables[1][3] = "-.5"
    sheet = read_blueprint(sheet.source())
    assert sheet.kind == "integer"
    assert sheet.variables[1] == ["x3", "0", "1", "-0.5", "二元"]
    assert sheet.constraints == [["4, 6", "<=", "10"]]
    sheet.remove_variable(1)
    assert read_blueprint(sheet.source()).kind == "linear"


@pytest.mark.parametrize("curve", FORMULAS)
def test_reuse_curve_template_before_collecting_samples(curve):
    sheet = new_blueprint("fit")
    sheet.set_curve(curve)
    template = read_blueprint(sheet.source())
    assert template == sheet
    with pytest.raises(ValueError, match="样本"):
        parse_script(template.source())
    template.fields.update(x="1, 2, 3, 4", y="2, 4, 6, 8")
    assert parse_script(template.source()).model.formula == FORMULAS[curve][0]


@pytest.mark.parametrize("mode", CONTROLLERS)
@pytest.mark.parametrize("plant", PLANTS)
def test_assemble_dynamic_model(plant, mode):
    sheet = new_blueprint("dynamic")
    sheet.fields.update(PLANTS[plant])
    sheet.set_controller(mode)
    assert read_blueprint(sheet.source()) == sheet
