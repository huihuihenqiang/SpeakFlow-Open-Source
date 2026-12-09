# 新加坡中继与实时语音延迟

核对日期为 2026-12-09。**本版保留手机与 GPT-Live 协商 WebRTC 的现有方案。** 新加坡的应用后端可以改善页面请求、建连和服务端控制的耗时。要改变通话中的音频路线，还需要一个实际转发媒体的节点。目前缺少用户手机到 GPT-Live 媒体端点的直连与新加坡中继对照数据，无法给出节省的毫秒数。

## 一次练习的数据路径

| 路径 | 本版传输的内容 | 服务端地域能影响的环节 |
| --- | --- | --- |
| 手机 → SpeakFlow 后端 → OpenAI | 手机取得麦克风，收集 ICE 候选地址，将 SDP offer POST 到同源 `/api/live`。后端用项目密钥创建会话，连接 sideband、绑定租约后将 SDP answer 返回手机。 | 请求往返、会话创建、监管连接和首次可用时间。麦克风授权发生在请求之前。 |
| 手机 ↔ OpenAI 协商出的 WebRTC 对端 | 麦克风和教练声音使用媒体轨，字幕与 `session.started` 等事件使用 `oai-events` 数据通道。Android 系统录音恢复路径同样将一条麦克风轨交给此连接。 | 媒体经 ICE 选中的候选对传输。应用当前调用 `new RTCPeerConnection()`，没有配置自建的新加坡 TURN。迁移网站本身不会让这条音轨经过新网站主机。 |
| 手机 ↔ SpeakFlow 后端 ↔ 同一场 Live 的 sideband | 手机发送心跳与操作，服务端接收转录、委托及用量，执行预算监管和关闭。官方 sideband 也会反映输入输出音频，本应用在适配器中丢弃这些副本。 | 服务端动作和关闭确认可能受益。显式接管话权时，手机先在本地切断正在播放的音轨。 |

