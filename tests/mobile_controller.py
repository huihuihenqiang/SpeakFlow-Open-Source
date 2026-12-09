"""Run with python tests/mobile_controller.py. Offline Chromium UI/phase tests.

The phase test substitutes the transport class so timer boundaries can be driven without
service credits. The permission test loads the production RTC adapter. No installer or app
imports the test harness.
"""

import os
import shutil
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
HTML = """<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="/styles.css"><link rel="stylesheet" href="/live.css"><main id="root"></main>
<script type="module">import {mountLive} from '/live.js';
window.cleanup=mountLive(document.querySelector('main'),'t',p=>window.destination=p, !location.search);</script>"""
ADAPTER = """
export {prepareVoiceAudio, warmMicrophone} from './rtc.mjs?device';
export function errorText(e) {return e.message}
export class LivePeer{
 constructor({api,attemptId,onLoss,onHardware}){
  this.api=api; this.id=attemptId; this.onHardware=onHardware; this.captions={groups:[],flush:()=>false};
  this.gate={open:false,sealed:false,blocked:false,play:async()=>{if(!this.gate.sealed)this.gate.open=true}};
  this.audio={paused:false}; window.peers ??= []; window.peers.push(this);
 }
 async connect(offer,update){
  update('connecting'); this.allocation=this.api('/api/live',{attempt_id:this.id,offer:'v=0'});
  this.sessionId=(await this.allocation).session_id;
  await offer(); this.started=true;
 }
 setInput(enabled,muted){this.inputAllowed=enabled;this.muted=muted;}
 cut(){this.gate.sealed=true;this.gate.open=false;}
 stopDevices(){this.ended=true;this.cut();this.setInput(false,true);}
 dispose(){this.stopDevices();}
}
"""


