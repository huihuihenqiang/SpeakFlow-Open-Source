"""Repeatable Chromium shell check, using an isolated temporary database and no API key.

Install Playwright in the test environment and Chromium (or use playwright install chromium).
Set SPEAKFLOW_PYTHON to the project interpreter if running this through a separate Playwright install.
Run: python tests/browser_profile.py
"""

import os
import re
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def touch_swipe(page, locator, dx, dy):
    locator.scroll_into_view_if_needed()
    box = locator.bounding_box()
    x = box["x"] + min(44, box["width"] / 2)
    if dx < 0:
        x = box["x"] + box["width"] - min(44, box["width"] / 2)
    y = box["y"] + box["height"] / 2
    session = page.context.new_cdp_session(page)
    try:
        for step in range(7):
            point = {"x": x + dx * step / 6, "y": y + dy * step / 6}
            session.send(
                "Input.dispatchTouchEvent",
                {
                    "type": "touchStart" if step == 0 else "touchMove",
                    "touchPoints": [point],
                },
            )
        session.send(
            "Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []}
        )
    finally:
        session.detach()


def run():
    with tempfile.TemporaryDirectory(prefix="speakflow-shell-") as tmp:
        password = secrets.token_urlsafe(24)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        env = dict(
            os.environ,
            DATABASE_PATH=f"{tmp}/test.sqlite",
            APP_PASSWORD=password,
            OPENAI_API_KEY="",
            COOKIE_SECURE="false",
            PUBLIC_ORIGIN=origin,
        )
        python = os.getenv("SPEAKFLOW_PYTHON", sys.executable)
        proc = subprocess.Popen(
            [
                python,
                "-m",
                "uvicorn",
                "server.main:app",
                "--host",
                "127.0.0.1",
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
                if proc.poll() is not None:
                    raise RuntimeError("The app exited before startup")
                try:
                    with urlopen(origin + "/healthz", timeout=0.5) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(0.1)
            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    executable_path=os.getenv("CHROMIUM_PATH")
                    or shutil.which("chromium"),
                    headless=True,
                    args=["--no-sandbox"],
                )
                ctx = browser.new_context(
                    viewport={"width": 360, "height": 800},
                    has_touch=True,
                    is_mobile=True,
                )
                page = ctx.new_page()
                failures, live_creates, requests = [], [], []
                page.on("request", lambda r: requests.append((r.method, r.url)))
                page.on("pageerror", lambda e: failures.append(str(e)))
                page.on(
                    "request",
                    lambda r: (
                        live_creates.append(r.url)
                        if r.method == "POST" and "/api/live" in r.url
                        else None
                    ),
                )
                page.goto(origin)
                page.locator("#password").fill(password)
                page.locator("#login-form [type=submit]").click()
                expect(page.locator("h1")).to_have_text("今日练习")
                expect(page.locator("#fav")).to_be_visible()
                check_width(page)
                assert not page.locator(".account-link").count()
                page.evaluate("window.originalNavigation = document.querySelector('.mobile-nav')")
                page.locator("#cover-settings").click()
                before_apply = len(requests)
                page.locator("#deck-settings-form [type=submit]").click()
                page.wait_for_timeout(150)
                assert not [url for _,url in requests[before_apply:] if "/api/" in url]
                previous_title = page.locator(".deck-content h2").inner_text()
                touch_swipe(page, page.locator(".deck-face"), -75, 0)
                expect(page.locator(".deck-content h2")).to_have_text(previous_title)
                touch_swipe(page, page.locator(".deck-face"), 85, 0)
                expect(page.locator(".deck-content h2")).to_have_text(previous_title)
                assert page.evaluate("location.hash") in ("", "#/today")
                before_library = len(requests)
                navigate(page, "library")
                page.locator(".scenario-tile").first.wait_for()
                assert page.evaluate("originalNavigation === document.querySelector('.mobile-nav')")
                assert not any("/api/scenarios?" in u for _,u in requests[before_library:])
                navigate(page, "today")
                page.locator("#start-today").wait_for()
                title = page.locator(".deck-content h2").inner_text()
                if screenshots := os.getenv("SPEAKFLOW_SCREENSHOTS"):
                    dest = Path(screenshots)
                    dest.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=dest / "today-360.png")
                    page.set_viewport_size({"width": 1280, "height": 820})
                    check_width(page)
                    page.screenshot(path=dest / "today-desktop.png")
                    page.set_viewport_size({"width": 360, "height": 800})
                page.add_init_script("""const testOffset = sessionStorage.getItem('deck-test-offset');
                  if (testOffset !== null) Math.random = () => Number(testOffset);""")
                page.evaluate("sessionStorage.setItem('deck-test-offset','0')")
                page.reload()
                expect(page.locator("#refresh-today")).to_have_count(0)
                initial = page.locator(".deck-content h2").inner_text()
                page.evaluate("sessionStorage.setItem('deck-test-offset','0.8')")
                page.reload()
                expect(page.locator(".deck-content h2")).not_to_have_text(initial)
                page.evaluate("sessionStorage.removeItem('deck-test-offset')")
                before_change = len(requests)
                for _ in range(4):
                    previous_title = page.locator(".deck-content h2").inner_text()
                    page.locator(".deck-content h2").click()
                    expect(page.locator(".deck-content h2")).not_to_have_text(previous_title)
                assert not any(method != "GET" and "/api/" in u for method,u in requests[before_change:])
                title = page.locator(".deck-content h2").inner_text()
                navigate(page, "history")
                page.locator(".empty-page").wait_for()
                navigate(page, "today")
                expect(page.locator(".deck-content h2")).to_have_text(title)
                for selector in [".deck-face", "#start-today", "#preview-today", "#cover-settings"]:
                    touch_swipe(page, page.locator(selector), 86, 1)
                    expect(page.locator(".deck-content h2")).to_have_text(title)
                    expect(page.locator("#sheet")).to_be_hidden()
                    assert not live_creates
                title = page.locator(".deck-content h2").inner_text()
                page.locator("#custom-topic").click()
                custom = page.locator("#custom-form")
                custom.locator("[name=mode]").select_option("everyday")
                expect(custom.locator("textarea")).to_have_attribute(
                    "placeholder", re.compile("餐厅")
                )
                custom.locator("textarea").fill("我在餐厅点餐")
                custom.locator("[type=submit]").click()
                expect(custom.locator("[data-custom-status]")).to_contain_text(
                    "OPENAI_API_KEY"
                )
                expect(custom.locator("textarea")).to_have_value("我在餐厅点餐")
                page.locator("[data-dismiss]").click()
                page.locator("#fav").click()
                expect(page.locator("#fav")).to_have_attribute("aria-pressed", "true")
                for mode in ("phd", "everyday", "ielts"):
                    page.locator(f".catalog-modes [data-choice={mode}]").click()
                    expect(page.locator(f".catalog-modes [data-choice={mode}]")).to_have_attribute("aria-pressed", "true")
                    page.locator("#preview-today").click()
                    expect(page.locator("#sheet [data-start]")).to_be_visible()
                    expect(page.locator("#sheet [data-save]")).to_have_count(0)
                    page.locator("[data-dismiss]").click()
                page.locator(".all-topics").click()
                page.locator("#favorites-only").click()
                expect(page.locator(".scenario-tile")).to_have_count(1)
                page.locator("#search").fill("zz_nonexistent")
                expect(page.locator("#tiles")).to_contain_text("没有匹配")
                page.locator("[data-pref=mode] [data-choice=phd]").click()
                expect(page.locator("#search")).to_have_value("zz_nonexistent")
                page.locator("[data-pref=mode] [data-choice=ielts]").click()
                navigate(page, "settings/prefs")
                expect(page.locator("#s-voice option")).to_have_count(12)
                page.locator("#s-voice").select_option("willow")
                page.locator("#s-pace").select_option("slow")
                page.locator("#s-vocabulary").fill("Bayesian calibration")
                page.locator("#settings-form button[type=submit]").click()
                expect(page.locator("#toast")).to_contain_text("设置已保存")
                page.reload()
                expect(page.locator("#s-voice")).to_have_value("willow")
                expect(page.locator("#s-vocabulary")).to_have_value(
                    "Bayesian calibration"
                )
                navigate(page, "settings/profile")
                page.locator("[data-add]").click()
                fact = page.locator(".fact").last
                fact.locator("textarea").fill("我的测试资料，供本人确认。")
                fact.locator("select").select_option("preliminary")
                fact.locator("[type=checkbox]").check()
                page.locator("#profile-form button[type=submit]").click()
                expect(page.locator("#toast")).to_contain_text("面试资料已保存")
                navigate(page, "settings")
                expect(
                    page.get_by_role("heading", name="我的", exact=True)
                ).to_be_visible()
                page.get_by_text("填写余额", exact=True).click()
                page.locator("#account-credit").fill("12.34")
                page.get_by_role("button", name="保存余额", exact=True).click()
                expect(
                    page.get_by_role("heading", name="$12.34", exact=True)
                ).to_be_visible()
                page.reload()
                expect(
                    page.get_by_role("heading", name="$12.34", exact=True)
                ).to_be_visible()
                page.get_by_text("重新校准余额", exact=True).click()
                page.get_by_role("button", name="清除记录", exact=True).click()
                expect(
                    page.get_by_role("heading", name="设置起始余额", exact=True)
                ).to_be_visible()
                expect(page.locator(".usage-summary")).to_contain_text("本应用记录")
                check_width(page)
                navigate(page, "today")
                page.locator("#cover-settings").click()
                settings = page.locator("#deck-settings-form")
                settings.locator("[name=minutes]").select_option("5")
                settings.locator("[type=submit]").click()
                expect(page.locator(".deck-time")).to_contain_text("5 分钟")
                page.locator("[data-pref=mode] [data-choice=phd]").click()
                expect(page.locator("[data-choice=phd]")).to_have_attribute(
                    "aria-pressed", "true"
                )
                page.locator("#cover-settings").click()
                expect(settings.locator("[name=style]")).to_have_count(0)
                settings.locator("[name=minutes]").select_option("10")
                expect(settings.locator("[name=minutes]")).to_be_visible()
                settings.locator("[type=submit]").click()
                expect(page.locator(".deck-time")).to_contain_text("10 分钟")
                page.locator("#start-today").click()
                page.locator("[data-conversation]").click()
                expect(page.locator(".sf-live")).to_be_visible()
                expect(page.locator("[data-id=start]")).to_have_count(0)
                expect(page.locator("[data-id=pause]")).to_be_disabled()
                check_width(page)
                original_route = page.url
                page.locator("[data-id=addKey]").click()
                fake_key = "sk-proj-" + secrets.token_hex(20)
                page.locator("#api-key").fill(fake_key)
                page.locator("#api-key-form [type=submit]").click()
                expect(page.locator("[data-id=addKey]")).to_be_hidden()
                assert page.url == original_route
                navigate(page, "settings")
                expect(page.locator(".key-panel")).to_contain_text("已保存在服务器")
                page.locator("[data-key-edit]").click()
                expect(page.locator("#api-key")).to_have_value("")
                page.locator("[data-dismiss]").click()
                assert fake_key not in page.evaluate(
                    "JSON.stringify([localStorage,sessionStorage])"
                )
                assert fake_key not in page.request.get(origin + "/api/export").text()
                page.locator("[data-key-delete]").click()
                page.locator("[data-confirm]").click()
                expect(page.locator(".key-panel")).to_contain_text("还未连接")
                navigate(page, "history")
                expect(page.locator(".record-list .row-action")).to_have_count(1)
                live_count = len(live_creates)
                page.locator(".record-list .row-action").click()
                expect(page.locator("h1")).to_have_text("练习详情")
                expect(page.locator(".transcript-panel")).to_be_visible()
                assert len(live_creates) == live_count
                page.locator("[data-resume]").click()
                expect(page.locator(".sf-live")).to_be_visible()
                assert page.url == original_route
                navigate(page, "history")
                trash = page.locator("[data-record-delete]")
                expect(trash).to_be_visible()
                trash.click()
                page.locator("[data-cancel]").click()
                expect(page.locator(".record-entry")).to_have_count(1)
                row = page.locator(".record-entry").first
                touch_swipe(page, row, 106, 2)
                expect(page.locator(".swipe-record.revealed")).to_have_count(0)
                touch_swipe(page, row, -106, 2)
                remove = page.locator(".swipe-record.revealed .swipe-delete")
                if screenshots := os.getenv("SPEAKFLOW_SCREENSHOTS"):
                    page.screenshot(path=Path(screenshots) / "history-reveal-360.png", animations="disabled")
                remove.click()
                expect(page.locator(".record-entry")).to_have_count(0)
                assert page.request.get(origin + "/api/attempts").json() == []
                # Paused and ended records use the same read-only row gesture.
                for action, heading in [("pause_practice", "练习详情"),("finish_practice", "练后复盘")]:
                    record=page.evaluate("""async ([action,origin]) => {
                      const {api}=await import('/common.js');
                      const a=await api('/api/attempts','POST',{scenario_id:'seed-ielts-map-guided'});
                      await api('/api/attempts/'+a.id+'/actions','POST',
                                {action,version:a.version,operation_id:'fixture-'+a.id});
                      return a.id;
                    }""",[action,origin])
                    navigate(page, "today")
                    navigate(page, "history")
                    card=page.locator('[data-record="'+record+'"]')
                    live_count=len(live_creates)
                    card.locator(".row-action").click()
                    expect(page.locator("h1")).to_have_text(heading)
                    assert len(live_creates)==live_count
                    if action=="pause_practice":
                        expect(page.locator("[data-resume]")).to_have_text("继续练习")
                    else:
                        expect(page.locator("[data-resume]")).to_have_count(0)
                        expect(page.locator("[data-redo]").last).to_be_visible()
                    navigate(page, "history")
                    card.locator("[data-record-delete]").click()
                    page.locator("[data-confirm]").click()
                    expect(card).to_have_count(0)
                    assert page.request.get(origin+"/api/attempts/"+record).status==404
                for end_choice in ("直接退出", "复盘"):
                    navigate(page, "today")
                    page.locator("#start-today").click()
                    page.locator("[data-conversation]").click()
                    page.locator("[data-id=orb]").click()
                    expect(page.locator(".sf-live")).to_have_attribute("data-captions", "open")
                    touch_swipe(page, page.locator("[data-id=captionBox]"), 0, -85)
                    expect(page.locator("[data-id=transcript]")).to_be_hidden()
                    start_requests = len(requests)
                    page.locator("[data-id=finish]").click()
                    page.get_by_role("button", name=end_choice, exact=True).click()
                    if end_choice == "直接退出":
                        expect(page.locator("[data-conversation]")).to_be_visible()
                        assert page.request.get(origin + "/api/attempts").json() == []
                        assert not any("/feedback" in url for _,url in requests[start_requests:])
                    else:
                        expect(page.locator("h1")).to_have_text("练后复盘")
                        assert page.request.get(origin + "/api/attempts").json()[0]["status"] == "finished"
                        page.wait_for_function("document.querySelector('#feedback-status')?.innerText.length > 0")
                navigate(page, "settings/data")
                expect(page.locator("[data-signout]")).to_be_visible()
                page.evaluate("async()=>{await navigator.serviceWorker.ready}")
                page.reload()
                page.wait_for_function("!!navigator.serviceWorker.controller")
                paths = page.evaluate(
                    "async()=>{const c=await caches.open((await caches.keys()).find(k=>k.startsWith('speakflow-shell-')));return (await c.keys()).map(r=>new URL(r.url).pathname)}"
                )
                assert "/index.html" in paths and not any(
                    p.startswith("/api/") for p in paths
                )
                # A card written by an earlier release can still be read and cleared.
                page.evaluate("""title=>localStorage.setItem('speakflow.offline.lesson',
                    JSON.stringify({title,question:'How do you get there?'}))""", title)
                ctx.set_offline(True)
                page.reload()
                expect(page.locator("h1")).to_have_text("当前处于离线状态")
                expect(page.locator(".offline")).to_contain_text(title)
                ctx.set_offline(False)
                navigate(page, "settings/data")
                page.locator("[data-signout]").click()
                expect(page.locator("#login-form")).to_be_visible()
                assert not page.evaluate(
                    "localStorage.getItem('speakflow.offline.lesson')"
                )
                page.set_viewport_size({"width": 1280, "height": 820})
                check_width(page)
                assert not live_creates, live_creates
                assert not failures, failures
                bundled_startup(browser, origin, password)
                browser.close()
                print(
                    "PASS: 360px shell, login/password, card-tap shuffle, left-swipe deletion without confirmation, favorites, search, profile, settings, in-place server key save/removal, no-key live entry, history, offline PWA cache, logout and desktop layout."
                )
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=12)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def bundled_startup(browser, origin, password):
    context = browser.new_context(
        viewport={"width": 390, "height": 844},
        is_mobile=True,
        has_touch=True,
        user_agent="Mozilla/5.0 SpeakFlowAndroid/1 SpeakFlowWorkspace/1 SpeakFlowBundled/1",
        service_workers="block",
    )
    page = context.new_page()
    cdp = context.new_cdp_session(page)
    cdp.send("Emulation.setSafeAreaInsetsOverride", {"insets": {"top": 40}})
    pending = []
    page.route("**/api/me?preferences=true", lambda route: pending.append(route))
    page.goto(origin, wait_until="domcontentloaded")
    card = page.locator(".deck-content h2")
    expect(card).to_be_visible(timeout=2500)
    assert page.locator(".today-heading").bounding_box()["y"] == 15
    title = card.inner_text()
    assert pending, "The home card must render while authentication is still pending"
    pending[0].continue_()
    expect(page.locator("[data-home-connection] button")).to_be_visible()
    expect(card).to_have_text(title)
    page.locator('.mobile-nav a[href="#/history"]').click()
    expect(page.get_by_role("heading", name="练习记录")).to_be_visible()
    assert page.locator(".page-heading").bounding_box()["y"] == 52
    expect(page.locator('.layout[data-page="history"] [data-connect-account]')).to_be_visible()
    navigate(page, "today")
    page.get_by_role("link", name="查看全部场景").click()
    expect(page.locator(".scenario-tile").first).to_be_visible()
    navigate(page, "today")
    page.locator("[data-home-connection] button").click()
    page.locator("#password").fill(password)
    page.unroute("**/api/me?preferences=true")
    page.locator("#login-form [type=submit]").click()
    expect(page.locator("#start-today")).to_be_visible()
    expect(page.get_by_role("link", name="查看全部场景")).to_be_visible()
    with page.expect_response(lambda res: "/api/scenarios?" in res.url):
        page.reload(wait_until="domcontentloaded")
    expect(page.locator("[data-home-connection] a")).to_be_visible()
    check_width(page)
    page.wait_for_function("""() => ['/api/attempts?summary=true', '/api/podcasts',
      '/api/usage', '/api/openai-key'].every(url => localStorage.getItem('speakflow.page.v1:' + url))
    """)
    page.evaluate("""() => {
      for (const key of Object.keys(localStorage).filter(k => k.startsWith('speakflow.page.v1:'))) {
        const saved = JSON.parse(localStorage[key]);
        saved.savedAt -= 60000;
        localStorage[key] = JSON.stringify(saved);
      }
    }""")
    delayed = []
    page.route(
        lambda url: url.split("?")[0].rsplit("/", 1)[-1] in ("attempts", "usage", "openai-key", "podcasts"),
        lambda route: delayed.append(route),
    )
    page.reload(wait_until="domcontentloaded")
    expect(page.locator(".deck-face")).to_be_visible()
    for tab, content in (
        ("history", ".record-list, .empty-page"),
        ("settings", ".balance-panel"),
        ("listen", ".listen-filters"),
    ):
        page.locator(f'.mobile-nav a[href="#/{tab}"]').click()
        expect(page.locator(content)).to_be_visible(timeout=2500)
    assert delayed, "First response for returning tabs must not be needed after a cold reload"
    for request in delayed:
        request.continue_()
    page.unroute_all(behavior="wait")
    android_back_stack(page)
    context.close()


