"""Task-based offline handbook, template browser and paired run review."""

from __future__ import annotations

import tomllib
from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.services_bridge import WorkbenchJobs
from mathagent.core.contracts import RunRecord
from mathagent.core.dynamic_types import TimeResponse
from mathagent.services.model_codec import decode_solution
from mathagent.services.model_script import EXAMPLES
from mathagent.viz.time_response import TimeResponseChart

if TYPE_CHECKING:
    from mathagent.app.workspace_window import WorkspaceWindow

LESSONS = [
    (
        "拟合降温曲线",
        "有成对的时间和温度观测，想估计冷却速率。",
        "打开副本，找到 x、y 两列样本。公式中的 a 是初始温差，k 是冷却速"
        "率，b 是环境温度。点击运行，检查拟合曲线是否穿过大部分观测点。残差平方"
        "和越小，样本内偏差通常越小。若提示参数不可识别，补充不同时间的样本。",
    ),
    (
        "分配有限资源",
        "已知每种活动的收益和资源占用，希望在上限内最大化总收益。",
        "运行示例，在运行记录中查看甲和乙的数量。打开线性表格，把第二种资源上限调"
        "小，再次运行。到运行对比选择两次记录，观察目标值和数量的变化。无可行解时"
        "先检查变量下限和约束方向。",
    ),
    (
        "选择整辆车",
        "车辆数量只能取整数，希望用最低费用运送至少 86 人。",
        "打开示例，确认车辆在 integer 列表里。运行后核对 40 × 大车"
        "数量 + 12 × 小车数量是否至少为 86。若车辆全用上仍不够，检查数"
        "量上限。",
    ),
    (
        "优化箱体尺寸",
        "目标中含有乘方或变量相乘，无法直接用线性表格表示。",
        "查看宽度 w 和高度 h 的初值与上下界。运行求体积最大值，再换一个初值"
        "运行。局部收敛只说明在附近找到了解，建议比较多次结果。",
    ),
    (
        "调试 PID",
        "想观察对象能否平稳跟踪目标值。",
        "打开副本，进入动态仿真，点击运行。观察输出、控制量和目标线。将比例增益 "
        "Kp 略微调小，再运行一次。到运行对比查看超调和稳定时间。曲线发散时先检"
        "查采样周期、增益符号和控制量上下限。",
    ),
]
GUIDE = [
    (
        "快速入门",
        "不配置 AI 也能走完第一次建模。",
        "点击下方按钮打开降温示例，按 Ctrl+Enter 运行。打开运行记录，"
        "展开曲线拟合 1 查看参数。按 Ctrl+S 保存工程。用左上角箭头或 "
        "Alt 加左右键返回刚才的页面。",
    ),
    (
        "选哪种模型",
        "先确定未知量和目标。",
        "求资源分配用线性规划。数量必须是整数时用整数规划。公式含有变量乘积时用非"
        "线性优化。从观测反推参数用曲线拟合。查看系统随时间的变化用动态仿真。模板"
        "库里每类都有可运行的例子。",
    ),
    (
        "导入与清洗",
        "用自己的两列观测替换演示数据。",
        "进入数据工作区，打开文件或从表格复制后粘贴。Excel 可切换工作表，区"
        "域填 B2:D20 后点重新预览。乱码时换 GBK，只有一列时检查分隔符"
        "。先检查缺失值再保存数据集。选曲线拟合，指定 x 和 y 后新建模型。修"
        "改已存数据会保留旧版，选择更新模型并确认才替换引用。",
    ),
    (
        "运行与排错",
        "定位没有结果的原因。",
        "先点检查，按提示核对行列、单位、边界和初值。拟合的 x、y 要等长，权重"
        "不能全部为零。无可行解时逐条核对上下限。停止计算后，先保留原参数再试较小"
        "的样例。",
    ),
    (
        "历史与恢复",
        "回到某次实验，同时保留当前模型。",
        "在顶部选择模型，按 F2 改名，Ctrl+Shift+D 创建副本。运行"
        "记录按模型展开，单击子项只预览。选恢复参数并确认后再运行，误操作可在工程"
        "菜单撤销参数恢复。运行对比只比较同一模型的两次运行。",
    ),
    (
        "让助手调参",
        "例如希望降低电机 PID 超调。",
        "在模型管理中配置支持工具调用的供应商。到动态仿真打开右侧助手，输入“试调"
        " PID，超调低于 5%，尽量缩短稳定时间”。检查基准和候选的参数及曲线"
        "。试算不会修改草稿，只有确认应用才写入。切换模型后需要重新试算。",
    ),
    (
        "会话与隐私",
        "只与他人共享必要的内容。",
        "建模助手用于生成模型，浮动助手用于查看参数和结果。两者的会话分别保存在本"
        "机，点历史可续聊或主动导出。提问会发送至配置的模型服务，工具按需读取参数"
        "或结果。请勿在问题中输入密钥或机密数据。",
    ),
    (
        "保存与交付",
        "将可复算工程交给同事。",
        "Ctrl+S 保存单个 .mathagent 文件，Ctrl+Shift"
        "+S 另存为独立副本。模型搭建里的另存为只导出模型文档。运行记录可以导出"
        " JSON、CSV 和图表。分享前检查模型与数据内容，保留旧版工程备份。",
    ),
]


