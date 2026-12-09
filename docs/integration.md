# 接线指南：你只需要改三个文件

D（AI 接入层）已经能跑，你**不需要读它的内部实现**，只 `import mathagent.services.api`。
契约字段与文案以 `docs/d-b-contract.md`（v1.6，2026-12-03 冻结）为准；这里只讲「怎么接」。

---

## B：界面改三个地方

### 0. 组装：把用户选的模型交给 D

D 的内置档位没有默认模型，必须把设置页里的模型名传进去：

```python
import os
from mathagent.services.api import ExplainService, KeyringStore, build_client

store = KeyringStore()
service = ExplainService(
    build_client("openai", model_from_settings, os.environ, store)
)
```

- 第一个参数选 `"openai"`（OpenAI 兼容，也认 `"openai-compatible"`）或 `"anthropic"`（也认 `"anthropic-compatible"`）；写错会当场报 `invalid_request`。
- 第三个参数不传就读当前进程的环境变量，缺的再用本机 `.env` 补（和 D 内部顺序一致）；`store` 要和保存密钥用的是同一个，否则读不到刚存进去的 Key。
- 用户换了模型或接口类型，重新组一次 `service`。

### 1. 设置页：保存密钥 + 刷新状态

```python
from mathagent.services.api import ExplainService, KeyringStore

store = KeyringStore()
store.set("openai-compatible", key_from_input)     # 只写系统凭据管理器，不落盘

state, message = service.settings_state()          # ("ready", "可以回答。") 两态之一
```

文案直接显示 `message`；`not_configured` 时把「解释」按钮置灰，只有 `ready` 才可点。
（v1.6 起没有 `one_shot` 了：不能流式的模型也归到 `not_configured`，并给一句「请换一个模型」。）

### 2. 结果页：点按钮 → 开线程 → 收信号

```python
from PySide6.QtCore import QThread, Signal

class ExplainWorker(QThread):
    delta = Signal(str)          # 每段文字
    finished_with = Signal(object)  # ExplainOutcome

    def __init__(self, service, run):
        super().__init__()
        self._service, self._run, self._stopped = service, run, False

    def request_stop(self):
        self._stopped = True

    def run(self):
        outcome = self._service.explain(
            self._run,
            on_delta=self.delta.emit,
            should_stop=lambda: self._stopped,
        )
        self.finished_with.emit(outcome)

worker = ExplainWorker(service, run)
worker.delta.connect(text_area.insertPlainText)   # 槽在界面线程里执行
worker.finished_with.connect(on_finished)
worker.start()
```

**唯一要守住的一条**：`on_delta` 是在工作线程里被调用的，只能往里发信号，不能直接改控件。

### 3. 结束：把结果落回记录

```python
def on_finished(outcome):
    if outcome.status == "ok":
        ...
    elif outcome.status == "canceled":
        ...   # 已收到的半句仍在 outcome.text 里
    else:
        show(outcome.user_message)   # 六种错误的文案已经写好了，原样显示即可
```

`outcome.retry_after` 可选：限流且有秒数时显示「请 N 秒后再试」。

---

## A：每次计算留下这几个字段

```python
run = {
    "run_id": "run-4",                  # 必填，同一次计算问两次 AI = 一条记录两条解释
    "objective_text": "最大化利润",      # 必填
    "status": "optimal",                # 必填，见契约 §4 的六个词
    "variables": [{"name": "甲", "value": 2.0, "unit": "批"}],
    "constraints": [{"text": "机时 ≤ 4", "slack": 0.0}],
    "objective_value": 10.0,
    "objective_unit": "万元",
}
```

不用拼这个字典也行：直接给 E 的 `Problem`/`Solution`，让 D 折一次。

```python
from mathagent.services.api import run_from_solution
run = run_from_solution(problem, solution, run_id)
```

---

## C：一句话确认

单位记在 `Problem.variables[].unit`（D 按这个位置取名）；如果你们放在别处，改一行 `solution_view.py` 就行，
或者直接在 `run["units"]` 里给我「变量名 → 单位」的映射。

## E：不用改任何东西

D 不 import `mathagent/solvers/`、也不 import `mathagent/core/`，只按属性名读
`solve_status / values / objective / objective_unit` 与 `problem.variables[].id,unit`。
`SolveStatus` 的六个值 D 都认识并给了中文说法。

---

## 验收清单（接完逐条勾）

- [ ] 没填地址或密钥时，「解释」按钮置灰，提示文案是契约里那两句
- [ ] 保存密钥后重新取状态，变成「可以回答」
- [ ] 点「解释」后文字**逐段**出现，而不是整段一次性蹦出来
- [ ] 点「停止」后 1 秒内停下，已收到的半句仍在
- [ ] 六种错误各显示契约里的那句话（可以用错误的地址/密钥各试一次）
- [ ] 同一个 `run_id` 连问两次，记录里是两条
- [ ] 关窗口时线程能退出，后台不残留进程

---

## 参考实现

`tools/reference_ui.py`：单文件 PySide6，把上面三段完整跑通的版本（含线程、停止、错误显示）。
真机运行截图见 `docs/reference-ui.png`。想自己跑：

```bash
MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE=https://api.deepseek.com \
MATHAGENT_LLM_MODEL_OPENAI_COMPATIBLE=deepseek-flash \
python tools/reference_ui.py --auto
```

密钥可以先用环境变量 `MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE` 顶上，界面上「保存密钥」会写进系统凭据管理器。