class QuietFiles(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


def run(browser, base):
    context = browser.new_context(
        viewport={"width": 360, "height": 780}, is_mobile=True, has_touch=True
    )
    page = context.new_page()
    failures = []
    page.on("pageerror", lambda exc: failures.append(str(exc)))
    state = dict(
        id="t",
        version=1,
        mode="ielts",
        style="mock",
        status="ready",
        stage="prep",
        stage_label="Part 2 · 准备",
        stage_index=1,
        gate="prep",
        transport="keep",
        input_enabled=False,
        remaining_seconds=60,
        clock_running=False,
        notes="",
        scenario={
            "titleZh": "描述一次学习新技能的经历",
            "stagePlan": [
                {"stage": s}
                for s in ("part1", "prep", "monologue", "followup", "part3")
            ],
            "cueCard": {
                "promptEn": "Describe a skill that you learned.",
                "bulletPointsEn": ["what it was", "how you learned it"],
            },
        },
    )
    actions, closed, beats, changes = [], [], [], []
    session_ids = []

    def api(route):
        path = route.request.url.split("/api/")[-1]
        method = route.request.method
        body = route.request.post_data_json or {} if method != "GET" else {}
        if path == "me":
            value = {"configured": True}
        elif path == "settings":
            if method == "PATCH":
                changes.append(dict(body))
            value = {"captions": "both"}
        elif path == "live":
            lid = "local" + str(len(session_ids) + 1)
            session_ids.append(lid)
            state.update(
                version=state["version"] + 1,
                live_id=lid,
                transport="keep",
                status="ready",
            )
            value = {"session_id": lid, "answer": "unused by phase fixture"}
        elif path.endswith("/heartbeat"):
            beats.append((state["stage"], body["version"], body["ready"]))
            if body["ready"] and body["version"] == state["version"]:
                state.update(status="running", clock_running=state["gate"] != "hint")
            value = dict(state=state.copy(), status="active", reason=None)
        elif path.endswith("/close"):
            closed.append((path, body["reason"]))
            value = {"status": "closed"}
        elif path == "attempts/t/actions":
            actions.append(body["action"])
            if body["action"] == "request_hint":
                state.update(transport="rotate", gate="hint", clock_running=False)
            if body["action"] == "resume_monologue":
                state.update(
                    transport="keep",
                    gate="monologue",
                    status="ready",
                    clock_running=False,
                )
            state["version"] += 1
            value = dict(state)
        elif path == "attempts/t":
            value = dict(state)
        else:
            raise AssertionError(path)
        route.fulfill(json=value)

    page.route("**/harness", lambda r: r.fulfill(content_type="text/html", body=HTML))
    page.route("**/api/**", api)
    page.route(
        "**/rtc.mjs", lambda r: r.fulfill(content_type="text/javascript", body=ADAPTER)
    )
    page.goto(base + "/harness")
    expect(page.locator('[data-id="start"]')).to_have_count(0)
    expect(page.locator(".sf-controls button")).to_have_count(3)
    expect(page.locator('[data-id="transcript"]')).to_be_hidden()
    expect(page.locator('[data-id="state"]')).to_have_text("准备你的陈述")
    assert page.evaluate("peers[0].gate.sealed && !peers[0].inputAllowed")
    ids_before = list(session_ids)
    page.locator('[data-id="orb"]').click()
    page.wait_for_function(
        "document.querySelector('[data-id=captionBox]').hidden === false"
    )
    page.wait_for_timeout(100)
    assert actions[-1] == "captions_on" and not changes
    assert session_ids == ids_before
    state.update(
        version=state["version"] + 1,
        stage="monologue",
        stage_label="Part 2 · 独白",
        stage_index=2,
        gate="monologue",
        input_enabled=True,
        status="ready",
        clock_running=False,
        remaining_seconds=119,
    )
    page.wait_for_function("peers[0].inputAllowed && peers[0].gate.sealed")
    mic = page.locator('[data-id="mic"]')
    stage_action = page.locator('[data-id="stageAction"]')
    expect(mic).to_have_text("静音")
    expect(stage_action).to_have_text("结束独白")
    mic.click()
    expect(mic).to_have_text("取消静音")
    assert page.evaluate("peers[0].muted") and "monologue_done" not in actions
    mic.click()
    expect(mic).to_have_text("静音")
    page.wait_for_timeout(1100)
    assert any(
        stage == "monologue" and ver == state["version"] and ready
        for stage, ver, ready in beats
    )
    expect(page.locator('[data-id="state"]')).to_have_text("现在由你来说")
    # The next heartbeat reflects a spoken hint accepted through the server delegate.
    expect(page.locator(".sf-tools")).to_have_count(0)
    state.update(
        transport="rotate",
        gate="hint",
        clock_running=False,
        version=state["version"] + 1,
    )
    page.wait_for_function("peers.length===2 && peers[0].ended && peers[1].gate.open")
    assert closed[-1][1] == "rotate"
    expect(mic).to_have_text("静音")
    expect(stage_action).to_have_text("继续独白")
    stage_action.click()
    page.wait_for_function("peers[1].gate.sealed && peers[1].inputAllowed")
    expect(stage_action).to_have_text("结束独白")
    assert state["remaining_seconds"] == 119
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    boxes = [b.bounding_box() for b in page.locator(".sf-controls button").all()]
    assert all(b and b["width"] >= 44 and b["height"] >= 44 for b in boxes)
    page.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide'))")
    expect(page.locator('[data-id="state"]')).to_have_text("已暂停")
    assert closed[-1][1] == "background" and page.evaluate(
        "peers.every(p=>p.ended && p.gate.sealed)"
    )
    assert len(session_ids) == 2
    assert not failures, failures
    context.close()

    # Production adapter; a denied browser request must not negotiate SDP.
    context = browser.new_context(
        viewport={"width": 360, "height": 780}, permissions=[]
    )
    page = context.new_page()
    page.route("**/harness", lambda r: r.fulfill(content_type="text/html", body=HTML))
    page.route("**/api/**", api)
    page.add_init_script("""navigator.mediaDevices.getUserMedia = async () => {
      throw new DOMException('Permission denied','NotAllowedError');
    };""")
    page.goto(base + "/harness")
    expect(page.locator('[data-id="start"]')).to_have_count(0)
    expect(page.locator('[data-id="notice"]')).to_contain_text("麦克风未获允许")
    expect(page.locator('[data-id="pause"]')).to_be_enabled()
    assert len(session_ids) == 2
    context.close()

    # A hardware failure with OS permission already granted has its own recovery
    # path, after a single retry and before any paid SDP allocation.
    context=browser.new_context(viewport={"width":360,"height":780},
        user_agent="Android SpeakFlowAndroid/1 SpeakFlowNativeMic/1", permissions=["microphone"])
    page=context.new_page()
    page.route("**/harness",lambda r:r.fulfill(content_type="text/html",body=HTML))
    page.route("**/api/**",api)
    page.add_init_script("""window.opens=0; navigator.mediaDevices.getUserMedia=async()=>{
        window.opens++;throw new DOMException('Failed starting audio input','NotReadableError');
    }""")
    page.goto(base+"/harness#/live/t")
    expect(page.locator('[data-id="notice"]')).to_contain_text('NotReadableError')
    expect(page.locator('[data-id="state"]')).to_have_text('麦克风未启动')
    expect(page.locator('[data-id="systemMic"]')).to_be_visible()
    assert page.evaluate("opens") == 2
    assert len(session_ids) == 2
    context.close()

    # Exercise the production app's login handler and live request lifecycle.
    context = browser.new_context(service_workers="block")
    page = context.new_page()
    auth = {"reject_creation": True, "expired": False}
    closes = []

    def auth_api(route):
        path = route.request.url.split("/api/")[-1].partition("?")[0]
        if path == "me":
            return route.fulfill(json={
                "authenticated": not auth["expired"], "configured": True,
                "login_configured": True, "settings": {"captions": "both"},
            })
        if path == "live" and auth["reject_creation"]:
            return route.fulfill(status=424, json={"detail": "OpenAI GPT-Live 返回 HTTP 401。请检查服务端 OpenAI 项目密钥。"})
        if auth["expired"]:
            if path.endswith("/close"):
                closes.append(path)
            return route.fulfill(status=401, json={"detail": "请登录后继续"})
        return api(route)

    page.route("**/api/**", auth_api)
    page.route("**/rtc.mjs", lambda r: r.fulfill(content_type="text/javascript", body=ADAPTER))
    page.add_init_script("window.expiries=0; addEventListener('session-expired',()=>window.expiries++);")
    page.goto(base + "/index.html#/live/t")
    pause = page.locator('[data-id="pause"]')
    expect(pause).to_be_enabled()
    pause.click()
    expect(page.locator('[data-id="state"]')).to_have_text("连接未就绪")
    notice = page.locator('[data-id="notice"]')
    expect(notice).to_contain_text("OpenAI GPT-Live 返回 HTTP 401")
    expect(notice).not_to_contain_text("待确认")
    assert page.evaluate("expiries===0 && peers[0].ended && peers[0].gate.sealed")
    auth["reject_creation"] = False
    pause.click()
    expect(page.locator('[data-id="state"]')).to_have_text("现在由你来说")
    auth["expired"] = True
    expect(page.locator("#login-form")).to_be_visible()
    expect(page.locator(".sf-live")).to_have_count(0)
    page.wait_for_function("peers.every(p=>p.ended && p.gate.sealed)")
    assert closes == ["live/" + session_ids[-1] + "/close"]
    assert page.evaluate("expiries") == 1
    context.close()


if __name__ == "__main__":
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(QuietFiles, directory=str(ROOT / "web"))
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as pw:
            executable = (
                os.environ.get("CHROMIUM_BIN") or shutil.which("chromium") or None
            )
            browser = pw.chromium.launch(
                executable_path=executable, args=["--no-sandbox"]
            )
            run(browser, "http://127.0.0.1:" + str(server.server_port))
            browser.close()
        print(
            "PASS: 360px controls, microphone errors, mock captions, phase-ready handshake, hint rotation, timer preservation, pagehide cleanup, provider auth refusal and app session expiry (Chromium, isolated fixtures)."
        )
    finally:
        server.shutdown()
