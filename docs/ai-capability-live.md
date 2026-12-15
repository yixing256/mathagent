# D 的真实能力矩阵（实测记录）

本文件记录「对着真服务测出来的」能力结论，是 `mathagent/ai/profiles.py` 里矩阵的依据。
断言「支持」的维度必须有真机用例；没测过的一律写「未测」，不允许凭文档猜。

## 2026-12-15 · 分析助手与本机工具检测

| 工作台档案 | 未检测时的工具权限 | 检测通过并保存后 | 本轮验证 |
|---|---|---|---|
| DeepSeek、通义千问、自建 OpenAI 兼容档案 | 未测，仅普通问答 | 按所选地址、协议、供应商和模型 ID 启用 | 离线工具调用与结果回传 |
| DeepSeek、通义千问、自建 Anthropic 兼容档案 | 未测，仅普通问答 | 同上 | 离线工具调用与结果回传 |
| 旧版兼容档案 | 沿用已有实测矩阵 | 未验证模型也可单独检测 | 离线回放 |

在「模型管理」选择模型后点「检测工具调用」。会向当前服务发送两次简短请求，可能产生用量。
第一次要求调用测试工具，第二次检查服务能否按调用编号取回并复述临时的六位数字。
检测不读取工程、样本或对话。点击「保存并启用」后，本机只记录通过检测的配置指纹。
检测失败或取消不会新增授权。「测试连接」只检查普通文本回复。
本轮没有向真实供应商发送请求，厂商的默认能力声明保持不变。

分析助手在每次对话中只发送最近的用户提问和助手回答。只有当模型主动调用工具时，
才按需返回当前模型的草稿、运行输入、求解选项和结果。长结果可分页读取，历史预览只开放读取工具。
试算在本机副本完成，最多 16 次求解，候选需用户确认才能应用。参数编辑、模型切换或数据版本变化会使候选过期。
本机试算对比、写入提示和错误消息不会随下次提问发送。两个助手的会话按工程和数学模型分别保存在本机，
不写入工程文件。可在「历史」搜索、继续、改名、单独导出 TXT 或删除会话。

## 2026-12-14 · 一句话建模与过程展示

| 工作台档案 | 主动请求思考 | 收到思考片段 | 本次证据 |
|---|---|---|---|
| deepseek 的 deepseek-flash 精确匹配，OpenAI 协议 | 支持，建模侧栏和结果解读自动启用 | reasoning_content | 开关沿用下文的历史实测，新增 SSE 回放 |
| 其它 OpenAI 工作台预设、自建档案 | 未测，不发开关 | 有 reasoning_content 时显示 | SSE 回放 |
| Anthropic 工作台预设、自建档案 | 未测，不发开关 | 有 thinking_delta 时显示，忽略签名和加密内容 | SSE 回放 |
| 旧版兼容档案 | 沿用已有模型矩阵 | 按所选协议接收 | 双协议回放 |

接收和主动开启分开判断。仅展示供应商返回的可见文字，缺少时只列实际工作步骤。过程区可折叠，仅保留本次，最多显示 16000 字。思考与正文分流，脱敏后显示思考，思考不进入模型、后续请求、运行记录或结果解读存档。显式环境变量 never、on 仍优先。下文的默认关闭策略适用于未请求思考的旧版调用。开启会增加延迟和输出用量。

