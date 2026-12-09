"""Exercise the custom-topic journey through the real app and SDK using a local HTTP fixture."""

import base64
from collections import Counter
import json
import os
import re
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import urlopen
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ART = (ROOT / "web/art/trattoria.webp").read_bytes()


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/v1/images/generations":
            self.server.calls["images"] += 1
            body = {
                "created": int(time.time()),
                "data": [{"b64_json": base64.b64encode(ART).decode()}],
                "usage": {
                    "input_tokens": 60,
                    "output_tokens": 350,
                    "total_tokens": 410,
                },
            }
        elif self.path == "/v1/responses":
            request = json.loads(data["input"])
            custom = "requestedScene" in request
            reader = data["text"]["format"]["name"] == "Reader"
            self.server.calls["preparation" if reader else ("custom" if custom else "daily")] += 1
            title = "罗马餐厅的坚果过敏" if custom else "在城市里散步"
            draft = {
                "titleZh": title,
                "objectiveZh": "确认要求",
                "questionEn": [
                    "How can I help?",
                    "What would you like?",
                    "Would that work?",
                    "Is that everything?",
                ],
                "cueBulletsEn": ["where", "when", "who"],
                "keywords": ["allergy", "alternative"],
                "openingEn": "Could I…",
                "allowedFactIds": [],
            }
            if reader:
                draft = {
                    "phrases": [f"phrase {i}" for i in range(5)],
                    "sentences": [f"Could I try alternative {i}?" for i in range(5)],
                    "passages": [f"I would like to order dish {i}." for i in range(3)],
                }
            body = {
                "id": "resp-" + uuid4().hex,
                "created_at": 0,
                "object": "response",
                "model": "gpt-6-luna",
                "status": "completed",
                "output": [
                    {
                        "id": "m",
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [
                            {
                                "type": "output_text",
                                "text": json.dumps(draft),
                                "annotations": [],
                            }
                        ],
                    }
                ],
                "usage": {
                    "input_tokens": 150,
                    "output_tokens": 100,
                    "total_tokens": 250,
                },
            }
        else:
            self.send_error(404)
            return
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def run():
    service = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    service.calls = Counter()
    threading.Thread(target=service.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            url = f"http://127.0.0.1:{port}"
            password = secrets.token_urlsafe(20)
            env = os.environ | {
                "OPENAI_BASE_URL": f"http://127.0.0.1:{service.server_port}/v1",
                "OPENAI_API_KEY": "nonfunctional-fixture",
                "APP_PASSWORD": password,
                "DATABASE_PATH": tmp + "/test.db",
                "PUBLIC_ORIGIN": url,
                "COOKIE_SECURE": "false",
            }
            app = subprocess.Popen(
                [
                    os.getenv("SPEAKFLOW_PYTHON", sys.executable),
                    "-m",
                    "uvicorn",
                    "server.main:app",
                    "--port",
                    str(port),
                    "--log-level",
                    "warning",
                ],
                cwd=ROOT,
                env=env,
            )
            try:
                for _ in range(100):
                    try:
                        with urlopen(url + "/healthz", timeout=1):
                            break
                    except OSError:
                        time.sleep(0.1)
                with sync_playwright() as pw:
                    b = pw.chromium.launch(
                        executable_path=shutil.which("chromium"), args=["--no-sandbox"]
                    )
                    page = b.new_page(
                        viewport={"width": 390, "height": 844},
                        is_mobile=True,
                        user_agent="Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36",
                        has_touch=True,
                        service_workers="block",
                    )
                    page.add_init_script(
                        "window.micRequests=0; navigator.mediaDevices.getUserMedia=async()=>{window.micRequests++;throw new DOMException('Denied','NotAllowedError')}"
                    )
                    page.add_init_script("""const query = window.matchMedia.bind(window);
                    window.matchMedia = q => q === '(display-mode: standalone)' ? {matches:true} : query(q);""")
                    page.goto(url)
                    page.locator("#password").fill(password)
                    page.locator("#login-form [type=submit]").click()
                    page.locator("#custom-topic").click()

                    def submit_scene():
                        form = page.locator("#custom-form")
                        expect(form.locator("[data-dictate]")).to_have_count(0)
                        form.locator("[name=scene]").fill("在罗马餐厅说明我对坚果过敏")
                        form.locator("[name=mode]").select_option("everyday")
                        form.locator("[type=submit]").click()
                        expect(page.locator("#sheet-title")).to_have_text(
                            "罗马餐厅的坚果过敏"
                        )

                    submit_scene()
                    assert service.calls["custom"] == 1
                    page.locator("[data-make-art]").click()
                    expect(page.locator("[data-detail-art]")).to_have_attribute(
                        "src", re.compile(r"/api/custom-topics/custom-[a-f0-9]+/banner")
                    )
                    src = page.locator("[data-detail-art]").get_attribute("src")
                    assert page.request.get(url + src).body() == ART
                    page.locator("[data-dismiss]").click()
                    expect(page.locator(".deck-photo")).to_have_attribute("src", src)
                    page.locator("#custom-topic").click()
                    submit_scene()
                    expect(page.locator("[data-make-art]")).to_have_count(0)
                    page.locator("[data-dismiss]").click()
                    expect(page.locator(".deck-content h2")).to_have_text(
                        "罗马餐厅的坚果过敏"
                    )
                    page.locator("#start-today").click()
                    expect(page.locator("[data-reader]")).to_be_visible()
                    assert service.calls == {"custom": 1, "preparation": 1, "images": 1}
                    assert page.evaluate("micRequests") == 0
                    page.locator("[data-conversation]").click()
                    expect(page.locator("[data-id=notice]")).to_contain_text(
                        "麦克风未获允许"
                    )
                    expect(page.locator("[data-id=micHelp]")).to_contain_text("长按桌面上的 SpeakFlow")
                    if screenshots := os.getenv("SPEAKFLOW_SCREENSHOTS"):
                        Path(screenshots).mkdir(parents=True, exist_ok=True)
                        page.screenshot(path=Path(screenshots) / "mic-guide-390.png")
                    assert page.evaluate("micRequests") == 1
                    page.click("[data-id=micRetry]")
                    expect(page.locator("[data-id=micHelp]")).to_be_visible()
                    assert page.evaluate("micRequests") == 2
                    expect(page.locator(".sf-controls button")).to_have_count(3)
                    page.reload()
                    expect(page.locator("[data-id=pause]")).to_have_text("继续")
                    assert page.evaluate("micRequests") == 0
                    page.evaluate("location.hash='/settings/data'")
                    page.click("[data-test-mic]")
                    expect(page.locator("[data-mic-guide]")).to_have_attribute("open", "")
                    page.evaluate("""navigator.mediaDevices.getUserMedia = async () => ({
                      getTracks: () => [{stop: () => window.micReleased = true}]
                    })""")
                    page.click("[data-test-mic]")
                    expect(page.locator("[data-mic-status]")).to_have_text("麦克风可用，检查已结束。")
                    assert page.evaluate("micReleased")
                    b.close()
            finally:
                app.terminate()
                app.wait(timeout=15)
    finally:
        service.shutdown()
        service.server_close()
    print(
        "PASS: custom scene and image via local SDK endpoints, persistent private artwork, zero duplicate generations, one-tap microphone request, no capture on reload."
    )


if __name__ == "__main__":
    run()