class Library(QWidget):
    def __init__(self, w: WorkspaceWindow, guide: bool = False) -> None:
        super().__init__()
        self.w = w
        self.guide = guide
        layout = QHBoxLayout(self)
        self.listing = QListWidget()
        self.listing.setFixedWidth(224)
        layout.addWidget(self.listing)
        body = QVBoxLayout()
        body.setContentsMargins(22, 18, 30, 15)
        layout.addLayout(body, 1)
        body.addWidget(QLabel("使用指南   /   离线帮助" if guide else "模板库   /   内置示例"))
        self.text = QTextBrowser()
        self.text.setObjectName("conversation")
        body.addWidget(self.text)
        tools = QHBoxLayout()
        body.addLayout(tools)
        self.go = QPushButton("打开示例副本")
        self.go.setObjectName("taskAction")
        self.go.clicked.connect(self.apply)
        tools.addWidget(self.go)
        if not guide:
            tools.addWidget(self.personal())
        tools.addStretch()
        self.listing.addItems([x[0] for x in (GUIDE if guide else LESSONS)])
        self.listing.currentRowChanged.connect(self.describe)
        self.listing.setCurrentRow(0)

    def personal(self) -> QPushButton:
        button = QPushButton("我的模板 / 另存…")
        button.clicked.connect(self.show_menu)
        return button

    def show_menu(self) -> None:
        self.w._switch_pane("studio")
        self.w._studio.templates.showMenu()

    def describe(self, row: int) -> None:
        title, intro, steps = (GUIDE if self.guide else LESSONS)[row]
        steps = steps.replace("。", "。</p><p>")
        self.text.setHtml(f"<h2>{title}</h2><p>{intro}</p><br><p>{steps}</p>")
        if self.guide:
            self.go.setText(
                [
                    "打开降温示例",
                    "进入模板库",
                    "打开数据工作区",
                    "回到模型搭建",
                    "查看运行记录",
                    "打开 PID 示例",
                    "打开模型管理",
                    "回到模型搭建",
                ][row]
            )

    def apply(self) -> None:
        i = self.listing.currentRow()
        if self.guide and i not in (0, 5):
            self.w._switch_pane(
                ["", "templates", "import", "studio", "run", "", "providers", "studio"][i]
            )
            return
        if self.guide:
            i = 4 if i == 5 else 0
        name, source = list(EXAMPLES.items())[i]
        self.w._switch_pane("studio")
        self.w._studio.load(source, name)
        self.w._studio._show_builder()


def entries(record: RunRecord) -> tuple[dict[str, Any], TimeResponse | None]:
    snap = record.input_snapshot or {}
    items: dict[str, Any] = {
        "运行状态": record.status,
        "数据版本": snap.get("data_version") or "" "无",
    }
    for k, v in tomllib.loads(str(snap.get("draft", ""))).items():
        items["输入 · " + k] = v
    if record.solution is None:
        return items, None
    solution = decode_solution(record.solution)
    items["求解状态"] = solution.solve_status
    if isinstance(solution, TimeResponse):
        items.update(solution.scores)
        return items, solution
    for field in ("rss", "objective", "values", "parameters"):
        value = getattr(solution, field, None)
        if isinstance(value, dict):
            items.update({"结果 · " + key: v for key, v in value.items()})
        elif value is not None:
            items[field] = value
    return items, None


