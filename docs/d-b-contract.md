# D ↔ B 接口契约 v1.6（2026-12-03 冻结）

D 是「解释层」，B 是「界面与图表」。这份文档只写两边交界处，谁也别越界。
冻结之后，任何一侧改字段都要先改这份文档、改版本号，再改代码。

**从哪 import**：只认 `mathagent.services.api`（`ExplainService`、`build_client`、`ExplainOutcome`、
`run_from_solution`、`KeyringStore`）；内部模块名会变，这个名字不会。
照着抄的接线步骤见 `docs/integration.md`，可运行的样子见 `tools/reference_ui.py`。

v1.1 相对 v1 只有三处：`status` 认 E 的六个值、`objective_text` 与数字 `objective` 分开、
`outcome.retry_after` 可显示限流倒计时。字段没删，只加。别再按§4 的四种状态写死分支。


## 1 边界

| 谁 | 负责 |
| --- | --- |
| D | 请求组装、协议适配、流式分片、错误归一、用量统计、记录生成 |
| B | 设置页（填地址/Key/模型）、结果面板上的「解释」按钮、逐字显示、错误提示样式 |

D 不碰 Qt；B 不碰 httpx。两边只通过下面三个入口和两个数据结构打交道。

## 2 设置页两态

B 调 `ExplainService.settings_state()`，返回 `(status, hint)`：

| status | 界面表现 | hint（原样显示） |
| --- | --- | --- |
| `not_configured` | 「解释」按钮置灰 | 还没有填写服务地址，请在设置里填写。 |
| `not_configured`（有地址没密钥） | 同上 | 还没有配置密钥，请在设置里填写。 |
| `not_configured`（有地址有密钥、没填模型） | 同上 | 还没有选择模型，请在设置里填写。 |
| `not_configured`（实测不支持流式） | 同上 | 这个模型不支持流式回答，没法用它解释结果，请换一个模型。 |
| `not_configured`（没实测过能不能流式） | 同上 | 还没有验证过这个模型能不能流式回答，请换一个已经验证过的模型。 |
| `ready` | 可点，流式出字 | 可以回答。 |

判定顺序是「地址 → 密钥 → 模型 → 能不能流式」：少任何一样、或者这个模型不能流式，都返回
`not_configured` 并给对应那句话，不会出现在「可以回答」显示后一点就报错的情况。

**v1.6 删掉了原来的 `one_shot`**：D 只有流式一条通道（`complete()` 就是循环读
`stream()`），「回答会一次性出现」从未真正实现过。B 侧如果还写着 `one_shot` 分支，
删掉即可——现在这类模型一律是「未配置」，界面上表现为按钮置灰加一句话。

状态在设置保存后重新取一次即可，不必轮询。

## 3 调用形状

```python
outcome = service.explain(run, on_delta=emit, should_stop=stopped)
```

- `run`：`RunView`（见 §4），由 A/E 提供，D 只读。
- `on_delta(text: str)`：每来一段文字调一次。**它在工作线程里被调用**，B 必须用
  `Signal(str)` 转回界面线程，不能直接改控件。
- `should_stop() -> bool`：B 在用户点「停止」时返回 True。D 每 100ms 查一次，
  1 秒内返回 `canceled`，已收到的半句仍会写进记录。
- 返回 `ExplainOutcome`：`status`、`text`、`user_message`、`code`、`usage`、`record`、
  `retry_after`（服务说了「X 秒后再试」时才有，见 §5）。

## 4 RunView：B 交给 D 的东西

```python
RunView = {
  "run_id": "run-4",              # 必填，A 生成
  "objective_text": "最大化利润",   # 必填（早期叫 objective，也认）
  "status": "optimal",            # 必填，见下面的六个词
  "variables": [                  # 推荐；可为空列表
      {"name": "甲", "value": 2.0, "unit": "批"},
  ],
  "constraints": [                # 可选
      {"text": "机时 ≤ 4", "slack": 0.0},
  ],
  "objective_value": 10.0,        # 可选
  "objective_unit": "万元",        # 可选
}
```

**也认 E 的 `Solution` 原样**：`values` 是「变量名 → 数值」字典时按字典展开；同名映射
`units` 提供单位；数字型的 `objective` 当作目标值。单位缺失就不显示单位，不报错。
注意 `objective` 这个名字在两种数据里含义不同（契约里是目标那句话，`Solution` 里是目标值），
新代码请用 `objective_text` 表示那句话。

**不想自己拼 dict**：`mathagent.services.solution_view.run_from_solution(problem, solution, run_id)`
把 E 的 `Problem`/`Solution` 原样折成上面这条记录（不 import E 的代码，按属性名读）；
`problem` 里没有目标那句话，函数会按 `direction` 生成「让目标尽量大/小」。

