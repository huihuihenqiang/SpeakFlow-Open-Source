# Emma 与 Alex 的替换表情

两位人偶和黏土演播室为本项目原创。使用 OpenAI 图像生成工具，以同一机位母图生成开口、圆唇和闭眼三个替换表情。开口帧提供牙齿和舌部纹理，圆唇帧提供另一套嘴唇造型，闭眼帧提供完整眼睑与睫毛。每个表情均以母图的像素坐标标定。[演播室素材说明](../HOST_FILM.md)

源图裁切以无损 WebP 保存。该文件只含构建所需的局部像素，保留两位人偶的中立表情、三张替换图的对应部位和插值边界。安装 Pillow、SciPy 与 NumPy 后，在项目根目录运行 `python scripts/build_host_expressions.py` 即可从这些像素重建图集。[裁切素材](host-v2-expression-source.webp) · [生成脚本](../../scripts/build_host_expressions.py)

每位主持人有五档圆唇程度、九档张口幅度，播放器在相邻姿势之间连续过渡。眉毛在重读处微抬，眼睑可独立活动。演员头部模型与播放器共享相同的矩阵，所以面部贴片会随头部和镜头一起移动。每个有声片段由当前字幕的说话人驱动，暂停与拖动时回到中立嘴形。口型根据响度和频谱近似发音。[播放器实现](../../web/host-performance.mjs) · [真实音轨回归](../../tests/browser_host_performance.py)
