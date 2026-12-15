import pytest
from mathagent.core.book import Dataset
from mathagent.services.documents import linear_request, linear_source
from mathagent.services.model_script import parse_script
from mathagent.services.tables import Options, mapped, profile, read_table, transform


def test_mixed_bounds_roundtrip_from_table_through_editor():
    table = read_table("name,c,c1,lower,upper\na,2,1,,10\nb,1,3,-5,", Options())
    link = dict(
        kind="linear",
        names="name",
        direction="max",
        objective="c",
        constraints='["c1"]',
        c1="c1",
        c1_sense="<=",
        c1_rhs="8",
        lower="lower",
        upper="upper",
    )
    script = mapped(table, link)
    model = parse_script(script).model
    assert [(v.lower, v.upper) for v in model.variables] == [(None, 10), (-5, None)]
    assert parse_script(linear_source(linear_request(model, {}))).model == model
    with pytest.raises(ValueError, match="下界"):
        parse_script(script.replace('["", -5.0]', "[11, -5]"))
    with pytest.raises(ValueError, match="有限数字"):
        parse_script(script.replace('[10.0, ""]', '[10.0, "nan"]'))
    with pytest.raises(ValueError, match="有效数值"):
        mapped(read_table("name,c,c1,lower,upper\na,2,1,,NA", Options()), link)


def test_long_profile_keeps_ends_and_peaks_in_order():
    rows = [("1",)] * 50002
    rows[0], rows[-1] = ("4",), ("9",)
    rows[87], rows[88] = ("800",), ("-500",)
    table = Dataset("sample", ("v",), tuple(rows))
    text, data = profile(table, 0)
    assert "数值 50002" in text
    assert len(data) <= 500
    assert (data[0], data[-1]) == (4, 9)
    assert data.index(800) < data.index(-500)
    with pytest.raises(InterruptedError):
        profile(table, 0, lambda: True)
    assert "均值 1e+308" in profile(Dataset("x", ("v",), (("1e308",),) * 2), 0)[0]


def test_type_checks_survive_transform_and_pid_binding():
    tab = read_table("p,i,d\n15,1,0\n,0,0", Options())
    binding = dict(kind="dynamic", Kp="p", Ki="i", Kd="d")
    with pytest.raises(ValueError, match="有效数值"):
        transform(transform(tab, 0, "数值", ""), 0, "填充缺失", "oops")
    with pytest.raises(ValueError, match="需要数值列"):
        mapped(transform(tab, 1, "文本", ""), binding)
    with pytest.raises(ValueError, match="请选择"):
        mapped(tab, {**binding, "Ki": ""})
    with pytest.raises(ValueError, match="须为整数"):
        mapped(tab, {**binding, "row": ""})


def test_import_feedback_and_variable_spacing(tmp_path):
    text = tmp_path / "测量.txt"
    text.write_text("时间   温度\n1    23\n2   24", encoding="gbk")
    with pytest.raises(ValueError, match="编码"):
        read_table(text, Options())
    table = read_table(text, Options(encoding="gbk", delimiter=" "))
    assert table.rows == (("1", "23"), ("2", "24"))
    for ext, message in [
        ("csv", "表格格式"),
        ("xlsx", "工作簿"),
        ("json", "第 1 行"),
        ("mat", "MAT"),
    ]:
        source = tmp_path / f"损坏.{ext}"
        source.write_text('"unexpected', encoding="utf-8")
        with pytest.raises(ValueError, match=message):
            read_table(source, Options())
    with pytest.raises(ValueError, match="范围"):
        read_table("a,b\n1,2", Options(region="invalid!"))
    with pytest.raises(ValueError, match="第 3 行"):
        read_table("a,b\n1,2\n3", Options(region="B1:B3"))