代码对应 `web/rtc.mjs` 的 `LivePeer.connect` 与 `gatherCandidates`、`server/live.py` 的 `_create` 和 `_attach`、`server/live_provider.py` 的 `create`、`Sideband` 和 `attach`。目前服务端使用全球 API 主机名；媒体端点以各次 SDP / ICE 的实际协商结果为准。[OpenAI WebRTC 接入](https://developers.openai.com/api/docs/guides/voice-webrtc?api=live) · [OpenAI sideband 与音频副本](https://developers.openai.com/api/docs/guides/voice-server-controls?api=live)

## 可选部署方式

| 方案 | 适用条件和代价 | 发布建议 |
| --- | --- | --- |
| 新加坡部署现有后端 | 仓库的 `render.yaml` 已指定 Singapore。该配置描述创建服务的位置，已运行实例的地区应在实际主机控制台核对。手机到后端、后端到 OpenAI 两段都影响启动。 | 可用于运行网站与监管服务，先从实测中区分启动慢和通话慢。 |
| 在新加坡 VM 上增加独立 TURN | 手机上的 ICE 客户端把加密的 WebRTC 数据包送至 TURN，再转至协商出的媒体对端。DTLS/SRTP 仍在手机和媒体对端间终结。直接线路遇到 NAT、丢包或绕行时有机会改善；直接线路本来稳定时，额外跳数、排队和流量费用可能使结果变差。 | 仅作为待验证的可选线路。测试时可强制 relay 以确定流量确实经过该节点；日常保持默认直连能力。 |
| 应用服务器终结两段音频传输 | 需实现手机到后端的实时音频协议，再由后端维护 GPT-Live 主连接。使用官方主 WebSocket 是一种选择；服务端需要处理收发音频、流控、缓冲、旧输出丢弃、断线与结束确认，还会接触明文音频。 | 当前版本不引入这套网关。普通 HTTPS 反向代理与现有 sideband 都无法直接代替这项实现。 |

Render 公共 Web Service 每个服务对外转发一个 HTTP 端口，支持 WebSocket。UDP TURN 监听和中继端口范围需要独立的公网网络能力。在支持公网 UDP 的新加坡 VM 上，可以保留原 HTTPS 应用，并单独部署 TURN。需核实公网 IP、云防火墙、系统防火墙、NAT 映射、媒体双向通达及流量价格。Compose 中 Caddy 的 `443/udp` 用于其 HTTPS 服务，不能通过修改页面 URL 变成 TURN。[Render Web Services](https://render.com/docs/web-services#port-binding) · [Render 地区](https://render.com/docs/regions) · [TURN 标准](https://www.rfc-editor.org/rfc/rfc8656.html) · [OpenAI 主 WebSocket](https://developers.openai.com/api/docs/guides/voice-websockets?api=live)

自建 TURN 属于浏览器的标准 ICE 配置，需用真实 GPT-Live 会话验证中继候选能否配对。官方示例与本地回环没有验证该供应商、机房或运营商组合。若进行 TURN 试验，后台需要向已登录、已获准练习的用户签发有限期的 TURN 凭据，前端在创建 peer connection 之前通过 `iceServers` 使用。有效期须覆盖计划中的会话及必要的分配刷新；长期签名密钥留在服务端。节点需限制用量与可达目标，核对运营商 UDP 策略，分别测试 UDP 与 TCP/TLS。TCP 重传在抖动线路上可能拖慢后续音频。普通 ICE 模式会同时考虑可用候选，不保证总选最低延迟线路。本版等待候选收集完成才提交 SDP，添加不可达 TURN 服务器还会增加启动等待。回环测试中允许本机对端的配置只用于隔离夹具。[ICE 配置与策略](https://developer.mozilla.org/en-US/docs/Web/API/RTCPeerConnection/RTCPeerConnection) · [TURN 协议与传输](https://www.rfc-editor.org/rfc/rfc8656.html)

## 如何判断用户的手机是否受益

1. **先定位耗时所在。** 将点击、获得麦克风、ICE 收集完成、收到 `/api/live` 应答、收到 `session.started`、首次听到教练分别计时。`NotReadableError` 出现在采集阶段。HTTP 400 表示请求被拒绝，需要核对具体错误。两类问题都不能据此判定媒体绕行。
2. **只比较同一手机上的真实媒体连接。** 在同一地点、相近时段交替测试默认线路和强制新加坡 TURN，Wi-Fi 和蜂窝分开记录。保持同一模型、音色、题目、设备和音量，每次只运行一个会话并确认回收。模型思考、受测者停顿、系统蓝牙与播放器缓冲也会影响听到回应的时间。
3. **确认路由，再读指标。** 通过 `getStats()` 从 `transport.selectedCandidatePairId` 找到候选对，记录本地候选类型和传输协议，强制中继组须看到 `relay`。比较建连成功率、建连时间、`currentRoundTripTime`、音频丢包、抖动及缓冲。RTT 与 jitter 以秒报告；可按窗口计算 `ΔjitterBufferDelay / ΔjitterBufferEmittedCount` 的秒数。不可用或无采样时记为缺失。只保留聚合指标，避免上传 SDP、IP、凭据、音频与转录。[W3C WebRTC 统计字段](https://www.w3.org/TR/webrtc-stats/)
4. **以可听体验作决定。** 同时记录用户说完到首次听见回答的间隔、卡音次数和自然插话效果，按网络分别报告样本数、中位数及足够样本下的高分位。仅当目标手机网络出现可重复改善，同时启动、旧音轨门控及费用回收均合格时，再开放中继选项。网页下载速度、服务器 ping 和本仓库的本机 TURN 回环都不能单独预测这项结果。试验中的真实 GPT-Live 会话照常计费。[Live 计量说明](https://developers.openai.com/api/docs/guides/voice-latency-cost?api=live)
