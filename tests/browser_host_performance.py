"""Exercise facial motion with the real bundled two-host conversation.

Run with `python tests/browser_host_performance.py` and Playwright/Chromium installed.
No OpenAI key or running application server is required.
"""

import json
import os
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
from threading import Thread

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "mobile/app/src/main/assets/builtin"
HTML = """<!doctype html>
<meta charset=utf-8><style>figure{width:480px;height:270px;position:relative}
img,canvas{position:absolute;inset:0;width:100%;height:100%}</style>
<figure><img src="/studio/host-v2-room.webp"><canvas></canvas></figure>
<button>Play</button><audio preload="auto"></audio>
<script type=module>
import {createHostPerformance} from '/host-performance.mjs';
const audio=document.querySelector('audio'),canvas=document.querySelector('canvas');
// Memory-backed fixture provides byte-addressable seeks on SimpleHTTPRequestHandler.
audio.src=URL.createObjectURL(await (await fetch('/episode.m4a')).blob());
const cueList=(await (await fetch('/episode.json')).json()).lines;
const currentHost=()=>cueList.find(c=>audio.currentTime>=c.start && audio.currentTime<c.end)?.speaker ?? null;
let analyser,gain;
window.samples=[];window.expressions=[];window.camera='wide';
const draw=CanvasRenderingContext2D.prototype.drawImage;
CanvasRenderingContext2D.prototype.drawImage=function(image,...args){
  if(image.src?.includes('/host-v2-expressions.webp')){
    const row=args[1]/144;
    const shape=row%7,kind=shape<5?'mouth':shape===5?'blink':'brow',who=row<7?'Emma':'Alex';
    const draw={speaker:who,time:audio.currentTime,pose:args[0]/208,shape,alpha:this.globalAlpha,kind,view:window.camera};
    if(kind==='mouth') samples.push(draw);
    else expressions.push(draw);
  }
  return draw.call(this,image,...args);
};
window.rig=createHostPerformance(canvas,{
  audio,frame:()=>document.querySelector('img'),shot:()=>window.camera,
  analyser:()=>analyser,speaker:currentHost,
});
window.isClear=()=>!canvas.getContext('2d').getImageData(0,0,canvas.width,canvas.height).data.some((x,i)=>i%4===3 && x>0);
window.resets=[];
for(const e of ['pause','seeking','waiting']) audio.addEventListener(e,()=>resets.push([e,isClear()]));
document.querySelector('button').onclick=async()=>{
  const ctx=new AudioContext(); await ctx.resume(); analyser=ctx.createAnalyser(); analyser.fftSize=1024; analyser.smoothingTimeConstant=0;
  gain=ctx.createGain(); ctx.createMediaElementSource(audio).connect(gain); gain.connect(analyser);
  analyser.connect(ctx.destination); window.gain=gain;
  audio.currentTime=0; await audio.play();
};
window.player=audio;
</script>"""


class Fixture(SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(HTML.encode())
        else:
            super().do_GET()

    def translate_path(self, path):
        if path in ("/episode.m4a", "/episode.json"):
            return str(BUNDLE / path[1:])
        return super().translate_path(path)

    def log_message(self, *_):
        pass


def exercise(page, address, cues):
    page.goto(address)
    page.wait_for_function("typeof rig !== 'undefined' && player.readyState>=2")
    assert page.locator("figure img").evaluate("i=>i.decode().then(()=>i.naturalWidth>0)")
    assert page.evaluate("isClear()"), "Paused poster should have no motion layer."
    page.locator("button").click()
    page.wait_for_function("samples.filter(s=>s.speaker==='Emma').length>8")
    first, second = cues[:2]
    assert first["speaker"] == "Emma" and second["speaker"] == "Alex" and first["end"] < second["start"]
    page.evaluate("(time)=>player.currentTime=time", first["end"] - .25)
    page.wait_for_function("(time)=>player.currentTime>time && samples.some(s=>s.speaker==='Alex')", arg=second["start"]+.6)
    assert abs(page.evaluate("player.currentTime") - (second["start"]+.6)) < .45
    actual = page.evaluate("samples")
    assert len({s["pose"] for s in actual}) >= 3
    assert len({s["shape"] for s in actual if s["alpha"] > .1}) >= 3, "Real dialogue should blend multiple lip shapes."
    assert any(.02 < s["alpha"] < .98 for s in actual), "Should interpolate levels."
    for sample in actual:
        t = sample["time"]
        assigned = [c["speaker"] for c in cues if c["start"] <= t < c["end"]]
        assert assigned == [sample["speaker"]], (sample, assigned)
    assert not any(first["end"] <= s["time"] < second["start"] for s in actual)

    page.evaluate("player.currentTime=.55")
    page.wait_for_function("samples.at(-1).speaker==='Emma' && samples.at(-1).time<2")
    page.evaluate("camera='alex'; rig.refresh()")
    # Emma is still speaking. A shot of the listening Alex cannot receive her jaw.
    page.wait_for_timeout(140)
    assert not page.evaluate("samples.some(s=>s.view==='alex')")
    page.evaluate("camera='emma'; rig.refresh()")
    page.wait_for_function("samples.some(s=>s.speaker==='Emma' && s.view==='emma')")
    page.evaluate("camera='wide'; rig.refresh()")
    page.evaluate("gain.gain.value=0")
    page.wait_for_timeout(200)
    before = page.evaluate("samples.length")
    page.wait_for_timeout(260)
    assert page.evaluate("samples.length") == before, "Silent waveform must close the mouth."

    page.evaluate("gain.gain.value=1; player.muted=true")
    page.wait_for_timeout(130)
    assert page.evaluate("samples.length") == before
    page.evaluate("player.muted=false")
    page.wait_for_function("(n)=>samples.length>n", arg=before)
    page.evaluate("player.pause()")
    assert page.evaluate("isClear()")
    assert all(clear for _, clear in page.evaluate("resets")), "Clear before presenting a seek or pause."
    page.evaluate("rig.dispose()")
    assert page.evaluate("isClear()")


def main():
    with (BUNDLE / "episode.json").open() as source:
        cues = json.load(source)["lines"]
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(Fixture, directory=str(ROOT / "web"))
    )
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as tool:
            with tool.chromium.launch(
                executable_path=os.getenv("CHROMIUM_PATH") or shutil.which("chromium"),
                args=["--no-sandbox"],
            ) as browser:
                page = browser.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                exercise(page, f"http://127.0.0.1:{server.server_port}", cues)
                assert not errors, errors
    finally:
        server.shutdown()
        server.server_close()
    print("PASS real two-host waveform, cue gap, camera-to-speaker binding, seeking, silent input, mute, pause and disposal")


if __name__ == "__main__":
    main()