字段依据见 [DeepSeek 流式示例](https://api-docs.deepseek.com/guides/thinking_mode/) 和 [Anthropic 流式事件](https://platform.claude.com/docs/en/build-with-claude/streaming)。回放只验证客户端行为，具体服务是否返回这些字段须独立联调。

### 本地建模工具

在「模型搭建 → AI 助手」输入“我要建一个电机的 PID”，选择「生成并运行」。本地技能生成可编辑文档并交由原有求解器仿真。输入“改成 1200 转，Kp=0.02”继续调整。参数表留空使用示例值，填写后应用并重跑。新对话清除续改状态，手动编辑文档后停用原参数表，避免覆盖改动。勾选附带模型会将文档发送给所选服务。

| MCP 工具 | 默认试算 | 适用假设 |
|---|---|---|
| motor_pid | 1500 rpm，12 V，采样 1 ms | 空载直流电机，电流与角速度两个状态，单向供电 |
| thermal_pid | 60 °C，室温 20 °C | 一阶热过程，加热功率 0 至 100% |
| tank_pid | 液位 1.2 m | 初始空箱，线性排水 |
| fit_samples | 直线或二次多项式拟合 | 未提供数据时用标明来源的合成样本 |

参数表分为「目标与控制」和「对象参数」。电机可填 24 V、5 mH、1 ms 等带单位数值，程序会换算成文档单位。输入超过对象稳态范围的目标时仍保留仿真，同时提示模型约束。修改数值后用「应用并运行」或 Ctrl+Enter 复算。

输入“做一个二次拟合”可以先得到示例。点击「粘贴拟合数据」，粘贴 Excel 的两列，第一列作为 x、第二列作为 y。支持逗号、制表符或空白分隔，每行一组，最多 10000 行。也可以在对话里首行写“直线拟合”，后面逐行给数据。粘贴面板单独在本机校验，错误提示会指出行号。勾选附带模型后再从对话框请求修改时，文档中的样本也将随请求发送。

参数、单位、方程和来源见生成的源码。所有默认值仅供试算。参数表可修改电机常数、PID 增益、采样周期和仿真时长。无可用网络时仍可使用这些本机指令。其它描述交给配置的模型，请求单个 JSON 动作，允许选择已注册工具、提出带试算假设的 TOML 草案或追问一项条件。工具不依赖供应商的原生函数调用能力，不执行模型提供的程序。

应用内使用独立会话。源码环境可用 `python -m mathagent.services.model_mcp` 启动同一组标准输入输出工具。采用 [MCP 2025-06-18 初始化流程](https://modelcontextprotocol.io/specification/2025-06-18/basic/lifecycle) 和 [工具接口](https://modelcontextprotocol.io/specification/2025-06-18/server/tools)，只返回文档，不读工程、文件或密钥。

## 2026-12-13 · 工作台档案与离线协议契约

| 档案 | 协议 | 模型候选 | system_field | max_tokens | stop | stream | cancel | tools | json_mode | vision | thinking | usage |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| deepseek | OpenAI | deepseek-flash / deepseek-v4-pro | 消息 | 支持 | stop | SSE | 客户端 | 未测 | 未测 | 未测 | 支持 / 未测 | 未测 |
| qwen | OpenAI | qwen-plus / qwen-flash / qwen3.7-plus / qwen4-max | 消息 | 支持 | stop | SSE | 客户端 | 未测 | 未测 | 未测 | 未测 | 未测 |
| deepseek-anthropic | Anthropic | deepseek-flash / deepseek-v4-pro | 独立 | 支持 | stop_sequences | SSE | 客户端 | 未测 | 不支持 | 未测 | 未测 | 未测 |
| qwen-anthropic | Anthropic | qwen-plus / qwen-flash / qwen3.7-plus / qwen4-max | 独立 | 支持 | stop_sequences | SSE | 客户端 | 未测 | 不支持 | 未测 | 未测 | 未测 |
| 自建供应商 | OpenAI | 用户填写 | 消息 | 支持 | stop | SSE | 客户端 | 未测 | 未测 | 未测 | 未测 | 未测 |
| 自建供应商 | Anthropic | 用户填写 | 独立 | 支持 | stop_sequences | SSE | 客户端 | 未测 | 不支持 | 未测 | 未测 | 未测 |

上表列出协议默认值，新增候选模型均待真实服务联调。工作台向用户指定的 HTTPS 地址发出文本请求，使用提示词约定 JSON 外层和 TOML 模型文档，依次校验两层结构和公式。新建的供应商各有独立 ID，密钥按 ID、协议与服务地址隔离，环境变量优先。已保存的旧版兼容档案继续使用原有 ID 和能力矩阵。

顶栏按模型 ID 和供应商切换，模型搭建、动态仿真、线性表格和结果解读使用同一选择。首次选择未配置的模型会打开内嵌管理页并填入所选模型。协议在管理页内设置。离线回放覆盖选取 `qwen-flash`、发出请求、补充缺失条件以及本机求解。切换模型清除待补充问题，附带当前文档需要用户勾选。

内置供应商按协议预填服务地址与模型，用户可编辑或恢复预设。通义千问使用中国内地北京地域的公共入口，有业务空间专属网关时可直接替换。开发版从 `%LOCALAPPDATA%\MathAgent\official\provider-presets.json` 读取公开地址表，键名为表中的四个内置档案名。打包时校验文件摘要，随 EXE 分发公开地址表。地址表缺失时可手填。用户点击「测试连接」或启用后主动发起建模和解读，才会向所选服务发送请求。

## 2026-12-01 · deepseek-flash（OpenAI 兼容协议）

地址 `https://api.deepseek.com`，模型 `deepseek-flash`，用 `tools/run_live.py` 与
`tools/probe_capabilities.py` 各跑一轮，全程只发几十个 token 的小请求。

| 维度 | 结论 | 依据 |
| --- | --- | --- |
| `stream` | 支持 | 流式返回 200，接受 `stream_options`，逐段出字 |
| `usage` | 支持 | 流尾收到 `usage`：input 86 / output 298 / total 384 |
| `max_tokens` | 支持 | 给 5 时 `finish_reason=length`，正文被截断 |
| `stop` | 支持 | `stop: ["3"]` 在「3」前截断 |
| `tools` | 支持 | 带一个 function 工具，返回 1 个 `tool_call` |
| `json_mode` | 支持 | `response_format={"type":"json_object"}` 返回 `{"ok": true}` |
| `system_field` | 支持 | 作为首条 `role=system` 消息下发 |
| `cancel` | 支持（本地） | 断开连接即停止；协议侧无特殊要求 |
| `vision` | 支持 | 96×48 三色块 PNG 走 `image_url` data URL，答「红色、绿色、蓝色」，5 tokens |
| `thinking` | 支持（私有字段） | 接受 `thinking: {"type": "disabled"/"enabled"}`。该结论适用于实测模型。 |

首字延迟 1687 ms，整段 2141 ms（86 输入 / 384 总计 token）。中文回答正常。

## 这个模型有一个坑：思考也算长度

`deepseek-flash` 属于**推理模型**：回答正文之前会先产出 `reasoning_content`，
`usage.completion_tokens_details.reasoning_tokens` 单独计数（实测 18 tokens）。
`max_tokens` 是「思考 + 正文」的总预算，给小了就会出现**一个字正文都没有、token 已经用完**。

第一次测 JSON 模式就是 `max_tokens=32` → 正文为空；放宽到 80 立刻正常返回。
所以 `ExplainService` 遇到空正文时不再笼统说「没有返回内容」，而是：

- `finish_reason=length` → 提示「回答被长度上限截断，推理模型的思考也占额度，请调大上限」；
- 内容过滤 → 提示换问法；
- 其它 → 提示重试一次、连续两次换模型。

代码位置：`mathagent/services/explain_result.py` 的 `_empty_answer_hint`。

## 省 token：默认关掉思考（2026-12-01 起）

`LLMClient` 对矩阵中已声明支持开关的 OpenAI 兼容模型默认发送 `thinking: {"type": "disabled"}`。
实测同一问题：

| 跑法 | 输入 | 输出 | 首字节 | 总耗时 |
| --- | --- | --- | --- | --- |
| 思考开（改造前） | 86 | 374 | 1687 ms | 2141 ms |
| 关思考后（现在默认） | 61 | 79 | 922 ms | 1032 ms |

输出 token 降到约五分之一，延迟腰斩，回答内容仍然正确、更简洁。

开关用环境变量 `MATHAGENT_LLM_THINKING` 控制：

| 值 | 行为 |
| --- | --- |
| 不设 / `auto` | 对当前请求的模型查询能力矩阵。已验证支持时发送「关思考」，其他模型按协议默认请求。 |
| `never` | 从不带该字段（对不认识的第三方服务最保险） |
| `on` | 显式要求启用思考。能力未知或不支持时在本地报告原因。 |

服务返回无效请求时，客户端向调用方报告错误，本次发送结束。Anthropic 兼容协议使用自己的请求字段。

## 自然语言建模使用的能力

模型编辑器的 AI 侧栏使用文本生成模型文档或询问缺失条件。服务层先解析文档并校验字段，再交给本机求解器计算。勾选「附带当前文档」后，本次请求会包含编辑区的模型和数据。

旧版线性建模动作接口要求模型的 `tools` 已验证。OpenAI 兼容的 `deepseek-flash` 档案可提交线性建模动作、索取缺失参数或说明超出范围。工具能力未知的请求在发送前被拒绝。

## 复现方式

```powershell
# 一次性把地址与密钥放进进程环境（不要写进仓库）
$env:MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE = Read-Host 'HTTPS 服务地址'
$env:MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE = (Get-Credential -UserName 'API' -Message '请在密码栏输入密钥').GetNetworkCredential().Password
$env:MATHAGENT_LLM_MODEL_OPENAI_COMPATIBLE='deepseek-flash'

.\.venv\Scripts\python tools/run_live.py --protocol openai          # 端到端一次
.\.venv\Scripts\python tools/probe_capabilities.py --protocol openai # 逐项探测
```

换服务、换模型、换协议（`--protocol anthropic`）后重跑这两条，再改 `profiles.py`
与本文档。结论有变化时两边要一起改，别只改代码。

## 2026-12-03：能力矩阵改成两层

以前把「OpenAI 兼容」当成一个整体，实测 `deepseek-flash` 支持工具调用，就等于宣布所有 OpenAI 兼容服务都支持——这是错的：同一家接口下面的模型也不一样。

现在分两层：

1. **协议默认**（`OPENAI_PROTOCOL_DEFAULTS` / `ANTHROPIC_PROTOCOL_DEFAULTS`）：协议保证的写 `supported`，其余（`tools`、`json_mode`、`vision`、`thinking`、`usage`）一律 `unknown`；
2. **模型实测**（`MODEL_CAPABILITIES`）：只登记真打过、写了日期的模型，按前缀匹配、大小写不敏感，例如 `deepseek-flash`。

没命中实测表的模型，能力查询会回落到协议默认，也就是「先当不支持」。`model_note(profile, model)` 会给 B 一句能直接显示的中文说明。

代价：用户换了没测过的模型，工具图像 JSON 这些功能会被先拦下来，提示「还不能确认这个模型支持……」。这是有意的——静默降级比拦下来更难查。

## 本地合并验收

两个协议继续使用同一套客户端取消机制。Windows 上已用模拟静默流验证取消，用持续心跳验证总时限；Anthropic 的正常、断流、限流和过载路径另经本机回环回放。此轮没有新增厂商或模型能力声明。
