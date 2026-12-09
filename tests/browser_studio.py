"""Verify the current-caption video podcast, camera cuts and audio-only fallback."""

import sys
from types import SimpleNamespace

from playwright.sync_api import expect

import browser_learning as suite


def puppet_motion(page):
    # Inspect actual decoded frames. A whole-image pan would move the static set too.
    return page.evaluate("""async () => {
      const src=document.querySelector('.film-shot:not([hidden]) video').currentSrc;
      const v=document.createElement('video'); v.muted=true; v.preload='auto';
      const ready=new Promise((ok,err)=>{v.onloadeddata=ok;v.onerror=err;});v.src=src;await ready;
      const canvas=document.createElement('canvas');canvas.width=960;canvas.height=540;
      const ctx=canvas.getContext('2d',{willReadFrequently:true});
      async function pixels(t){
        const seeked=new Promise(ok=>v.addEventListener('seeked',ok,{once:true}));
        v.currentTime=t; await seeked; ctx.drawImage(v,0,0,960,540);
        return ctx.getImageData(0,0,960,540).data;
      }
      const a=await pixels(.02), b=await pixels(1.7);
      function changed(x,y,w,h){
        let hits=0;
        for(let j=y;j<y+h;j++)for(let i=x;i<x+w;i++){
          const at=(j*960+i)*4;
          if(Math.max(...[0,1,2].map(c=>Math.abs(a[at+c]-b[at+c])))>16) hits++;
        }
        return hits/(w*h);
      }
      v.removeAttribute('src');v.load();
      return {emma:changed(129,40,220,178),hand:changed(26,204,114,126),
              alex:changed(596,40,178,201),set:changed(431,86,79,165)};
    }""")