def compare(
    a: RunRecord, b: RunRecord
) -> tuple[list[list[str]], TimeResponse | None, TimeResponse | None]:
    left, right = a.input_snapshot or {}, b.input_snapshot or {}
    if (
        not left.get("model_id")
        or left["model_id"] != right.get("model_id")
        or a.run_id == b.run_id
    ):
        raise ValueError("请选择同一模型的两次不同运行")
    x, u = entries(a)
    y, v = entries(b)
    compatible = left.get("extra") == right.get("extra") and a.problem.get("kind") == b.problem.get(
        "kind"
    )
    rows = []
    for key in dict.fromkeys([*x, *y]):
        p, q = x.get(key), y.get(key)
        diff = "—"
        if (
            compatible
            and isinstance(p, int | float)
            and isinstance(q, int | float)
            and key != "数据版本"
        ):
            diff = f"{q-p:+.7g}"
        elif p != q:
            diff = "已变化" if compatible else "单位或类型不同"
        rows.append([key, str(p) if p is not None else "—", str(q) if q is not None else "—", diff])
    return rows, u, v


class Compare(QWidget):
    def __init__(self, w: WorkspaceWindow) -> None:
        super().__init__()
        self.w = w
        self.jobs = WorkbenchJobs(self)
        root = QVBoxLayout(self)
        line = QHBoxLayout()
        root.addLayout(line)
        self.owner, self.a, self.b = QComboBox(), QComboBox(), QComboBox()
        for name, box in zip(("模型", "基准", "对照"), (self.owner, self.a, self.b), strict=True):
            line.addWidget(QLabel(name))
            line.addWidget(box, 1)
        self.owner.activated.connect(self.populate)
        self.a.activated.connect(self.show_diff)
        self.b.activated.connect(self.show_diff)
        self.note = QLabel()
        self.jobs.failed.connect(self.note.setText)
        root.addWidget(self.note)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["字段", "基准", "对照", "对照 − 基准"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.chart = TimeResponseChart()
        root.addWidget(self.table, 1)
        root.addWidget(self.chart, 1)

    def refresh(self) -> None:
        docs = self.w.docs
        self.owner.clear()
        for m in docs.book.models:
            self.owner.addItem(m.name, m.key)
        self.owner.setCurrentIndex(self.owner.findData(docs.book.active))
        self.populate()

    def populate(self) -> None:
        for box in (self.a, self.b):
            box.clear()
            for key, rid, stamp in self.w.docs.history:
                if key == self.owner.currentData():
                    box.addItem(f"运行 {box.count()+1:02}  {stamp[:16].replace('T',' ')}", rid)
        self.b.setCurrentIndex(self.b.count() - 1)
        self.show_diff()

    def show_diff(self) -> None:
        self.jobs.cancel()
        self.chart.hide()
        self.table.setRowCount(0)
        a, b = self.a.currentData(), self.b.currentData()
        store = self.w._store
        if not store or not a or not b or a == b:
            self.note.setText("先为同一模型运行两次，再选择不同的基准与对照。")
            return
        self.note.setText("正在读取两次运行…")

        def show(result: tuple[list[list[str]], TimeResponse | None, TimeResponse | None]) -> None:
            rows, base, other = result
            self.note.setText("差值以原始单位显示。— 表示缺失或不适用。")
            self.table.setRowCount(len(rows))
            for i, row in enumerate(rows):
                for j, value in enumerate(row):
                    item = QTableWidgetItem(value[:500])
                    self.table.setItem(i, j, item)
            if base and other:
                self.chart.set_theme(self.w._vm.theme)
                self.chart.set_response(other, base)
                self.chart.show()
                self.note.setText(
                    "实线为对照，虚线为基准。按各自的实际时间绘制，纵轴使用模型原单位。"
                )

        self.jobs.start(lambda _: compare(store.load_run(a), store.load_run(b)), show)
