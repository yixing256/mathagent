"""Text for the native modelling workbench."""

TABLE_START = "选择线性规划的起点"
START_OPTIONS = (
    ("max   3x₁ + 2x₂", "在机时和产量上限内安排两种产品，使利润最大。"),
    ("max   Q₁ + Q₂", "拖动功率上限，观察可行域与供水量的变化。"),
    ("max   cᵀx", "映射变量、目标系数与约束，检查数据后生成模型。"),
)
TABLE_HINT = "指定变量数和约束数，填写目标系数与约束矩阵，即可独立建模。"
PRODUCTION = "排产示例"
PUMP = "双泵供水实验"
CSV = "从数据集建模"
THERMAL = "打开温控实验"
THERMAL_HELP = "先拖动设定温度，再载入模型。运行后固定基线，修改 PID 参数即可对比两条响应。"
SEARCH = "查找源码"
NOT_FOUND = "没有匹配项"
DRAFT_HINT = "可直接修改或重写消息。只发送框内的正文，原始计算结果保持不变。"
DRAFT_PLACEHOLDER = "编辑计算摘要，或输入你想了解的问题"
DRAFT_EMPTY = "尚未选择结果。先运行模型，或从运行记录中选择一次计算。"
DRAFT_RESTORE = "恢复原摘要"
DRAFT_UNDO = "撤销恢复"
DRAFT_SEND = "发送"
DRAFT_COPY = "复制消息"
DRAFT_REPLY = "回答将显示在这里"
DRAFT_CONTEXT = "待发消息"
DRAFT_BUSY = "正在请求解读，可随时停止。"
RESULTS_EMPTY = "暂无运行记录。创建模型并运行后，可以在此查看结果、诊断约束并导出数据。"
QUESTIONS = ("解释关键约束", "检查结果是否合理", "建议下一步实验")
HELP = (
    ("Alt + 1 … 7", "切换左侧工作页面，Alt + 7 打开运行对比"),
    ("Ctrl + O / S", "在模型搭建中打开或另存模型"),
    ("Ctrl + F", "查找源码，按 Enter 跳到下一处"),
    ("Ctrl + Z", "撤销当前编辑"),
    ("Ctrl + L", "展开或收起建模助手"),
    ("Enter / Shift + Enter", "助手中发送消息 / 换行"),
    ("Ctrl + Enter", "在编辑区运行当前模型"),
)
GUIDE = (
    "排产实验　在线性表格载入排产示例，求解后把机时从 4 改为 3，再比较两次运行的目标值。",
    "温控实验　在动态仿真载入温控模型，运行后固定基线，修改 PID 参数并观察超调和调节时间。",
    "结果复核　在运行记录中选择一次计算，载入模型重算，或导出该次运行的数据与图表。",
)
RESPONSE_FIELDS = {
    "final_error": "末端误差",
    "peak": "峰值",
    "overshoot": "超调量",
    "settling_time": "调节时间 / s",
}