`status` 取 E 的 `SolveStatus` 六个值：
`optimal` / `infeasible` / `unbounded` / `limit_reached` / `numerical_failure` / `invalid_input`。
前四个是早期契约里的说法，另外三个依次显示为「在时间上限内没解完」「数值上算不下去」「题目数据有问题」。

缺 `run_id`/`objective_text`（或 `objective`）/`status` 时 D 不抛异常，返回 `error` + `invalid_request`，
`user_message` 是「这条结果的数据不完整，无法解释」。B 照常显示这句即可。

## 5 错误：B 只需要认识六种

| code | 界面提示（原样显示） |
| --- | --- |
| `auth` | 密钥不对或已经失效。请到设置里重新填一次。 |
| `rate_limit` | 服务有点忙，请求被限流了。等几秒再点一次。 |
| `context_length` | 要解释的内容太长，超过了模型一次能读的上限。请少选几行，或换一个上下文更大的模型。 |
| `network` | 连不上服务。请检查网络，以及设置里的服务地址是否写对（一般形如 https://api.xxx.com，不要带后面的路径）。 |
| `invalid_request` | 这个服务不接受当前的请求，多半是模型名写错或接口类型选错。请检查设置里的「模型」和「接口类型」。 |
| `canceled` | （不提示，只把已收到的文字留下并标注「已停止」） |
| 其它 | 服务端出错了，不是你的操作问题。过一会儿再试一次；反复失败就换个模型。 |

`status` 只有三种：`ok` / `error` / `canceled`。

- 用户点「停止」→ `canceled`，已收到的半句留在 `text` 里。
- 回答说到一半连接断了（没收到结束标记）→ `error` + `network`，`text` 里是被截断的半句，
  `user_message` 以「回答还没说完就断了」开头。**这种情况以前会被误报成 `ok`**，v1.5 起修掉。

`invalid_request` 下面有两种情况，用 `user_message` 的开头区分（角色包只给九类码，能力拒绝并进了这一类）：
以「当前模型不支持」或「还不能确认这个模型支持」开头的 = **能力不够**（看图、工具调用、JSON 输出），提示换模型或关掉该功能；
其余 = **模型名或接口类型写错**，提示检查设置。B 按 code 分支时照这条判断即可，不用再拆新码。

**能力按模型分档**（v1.4）：同一家接口下面，不同模型支持的东西不一样，所以 D 只看用户在设置里填的「模型」名。命中我们实测过的模型（目前是 `deepseek-flash`、`deepseek-chat`）就按实测结论放宽；没命中就一律保守——看图、工具调用、JSON 输出先当不支持。想给用户一句说明，可以调用 `model_note(profile, model)`，它返回「这个模型我们测过了」或「还没实测过：工具、JSON 这类功能会先按不支持处理」，放在模型输入框下面即可。

**B 不用自己再加超时**：D 内部连接超时 10 秒（`00-base` 定的是 10 秒），域名写错会立刻返回 `network`（实测 0.34 秒，不重试）；端口写错最多约 10.6 秒就返回（连接阶段失败不再重试，免得再干等三次）。界面只要按上表原样显示即可。

**限流时可以显示倒计时**：`outcome.retry_after` 是服务自己给的「几秒后再试」（没有就给 `None`）。想显示就写成「请 7 秒后再试」，不想显示就忽略——文案表不用改。

**一条流最多 600 秒**（`MATHAGENT_LLM_TOTAL_TIMEOUT_S` 可调）：慢慢吐字、总也说不完的服务会被按 `network` 停下，已经出现的文字保留。这时 `user_message` 是「这次回答太久还没结束，已经先停下了。可以再点一次，或者换一个更快的模型。」——即 `network` 下有两种文案，以「这次回答太久」开头的就是超时收尾，界面上照原样显示即可。

## 6 密钥：B 只能这样碰

```python
store = KeyringStore()          # 系统凭据管理器
store.set("openai-compatible", key)
store.get("openai-compatible")  # 无则 None
store.delete("openai-compatible")
```

- 输入框显示时用 `mask_key(key)`（只留后四位）；参考界面在状态行也回显"已保存，结尾 abcd"。
- 禁止把 Key 写进日志、异常信息、项目文件。D 的日志里已经做了脱敏，B 也别破坏。
- 用户没填 Key 时按「进程环境 → 用户级 `.env` → 系统凭据管理器」兜底，这是 D 的事，B 不用管。
  用户级 `.env` 的位置依次是：`MATHAGENT_ENV_FILE` 指定的文件 → `%APPDATA%\mathagent\.env` → 当前工作目录 `.env`，找到第一个能读的就停。

