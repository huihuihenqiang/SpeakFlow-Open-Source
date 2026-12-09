"""Capture the real UI with isolated records. No provider calls or personal data.
Usage: python tests/visual_pages.py output-directory [--widths 360 390 430]
Set SPEAKFLOW_PYTHON if the app dependencies use another Python interpreter.
"""

import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from unittest.mock import AsyncMock, patch
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def seed():
    from server import database, learning, practice

    database.initialize()
    uid = "owner"
    a = practice.create_attempt(uid, "seed-ielts-map-guided")
    aid = a["id"]
    phrase = "A map help me find quiet streets."
    practice.bind_live(uid, aid, "visual-fixture")
    practice.ingest(
        uid,
        aid,
        "visual-fixture",
        {
            "type": "session.input_transcript.delta",
            "event_id": "design-evidence",
            "delta": phrase,
        },
    )
    practice.apply_action(
        uid,
        aid,
        "finish_practice",
        "design-finish",
        practice.state(uid, aid)["version"],
    )
    sid = practice.review_context(uid, aid)["segments"][0]["id"]
    draft = learning.ReportDraft.model_validate(
        {
            "strengths": [
                {
                    "evidenceId": sid,
                    "original": "quiet streets",
                    "skill": "vocabulary",
                    "textZh": "你用 quiet streets 说出了自己喜欢怎样的路线。",
                }
            ],
            "priorities": [
                {
                    "evidenceId": sid,
                    "original": phrase,
                    "skill": "grammar",
                    "explanationZh": "主语是单数 a map，动词要用 helps。",
                    "improvedEn": "A map helps me find quiet streets.",
                    "retryPromptEn": "How do you find your way around a new city?",
                }
            ],
            "nextObjectiveZh": "用一个具体地点，把这句话再说一遍。",
        }
    )
    with (
        patch.dict(os.environ, {"OPENAI_API_KEY": "visual-test-only"}),
        patch.object(learning, "structured", AsyncMock(return_value=draft)),
    ):
        asyncio.run(learning.generate_feedback(aid, uid))
    live = practice.create_attempt(uid, "seed-ielts-hometown-guided")
    print(json.dumps({"live": live["id"], "review": aid}))


def capture(args):
    from playwright.sync_api import sync_playwright

    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    py = os.getenv("SPEAKFLOW_PYTHON", sys.executable)
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        port = reserve.getsockname()[1]
        reserve.close()
        url = f"http://localhost:{port}"
        pw = secrets.token_urlsafe(25)
        env = os.environ | dict(
            DATABASE_PATH=f"{tmp}/design.db",
            APP_PASSWORD=pw,
            OPENAI_API_KEY="",
            COOKIE_SECURE="false",
            PUBLIC_ORIGIN=url,
        )
        fixture = json.loads(
            subprocess.check_output(
                [py, __file__, "--seed"], cwd=ROOT, env=env, text=True
            )
        )
        proc = subprocess.Popen(
            [
                py,
                "-m",
                "uvicorn",
                "server.main:app",
                "--port",
                str(port),
                "--log-level",
                "warning",
            ],
            env=env,
            cwd=ROOT,
        )
        try:
            for _ in range(80):
                try:
                    with urlopen(url + "/healthz", timeout=1):
                        break
                except OSError:
                    time.sleep(0.1)
            routes = {
                "today": ("today", "#start-today"),
                "library": ("library", "[data-preview]"),
                "live": (
                    "live/" + fixture["live"],
                    "[data-id=start]:visible"
                    if args.baseline
                    else "[data-id=addKey]:visible",
                ),
                "review": ("review/" + fixture["review"], ".strength"),
                "history": ("history", ".record-list"),
                "account": ("settings", ".usage-summary"),
                "queue": ("queue", "h1"),
                "preferences": ("settings/prefs", "#settings-form"),
                "profile": ("settings/profile", "#profile-form"),
                "data": ("settings/data", "[data-signout]"),
            }
            with sync_playwright() as runner:
                browser = runner.chromium.launch(
                    executable_path=shutil.which("chromium"), args=["--no-sandbox"]
                )
                for w in args.widths:
                    ctx = browser.new_context(
                        viewport={"width": w, "height": 844 if w < 600 else 950},
                        device_scale_factor=1,
                        is_mobile=w < 600,
                        has_touch=w < 600,
                        service_workers="block",
                        locale="zh-CN",
                    )
                    page = ctx.new_page()
                    page.goto(url)
                    page.locator("#password").wait_for()

                    def snap(name):
                        page.evaluate("document.fonts.ready")
                        page.wait_for_timeout(140)
                        overflow = page.evaluate("document.documentElement.scrollWidth")
                        assert overflow <= w + 1, (name, w, overflow)
                        page.screenshot(
                            path=str(output / f"{name}-{w}.png"), animations="disabled"
                        )

                    snap("login")
                    page.locator("#password").fill(pw)
                    page.locator("#login-form button[type=submit]").click()
                    for name, (route, selector) in routes.items():
                        page.goto(f"{url}/#/{route}")
                        page.locator(selector).first.wait_for()
                        snap(name)
                        if name == "live" and not args.baseline:
                            page.click("[data-id=finish]")
                            page.get_by_role("button", name="直接退出").wait_for()
                            snap("finish")
                            page.keyboard.press("Escape")
                        if name == "today" and not args.baseline:
                            page.locator("#custom-topic").click()
                            page.locator("#custom-form [name=mode]").select_option(
                                "everyday"
                            )
                            snap("custom-form")
                            page.locator("[data-dismiss]").click()
                            page.locator("#cover-settings").click()
                            snap("card-settings")
                            page.locator("[data-dismiss]").click()
                        if name == "account" and not args.baseline:
                            page.get_by_text("填写余额", exact=True).click()
                            page.locator("#account-credit").fill("17.86")
                            page.locator("[data-credit] [type=submit]").click()
                            page.locator(
                                "[data-credit-value]", has_text="$17.86"
                            ).wait_for()
                            snap("credit-calibrated")
                            page.get_by_text("重新校准余额", exact=True).click()
                            page.locator("[data-clear-credit]").click()
                            page.locator(
                                "[data-credit-value]", has_text="设置起始余额"
                            ).wait_for()
                            page.locator("[data-key-edit]").click()
                            page.locator("#api-key-form").wait_for()
                            snap("key-form")
                            page.locator("[data-dismiss]").click()
                        if name == "review" and not args.baseline:
                            reference = page.locator("[data-ref]").first
                            reference.click()
                            page.locator(".segment.highlight .return-to-note").click()
                            assert reference.evaluate(
                                "el => el === document.activeElement"
                            )
                    ctx.close()
                browser.close()
        finally:
            proc.terminate()
            proc.wait(timeout=12)


if __name__ == "__main__":
    if sys.argv[1:] == ["--seed"]:
        seed()
    else:
        parser = argparse.ArgumentParser()
        parser.add_argument("output")
        parser.add_argument(
            "--baseline",
            action="store_true",
            help="Capture the original UI in its source checkout",
        )
        parser.add_argument(
            "--widths", type=int, nargs="+", default=[360, 390, 430, 1280]
        )
        capture(parser.parse_args())
