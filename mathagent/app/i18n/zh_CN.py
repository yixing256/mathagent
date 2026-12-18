"""MathAgent 工作台简体中文文案表。

所有用户可见字符串集中在此；控件 / QSS 里只引用常量，不写长文案。
对应 10-role-ui.md §5 与 20-sop-ui-change.md §2。
"""

from __future__ import annotations

from typing import Final

APP_TITLE: Final[str] = "MathAgent 数字建模工作台"
UNDO_CONFLICT: Final[str] = "这些参数已再次修改，已保留当前值。可在运行记录中查看原参数。"
INVALID_DRAFT: Final[str] = "当前参数不完整，请先更正，或选择不保存以放弃修改。"
SAVE_PROJECT_HINT: Final[str] = "保存工程和草稿修改？选择不保存仍会保留正式运行及当时的输入。"
APP_SUBTITLE: Final[str] = "模型编辑 · 本地求解 · 结果诊断"
WINDOW_TITLE: Final[str] = "MathAgent 数字建模工作台"

TAB_ORDER: Final[tuple[str, ...]] = ("model", "import", "run", "ai", "about")
TAB_LABELS: Final[dict[str, str]] = {
    "model": "① 模型定义",
    "import": "② 数据导入",
    "run": "③ 运行与结果",
    "ai": "④ AI 解读",
    "about": "⑤ 关于",
}
TAB_PUB_LABELS: Final[dict[str, str]] = {
    "model": "① 描述问题",
    "import": "② 导入数据",
    "run": "③ 查看结果",
    "ai": "④ AI 解读",
    "about": "⑤ 关于",
}
ADVANCED_TABS: Final[frozenset[str]] = frozenset({"ai", "about"})
NAV_TITLE: Final[str] = "工作流"

TOOLBAR_THEME_LIGHT: Final[str] = "☾ 深色"
TOOLBAR_THEME_DARK: Final[str] = "☀ 浅色"
TOOLBAR_MODE_PUB: Final[str] = "☰ 简易模式"
TOOLBAR_MODE_PRO: Final[str] = "⚙ 专业模式"
TOOLBAR_RUN: Final[str] = "求解 (Ctrl+Enter)"
TOOLBAR_CANCEL: Final[str] = "取消"
CHIP_MODEL: Final[str] = "模型"
CHIP_STATUS: Final[str] = "状态"
CHIP_RUNS: Final[str] = "运行"

GATE_TITLE: Final[str] = "开始前请选择界面版本"
GATE_SUBTITLE: Final[str] = "随时可在右上角一键切换，模型与数据两版共用。"
GATE_PRO_NAME: Final[str] = "专业版"
GATE_PRO_DESC: Final[str] = "面向运筹 / 工程 / 研究人员。完整工作流与术语、全部分析工具。"
GATE_PRO_FEAT: Final[str] = "模型系数、约束诊断、历史运行与 AI 解读"
GATE_PUB_NAME: Final[str] = "大众版"
GATE_PUB_DESC: Final[str] = "用自己的话描述目标和限制，查看求解结果。"
GATE_PUB_FEAT: Final[str] = "连续线性建模、变量图表和结果导出"
GATE_REMEMBER: Final[str] = "记住我的选择，下次不再询问（可随时在右上角切换）"
GATE_SKIP: Final[str] = "跳过，沿用上次设置进入"

MODEL_TITLE: Final[str] = "模型定义"
MODEL_HINT: Final[str] = "填写目标方向与变量、约束；改动会即时校验，非法输入就地标红。"
MODEL_OBJECTIVE: Final[str] = "目标方向"
MODEL_MAX: Final[str] = "最大化"
MODEL_MIN: Final[str] = "最小化"
MODEL_VARS: Final[str] = "决策变量"
MODEL_CONS: Final[str] = "约束条件"
MODEL_ADD_VAR: Final[str] = "＋ 加变量"
MODEL_ADD_CON: Final[str] = "＋ 加约束"
MODEL_MACHINE_HOURS: Final[str] = "可用机时"
MODEL_VALID: Final[str] = "模型校验通过，可以求解。"
MODEL_INVALID: Final[str] = "存在建模错误，已阻止求解："
MODEL_ERR_NONNUMERIC: Final[str] = "第 {row} 行「{field}」不是有限数值，请补一个数字。"