def android_back_stack(page):
    history_length = page.evaluate("history.length")
    for tab in ("today", "listen", "history", "settings", "today"):
        page.locator(f'.mobile-nav a[href="#/{tab}"]').click()
        assert page.evaluate("window.speakflowBack()") is False, tab
        assert page.evaluate("history.length") == history_length, tab

    page.locator("#start-today").click()
    conversation = page.locator("[data-conversation]")
    expect(conversation).to_be_visible()
    preparation_hash = page.evaluate("location.hash")
    assert preparation_hash.startswith("#/prepare/")
    conversation.click()
    expect(page.locator(".sf-live")).to_be_visible()
    assert page.evaluate("window.speakflowBack()") is True
    page.wait_for_function("hash => location.hash === hash", arg=preparation_hash)
    expect(conversation).to_be_visible()
    assert page.evaluate("window.speakflowBack()") is True
    page.wait_for_function("location.hash === '#/today'")
    assert page.evaluate("window.speakflowBack()") is False


def check_width(page):
    assert (
        page.evaluate("document.documentElement.scrollWidth")
        <= page.viewport_size["width"]
    ), "Horizontal overflow"


def navigate(page, target):
    page.evaluate("hash=>{location.hash=hash}", "#/" + target)


if __name__ == "__main__":
    run()
