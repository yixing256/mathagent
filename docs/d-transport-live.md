# 传输层在真实 socket 上跑出来的四条路径

契约测试里的 transport 都是假的：快、离线、可复现，但 httpx 那一层从没被真跑过。
地址写错会报什么、要等多久、真实 401 长什么样，这些只有真连一次才知道。
`tools/probe_transport.py` 就是干这个的：**不读真实密钥、不打真实模型**。

跑法：

```bat
.venv\Scripts\python tools\probe_transport.py
```

## 2026-12-03 实测

| 场景 | 结果 code | 可重试 | 耗时 | 用户看到的话 |
| --- | --- | --- | --- | --- |
| 域名不存在（`no-such-host-xyz.invalid`） | `network` | 否 | **0.31 s** | 连不上服务。请检查网络，以及设置里的服务地址是否写对…… |
| 端口写错（`api.deepseek.com:9`） | `network` | 否 | **10.62 s** | 同上 |
| 真实 401（假密钥打 `api.deepseek.com`） | `auth` | 否 | **0.91 s** | 密钥不对或已经失效。请到设置里重新填一次。 |
| 本地 429 + `Retry-After: 1` | `ok` | — | **1.44 s** | 第 2 次请求成功，回答「甲可以再做 1 批。」 |

四条都对。**端口写错原来要等 25 秒**（10 秒连接超时 × 3 次尝试 + 两次退避），已按用户批准改成
「连接阶段失败一律不重试」，现在最多等 10.62 秒。真正的网络抖动落在读数据阶段，
那条路径仍然会重试。

## 真实模型（DeepSeek `deepseek-flash`，2026-12-03，新密钥）

`tools/probe_live_round.py` 打两轮：一轮正常流式，一轮故意用错密钥。

| 场景 | 结果 | 数字 |
| --- | --- | --- |
| 正常一次（含 5 个字段的结果） | `ok` | 首字节 **250 ms**、总耗时 **969 ms**、用量 in 89 / out 76 |
| 错误密钥 | `auth` | **203 ms**，文案「密钥不对或已经失效。请到设置里重新填一次。」 |

顺带修了一处工具与契约不一致：`tools/run_live.py` 里那个手写 `Run` 对象只有 `summary_line()`，
而契约要求 `run_id` + `status` + 目标描述三个字段，于是被自己判成「数据不完整」。
现在改成字典形状（`{"run_id", "status", "objective_text", "explanations"}`），跑通了。

还有一处小瑕疵一并修掉：目标描述以「。」结尾时，摘要在拼「…目标是让利润尽量大。，求得最优解」，
多了一个逗号。`_clean_goal()` 现在会去掉尾部标点。


## 为什么会等 25 秒

`api.deepseek.com:9` 这种「主机通、端口不通」的情形，httpx 抛的是 `ConnectError`，
按契约它属于 `network`、可重试，于是「10 秒超时 → 退避 2 秒 → 再来 10 秒 → 退避 4 秒 → 第三次」。
用户只是把端口多打了一位，却要盯着转圈 25 秒才看到提示。

## 改法（2026-12-03 已落地）

`transport._is_connect_failure()`：`ConnectError` / `ConnectTimeout` 一律 `retry=False`。
- 好处：写错地址最多等 10 秒，提示来得干脆；
- 代价：真正的网络抖动在**建立连接**阶段不再重试（读数据阶段的抖动仍按原规则重试）；
- 与规则的关系：`00-base` 要求「仅 429/网络/5xx 可重试，≤2 次」，这是**少重试**，不越界。
- 新增测试：`test_connect_failure_is_not_retried`。


## Anthropic 兼容协议：本机回放（2026-12-03）

OpenAI 侧有真实服务可打，Anthropic 侧一直没验证过——`parse_stream` 只吃过手工拼的行列表。`tools/anthropic_replay.py` 起一个本机 HTTP 服务，按 Anthropic 线上格式逐块吐 SSE，客户端走**真的 httpx 与真的 socket**连上去，四个剧本：

```bat
.venv\Scripts\python tools\anthropic_replay.py
```

| 剧本 | 期望 | 实测 |
| --- | --- | --- |
| 正常流 | 拼出整句、DONE 恰好一次且在末尾 | 「甲 2 批、乙 2 批，目标值 10 万元。」，DONE=1 ✓ |
| 中途断流 | 不抛错、保留已收到的半句 | 留下「甲可以再做」✓ |
| 429 + `Retry-After: 1` | 归 `rate_limit`、透传 1.0 秒、重试两次 | code=rate_limit，retry_after=1.0，等 2 次 ✓ |
| 流中途 `overloaded_error` | 归 `unknown` 且可重试 | code=unknown，retryable=True ✓ |

两点结论：

1. **用量分两段到**：`message_start` 只带 `input_tokens`，`message_delta` 只带 `output_tokens`。`Usage.merged` 会合并，记录里两项都在；如果哪天有人把合并逻辑删了，这条回放会立刻发现。
2. **`event:` 前缀与空行**是解析的关键：本机回放写的是标准 `event: x\ndata: {...}\n\n`，CRLF 与多余空行由 `_iter_events` 归一，不需要服务端配合。

这一步把「Anthropic 协议未验证」从「没跑过」降级为「字节级验证过」。仍然缺的是**真实服务商的怪癖**（例如某些网关在流中间夹心跳、或把 `message_delta` 拆成多次），那部分只能等有可用端点时再补。
