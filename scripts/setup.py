"""Create the first server-local configuration. Refuse to overwrite existing secrets."""

import os
import secrets
from pathlib import Path

root = Path(__file__).resolve().parents[1]
password = secrets.token_urlsafe(20)
example = (root / ".env.example").read_text()
target = root / ".env"
try:
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    raise SystemExit(".env 已存在，保留原有配置。")
with os.fdopen(fd, "w") as stream:
    stream.write(example.replace("APP_PASSWORD=\n", f"APP_PASSWORD={password}\n", 1))
print("已写入 .env。个人登录密码见文件的 APP_PASSWORD 行。")
print("登录后可在「我的 → API 与额度」添加项目密钥，也可在服务器填写 OPENAI_API_KEY。")
