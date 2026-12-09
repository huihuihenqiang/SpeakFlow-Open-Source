# 本地 WebRTC 音频回归

`tests/browser_audio.py` 在无头 Chromium 中加载正式实时练习页，点按页面上的语音、话权、字幕和暂停控件。测试页面为应用 API 提供本地响应，使用浏览器的虚拟麦克风。另一端是真实的浏览器 WebRTC 对等连接，通过 RTP 发声，通过数据通道发送测试启动事件。

安装 Playwright Python 包并准备与它兼容的 Chromium 后，在项目根目录运行：

```sh
CHROMIUM_PATH=/usr/bin/chromium python tests/browser_audio.py
```

若所在环境的 Chromium 禁止直连 UDP，可在同一机器使用仅限回环地址的 coturn。以下命令单独用于本地测试。在一个终端运行：

```sh
turnserver -n --listening-ip=127.0.0.1 --relay-ip=127.0.0.1 \
  --listening-port=34790 --realm=loopback --user=fixture:local-audio-loop-test \
  --lt-cred-mech --no-tls --no-dtls --no-cli --no-udp --no-multicast-peers \
  --allow-loopback-peers --relay-threads=1 --log-file=stdout
```

在另一个终端运行：

```sh
TEST_TURN_URL='turn:127.0.0.1:34790?transport=tcp' \
  CHROMIUM_PATH=/usr/bin/chromium python tests/browser_audio.py
```

脚本验证以下行为：

- 服务端阶段确认仍在等待时，浏览器保持播放器静音和麦克风发送轨禁用，尚未应用远端 SDP。
- 正式播放后，脚本从应用播放器的 `captureStream()` 测得 440 Hz 测试音。
- 按住麦克风时连接不变。点击静音禁用发送轨，服务端心跳期间仍能听到 440 Hz，取消静音后同一连接恢复发送。麦克风操作不调用服务端练习动作。
- 暂停会关闭原连接。点继续后，新播放器输出 880 Hz，旧播放器持续无信号。
- 切换字幕保留当前连接，点击暂停关闭第二条连接。

这些检查记录 Chromium 媒体管线的行为。真实手机扬声器停止延迟、蓝牙尾音、移动网络、真实 GPT-Live 自然插话和上游计费均需另外验收。

## Android 系统录音恢复路径

用上面同一个回环 TURN 服务运行以下检查。测试从本机消息端口送入人工 PCM 测试音，经过正式录音适配器转为麦克风轨，另一端从 WebRTC 解码后的音轨测量能量和接收字节。检查覆盖静音、继续和页面转后台。Android 系统的录音驱动、WebView 原生端口传递和真实扬声器听感需要另行验证。

```sh
TEST_TURN_URL='turn:127.0.0.1:34790?transport=tcp' \
  CHROMIUM_PATH=/usr/bin/chromium python tests/browser_native_mic.py
```

Android 实机复现夹具为 `tests/android_mic.html`。在隔离的受信任 HTTPS 测试主机将它提供为首页，将本版 `web/native-mic.mjs` 的导出声明改为普通函数声明后提供为 `/native-mic-test.js`，以兼容旧版测试 WebView。使用同签名 APK，在设备设置选择测试服务地址，授予录音权限，点「开启系统录音」。页面只有在从原生录音读到采样并在第二个本地 WebRTC 对端收到音频 RTP 时才显示 `SYSTEM_MIC_RTP_OK`。点「停止」应出现 `SYSTEM_MIC_STOP ended`。夹具仅显示样本及网络字节计数。无需 API key，测试结束后可将服务地址切回自己的部署。