## 7 线程与取消

- 禁止在 GUI 线程里调 `explain()`，用 `QThread` 包一层。
- 取消：置标志位，等线程结束；不要 `terminate()`。
- 一次结果允许发起多次解释，每次都是独立记录；同一个 `run_id` 下会有多条。

## 8 B 侧自测清单（做完这六条就算接通）

1. 没填地址时按钮是灰的，提示文案与 §2 一致。
2. 填好能用 https 地址后，按钮可点，文字逐段出现。
3. 故意填错 Key，出现「密钥不对或已经失效…」，且日志里看不到完整 Key。
4. 点「停止」后 1 秒内停下，已出现的那半句不消失。
5. 关掉网络，出现「连不上模型服务…」而不是卡死。
6. 同一结果连点两次，得到两条独立记录，都能在项目里找到。

## 9 冻结方式

两边过一遍，改完这份文档后把日期写进标题（v1 → v1.1），再各写一条契约测试：
B 侧一条（两态文案），D 侧一条（`settings_state()` 返回值）。之后谁改字段谁先改文档。

## 10 v1.6 相对 v1.5 的变化

行为上只有一处：**设置页从「三态」收回「两态」，删掉 `one_shot`**。

- 原因是它名不副实：D 只有流式这一条路，`complete()` 内部也是循环读 `stream()`，
  「回答会一次性出现」从来没有对应的发送路径，任何模型都走不到那个分支。
- 现在不能流式的模型返回 `not_configured`，两种文案见 §2——「不支持」和「还没验证过」
  分开说，后者对应我们没实测过的模型名（默认保守）。
- B 侧要做的：删掉 `one_shot` 分支，只按 `ready` / 其余 判断按钮能不能点。

同一版还补了一个纯增量的构造入口 `build_client(protocol, model, env=None, store=None)`：
内置档位的 `default_model` 是空的，B 用它把设置页里的模型带进来；老代码不用改，
只是多了一个更省事的写法（见 `docs/integration.md` §0）。

**留作 backlog**：如果以后真接上一个只支持整包返回的服务，再按「加字段、升版本」的方式补
`one_shot`——那时它得有一条真通道、契约测试和至少一个能验证的端点，三条缺一不可。

## 11 v1.5 相对 v1.4 的变化

四处，都是 12-03 自查发现的实际问题（B 侧代码基本不用改，但行为会变）：

1. **断流不再算答完**：回答说到一半连接断了（没有结束标记）→ `status="error"` + `network`，`text` 保留半句。以前这种情况会报 `ok`，用户看到的是半句话当完整答案。
2. **状态词按契约收紧**：取消固定是 `canceled`（以前代码里写成 `cancelled`），不再有第四种 `interrupted`——收到半句后出错也算 `error`。
3. **设置页三态把「模型」也算进配置**：有地址有密钥但没填模型时返回 `not_configured`，提示「还没有选择模型」，不会再显示「可以回答」然后一点就报错。
4. **地址可以整段粘**：用户把 `.../v1/chat/completions` 或 `.../v1/messages` 整段粘进设置页，D 不再重复拼后缀（以前会变成 `.../chat/completions/chat/completions`，被当成路径写错）。

另外两处内部修正不影响 B：`.env` 认 `export KEY=...` 与行尾注释；模型名按词边界匹配（`deepseek-flashlite` 不再被当成实测过的 `deepseek-flash`）。

## 12 v1.4 相对 v1.3 的变化

只有一处：**能力矩阵从「按接口」改成「按模型」**。以前只要选了 OpenAI 兼容，就默认工具调用、JSON 输出可用；现在只看用户填的模型名——命中实测过的模型才放宽，否则一律保守。B 侧代码不用改，只是「不能确认」的提示会比以前多出现一些，遇到就显示 `model_note(...)` 那句话。

## 13 v1.3 相对 v1.2 的变化

只有四处，都是"按仓库规则收口"，B 侧代码不用动：

1. 连接超时按 `00-base` 回到 **10 秒**（原来 5 秒）；连接超时**不再重试**，端口写错最坏 10 秒就报 `network`。
2. 错误码严格只用 `12-role-ai.md §5` 的九类：能力矩阵拒绝改报 `invalid_request`（D 侧仍抛 `UnsupportedCapability` 这个异常类型，文案不变）。
3. 密钥兜底顺序补上 **用户级 `.env`**：进程环境变量 → `.env` → 系统凭据管理器。
4. 参考界面在 `ready` 时回显"已保存，结尾 abcd"。


