"""Mobile UI regression for learning and listening. Uses a temporary database.

Podcast episodes, transcripts and quiet test WAVs are fixtures, not OpenAI output.
Word TTS quality, locked-screen playback and device audio need a phone.
Run with: SPEAKFLOW_PYTHON=.venv/bin/python python tests/browser_learning.py [screenshots]
"""

import argparse
import io
import json
import math
import os
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

EPISODES = (
    (
        "library-hours",
        "campus",
        "When the library stays open late",
        "在图书馆的闭馆铃声响起前，两位同学聊起了自己的阅读习惯。",
    ),
    (
        "station-cafe",
        "life",
        "A tiny café at the station",
        "一杯咖啡和一段意外的旅途对话。",
    ),
    ("train-story", "stories", "The night train home", "一段关于回家路上的小故事。"),
)
SCENE = "seed-ielts-map-guided"
READING = {
    "phrase": [
        "find my bearings",
        "take a shortcut",
        "follow a paper map",
        "turn the corner",
        "a familiar landmark",
    ],
    "sentence": [
        "I am improving my sense of direction.",
        "I usually look at the street signs first.",
        "A paper map helps me see the whole route.",
        "I prefer to ask someone who knows the area.",
        "Once I spot the station I can find my way home.",
    ],
    "passage": [
        "When I visit a new neighbourhood, I look for a familiar landmark first. A tall building or an old clock tower helps me remember where I started.",
        "I once walked past a turning on the way to the museum. A shopkeeper drew a quick map and pointed out a quiet route.",
        "I carry a small map when I travel because I like seeing how the streets fit together. It also helps when my phone runs out of power.",
    ],
}
TURNS = [
    {"speaker": "Emma", "text": "Books help me find new ideas.", "start": 0, "end": 8},
    {
        "speaker": "Alex",
        "text": "I am improving my reading one page at a time.",
        "start": 8,
        "end": 16,
    },
    {
        "speaker": "Emma",
        "text": "Do you have a quiet place to read on campus?",
        "start": 16,
        "end": 24,
    },
]


def test_wave(seconds):
    stream = io.BytesIO()
    with wave.open(stream, "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        tone = b"".join(
            struct.pack("<h", int(50 * math.sin(2 * math.pi * i * 220 / 8000)))
            for i in range(8000)
        )
        wav.writeframes(tone * seconds)
    return stream.getvalue()


def seed():
    from server import database, learning, preparation, speech
    from server.core import db, get_settings

    database.initialize()
    with db() as c:
        items = [
            {"kind": kind, "text": text}
            for kind, lines in READING.items()
            for text in lines
        ]
        c.execute(
            "INSERT INTO preparations VALUES (?,?,?,?,?)",
            ("owner", SCENE, 1, preparation.signature([]), json.dumps(items)),
        )
        # Local synthetic WAV fixture in the production verified-cache schema.
        ident,voice,*_=speech.clip_spec("owner",items[0]["text"])
        c.execute("INSERT INTO speech_clips(user_id,id,voice,duration,wav,verified) VALUES(?,?,?,?,?,1)",
                  ("owner",ident,voice,3,test_wave(3)))
        day = str(learning.today(get_settings("owner")))
        for index, (eid, channel, title, description) in enumerate(EPISODES):
            c.execute(
                """INSERT INTO podcast_episodes
                (id,user_id,request_id,day,is_daily,channel,level,created_at,status,script,title,description,completed,total,duration,position)
                VALUES (?,'owner',?,?,?,?,?,?,'ready',?,?,?,3,3,24,?)""",
                (
                    eid,
                    eid,
                    day,
                    int(index == 0),
                    channel,
                    "standard",
                    time.time() - index,
                    json.dumps({"turns": TURNS, "sources": []}),
                    title,
                    description,
                    3 if index == 0 else 0,
                ),
            )
            c.execute("INSERT INTO podcast_audio VALUES (?,?)", (eid, test_wave(24)))


def tap_word(page, area, word):
    area.scroll_into_view_if_needed()
    point = area.evaluate(
        """(el, word) => {
      const n=el.firstChild, i=n.textContent.indexOf(word);
      if (i<0) throw Error(word+' not found');
      const range=new Range(); range.setStart(n,i); range.setEnd(n,i+word.length);
      const r=range.getClientRects()[0]; return [r.x+r.width/2,r.y+r.height/2];
    }""",
        word,
    )
    page.touchscreen.tap(*point)


def assert_dictionary(page, text, word, lemma):
    from playwright.sync_api import expect

    tap_word(page, text, word)
    sheet = page.get_by_role("dialog", name="英文单词释义")
    expect(sheet.locator("h2")).to_have_text(word)
    expect(sheet.locator("[data-entry]")).to_contain_text("ECDICT")
    expect(sheet.locator("[data-entry]")).to_contain_text(lemma)
    return sheet


def wait_until(page, expression):
    deadline = time.monotonic() + 5
    while not page.evaluate(expression):
        if time.monotonic() > deadline:
            raise AssertionError(expression)
        page.wait_for_timeout(40)


