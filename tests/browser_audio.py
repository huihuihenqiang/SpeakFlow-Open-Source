"""Local Chromium WebRTC regression. Optional dependency: playwright and Chromium.

Run: CHROMIUM_PATH=/usr/bin/chromium python tests/browser_audio.py
A test-only browser peer substitutes for the upstream service. No network API key
or physical microphone/speaker is used. The application controller and audio
gate come from web/ unchanged. This does not measure handset stop latency.
"""

import functools
import json
import os
import shutil
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def run():
    handler = functools.partial(Handler, directory=str(ROOT))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as pw:
            chrome = pw.chromium.launch(
                executable_path=os.getenv("CHROMIUM_PATH") or shutil.which("chromium"),
                args=[
                    "--use-fake-device-for-media-stream",
                    "--use-fake-ui-for-media-stream",
                    "--autoplay-policy=no-user-gesture-required",
                ],
                headless=True,
            )
            ctx = chrome.new_context(
                permissions=["microphone"], viewport={"width": 360, "height": 780}
            )
            # A local TCP TURN relay is optional on networks that restrict host ICE.
            if relay := os.getenv("TEST_TURN_URL"):
                ice = {
                    "urls": [relay],
                    "username": os.getenv("TEST_TURN_USER", "fixture"),
                    "credential": os.getenv(
                        "TEST_TURN_PASSWORD", "local-audio-loop-test"
                    ),
                }
                ctx.add_init_script(
                    "window.localTestIce = "
                    + json.dumps({"iceServers": [ice], "iceTransportPolicy": "relay"})
                )
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route(
                "**/art/voice-sky.webp",
                lambda r: r.fulfill(
                    path=str(ROOT / "web/art/voice-sky.webp"), content_type="image/webp"
                ),
            )
            page.goto(f"http://127.0.0.1:{httpd.server_port}/tests/browser_audio.html")
            assert page.locator("[data-id=start]").count() == 0
            # SDP/data-channel establishment alone cannot open either app audio path.
            page.wait_for_function("fixture.waiting")
            early = page.evaluate("fixture.inspect(0)")
            assert (
                early["muted"]
                and not early["attached"]
                and not early["micEnabled"]
                and page.evaluate("fixture.peers[0].remoteDescription === null")
            ), early
            page.evaluate("fixture.authorize()")
            page.wait_for_function("fixture.started(0)")
            page.wait_for_function("fixture.toneAt(0,440)")
            assert not page.evaluate("!!fixture.extraHandshake")
            page.wait_for_function("fixture.microphoneActive(0)")
            if destination := os.getenv("SPEAKFLOW_AUDIO_SCREENSHOT"):
                path = Path(destination)
                page.screenshot(path=path.with_name("orb-" + path.name))
            page.evaluate("""() => {
                const send=(type,id,delta)=>fixture.channel.send(JSON.stringify({type,event_id:id,delta,start_ms:1000,end_ms:1600}));
                send('session.input_transcript.delta','test-u','A table for two,');
                send('session.input_transcript.delta','test-u2',' please.');
                send('session.output_transcript.delta','test-a','Inside or on the terrace?');
            }""")
            page.click("[data-id=orb]")
            page.wait_for_selector("[data-id=transcript]:visible")
            page.locator(".sf-user p", has_text="A table for two, please.").wait_for()
            page.locator(".sf-coach p", has_text="Inside or on the terrace?").wait_for()
            # The full transcript exposes both meters; idle or hidden canvases do no work.
            page.click("[data-id=drawer]")
            page.wait_for_function("""() => {
              const c = document.querySelector('[data-id=coachMeter]');
              return c.width && Array.from(c.getContext('2d').getImageData(0,0,c.width,c.height).data).some(v => v > 0);
            }""")
            page.click("[data-id=dismiss]")
            page.wait_for_function("document.querySelector('[data-id=meters]').hidden")
            if dest := os.getenv("SPEAKFLOW_AUDIO_SCREENSHOT"):
                path = Path(dest)
                for w in (360, 390, 430):
                    page.set_viewport_size({"width": w, "height": 844})
                    page.screenshot(path=path.with_name("chat-" + str(w) + ".png"))
                page.set_viewport_size({"width": 360, "height": 780})
            # Heartbeats and steady audio levels must not replace control glyphs,
            # caption paragraphs or RTP receivers.
            page.evaluate("""() => {
              window.stableNodes = ['[data-id=mic] svg', '.sf-user p', '.sf-coach p']
                .map(selector => [selector, document.querySelector(selector)]);
            }""")
            page.wait_for_timeout(1200)
            assert page.evaluate("stableNodes.every(([s,n])=>document.querySelector(s)===n)")
            mic = page.locator("[data-id=mic]")
            box = mic.bounding_box()
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            page.mouse.down()
            page.wait_for_timeout(650)
            assert mic.get_attribute("aria-pressed") == "false"
            assert page.evaluate("fixture.toneAt(0,440) && fixture.inspect(0).micEnabled")
            page.mouse.up()
            mic.click()  # Return to the original state after the normal release click.
            assert mic.get_attribute("aria-pressed") == "false"
            mic.click()
            assert mic.get_attribute("aria-pressed") == "true"
            page.wait_for_timeout(1100)  # A heartbeat must preserve the local mute.
            muted = page.evaluate("fixture.inspect(0)")
            assert not muted["micEnabled"] and not muted["paused"] and muted["remoteEnabled"], muted
            assert page.evaluate("fixture.toneAt(0,440) && fixture.peers.length===1 && !fixture.actions.length")
            mic.click()
            assert mic.get_attribute("aria-pressed") == "false"
            initial = page.evaluate("fixture.receivedSamples(0)")
            page.wait_for_function(
                "async n => (await fixture.receivedSamples(0)) > n + 1000", arg=initial
            )
            assert page.evaluate("fixture.inspect(0).micEnabled && fixture.toneAt(0,440)")
            page.click("[data-id=pause]")
            page.wait_for_function("fixture.inspect(0).closed")
            page.get_by_role("button", name="继续").click()
            page.wait_for_function("fixture.started(1)")
            page.wait_for_function("fixture.toneAt(1,880)")
            final = page.evaluate("fixture.inspect(0)")
            assert (
                final["muted"]
                and final["paused"]
                and not final["attached"]
                and final["closed"]
            ), final
            # A partial FFT window at tone onset spreads energy across unrelated bins.
            # Compare steady-state bands after at least one full 2048-sample window.
            page.wait_for_function(
                "fixture.windowIsFresh && fixture.silentAt(0) && fixture.bandLevel(1,440) < -65"
            )
            assert page.evaluate(
                "fixture.peers[1].getReceivers()[0].track.id !== fixture.peers[0].getReceivers()[0].track.id"
            )
            # The obsolete oscillator continues generating 440Hz until the fixture is cleaned up.
            assert page.evaluate(
                "fixture.tones[0].frequency.value === 440 && fixture.tones[1].frequency.value === 880"
            )
            page.evaluate("""() => {
                fixture.caption = (id, delta, start, end) => fixture.channel.send(JSON.stringify({
                    type:'session.output_transcript.delta', event_id:id, delta, start_ms:start, end_ms:end
                }));
                fixture.caption('second-open','Your seat is ready',1000,1100);
            }""")
            sentence = page.locator(".sf-coach p", has_text="Your seat is ready")
            sentence.wait_for()
            page.evaluate("fixture.endTone(1)")
            page.wait_for_function("fixture.silentAt(1)")
            page.wait_for_timeout(100)
            page.evaluate("fixture.caption('second-tail', ', by the window overlooking the street.', 1100, 1200)")
            page.locator(".sf-coach p", has_text="Your seat is ready, by the window overlooking the street.").wait_for(timeout=2000)
            page.click("[data-id=back]")
            page.locator("[data-id=transcript]").wait_for(state="hidden")
            page.click("[data-id=orb]")
            assert page.evaluate("fixture.peers.length") == 2
            page.click("[data-id=pause]")
            page.wait_for_function("fixture.inspect(1).closed")
            assert not errors, errors
            print(
                json.dumps(
                    {
                        "passed": True,
                        "browser": chrome.version,
                        "mode": "local WebRTC + synthetic audio",
                        "old_tone_hz": 440,
                        "new_tone_hz": 880,
                        "mute_only_disables_input": True,
                        "no_long_press_action": True,
                        "unmute_resumes_input_in_same_session": True,
                        "fresh_sink_excludes_old_tone": True,
                        "closed_on_pause": True,
                        "received_late_caption_after_rtp_silence": True,
                    },
                    ensure_ascii=False,
                )
            )
            chrome.close()
    finally:
        httpd.shutdown()
        httpd.server_close()


if __name__ == "__main__":
    run()
