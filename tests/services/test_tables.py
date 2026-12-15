import pytest
from mathagent.services.model_script import parse_script
from mathagent.services.tables import Options, mapped, members, profile, read_table, transform
from mathagent.solvers.curve_fit import solve_fit
from openpyxl import Workbook
from scipy.io import savemat


def test_sources(tmp_path):
    path = tmp_path / "实验.xlsx"
    wb = Workbook()
    ws = wb.create_sheet("二")
    for row in [["id", "时间", "温度"], ["001", 0, 1], ["002", 1, 3], ["003", 2, 5]]:
        ws.append(row)
    wb.save(path)
    assert members(path)[1] == "二"
    t = read_table(path, Options(member="二", region="B1:C4"))
    fit = parse_script(mapped(t, dict(kind="fit", x="时间", y="温度"))).model
    assert solve_fit(fit).parameters == pytest.approx(dict(a=2, b=1))
    p = tmp_path / "编码.txt"
    p.write_text("跳过\n编号;时间\n001;3\n", encoding="gbk")
    assert read_table(p, Options(encoding="gbk", delimiter=";", skip=1)).rows == (("001", "3"),)
    p = tmp_path / "数据.mat"
    savemat(p, {"a": [[1, 2], [3, 4]], "b": [[3], [4]]})
    assert members(p) == ["a", "b"]
    assert read_table(p, Options(member="b")).rows == (("3",), ("4",))
    p = tmp_path / "数据.json"
    for content in ('[{"x":1,"y":2}]', '{"x":[1],"y":[2]}', '[["x","y"],[1,2]]'):
        p.write_text(content, encoding="utf-8")
        assert read_table(p, Options()).rows == (("1", "2"),)
    for content in ('[{"x":[]}]', '{"x":[1],"y":[]}', "null"):
        p.write_text(content, encoding="utf-8")
        with pytest.raises(ValueError):
            read_table(p, Options())


def test_process():
    t = read_table("x\ty\n001\t3\n002\t\n003\tNA", Options())
    assert profile(t, 1)[1] == [3]
    assert len(transform(t, 1, "跳过缺失行", "").rows) == 1
    fixed = transform(t, 1, "填充缺失", "1")
    assert fixed.rows[-1] == ("003", "1")
    assert transform(fixed, 1, "数值", "").types == ("自动", "数值")
    with pytest.raises(ValueError, match="第 2 行"):
        mapped(t, dict(kind="fit", x="x", y="y"))
    with pytest.raises(InterruptedError):
        read_table("a\n1", Options(), lambda: True)
    with pytest.raises(ValueError):
        read_table("a,b\n1,2\n3", Options())
    with pytest.raises(ValueError):
        read_table("a,b\n1,2", Options(region="B3:A2"))
    data = read_table("name,c,lim\nx,5,1\ny,3,2", Options())
    cfg = dict(
        kind="linear",
        names="name",
        direction="max",
        objective="c",
        constraints='["c1"]',
        c1="lim",
        c1_sense="<=",
        c1_rhs="3",
    )
    assert parse_script(mapped(data, cfg)).model.rhs == (3,)
    pid = read_table("p,i,d\n2,1,0", Options())
    assert parse_script(
        mapped(pid, dict(kind="dynamic", Kp="p", Ki="i", Kd="d"))
    ).model.parameters == (2, 1, 0)
