# SpeakFlow 口语练习室

SpeakFlow 是一个个人自托管的英语学习工具。手机上可以准备口语题、和语音教练练习、回看本场表现，也可以收听带同步字幕的英语播客。支持 Android 8 及以上，也可在浏览器使用。

- **口语、Interview、生活场景**支持内置场景和自定义题目。练前有短语、句型与短文，可点词和重听。
- **实时练习**通过 GPT-Live 支持双向语音、字幕、暂停和恢复。口语 Part 2 有固定准备时长与最长独白时长。
- **练习记录**点整行打开详情或复盘，未完成的练习可从详情页继续。每条均有删除按钮，也可左滑删除。删除时仍在使用的语音会话会请求关闭并保留待核对用量。已生成的复盘可导出。
- **播客**在节目库生成和保存节目。播放器支持当前段字幕、点词、重听、倍速和纯音频。
- **手机本地加载**内置界面、题库、封面和离线素材。已登录的 Android App 可以先读本机的列表摘要，再同步服务。
- **用量限制**由服务端检查预算、保存用量、管理活跃会话并在失联后回收。普通项目 Key 对应的账户余额在应用中以用户校准后的估算值展示。

## 架构

```mermaid
flowchart LR
    APK["Android APK<br/>内置 WebView、界面、题库与离线素材"]
    Web["浏览器 / PWA"]
    TLS["腾讯云 Lighthouse<br/>Caddy · HTTPS"]
    API["FastAPI · 单实例<br/>配对、练习、播客、复盘与用量"]
    DB[("SQLite 持久卷<br/>记录、素材、音频与预算")]
    Key["服务端凭据<br/>环境变量或私有文件"]
    OA["OpenAI API<br/>文本、合成语音及 Live 会话"]
    RTC["GPT-Live WebRTC 媒体端点"]
    APK -->|"HTTPS /api"| TLS
    Web -->|"HTTPS 页面及 /api"| TLS
    TLS --> API
    API --> DB
    Key --> API
    API -->|"创建会话、sideband、生成"| OA
    APK <-->|"音轨与实时数据通道"| RTC
    Web <-->|"音轨与实时数据通道"| RTC
```

后端用官方 GPT-Live 接口创建会话并维持 sideband。实际媒体路线由 WebRTC 协商。腾讯云服务器负责信令、会话监管和持久化。OpenAI 项目 Key 留在服务端，Android 配置的是 SpeakFlow 的 HTTPS 服务地址。[实时语音链路与部署取舍](docs/LIVE_NETWORK.md)

| 目录 | 职责 |
| --- | --- |
| `web/` | 无 Node 构建步骤的 ES 模块前端、PWA 与公共资源 |
| `mobile/` | Android WebView、系统录音、后台播放、离线练习和 APK 构建 |
| `server/` | FastAPI、SQLite、OpenAI 适配、会话回收、数据和预算 |
| `data/`、`prompts/` | 公共种子、词典许可与练习提示 |
| `tests/` | 后端单测、浏览器回归和语音控制测试 |

## 部署到腾讯云 Lighthouse

一套部署只有一个拥有者账户。配对设备共享这一实例的历史、用量和服务器 Key。要给另一位用户独立使用，可以让对方部署自己的实例。

### 1. 准备服务器与域名

购买腾讯云「轻量应用服务器（Lighthouse）」，选择 Ubuntu 24.04 LTS。已有同规格实例可复用。为该实例准备一个能解析到公网 IPv4 的域名，在腾讯云防火墙允许入站 **TCP 80 和 443**。通过 HTTPS 使用 App，浏览器与服务器分别需要能访问对应的 OpenAI 服务。

从控制台进入 **登录 → 免密登录**。安装项目依赖：

```sh
sudo apt-get update
sudo apt-get install -y docker.io docker-compose-v2 unzip
sudo systemctl enable --now docker
docker compose version
```

以下以腾讯云终端已经使用 root 用户为例。也可按本机 Docker 权限使用 `sudo`。