def exercise_player(page, origin, snap):
    from playwright.sync_api import expect

    page.goto(origin + "/#/listen")
    tiles = page.locator(".episode-row")
    expect(tiles).to_have_count(3)
    snap("podcast-library")
    page.locator("[data-channel=life]").click()
    expect(tiles).to_have_count(1)
    expect(tiles).to_contain_text("A tiny café")
    filters = page.locator(".listen-filters")
    # The selected control should stay on screen after the list redraws.
    selected = filters.locator("[aria-pressed=true]")
    selected_visible = selected.evaluate("""el=>{const r=el.getBoundingClientRect(),p=el.parentElement.getBoundingClientRect();
       return r.left>=p.left-1 && r.right<=p.right+1;}""")
    assert selected_visible, "The selected channel scrolled out of the viewport"
    page.locator("[data-channel=news]").click()
    expect(page.locator(".listen-empty")).to_be_visible()
    filters.locator("[data-channel='']").click()
    page.locator("[data-new]").click()
    expect(page.locator(".episode-form option")).to_have_count(6)
    page.locator("[data-dismiss]").click()
    page.locator(".episode-cover").click()
    audio = page.locator("audio")
    wait_until(page, "document.querySelector('audio')?.readyState>=1")
    seek = page.get_by_role("slider", name="播放进度")
    expect(page.locator(".listen-transcript")).to_be_visible()
    play = page.locator("[data-play]")
    play.click()
    expect(play).to_have_attribute("aria-label", "暂停节目")
    wait_until(page, "document.querySelector('audio').currentTime>.25")
    play.click()
    expect(play).to_have_attribute("aria-label", "播放节目")
    assert audio.evaluate("a=>a.paused")
    seek.scroll_into_view_if_needed()
    rect = seek.bounding_box()
    page.mouse.move(rect["x"] + 12, rect["y"] + rect["height"] / 2)
    page.mouse.down()
    page.mouse.move(
        rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2, steps=8
    )
    page.mouse.up()
    assert 10 < audio.evaluate("a=>a.currentTime") < 14, (
        "Dragging the seek bar must move the audio"
    )

    def set_progress(seconds):
        seek.evaluate(
            """(el,value) => {el.value=value;el.dispatchEvent(new Event('input'));
          el.dispatchEvent(new Event('change'));}""",
            seconds,
        )

    set_progress(9)
    wait_until(page, "Math.abs(document.querySelector('audio').currentTime-9)<.4")
    page.locator("[data-jump='10']").click()
    wait_until(page, "Math.abs(document.querySelector('audio').currentTime-19)<.4")
    page.locator("[data-jump='-10']").click()
    wait_until(page, "Math.abs(document.querySelector('audio').currentTime-9)<.4")
    page.get_by_label("播放速度").select_option("1.5")
    assert audio.evaluate("a=>a.playbackRate") == 1.5
    expect(page.locator("article.current [data-lookup]")).to_contain_text("improving")
    expect(page.locator(".listen-transcript [data-lookup]")).to_have_count(1)
    set_progress(16)
    expect(page.locator("[data-repeat]")).to_have_attribute("data-seek","2")
    set_progress(9)
    page.locator("[data-repeat]").click()
    expect(page.locator("article.current")).to_contain_text("improving")
    snap("podcast-player")
    expect(play).to_have_attribute("aria-label", "暂停节目")
    line = page.locator(".listen-transcript [data-lookup]")
    sheet = assert_dictionary(page, line, "improving", "improve")
    assert audio.evaluate("a=>a.paused"), "A dictionary tap must pause the podcast"
    snap("podcast-dictionary")
    # Headless Linux may not have any local English speech voice.
    sheet.get_by_role("button", name="朗读单词").click()
    page.touchscreen.tap(5, 5)
    expect(sheet).to_have_count(0)
    expect(page.locator(".listen-transcript")).to_be_visible()
    # Leave room for Chromium's fractional-second seek precision.
    set_progress(12.2)
    page.locator("[data-back]").click()
    expect(page.locator(".listen-resume")).to_contain_text("0:12")
    page.locator(".listen-resume").click()
    wait_until(
        page, "Math.abs((document.querySelector('audio')?.currentTime ?? 0)-12.2)<.4"
    )
    page.locator("[data-more]").click()
    page.locator("[data-delete]").click()
    page.locator("[data-cancel]").click()
    expect(play).to_be_visible()


