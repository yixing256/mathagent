# D 的真实能力矩阵（实测记录）

本文件记录「对着真服务测出来的」能力结论，是 `mathagent/ai/profiles.py` 里矩阵的依据。
断言「支持」的维度必须有真机用例；没测过的一律写「未测」，不允许凭文档猜。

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
| `thinking` | 支持（私有字段） | 接受 `thinking: {"type": "disabled"/"enabled"}`；不是标准 OpenAI 字段，别家不认会自动退回 |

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

`LLMClient` 默认发送 `thinking: {"type": "disabled"}`（仅 OpenAI 兼容协议）。
实测同一问题：

| 跑法 | 输入 | 输出 | 首字节 | 总耗时 |
| --- | --- | --- | --- | --- |
| 思考开（改造前） | 86 | 374 | 1687 ms | 2141 ms |
| 关思考后（现在默认） | 61 | 79 | 922 ms | 1032 ms |

输出 token 降到约五分之一，延迟腰斩，回答内容仍然正确、更简洁。

开关用环境变量 `MATHAGENT_LLM_THINKING` 控制：

| 值 | 行为 |
| --- | --- |
| 不设 / `auto` | 带上「关思考」字段；服务回 400 说参数不认识就自动去掉重发，之后一直不带 |
| `never` | 从不带该字段（对不认识的第三方服务最保险） |
| `on` | 显式要求思考（需要推理质量时用） |

如果某家服务连 400 都不回、直接忽略未知字段，也没关系：字段被忽略等价于「带没带都一样」。
Anthropic 兼容协议永远不追加这个字段。

## 复现方式

```powershell
# 一次性把地址与密钥放进进程环境（不要写进仓库）
$env:MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE='https://api.deepseek.com'
$env:MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE='sk-...'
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
