# 定格风格播客演播室

Emma 和 Alex 是为 SpeakFlow 创作的虚构主持人。两人位于同一手工拼贴风格的演播室，镜头中的辫发、针织上衣、卷发与蓝色外套属于本版原创形象。场景母图和专门用于开口、圆唇、闭眼的图像由 OpenAI 图像生成工具产生。素材没有使用现实主持人的相貌或采访片段。[OpenAI 服务条款](https://openai.com/policies/terms-of-use/)

## 镜头与动作

| 镜头 | 视频 | 静帧 |
| --- | --- | --- |
| 双人 | [host-v2-room.mp4](../web/studio/host-v2-room.mp4) | [host-v2-room.webp](../web/studio/host-v2-room.webp) |
| Emma | [host-v2-emma.mp4](../web/studio/host-v2-emma.mp4) | [host-v2-emma.webp](../web/studio/host-v2-emma.webp) |
| Alex | [host-v2-alex.mp4](../web/studio/host-v2-alex.mp4) | [host-v2-alex.webp](../web/studio/host-v2-alex.webp) |

母图宽 1672 像素、高 941 像素。背景、两位人偶、前景话筒和道具分别制作为对齐的透明图层。肩膀、头部和手腕各有自己的转轴与动作节奏。每秒制作 12 个姿态帧，视频以 960 × 540、24 fps 的 H.264 保存。播放器仅从原节目音轨取声。离线渲染器和手机上的表情层共享同一套镜头裁切与头部变换参数。[动作与机位](../web/host-rig.mjs) · [镜头渲染器](../scripts/render_host_studio.py)

嘴部动作由当前说话人音轨的响度与频谱驱动，系统减弱动态效果时保留静帧。口形为近似动画，目前不能逐个音素还原真人发音。[时间轴和播放规则](PODCAST_STUDIO.md) · [表情控制器](../web/host-performance.mjs)

## 重建

在安装 Node、FFmpeg、Python、NumPy 与 OpenCV 的电脑上，从仓库根目录运行 `python scripts/render_host_studio.py` 可重建三条静音视频和封面。分层绘制素材保存在 `docs/artwork/hosts`。[表情素材与图集重建说明](artwork/PUPPET_EXPRESSIONS.md)。手机播放使用打包的成品，无需下载渲染工具或输入第三方数字人密钥。