def stage(page, origin, snap):
    # Model an old episode with a pause and an unrecognized guest in the stored timeline.
    def with_gap(route):
        response = route.fetch()
        ep = response.json()
        ep["turns"][0]["end"] = 7.2
        ep["turns"].append(
            {"start": 22, "end": 23, "speaker": "Guest", "text": "Thanks."}
        )
        ep["turns"][2]["end"] = 21.8
        route.fulfill(response=response, json=ep)

    page.route("**/api/podcasts/library-hours", with_gap)
    page.goto(origin + "/#/listen")
    page.locator(".episode-cover").click()
    film = page.locator("[data-stage]")
    caption = page.locator(".listen-transcript p")
    play = page.locator("[data-play]")
    audio = page.locator("audio")
    expect(page.locator("button[data-mode]")).to_have_count(2)
    expect(page.locator("[data-camera]")).to_have_count(0)
    page.locator("button[data-mode=podcast]").click()
    suite.wait_until(page, "document.querySelector('audio')?.readyState>=1")
    audio.evaluate("a=>a.currentTime=0")
    expect(film).to_have_attribute("data-shot", "wide")
    suite.wait_until(
        page, "document.querySelector('.film-shot:not([hidden]) img').naturalWidth>0"
    )
    expect(caption).to_have_count(1)
    snap("studio-wide")
    pending_video = []
    page.route("**/studio/host-v2-room.mp4", lambda route: pending_video.append(route), times=1)
    play.click()
    expect(film).to_have_attribute("data-speaker", "Emma")
    video = film.locator(".film-shot:not([hidden]) video")
    poster = film.locator(".film-shot:not([hidden]) img")
    expect(video).to_have_css("opacity", "0")
    expect(poster).to_be_visible()
    assert video.evaluate("v => v.poster === v.previousElementSibling.src && !v.controls")
    for _ in range(20):
        if pending_video:
            break
        page.wait_for_timeout(25)
    assert pending_video, "The first camera frame must be tested with a delayed response"
    pending_video[0].continue_()
    expect(video).to_have_attribute("data-frame-ready", "true")
    expect(video).to_have_css("opacity", "1")
    play.click()
    expect(video).to_have_css("opacity", "0")
    expect(poster).to_be_visible()
    assert poster.evaluate("img => img.complete && img.naturalWidth > 0")
    play.click()
    expect(video).to_have_attribute("data-frame-ready", "true")
    motion = puppet_motion(page)
    assert min(motion["emma"], motion["alex"], motion["hand"]) > 0.035, motion
    assert motion["set"] < 0.02, motion
    cuts = page.evaluate("""async () => {
      const id = location.hash.split('/').pop();
      const ep = await fetch('/api/podcasts/' + id).then(r => r.json());
      const {planShots} = await import('/host-film.mjs');
      return planShots(ep.turns, ep.id);
    }""")
    assert {cut["name"] for cut in cuts} == {"emma", "alex"}
    assert sum(cut["stop"] - cut["start"] for cut in cuts) <= 24 * 0.3 + 0.001
    for cut in cuts:
        audio.evaluate("(a,t)=>a.currentTime=t", (cut["start"] + cut["stop"]) / 2)
        expect(film).to_have_attribute("data-shot", cut["name"])
        expect(film).to_have_attribute("data-speaker", cut["name"].title())
        expect(page.locator(".listen-transcript [data-speaker]")).to_have_text(
            cut["name"].title()
        )
        suite.wait_until(
            page,
            "document.querySelector('.film-shot:not([hidden]) img')?.naturalWidth>0",
        )
        expect(caption).not_to_be_empty()
        snap("studio-" + cut["name"])
    # Seeking backwards and forwards must immediately reevaluate the actual speaker.
    play.click()
    expect(film).to_have_attribute("data-speaker", "")
    for t, name in [(14, "Alex"), (5, "Emma"), (8, "Alex")]:
        audio.evaluate("(a,t)=>a.currentTime=t", t)
        expect(page.locator(".listen-transcript [data-speaker]")).to_have_text(name)
        expect(film).to_have_attribute("data-speaker", "")
    audio.evaluate("a=>a.currentTime=7.38")
    expect(film).to_have_attribute("data-shot", "wide")
    expect(caption).to_be_hidden()
    play.click()
    expect(film).to_have_attribute("data-speaker", "")
    expect(film).to_have_attribute("data-speaker", "Alex", timeout=2000)
    audio.evaluate("a=>a.currentTime=22.2")
    expect(page.locator(".listen-transcript [data-speaker]")).to_have_text("Guest")
    expect(film).to_have_attribute("data-speaker", "")
    expect(film).to_have_attribute("data-shot", "wide")
    assert page.evaluate("""async () => {
        const {cueAt} = await import('/host-film.mjs');
        const turns = [{start:0,end:2},{start:1,end:3},{start:5,end:7}];
        return [cueAt(turns,0),cueAt(turns,1.5),cueAt(turns,2),cueAt(turns,4),cueAt(turns,7)].join() === '0,-1,1,-1,-1';
    }""")
    audio.evaluate("a=>a.currentTime=1")
    expect(film).to_have_attribute("data-shot", "wide")
    expect(caption).to_contain_text("Books")
    if play.get_attribute("aria-label") == "暂停节目":
        play.click()
    page.locator("button[data-mode=audio]").click()
    expect(film).to_be_hidden()
    assert page.locator("video").evaluate_all("videos=>videos.every(v=>v.paused)")
    snap("studio-audio")
    video_requests = []
    page.on(
        "request",
        lambda req: (
            video_requests.append(req.url) if req.url.endswith(".mp4") else None
        ),
    )
    page.reload()
    expect(page.locator("button[data-mode=audio]")).to_have_attribute(
        "aria-pressed", "true"
    )
    play.click()
    suite.wait_until(page, "!document.querySelector('audio').paused")
    expect(page.locator("video")).to_have_count(0)
    assert not video_requests
    play.click()
    page.emulate_media(reduced_motion="reduce")
    page.locator("button[data-mode=podcast]").click()
    play.click()
    expect(film).to_be_visible()
    assert page.locator("video").evaluate_all("videos=>videos.every(v=>v.paused)")
    snap("studio-reduced-motion")
    page.locator("[data-more]").click()
    page.locator("button[data-captions]").click()
    expect(page.locator(".listen-transcript")).to_be_hidden()
    page.locator("[data-more]").click()
    page.locator("button[data-captions]").click()
    expect(page.locator(".listen-transcript")).to_be_visible()
    # A broken image must leave the original programme and captions usable.
    page.route("**/studio/host-*.webp", lambda route: route.abort())
    page.reload()
    expect(page.locator("button[data-mode=audio]")).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(page.locator("[data-status]")).to_contain_text("纯音频")
    play.click()
    suite.wait_until(page, "!document.querySelector('audio').paused")
    expect(caption).to_be_visible()


if __name__ == "__main__":
    suite.exercise_player = stage
    suite.exercise_preparation = lambda *_: None
    suite.run(SimpleNamespace(output=sys.argv[1] if len(sys.argv) > 1 else None))