IMPORT_TITLE: Final[str] = "数据导入"
IMPORT_HINT: Final[str] = "确认四项列映射后完整读取，校验通过的产品会写入建模页。"
IMPORT_ENCODING: Final[str] = "编码"
IMPORT_DELIMITER: Final[str] = "分隔符"
IMPORT_OPEN: Final[str] = "选择 CSV…"
IMPORT_PREVIEW: Final[str] = "预览前 8 行"
IMPORT_LOAD: Final[str] = "完整读取"
IMPORT_EMPTY: Final[str] = "粘贴 CSV 内容或选择文件后预览。"
IMPORT_OK: Final[str] = "完整读取 {rows} 行，发现 {issues} 处字段错误。"
IMPORT_PREVIEW_OK: Final[str] = "预览成功：已读 {shown} 行；完整读取会校验全部 {total} 行。"
IMPORT_BAD_CELL: Final[str] = "第 {row} 行 第 {col} 列「{header}」= {value}（非数值）"

RUN_TITLE: Final[str] = "运行与结果"
RUN_HINT: Final[str] = "结果按本次运行的求解状态渲染；无有效解时隐藏最优值并给出原因。"
RUN_IDLE: Final[str] = "尚未运行。点击右上角「求解」开始。"
RUN_BUSY: Final[str] = "后台线程求解中…"
RUN_OK: Final[str] = "求解完成"
RUN_FAILED: Final[str] = "求解失败：{reason}"
RUN_NO_OPTIMAL: Final[str] = "本次求解未得到最优值（{status}）。"
RUN_KPI_OBJECTIVE: Final[str] = "目标值"
RUN_KPI_STATUS: Final[str] = "求解状态"
RUN_KPI_ITER: Final[str] = "迭代次数"
RUN_KPI_VIOLATION: Final[str] = "最大违反量"
RUN_DIAGNOSTICS: Final[str] = "约束诊断（原始单位复算）"
RUN_EXPORT_CSV: Final[str] = "导出 CSV（本次运行）"
RUN_EXPORT_PNG: Final[str] = "导出结果图 PNG"
RUN_EXPORTED: Final[str] = "已导出：{path}"

AI_TITLE: Final[str] = "AI 解读"
AI_HINT: Final[str] = "核对所选运行的摘要，确认后可发给配置的模型服务。"
AI_SUMMARY_TITLE: Final[str] = "将要发送的摘要"
AI_COPY: Final[str] = "复制摘要"
AI_COPIED: Final[str] = "摘要已复制到剪贴板。"
AI_NO_RESULT: Final[str] = "先完成一次求解，再生成解读摘要。"
AI_DISCLAIMER: Final[str] = "服务地址和密钥来自本机配置；回答会保存在所选运行下。"

ABOUT_TITLE: Final[str] = "关于"
ABOUT_HINT: Final[str] = "工作台与计算内核信息"
ABOUT_BODY: Final[str] = (
    "技术栈：Python 3.11 · PySide6 6.7 · QSS · SciPy/NumPy 数值内核。\n"
    "交付形态：PyInstaller onedir（禁止 onefile）。\n"
    "分层：app → services → (core, solvers)；数值求解在独立子进程。\n"
    "样式：设计令牌集中在 resources/qss/tokens.qss，浅色 / 深色共用一份组件样式。\n"
    "治理：AGENTS.md 与 docs/agents 受架构负责人审批保护，本分支不修改。"
)

STATUS_IDLE: Final[str] = "就绪"
STATUS_RUNNING: Final[str] = "求解中"
STATUS_DONE: Final[str] = "已完成"
STATUS_CANCEL: Final[str] = "已取消，可重新运行"
STATUS_ERROR: Final[str] = "失败"
IMPORT_ENCODINGS = ("UTF-8（含 BOM）", "GBK（中文 Excel）")
IMPORT_DELIMITERS = ("逗号 ,", "制表符 Tab", "分号 ;")
IMPORT_POLICY = "缺值处理"
IMPORT_POLICIES = ("提示错误", "跳过缺值行")
IMPORT_COLUMN_LABELS = ("产品列", "利润列（万元/批）", "机时列（机时/批）", "上限列（批）")
IMPORT_PASTE = "使用粘贴内容"
IMPORT_FILTER = "CSV 文件 (*.csv);;所有文件 (*)"
IMPORT_REVIEW = "请按当前设置重新预览或完整读取。"
IMPORT_READING = "正在后台读取和校验数据…"
IMPORT_LOCATION = "第 {row} 行「{column}」：{reason}"
IMPORT_ISSUES = "数据有 {count} 处错误，请修正数据或列映射后重试。"
IMPORT_APPLIED = "已将 {count} 个产品导入建模页。"
IMPORT_SHOWN = "已预览 {count} 行，点击「完整读取」校验全表并导入建模页。"
IMPORT_SKIPPED = " 已跳过 {count} 个缺值行。"
MODEL_CONST = "目标常数"
MODEL_COEFFICIENT = "{name}系数"
MODEL_MISSING = "第 {row} 行「{field}」不能为空。"