def exercise_preparation(page, origin, snap):
    from playwright.sync_api import expect

    # The first public test phrase is preverified in this isolated database.
    # Uncached bytes use a local transport fixture, never an external provider.
    audio_requests, cache_reads = [], []
    def provide_clip(route):
        audio_requests.append(route.request.post_data_json)
        route.fulfill(content_type="audio/wav",body=test_wave(2))
    def track(response):
        if "/revisions/" in response.url and response.url.endswith(".wav"):
            cache_reads.append(response.status)
    page.on("response",track)
    page.route("**/api/preparations/*/audio.wav",provide_clip)
    page.goto(origin+"/#/prepare/"+SCENE)
    expect(page.locator(".prep-line")).to_have_count(5)
    expect(page.locator("[data-all]")).to_have_text("全部连读")
    assert page.locator(".prep-audio, [data-seek], [data-speed]").count()==0
    tabs,all_button=page.locator(".prep-tabs").bounding_box(),page.locator("[data-all]").bounding_box()
    assert abs(tabs["y"]-all_button["y"])<8 and all_button["x"]>=tabs["x"]+tabs["width"]
    snap("preparation-phrases")
    first=page.locator("[data-play='0']")
    first.click()
    expect(first).to_have_attribute("aria-label","暂停短语："+READING["phrase"][0])
    first.click()
    assert cache_reads==[200] and not audio_requests
    page.locator("[data-section=sentence]").click()
    expect(page.locator(".prep-line")).to_have_count(5)
    first=page.locator("[data-play='5']")
    first.click()
    expect(first).to_have_attribute("aria-label","暂停句型："+READING["sentence"][0])
    sheet=assert_dictionary(page,page.locator(".prep-line p").first,"improving","improve")
    expect(first).to_have_attribute("aria-label","朗读句型："+READING["sentence"][0])
    sheet.get_by_role("button",name="关闭词典").click()
    first.click()
    first.click()
    page.locator("[data-section=passage]").click()
    expect(page.locator(".prep-line")).to_have_count(3)
    page.locator("[data-play='10']").click()
    expect(page.locator("[data-play='10']")).to_have_attribute("aria-label","暂停段落："+READING["passage"][0])
    page.locator("[data-play='10']").click()
    page.locator("[data-section=sentence]").click()
    page.locator("[data-play='5']").click()
    page.locator("[data-play='5']").click()
    assert [c["index"] for c in audio_requests]==[5,10]
    page.locator("[data-section=passage]").click()
    snap("preparation-passages")
    page.locator("[data-all]").click()
    expect(page.locator("[data-all]")).to_have_text("暂停连读")
    expect(page.locator("[data-play='1']")).to_have_attribute("aria-label","暂停短语："+READING["phrase"][1],timeout=7000)
    page.locator("[data-all]").click()
    expect(page.locator("[data-all]")).to_have_text("继续连读")
    assert cache_reads==[200] and [c["index"] for c in audio_requests]==[5,10,1]
    snap("preparation-controls")
    page.locator("[data-conversation]").click()
    expect(page.locator(".sf-live")).to_be_visible()
    page.goto(origin+"/#/listen")
    page.unroute("**/api/preparations/*/audio.wav")
    page.remove_listener("response",track)


def run(args):
    from playwright.sync_api import sync_playwright

    server_python = os.path.abspath(os.getenv("SPEAKFLOW_PYTHON", sys.executable))
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        port = reserve.getsockname()[1]
        reserve.close()
        origin = f"http://localhost:{port}"
        pw = secrets.token_urlsafe(24)
        env = os.environ | {
            "DATABASE_PATH": f"{tmp}/app.sqlite",
            "APP_PASSWORD": pw,
            "COOKIE_SECURE": "false",
            "OPENAI_API_KEY": "",
            "PUBLIC_ORIGIN": origin,
        }
        subprocess.run(
            [server_python, __file__, "--seed"], env=env, cwd=ROOT, check=True
        )
        proc = subprocess.Popen(
            [
                server_python,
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
                if proc.poll() is not None:
                    raise RuntimeError("server exited")
                try:
                    with urlopen(origin + "/healthz", timeout=0.5):
                        break
                except OSError:
                    time.sleep(0.1)
            with sync_playwright() as pw_api:
                browser = pw_api.chromium.launch(
                    executable_path=os.getenv("CHROMIUM_PATH")
                    or shutil.which("chromium"),
                    args=["--no-sandbox"],
                )
                for width in (360, 390, 430):
                    ctx = browser.new_context(
                        viewport={"width": width, "height": 844},
                        is_mobile=True,
                        has_touch=True,
                        locale="zh-CN",
                        service_workers="block",
                    )
                    page = ctx.new_page()
                    errors = []
                    page.on("pageerror", lambda e, found=errors: found.append(str(e)))
                    page.goto(origin)
                    page.locator("#password").fill(pw)
                    page.locator("#login-form button[type=submit]").click()
                    page.locator("#start-today").wait_for()

                    def snap(name, page=page, width=width):
                        page.evaluate("document.fonts.ready")
                        assert (
                            page.evaluate("document.documentElement.scrollWidth")
                            <= width + 1
                        ), (width, name)
                        if args.output:
                            path = Path(args.output)
                            path.mkdir(parents=True, exist_ok=True)
                            page.screenshot(
                                path=path / f"{name}-{width}.png", animations="disabled"
                            )

                    exercise_player(page, origin, snap)
                    exercise_preparation(page, origin, snap)
                    assert not errors, errors
                    ctx.close()
                    print(f"PASS {width}px", flush=True)
                browser.close()
        finally:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", nargs="?")
    parser.add_argument("--seed", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    seed() if args.seed else run(args)
