"""Readable solver outcomes shared by workbench views and local review trials."""

_LABELS = {
    "optimal": "最优解",
    "fitted": "拟合完成",
    "local_converged": "局部收敛",
    "simulated": "仿真完成",
    "infeasible": "无可行解",
    "unbounded": "目标无界",
    "limit_reached": "达到计算上限",
    "numerical_failure": "数值求解未成功",
    "invalid_input": "输入数据有误",
    "succeeded": "运行结束",
    "failed": "运行失败",
    "timed_out": "运行超时",
    "canceled": "已取消",
}
_HINTS = {
    "infeasible": "没有同时满足全部条件的方案。请检查约束方向、资源上限和变量范围。",
    "unbounded": "目标值可以无限改善。请检查是否缺少变量边界或资源约束。",
    "limit_reached": "尚未确认最优解。请缩小搜索范围或增加计算时间。",
    "numerical_failure": "请检查参数量级、初始值和公式的取值范围。",
    "invalid_input": "请检查数据维度、变量边界和约束条件。",
}


def status_label(status: str) -> str:
    return _LABELS.get(status, "未获得有效结果")


def solve_hint(status: str) -> str:
    return status_label(status) + "。" + _HINTS.get(status, "请检查输入后重试。")
