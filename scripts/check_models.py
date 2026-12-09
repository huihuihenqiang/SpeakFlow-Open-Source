"""Query model metadata using the server's credential. Does not start a voice session."""

import asyncio
import os
import sys
from pathlib import Path
from dotenv import load_dotenv
from openai import APIConnectionError, APIStatusError, AsyncOpenAI

load_dotenv(Path(__file__).resolve().parents[1] / ".env")


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server.core import openai_key


async def main():
    key = openai_key()
    if not key:
        raise SystemExit("缺少 OPENAI_API_KEY。尚未验证账户权限。")
    models = [
        os.environ.get(k, default)
        for k, default in [
            ("LIVE_MODEL", "gpt-live-1.1"),
            ("PLANNER_MODEL", "gpt-6-luna"),
            ("REVIEW_MODEL", "gpt-6-luna"),
            ("IMAGE_MODEL", "gpt-image-2.6-flare"),
        ]
    ]
    ok = True
    async with AsyncOpenAI(api_key=key, max_retries=0, timeout=15) as client:
        for model in dict.fromkeys(models):
            try:
                item = await client.models.retrieve(model)
            except APIStatusError as err:
                print(f"{model} 查询返回 HTTP {err.status_code}")
                ok = False
            except APIConnectionError:
                print(f"{model} 查询未能连接 OpenAI")
                ok = False
            else:
                print(f"{item.id} 可读取模型元数据。实际推理需另行试练。")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
