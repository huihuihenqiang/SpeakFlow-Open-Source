# API 核实记录

核实于 2026-12-07。检查了 OpenAI 官方 WebRTC、会话管理、sideband、委托、提示词、计价、模型及结构化输出文档，并检查了安装的 Python SDK 源码、生成类型和实际序列化请求。SDK 为 `openai[realtime]==3.65.0`，本地执行使用 Python 3.12.14、websockets 16.0。依赖 extra 名称 `realtime` 安装通用 WebSocket 库；代码入口为 `AsyncOpenAI.live`。[Python SDK 发行包](https://pypi.org/project/openai/3.65.0/) · [官方 Python Create session](https://developers.openai.com/api/reference/python/resources/live/methods/create)

## 模型和接入

- **实时交流**采用 `gpt-live-1.1`。浏览器在 HTTPS 或 localhost 上申请麦克风，建立 WebRTC 媒体轨与 `oai-events` 数据通道，通过登录后的同源服务提交 SDP offer。服务端 SDK 在 `POST /v1/live/sessions` 的 JSON 中提交 `session` 及 `transport={type:"webrtc",sdp:...}`。返回的 `session.id` 留给后端，浏览器取得 SDP answer 和应用会话编号，等待 `session.started`。HTTP 创建已启动会话。[GPT-Live 入门](https://developers.openai.com/api/docs/guides/live) · [WebRTC 连接序列](https://developers.openai.com/api/docs/guides/voice-webrtc?api=live)
- **服务端监管**通过 `client.live.sideband.connect(session_id=...).enter()` 连接 `wss://api.openai.com/v1/live/sessions/{id}/attach`。认证凭据只用于服务器请求。前端数据通道的 `allowed_client_events` 是空数组，`allowed_server_events` 逐类授权。服务端读取字幕、委托和用量，丢弃 sideband 镜像 PCM。每次重新附加有约 3 秒的重播窗口。[Sideband 协议](https://developers.openai.com/api/reference/resources/live/sideband-websocket) · [服务端控制](https://developers.openai.com/api/docs/guides/voice-server-controls?api=live)
- **课前及课后**默认使用 Responses API 的 `gpt-6-luna`。计划、复盘与有需要的语音控制意图识别使用结构化输出。课中普通追问由 Live 处理。普通文本模型的使用权限与 Live 的使用权限需在部署项目中分别验证。[GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna) · [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs)
- **音色与语速**在创建时以 `audio.output.voice` 传入官方音色 ID，例如 `halo`（英式）或 `meridian`（北美）。通过会话指令表达慢速、自然等待、语气和口音偏好。完整的十二种英语选项与试听范围见本页末的复核记录。[会话与音色](https://developers.openai.com/api/docs/guides/live-conversations#voice-options) · [Live 提示](https://developers.openai.com/api/docs/guides/live-prompting) · [官方试听](https://openai.com/index/introducing-gpt-live-1-in-the-api/)

## 事件约定

| 用途 | 已核实的 Live 协议 | 应用中的处理原则 |
| --- | --- | --- |
| 双路字幕 | `session.input_transcript.delta`、`session.output_transcript.delta` 含 `event_id`、`delta`、`start_ms`、`end_ms` | 保留空格和重复词，按事件编号去重，记录近似会话相对时间。程序管理问题和独白边界。 |
| 行为控制 | `session.instructions.append`、`session.thinking.append`、`session.commentary.append` 需要字符串 `content` 与 `delegation_id` | 阶段及聆听指令用空委托编号。关联任务结果携带相应编号。单次官方上限 500 tokens，适配器为短控制消息采用 500 UTF-8 字节的保守边界。 |
| 委托 | 显式选择 `delegation.type="client"` 后，`session.delegation.created` 提供 `delegation.id`、`target` 与 `offset_ms` | 从真实转录及当前阶段理解请求，校验应用动作和当前状态。应用持久化任务结果，再向 Live 发送简短说明。 |
| 显式打断 | 客户端控制播放，sideband 通过 `session.instructions.append` 改变后续行为 | 用户点击后立即屏蔽输出并继续收音。WebRTC 连续音轨缺少回答边界；要恢复可听输出，须在明确边界回收旧会话，建立新音轨。指令送达回执仅证明上下文注入。 |
| 用量与关闭 | `session.usage.updated` 跟踪累计 `usage.seconds`。可选 `active_seconds`、`paused_seconds` 提供细分。先监听，后发送 `session.close`，最终保存 `session.closed` 和 `reason` | 同一会话对账采用累计快照；所有关闭路径都保留终态监听。发生失联、超时等异常时，终态与费用保留待确认标记。 |

旧 Realtime 的 `client_secrets`、`response.cancel`、`conversation.item.truncate` 均不在应用的 GPT-Live 调用链中。未使用输出音频 fixture 来实现聆听，因 fixture 播放会丢弃期间的用户输入。WebRTC 不发送 `session.start`。字幕和控制注入的时间均不能证明某句话已从扬声器播放。[会话生命周期](https://developers.openai.com/api/docs/guides/live-conversations) · [客户端委托](https://developers.openai.com/api/docs/guides/live-delegation) · [迁移对照](https://developers.openai.com/api/docs/guides/live-migration)

## 计量与隐私

此日期的 GPT-Live-1.1 活跃费率为每分钟 0.05 美元，待机费率为每分钟 0.02 美元。应用采用默认即时启动 WebRTC，创建时预收的 15 秒抵扣同一会话的运行时长；同一次创建不能在最终快照上再加 15 秒。显式切换输出阶段需要新建会话时，会产生独立的启动计量。应用暂停会尝试关闭收费会话。文本费用单独核算。GPT-6 Luna 当天标准短上下文价为每百万 token 输入 0.10、缓存输入 0.01、输出 0.50 美元。应用金额是本地估算，实际账户以项目计费记录为准。[Live 模型价格](https://developers.openai.com/api/docs/models/gpt-live-1.1) · [计费规则](https://developers.openai.com/api/docs/guides/voice-latency-cost?api=live) · [文本价格](https://developers.openai.com/api/docs/models/gpt-6-luna)

创建 Live 时显式设置 `store:false`，本应用没有配置服务商端的录音下载或会话分叉，也不归档 sideband 音频。OpenAI 项目的数据控制与组织的保留策略另行生效。[Live 数据控制](https://developers.openai.com/api/docs/guides/data-residency#v1livesessions)

## 可复核的验证

`python -m unittest discover -s tests -p test_provider.py -v` 将实际安装的 SDK 连接到仅监听本机的 HTTP 和 WebSocket 测试端点。测试检查真实序列化后的 URL、Bearer 认证、媒体协商参数、前端事件权限、恢复历史的角色、双工控制通道、字幕解析、关联委托、终态、用量，以及 401／403／429／503 的处理。测试输入和上游应答为本地测试夹具。

项目以隔离的 SDK 与浏览器回环检查 Live 会话创建、SDP 应答和关闭。实机回声与停止延迟、Wi-Fi／蜂窝切换，以及 OpenAI 最终账单仍需用户设备与官方账单核对。正式验收应使用自有项目密钥和 HTTPS 域名，在手机浏览器打开应用，按验收清单实际操作。

与语音体验相关的外部约束按官方说明核实。IELTS 三部分时长、评分维度直接参照考试机构；手机麦克风与安装依赖安全上下文和平台支持。Chrome 会限制自动播放并可能冻结后台页面。[IELTS 口语结构](https://ielts.org/take-a-test/test-types/ielts-academic-test/ielts-academic-format-speaking) · [评分维度](https://ielts.org/take-a-test/your-results/ielts-scoring-in-detail) · [PWA 安装](https://web.dev/learn/pwa/installation) · [页面生命周期](https://developer.chrome.com/docs/web-platform/page-lifecycle-api) · [麦克风权限](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia) · [自动播放](https://developer.chrome.com/blog/autoplay)

### 真机首场开场探针

1. 在服务器执行 `python scripts/check_models.py` 检查项目能否读取所选模型的元数据。通过后再进行一次实际计费练习。
2. 在手机浏览器 在 HTTPS 域名登录，选择雅思指导练习，记下练习名称。在首页点开始练习并允许麦克风，点球打开字幕。麦克风保持开启，在安静环境先不讲话。
3. 检查是否听见当前题目的第一句、开头是否完整、教练一侧是否出现对应文字。记录从点开始到首次可听输出的大致时间、设备型号、Chrome 版本及音频输出设备。如长时间无开场，记为该次开场未通过，再说 “Please ask me the first question” 检查用户发起的双向会话。不要将这次重试计为主动开场成功。
4. 在教练说话时自然说 “Wait, I’m still thinking”，然后长按麦克风接管话权。区分自然插话与点击后的停止。说出一个此前没出现过的短句，交还话权，检查恢复后回答针对新短句，旧回答尾部没有重播。
5. 点击暂停，检查服务端状态和用量，核对练习记录中用户与教练的片段。手机扬声器的真实输出必须由接听者确认。若无 `session.closed`，记录“关闭待确认”并等待服务端继续回收。

开场指令置于 `session.input` 的开发者消息中，另将当前题目写入会话指令。OpenAI 建议维持输入音轨，即便用户尚未开口。官方将开场行为描述为需要验证的模型行为。[主动开场规范](https://developers.openai.com/api/docs/guides/live-conversations#greet-before-the-caller-speaks)

## 题卡版 API 复核

- `audio.output.voice` 支持的英语音色已复核为 Vesper、Halo、Meridian、Gleam、Pearl、Quartz、Ripple、Willow、Stone、Beacon、Delta、Cinder。偏好可指定跟随所选音色的口音。官方发布页提供其中十种可下载的试听。[Live 音色表](https://developers.openai.com/api/docs/guides/live-conversations#voice-options) · [官方试听](https://openai.com/index/introducing-gpt-live-1-in-the-api/)
- 生成封面使用 Image API 和 GPT-Image-2.6 Flare，SDK 方法为 `client.images.generate`。截至核实日，文本输入每百万 token 5 美元，图像输出 30 美元。应用只发送简短文字并请求一张 1024 方形 WebP，分别处理明确失败和未确认用量。[模型与价格](https://developers.openai.com/api/docs/models/gpt-image-2.6-flare) · [图像生成](https://developers.openai.com/api/docs/guides/image-generation)
- 官方文档指向组织账单查看可用额度。公开项目 Key 接口未提供等价的信用余额读取功能。应用把用户校准的金额减去两次累计用量之差，并独立展示安全预算。[账户额度指南](https://developers.openai.com/api/docs/guides/chatgpt-api-credits)

上线后已在原数据卷使用服务器保存的项目凭据，对 Live、规划与图像三个模型各作了一次只读元数据查询，均返回成功。该检查没有发起推理或生成图像。


## 2026-12-08 学习素材与双人播客

在线实时通话沿用 gpt-live-1.1、服务器会话回收和 WebRTC。课前素材默认通过 Responses API 的 gpt-6-luna 生成，模型可用 PREPARATION_MODEL 配置。播客文稿可用 PODCAST_MODEL 覆盖，默认沿用 PLANNER_MODEL。新闻与科技获取出版方的最新文章、核实原始来源及发布日期；支持 Responses 的 web_search 回退。朗读使用 gpt-realtime-2.1-mini 的服务端 WebSocket，gpt-transcribe 独立核对其 WAV。模型、文档来源和计价见 [学习音频说明](docs/STUDY_AUDIO.md)。
