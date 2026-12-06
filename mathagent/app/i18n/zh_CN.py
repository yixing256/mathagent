"""MathAgent 工作台简体中文文案表。

所有用户可见字符串集中在此；控件 / QSS 里只引用常量，不写长文案。
对应 10-role-ui.md §5 与 20-sop-ui-change.md §2。
"""

from __future__ import annotations

from typing import Final

APP_TITLE: Final[str] = "MathAgent 数字建模工作台"
APP_SUBTITLE: Final[str] = "线性 / 整数规划 · 数据拟合 · 灵敏度 · 结果诊断 · 离线优先"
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
GATE_PRO_FEAT: Final[str] = "全部页签 · 求解过程 · 结果诊断 · 目标系数与影子价格 · 代码导出 · 快捷键"
GATE_PUB_NAME: Final[str] = "大众版"
GATE_PUB_DESC: Final[str] = "面向第一次接触数学建模的使用者。白话表单，三步出结果。"
GATE_PUB_FEAT: Final[str] = "① 描述问题 → ② 导入数据 → ③ 查看结果 · 大白话结论卡 · 一键示例 · 填写自动保存"
GATE_REMEMBER: Final[str] = "记住我的选择，下次不再询问（可随时在右上角切换）"
GATE_SKIP: Final[str] = "跳过，沿用上次设置进入"

MODEL_TITLE: Final[str] = "模型定义"
MODEL_HINT: Final[str] = "填写目标方向与变量、约束；改动会即时校验，非法输入就地标红。"
MODEL_OBJECTIVE: Final[str] = "目标方向"
MODEL_MAX: Final[str] = "最大化（利润最高）"
MODEL_MIN: Final[str] = "最小化（成本最低）"
MODEL_VARS: Final[str] = "决策变量"
MODEL_CONS: Final[str] = "约束条件"
MODEL_ADD_VAR: Final[str] = "＋ 加变量"
MODEL_ADD_CON: Final[str] = "＋ 加约束"
MODEL_MACHINE_HOURS: Final[str] = "可用机时"
MODEL_VALID: Final[str] = "模型校验通过，可以求解。"
MODEL_INVALID: Final[str] = "存在建模错误，已阻止求解："
MODEL_ERR_NONNUMERIC: Final[str] = "第 {row} 行「{field}」不是有限数值，请补一个数字。"

IMPORT_TITLE: Final[str] = "数据导入"
IMPORT_HINT: Final[str] = "预览只保证已读行有效；完整读取会校验全部行。编码与分隔符对预览和读取一致。"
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
RUN_NO_OPTIMAL: Final[str] = "无最优值（{status}），不导出利润。"
RUN_KPI_OBJECTIVE: Final[str] = "目标值"
RUN_KPI_STATUS: Final[str] = "求解状态"
RUN_KPI_ITER: Final[str] = "迭代次数"
RUN_KPI_VIOLATION: Final[str] = "最大违反量"
RUN_DIAGNOSTICS: Final[str] = "约束诊断（原始单位复算）"
RUN_EXPORT_CSV: Final[str] = "导出 CSV（本次运行）"
RUN_EXPORT_PNG: Final[str] = "导出结果图 PNG"
RUN_EXPORTED: Final[str] = "已导出：{path}"

AI_TITLE: Final[str] = "AI 解读"
AI_HINT: Final[str] = "发送前可预览摘要。首版仅生成可解释文本，不发起任何网络请求。"
AI_SUMMARY_TITLE: Final[str] = "将要发送的摘要"
AI_COPY: Final[str] = "复制摘要"
AI_COPIED: Final[str] = "摘要已复制到剪贴板。"
AI_NO_RESULT: Final[str] = "先完成一次求解，再生成解读摘要。"
AI_DISCLAIMER: Final[str] = "密钥与端点由 D 角色在后续版本接入；本页不显示、不保存任何凭据。"

ABOUT_TITLE: Final[str] = "关于"
ABOUT_HINT: Final[str] = "版本与技术栈信息；本分支为 B 角色 UI 样式骨架交付。"
ABOUT_BODY: Final[str] = (
    "技术栈：Python 3.11 · PySide6 6.7 · QSS · SciPy/NumPy 数值内核。\n"
    "交付形态：PyInstaller onedir（禁止 onefile）。\n"
    "分层：app → services → (core, solvers)；计算在 QThreadPool 工作线程。\n"
    "样式：设计令牌集中在 resources/qss/tokens.qss，浅色 / 深色共用一份组件样式。\n"
    "治理：AGENTS.md 与 docs/agents 受架构负责人审批保护，本分支不修改。"
)

STATUS_IDLE: Final[str] = "就绪"
STATUS_RUNNING: Final[str] = "求解中"
STATUS_DONE: Final[str] = "已完成"
STATUS_CANCEL: Final[str] = "已取消，可重新运行"
STATUS_ERROR: Final[str] = "失败"
