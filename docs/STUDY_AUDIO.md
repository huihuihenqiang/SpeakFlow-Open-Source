# 学习素材与播客音频

学习素材和播客使用服务端 OpenAI Python SDK 预生成语音。旧版 Speech 接口的 TTS 型号已列入官方停用计划。实时练习继续使用项目已有的 GPT-Live WebRTC 接口。两种连接分别处理各自的协议。[官方语音合成指南](https://developers.openai.com/api/docs/guides/text-to-speech) · [模型停用计划](https://developers.openai.com/api/docs/deprecations)

服务端每个片段发起一次 Realtime 音频响应。默认使用 `gpt-realtime-2.1-mini`，读取 `response.output_audio.delta` 中的 24 kHz 单声道 PCM，并写成标准 PCM16 WAV。两位主持人的默认音色分别为 `marin`、`cedar`。美式、英式是生成指令，选择效果取决于模型。[语音生成模型](https://developers.openai.com/api/docs/models/gpt-realtime-2.1-mini)

服务端将实际 WAV 提交到 `POST /v1/audio/transcriptions`，默认使用 `gpt-transcribe`。校验时不提供原文提示。程序忽略标点与大小写，按顺序逐词核对，漏词、添词或替换都会拒绝发布。数字、缩写等转写差异也可能触发拒绝。书写和语音并非一一对应，自动转写不能代替人工审听发音、口音或情感。[转写指南](https://developers.openai.com/api/docs/guides/speech-to-text)

音频按用户、文本、模型、音色、口音和校验模型缓存到 SQLite。并发索取相同片段共享一次生成。临时转写失败时，重试直接使用已保存的 WAV。校验通过的片段可直接播放。素材和节目都复用这一机制。请求先从本地预算预留金额，生成按服务返回的文本与音频用量估算，转写按音频时长估算。可在 `.env.example` 查看或调整单价与模型。[官方定价](https://developers.openai.com/api/docs/pricing)

## 实测与范围

2026-12-08 在已有服务端使用已配置的 API Key 完成两个极短片段的真实生成及独立转写。两份 WAV 均为 24 kHz PCM16 单声道，转写词序与原文完全一致。

| 原文 | 合成音色 | 实测时长 | WAV 大小 |
| --- | --- | ---: | ---: |
| Could we meet after lunch? | marin | 1.65 秒 | 79,244 字节 |
| That sounds good to me. | cedar | 1.40 秒 | 67,244 字节 |

`python -m unittest discover -s tests -p 'test_study_speech.py'` 完成本地协议与数据库回归，覆盖两种音色、跨用户隔离、重复生成、缓存、持久化、音文不一致、转写中断重试和预算上限。测试使用本地受控音频与转写返回值。上述真实短句测试的范围不含整期节目的连续听感、英式口音的主观辨识、物理手机扬声器和锁屏播放。

## 部署网络

后端需要 HTTPS 访问 `api.openai.com`，语音合成还使用 WSS。用服务器不带身份凭据请求 `https://api.openai.com/v1/models`，HTTP 401 表明 DNS、TLS 和 HTTPS 已连通。语音握手与实际生成应单独验证。

本次测试发现预览容器保存的旧平台代理 IP 已失效。当次平台提供的代理从宿主机解析，通过仅对后端进程设置大小写两组 HTTP/HTTPS 代理变量恢复了连接。若部署环境提供稳定的代理 DNS，应使用该主机名；当容器不能解析平台内部 DNS 时，应在每次创建容器时从宿主机重新解析并映射该名称。此环境的私网地址不适用于其他服务器。测试始终使用 SDK 默认的官方 HTTPS/WSS 地址与 TLS 证书校验。永久 API Key 由服务器已有密钥配置读取。

## 安卓内置素材

APK 随附公共场景「在机场寻找行李」（`seed-everyday-luggage-guided`）的 5 个短语、5 个句型、3 个段落。服务端生成的 11 个片段通过了独立转录，转换为 24 kHz 单声道 MP3 后逐文件解码检查。第 6 项（含航班信息占位的句型）和第 13 项（含联系方式占位的段落）各生成两次仍未通过逐词校验，其索引仅含原文，安卓端可调用设备英文 TTS。内置索引位于 `mobile/app/src/main/assets/builtin/preparations.json`，使用与在线场景一致的 ID。

## 整期节目实测

《The Lemon Shelf》为生活栏目虚构情景，20 句共 137 秒，已随包提供。《A Billion Pixels of Carina》为科技栏目，文稿引用 2026-12-07 的 NASA 原始报道，19 句共 142.42 秒，保存在服务端节目库。两期均实际分配了两种音色，逐句完成独立转写比对与时间定位。出现不一致时拦截发布，重试从已通过的缓存继续。[NASA 原文](https://www.nasa.gov/image-article/nasas-roman-space-telescope-first-images-revealed/)

## 练前素材的首次播放与重播

「全部连读」位于短语、句型、段落标签右侧，按素材顺序播放，再点一次暂停。每条也可以单独朗读。点词时素材会暂停，避免两路语音重叠。

打开素材页时，服务端在当前用户和已授权的素材版本下检查 SQLite 的已校验索引，只返回可用条目的序号。浏览器可预读当前分类第一条已有录音；连读期间可预读下一条已有录音。开启浏览器省流量模式时跳过预读。这些预读只使用 GET，未命中不会触发生成。服务器没有已校验片段时，用户点播或连读轮到该条后才请求合成与独立转写，两步通过后同一 HTTP 响应直接返回 WAV。新生成的录音仍需等待外部服务完成。

同一素材页内已取得的 WAV 只保存在该页面内存，切分类、来回点播、暂停后继续均可直接重用。离页或换素材版本会清理内存副本。重新打开页面仍可从服务端已校验缓存读取，响应使用 `private, no-store`，Service Worker 不缓存私人音频。浏览器播出首个声音的实际延迟还取决于设备解码与音频输出。

2026-12-08 只读检查预览库内「在机场寻找行李」第 1 版，共 13 条，包含首条短语在内的 11 条有符合当前音色、模型和校验模型的已验证美式 WAV，合计 50.5 秒。此检查没有请求 OpenAI，也不代表其余 2 条已验证。APK 的随包录音直接从本机资源读取；缺少随包录音时界面会标明使用设备英语语音。