### 2. 放入代码并启动

有 GitHub 仓库时，在服务器将它克隆到 `/opt/speakflow`。也可在腾讯云「文件管理」中上传源码 ZIP，再在终端解压到该目录。

```sh
mkdir -p /opt/speakflow
unzip /root/SpeakFlow-Open-Source-1.5.zip -d /opt/speakflow
cd /opt/speakflow
python3 scripts/setup.py
chmod 600 .env
nano .env
```

将下列地址换成自己的域名，并保留脚本生成的 `APP_PASSWORD`。OpenAI Key 可留在服务器环境变量中，或在配对后通过 App 的「我的 → API 与额度」保存。

```dotenv
DOMAIN=speaking.example.com
PUBLIC_ORIGIN=https://speaking.example.com
COOKIE_SECURE=true
```

启动 Compose，Caddy 会申请 HTTPS 证书并把请求转发给应用。

```sh
docker compose --profile https up -d --build --wait
docker compose ps
curl -fsS https://speaking.example.com/healthz
```

将健康检查的域名也换成自己的。看到 `{"status":"ok"}` 后，浏览器可以打开网站。Android 用户先在「设备设置 → 更改服务地址」填入同一个 HTTPS 地址。随后在服务器生成一次性配对码：

```sh
docker compose exec app python scripts/pair_device.py
```

把配对码输入 App 的登录页。首次开始语音时按系统提示授权麦克风。检查模型权限、成本变量和账期设定时可参照 [API 与模型说明](API_RESEARCH.md) 和 [会话及费用运维](docs/SESSION_OPERATIONS.md)。

### 升级和备份

保留 `.env` 与 Compose 数据卷，替换代码后执行 `docker compose --profile https up -d --build --wait app`。备份 SQLite 前应关闭进行中的语音会话：

```sh
mkdir -p backups
docker compose exec app python scripts/backup.py /state/speakflow.db /state/before-upgrade.sqlite3
docker compose cp app:/state/before-upgrade.sqlite3 ./backups/before-upgrade.sqlite3
```

备份、转录、私有资料及项目 Key 都属于部署数据。手机从旧 APK 覆盖升级需要同一个签名证书。[Android 构建与签名](mobile/BUILD.md)

## 把干净源码发布到 GitHub

这个流程从公开源码压缩包新建一份只有一次初始提交的仓库。发布脚本只复制发布清单中已校验的文件，Git 提交使用 GitHub 的 noreply 邮箱。请选一个尚未创建的仓库名。

1. 安装 [GitHub CLI](https://cli.github.com/)，运行 `gh auth login --hostname github.com --git-protocol https`。
2. 解压公开源码包，进入解压目录。要先建私有仓库，执行下面的命令，将 `YOUR_NAME` 换成自己的 GitHub 用户名。

```sh
python3 scripts/publish_github.py YOUR_NAME/speakflow
```

要直接公开且选择 MIT 作为项目原创代码的许可证，执行：

```sh
python3 scripts/publish_github.py YOUR_NAME/speakflow --public --license mit
```

用 `python3 scripts/publish_github.py --check` 可在本机核对发布包。若已经用脚本创建私有仓库，可在该仓库的 GitHub 设置中调整可见性。第三方素材依原署名与许可分发，包括 [播放器素材](docs/HOST_FILM.md)、[ECDICT 词典](data/ECDICT-LICENSE.txt) 和 [字体及界面素材授权](web/licenses/)。

## 本地开发和验证

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.lock
python scripts/setup.py
python -m uvicorn server.main:app --host 127.0.0.1 --port 3000
```

浏览器打开 `http://localhost:3000`。测试依赖见 `requirements-test.lock`。后端测试使用隔离数据，浏览器验收需要 Chromium 和 Playwright：

```sh
python -m unittest discover -s tests -p 'test_*.py'
node --test tests/audio.test.mjs
python tests/browser_profile.py
python tests/browser_studio.py
```