AI_SEND: Final[str] = "确认并发送摘要"
AI_MODEL_HINT: Final[str] = "模型名称（留空使用本机配置）"
AI_PREVIEW_CHANGED: Final[str] = "摘要已变更，请重新选择并预览。"
AI_SAVED: Final[str] = "回答已保存至所选运行。"
PROJECT_MENU: Final[str] = "工程"
PROJECT_NEW: Final[str] = "新建工程…"
PROJECT_OPEN: Final[str] = "打开工程…"
PROJECT_DEFAULT: Final[str] = "默认工程"
PROJECT_REUSE: Final[str] = "将所选运行载入模型"
PROJECT_UNSUPPORTED: Final[str] = "当前表格支持连续线性模型。可在运行历史中查看此模型的结果。"
PROJECT_MISSING: Final[str] = "上次工程无法打开，请从工程菜单重新选择。"
MODEL_VAR_HEADERS = ("ID", "单位", "下界", "上界", "目标系数")
MODEL_CON_HEADERS = ("约束", "关系")
MODEL_LIMIT = "右端项"
MODEL_SEE_MACHINE = "见可用机时"
MODEL_SENTENCE_TITLE = "描述建模问题"
MODEL_SENTENCE_HINT = "写出要最大化或最小化的目标，以及每项决策受到的数量限制。"
MODEL_SENTENCE_LABEL = "问题描述"
MODEL_SENTENCE_RUN = "建模并求解"
MODEL_EXAMPLE = "载入排产示例"
MODEL_EMPTY = "工程中还没有可求解的模型。输入问题或载入示例后即可开始。"
MODELING_BUSY = "正在理解问题并校验模型，可在工具栏取消。"
RESTORE_BUSY = "正在读取模型和约束…"
MODELING_CANCELED = "已取消建模。可以修改描述并重新提交。"
PROJECT_LOADING = "正在打开工程…"
MODEL_DRAFT = "草稿"
MODEL_REVISION = "模型修订 {revision}"
MODEL_EDITED = "{revision} · 有待求解的改动"
MODEL_EDITOR = "模型参数"
MODEL_VAR_BOUNDS = "变量「{name}」的下界大于上界，请调整取值范围。"
MODEL_CON_RELATION = "第 {row} 行的约束关系必须是 ≤、≥ 或 =。"
REPLAY_TITLE: Final[str] = "响应回放"
REPLAY_PREVIOUS: Final[str] = "上次响应"
REPLAY_PLAY: Final[str] = "播放"
REPLAY_PAUSE: Final[str] = "暂停"
REPLAY_IDLE: Final[str] = "求解后可回看采样响应"
REPLAY_TIME: Final[str] = "t = {time:.4g} s"
MODEL_REPLACE_TITLE = "替换当前草稿"
MODEL_REPLACE_MESSAGE = "新模型生成后将替换表格中尚未求解的修改。继续建模？"
PROVIDER_HINT = "请求路径 {path}  ·  密钥由 Windows 凭据管理器保存"
ASSISTANT_INTRO = "先说目标，参数可以稍后补。选一个本机示例，或直接输入一句话。"
ASSISTANT_HINT = "本机技能可离线运行，其他问题将发给所选模型。"
CONTROL_FORM_HINT = "留空用灰色示例值。可带单位，如 1 ms。仅用于仿真，未经实机验证。"
SAMPLE_HINT = (
    "从 Excel 复制两列 x、y，或逐行填写，用逗号、空格或制表符分隔。最多 10000 行，仅在本机处理。"
)
CONTROL_RESULT_HINT = "可直接回复新目标，或输入 Kp、Ki、Kd。"
CONTROL_ASSUMPTION = "未指定参数采用示例值，仅用于仿真。"
CONTROL_PROGRESS = "已生成模型，正在本机求解。"
REMOTE_PROGRESS = "已建好模型，正在本机求解。可在「搭建」中调整参数。"
CHAT_KEYS = "Enter 发送    Shift+Enter 换行"
REVIEW_WELCOME = "可以问我参数含义、约束条件或运行结果"
REVIEW_TUNE = {
    "linear": "分析系数和约束，调整请选「模型修改」",
    "integer": "分析整数约束，调整请选「模型修改」",
    "nonlinear": "可调初值，改边界请选「模型修改」",
    "fit": "可调初值，改公式请选「模型修改」",
    "dynamic": "PID 模式可试调增益，保留对象和限幅",
}
REVIEW_EDIT = "仅本轮可改边界、约束和目标，试算后确认"
REVIEW_EDIT_FIT = "仅本轮可改初值、边界和公式，保留样本"
REVIEW_EDIT_PID = "仅限 PID 增益，修改对象请用建模助手"
REVIEW_AUTO = "保持原始条件，寻找更优方案"
REVIEW_MODE = "本轮权限。模型修改仅限本次，发送后恢复普通调参。"
