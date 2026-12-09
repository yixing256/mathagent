# A 共享运行样例

这个目录是一个可直接通过
`ProjectStore.open("examples/a-shared-runs")` 打开的 MathAgent 工程。

三个固定编号分别覆盖：

| `run_id` | 要验证的行为 |
| --- | --- |
| `run-a-optimal-100000` | 总机时 4，甲 2 批、乙 2 批，利润 10 万元。 |
| `run-a-infeasible-negative-hours` | 总机时为 -1；任务正常结束，但求解状态为 `infeasible`，利润为空。 |
| `run-a-canceled-before-solve` | 用户取消；任务状态为 `canceled`，没有求解结果。 |

不可行表示求解器成功判断“没有满足条件的方案”，因此该运行记录的
`status` 仍是 `succeeded`。取消表示任务没有完成，不能写入结果。

工程默认指向 10 万元运行。B 可以直接显示样例，D 可以按 `run_id` 取解释
所需字段，C 和 E 可以核对表中数字、单位与求解状态。

样例由以下命令生成，生成目录必须为空：

```powershell
.\.venv\Scripts\python.exe -m scripts.generate_a_examples --output <空目录>
```
