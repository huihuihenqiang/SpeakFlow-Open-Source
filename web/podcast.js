import {
  api,
  at,
  busy,
  confirmAction,
  esc,
  icon,
  idPath,
  modal,
  pageRead,
  pageSnapshot,
  rememberPodcastPosition,
  toast,
} from "./common.js";

import { cueAt, hostFilm } from "./host-film.mjs";

const media = "/api/podcasts";
const covers = {
  news: "rail",
  tech: "observatory",
  campus: "campus",
  overheard: "trattoria",
  life: "kyoto",
  stories: "reading",
};
const names = {
  news: "Daily News",
  tech: "AI & Tech",
  campus: "Campus Life",
  overheard: "Overheard",
  life: "Daily Life",
  stories: "Interesting Stories",
};
const levels = {
  foundation: "基础",
  standard: "标准",
  advanced: "进阶",
  challenge: "进阶",
};
const clock = (seconds) => {
  const n = Math.floor(Math.max(0, Number(seconds) || 0));
  return Math.floor(n / 60) + ":" + String(n % 60).padStart(2, "0");
};
const cover = (ep) =>
  ep.coverUrl || "/art/" + (covers[ep.channel] || "reading") + ".webp";
const pending = (ep) => ["queued", "script", "audio"].includes(ep.status);
const stage = (ep) =>
  ({
    queued: "正在排队",
    script: "正在编写节目",
    audio: "正在合成语音 " + (ep.completed || 0) + "/" + (ep.total || "…"),
    failed: "生成未完成 · 点击重试",
  })[ep.status] || "";
const title = (ep) => ep.title || names[ep.channel] || "今日播客";
const detail = (ep) =>
  [
    names[ep.channel],
    levels[ep.level] || ep.level,
    ep.duration ? clock(ep.duration) : null,
  ]
    .filter(Boolean)
    .join(" · ");
function episodeTile(ep) {
  return `<button type="button" class="episode-row" data-episode="${esc(ep.id)}" ${pending(ep) ? "disabled" : ""}><img alt="" loading="lazy" src="${esc(cover(ep))}"><span><small>${esc(ep.date || "")} · ${esc(detail(ep))}</small><strong lang="en">${esc(title(ep))}</strong><span>${esc(ep.status === "ready" ? ep.description : stage(ep))}</span></span>${pending(ep) ? "" : icon("chevron")}</button>`;
}
function generationForm(channels, open) {
  const d = modal(
    "生成新节目",
    `<form class="episode-form"><label>栏目<select name="channel">${channels.map((c) => `<option value="${esc(c.id)}">${esc(c.title)}</option>`).join("")}</select></label><p class="fineprint">生成文稿和双人语音会使用 API 额度。生成后可反复播放。</p><button class="btn primary" type="submit">生成节目</button><p role="status"></p></form>`,
  );
  const form = d.querySelector("form"),
    requestId = crypto.randomUUID();
  form.onsubmit = (e) => {
    e.preventDefault();
    void busy(form.querySelector("button"), async () => {
      try {
        const ep = await api(media, "POST", {
          channel: form.elements.channel.value,
          request_id: requestId,
        });
        if (d.open && form.isConnected) {
          d.close();
          open();
        }
      } catch (error) {
        form.querySelector("[role=status]").textContent = error.message;
      }
    });
  };
}

export function listenPage(root, ctx, id) {
  let disposed = false,
    timer = 0,
    detachAudio = null,
    filter = "",
    dailyError = "";
  let librarySnapshot = "",
    libraryDrawn = false;
  const layout = root.closest(".layout");
  const valid = () => !disposed && root.isConnected;
  const open = (key) => ctx.go("/listen/" + idPath(key));
  const later = (fn) => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (valid()) void fn();
    }, 2500);
  };
  function failed(e) {
    if (!valid()) return;
    libraryDrawn = false;
    root.innerHTML = `<h1>播客</h1><p role="alert">${esc(e.message)}</p><button class="btn secondary" data-retry>重试</button>`;
    at(root, "[data-retry]", () => (id ? episode() : library(true)));
  }
  function renderLibrary(data) {
      const episodes = data.episodes || [];
      const today = episodes.find((e) => e.daily && e.date === data.today);
      const featured =
        today?.status === "failed"
          ? episodes.find((e) => e.status === "ready") || today
          : today;
      const resume = episodes.find(
        (e) =>
          e.status === "ready" && e.position > 0 && e.position < e.duration - 1,
      );
      function draw(revealFilter = false) {
        if (!valid()) return;
        const scroll = root.querySelector(".listen-filters")?.scrollLeft || 0;
        const focusedChannel = document.activeElement?.dataset.channel;
        const subset = episodes.filter((e) => !filter || e.channel === filter);
        root.innerHTML = `<section class="listen-view"><header class="listen-title"><h1>播客</h1><button type="button" class="btn secondary" data-new>${icon("plus")}生成节目</button></header>
        ${featured ? `<button class="episode-cover" data-episode="${esc(featured.id)}" ${pending(featured) ? "disabled" : ""}><img alt="" src="${esc(cover(featured))}">${featured.status === "ready" ? `<span class="cover-preview"><img src="/studio/host-v2-room.webp" alt=""></span>` : ""}<span class="episode-cover-copy"><small>${featured === today ? "今日推荐" : "最近可听"} · ${esc(names[featured.channel] || "")}</small><strong lang="en">${esc(title(featured))}</strong><span>${esc(featured.status === "ready" ? featured.description : "")}</span><b>${featured.status === "ready" ? "播放 · " + clock(featured.duration) : esc(stage(featured))}</b></span></button>` : `<section class="listen-welcome"><img src="/art/rail.webp" alt=""><div><h2>今日播客</h2><p role="status">${esc(dailyError || (ctx.me.configured ? "每天一期，两位主持人陪你听英语。" : "添加 API Key 后即可生成今天的节目。"))}</p>${ctx.me.configured ? '<button class="textbtn" data-daily>获取今日节目</button>' : '<a class="textbtn" href="#/settings/budget">设置 API Key →</a>'}</div></section>`}
        ${featured && today && featured !== today ? `<button class="listen-resume" data-episode="${esc(today.id)}"><span>今日节目尚未完成 · ${esc(title(today))}</span><b>重试生成</b></button>` : ""}
        ${resume ? `<button class="listen-resume" data-episode="${esc(resume.id)}"><span>继续收听 · ${esc(title(resume))}</span><b>${clock(resume.position)} →</b></button>` : ""}
        <div class="listen-section"><h2>节目库</h2><span>${episodes.length} 期</span></div><div class="listen-filters" aria-label="按栏目筛选">${[{ id: "", title: "全部" }, ...data.channels].map((c) => `<button aria-pressed="${filter === c.id}" data-channel="${esc(c.id)}">${esc(c.title)}</button>`).join("")}</div>
        <div class="episode-list">${subset.length ? subset.map(episodeTile).join("") : '<p class="listen-empty">这个栏目还没有节目。</p>'}</div></section>`;
        const strip = root.querySelector(".listen-filters");
        strip.scrollLeft = scroll;
        const selectedChannel = strip.querySelector("[aria-pressed=true]");
        if (revealFilter) {
          const delta =
            selectedChannel.getBoundingClientRect().left -
            strip.getBoundingClientRect().left;
          if (delta < 0) strip.scrollLeft += delta;
          else if (delta + selectedChannel.offsetWidth > strip.clientWidth)
            strip.scrollLeft +=
              delta + selectedChannel.offsetWidth - strip.clientWidth;
        }
        if (focusedChannel !== undefined)
          selectedChannel.focus({ preventScroll: true });
        for (const b of strip.children)
          b.onclick = () => {
            filter = b.dataset.channel;
            draw(true);
          };
        for (const b of root.querySelectorAll("[data-episode]"))
          b.onclick = () => {
            const entry = episodes.find((e) => e.id === b.dataset.episode);
            if (entry?.status === "ready") open(entry.id);
            if (entry?.status === "failed")
              void busy(b, async () => {
                await api(
                  media + "/" + idPath(entry.id) + "/retry",
                  "POST",
                  {},
                );
                await library(false);
              });
          };
        at(root, "[data-new]", () =>
          generationForm(data.channels, () => library(false)),
        );
        at(root, "[data-daily]", () => library(true));
      }
      const snapshot = JSON.stringify(data);
      if (!libraryDrawn || librarySnapshot !== snapshot) {
        draw();
        libraryDrawn = true;
        librarySnapshot = snapshot;
      }
    return {episodes, today, draw};
  }
  async function library(generate = false) {
    if (!valid()) return;
    const cached = pageSnapshot(media);
    if (cached && !libraryDrawn) renderLibrary(cached);
    try {
      const data = await pageRead(media, {
        force: cached?.episodes.some(pending),
      });
      if (!valid()) return;
      const {episodes, today, draw} = renderLibrary(data);
      if (generate && !today && ctx.me.configured) {
        try {
          const ep = await api(media + "/daily", "POST", {});
          if (ep && valid()) return library(false);
          if (!ep && valid()) {
            dailyError = "今天的节目已删除。可以选择栏目生成其他节目。";
            draw();
          }
        } catch (e) {
          dailyError = e.message;
          draw();
        }
      }
      if (episodes.some(pending)) later(library);
    } catch (e) {
      if (!libraryDrawn) failed(e);
    }
  }
  async function episode() {
    const base = media + "/" + idPath(id);
    try {
      const ep = await pageRead(base);
      if (!valid()) return;
      layout?.classList.add("reading-podcast");
      if (ep.status !== "ready") {
        ctx.go("/listen", { replace: true });
        return;
      }
      root.innerHTML = `<section class="podcast-reader">
        <header class="reader-header"><button type="button" data-back aria-label="返回节目库">${icon("back")}</button><div class="reader-title"><span>${esc(names[ep.channel] || "播客")}</span><h1 lang="en">${esc(title(ep))}</h1></div><button type="button" data-more aria-label="更多节目选项"><span aria-hidden="true">•••</span></button></header>
        <div class="reader-body" data-player></div></section>`;
      const box = root.querySelector("[data-player]");
      at(root, "[data-back]", () => ctx.back("/listen"));
      at(root, "[data-more]", () => {
        const sources = (ep.sources || []).filter((s) =>
          /^https:\/\//i.test(s.url),
        );
        const handoff =
          ep.status === "ready" &&
          /SpeakFlowAndroid\/1/.test(navigator.userAgent);
        const info = modal(
          title(ep),
          `<div class="reader-info"><p>${esc(names[ep.channel] || "")} · ${esc(ep.date)} · AI 合成语音${ep.fictional ? " · 虚构情景" : ""}</p>${ep.description ? "<p>" + esc(ep.description) + "</p>" : ""}
          <p>Emma 与 Alex 是原创定格风格的虚构主持人。节目音轨决定谁在发言，嘴部表情随声音强弱与音色变化。</p><button class="textbtn" data-captions>${box.dataset.captions === "off" ? "显示英文字幕" : "隐藏英文字幕"}</button>
          ${sources.length ? "<h3>本期来源</h3>" + sources.map((s) => `<a target="_blank" rel="noopener noreferrer" href="${esc(s.url)}">${esc(s.name)} · ${esc(s.date)}</a>`).join("") : ""}
          ${handoff ? '<button class="btn secondary" data-background>后台播放</button>' : ""}
          ${pending(ep) ? "" : '<button class="textbtn" data-delete>删除本期节目</button>'}</div>`,
        );
        at(info, "[data-captions]", () => {
          box.dispatchEvent(new Event("togglecaptions"));
          info.close();
        });
        at(info, "[data-background]", () => {
          info.close();
          box.dispatchEvent(new Event("backgroundplay"));
        });
        at(info, "[data-delete]", async () => {
          const closed = new Promise((resolve) =>
            info.addEventListener("close", resolve, { once: true }),
          );
          info.close();
          await closed;
          if (
            valid() &&
            (await confirmAction(
              "删除本期节目？",
              "本期音频、字幕和收听进度将一起删除。",
              "删除节目",
            ))
          ) {
            await api(base, "DELETE");
            if (valid()) ctx.back("/listen");
          }
        });
      });
      detachAudio = player(box, ep, base);
    } catch (e) {
      failed(e);
    }
  }
  root.innerHTML =
    '<section class="listen-view"><h1>播客</h1><p role="status">正在读取节目…</p></section>';
  if (id) void episode();
  else void library(true);
  return () => {
    disposed = true;
    layout?.classList.remove("reading-podcast");
    clearTimeout(timer);
    detachAudio?.();
  };
}

function player(box, ep, base) {
  box.innerHTML = `<audio preload="metadata"></audio>
    <div class="film-mode" role="group" aria-label="播放模式"><button type="button" data-mode="podcast" aria-pressed="true">${icon("video")}播客</button><button type="button" data-mode="audio" aria-pressed="false">${icon("headphone")}纯音频</button></div>
    <div class="film-frame" data-stage><canvas data-performance aria-hidden="true"></canvas></div>
    <div class="film-audio-cover" hidden><img alt="" decoding="async"></div>
    <section class="listen-transcript" aria-label="当前英文字幕"><article class="current"><header><span data-speaker></span><time data-cue-time></time><button type="button" data-repeat aria-label="重听本句">${icon("retry")}重听</button></header><p data-lookup lang="en"></p></article></section>
    <footer class="reader-dock"><p role="status" data-status></p><div class="reader-progress"><span data-time>${clock(ep.position)}</span><input class="listen-track" type="range" min="0" max="${ep.duration}" step=".1" value="${ep.position || 0}" aria-label="播放进度"><span>${clock(ep.duration)}</span></div>
    <div class="listen-controls"><select data-rate aria-label="播放速度">${[0.75, 1, 1.25, 1.5].map((v) => `<option value="${v}" ${v === 1 ? "selected" : ""}>${v}×</option>`).join("")}</select><button type="button" data-jump="-10" aria-label="后退10秒">${icon("skipBack")}</button><button type="button" class="listen-play" data-play aria-label="播放节目">${icon("play")}</button><button type="button" data-jump="10" aria-label="前进10秒">${icon("skipAhead")}</button></div></footer>`;
  const audio = box.querySelector("audio"),
    bar = box.querySelector("input"),
    play = box.querySelector("[data-play]");
  const status = box.querySelector("[data-status]"),
    transcript = box.querySelector(".listen-transcript");
  const events = new AbortController();
  const on = (el, type, fn) =>
    el.addEventListener(type, fn, { signal: events.signal });
  const modeButtons = [...box.querySelectorAll("[data-mode]")];
  const art = box.querySelector(".film-audio-cover");
  const speaker = box.querySelector("[data-speaker]"),
    cueTime = box.querySelector("[data-cue-time]");
  const words = transcript.querySelector("[data-lookup]"),
    replay = box.querySelector("[data-repeat]");
  let last = Number(ep.position) || 0,
    lastSent = last,
    saving = Promise.resolve(),
    activeTurn = -1;
  let restored = false,
    replayEnd = null,
    boundaryTimer = 0,
    mode = "podcast";
  const film = hostFilm(
    box.querySelector("[data-stage]"),
    audio,
    ep.turns,
    ep.id,
    () => {
      selectMode("audio", false);
      status.textContent = "摄影棚画面暂不可用，已切换到纯音频。";
    },
  );
  function selectMode(value, remember = true) {
    mode = value;
    box.dataset.mode = mode;
    for (const b of modeButtons)
      b.setAttribute("aria-pressed", String(b.dataset.mode === mode));
    art.hidden = mode !== "audio";
    if (!art.hidden && !art.firstElementChild.getAttribute("src"))
      art.firstElementChild.src = cover(ep);
    film.setMode(mode === "podcast");
    if (remember) {
      try {
        localStorage.setItem("speakflow.podcast.mode", mode);
      } catch {}
    }
  }
  try {
    mode =
      localStorage.getItem("speakflow.podcast.mode") === "audio"
        ? "audio"
        : "podcast";
  } catch {}
  for (const b of modeButtons)
    b.onclick = () => {
      status.textContent = "";
      selectMode(b.dataset.mode);
      if (mode === "podcast" && !audio.paused) film.gesture();
    };
  on(box, "togglecaptions", () => {
    transcript.hidden = !transcript.hidden;
    box.dataset.captions = transcript.hidden ? "off" : "on";
  });
  selectMode(mode, false);
  function save() {
    if (!restored) return saving;
    const position = Math.max(0, Number(audio.currentTime) || 0);
    if (Math.abs(position - lastSent) < 0.15) return saving;
    lastSent = position;
    rememberPodcastPosition(base, position);
    saving = saving
      .then(() => api(base + "/progress", "PUT", { position }))
      .catch(() => {
        if (lastSent === position) lastSent = -1;
        status.textContent = "收听进度尚未同步，可恢复网络后重试。";
      });
    return saving;
  }
  const seek = (time) => {
    replayEnd = null;
    if (audio.readyState) {
      audio.currentTime = Math.max(0, Math.min(time, ep.duration));
      sync(true);
    }
  };
  const start = () => {
    film.gesture();
    return audio.play().catch(() => {
      status.textContent = "播放未成功，请检查网络后再点播放。";
    });
  };
  on(audio, "loadedmetadata", () => {
    if (!restored) {
      seek(last >= ep.duration - 1 ? 0 : last);
      restored = true;
    }
  });
  function sync(forceSeek = false) {
    const now = audio.currentTime;
    if (replayEnd !== null && now >= replayEnd - 0.015) {
      replayEnd = null;
      audio.pause();
    }
    bar.value = now;
    bar.style.setProperty("--progress", (100 * now) / ep.duration + "%");
    box.querySelector("[data-time]").textContent = clock(now);
    if (Math.abs(now - lastSent) > 5) save();
    const i = cueAt(ep.turns, now);
    const cue = ep.turns[i];
    transcript.querySelector("article").hidden = !cue;
    if (i !== activeTurn) {
      activeTurn = i;
      words.textContent = cue?.text || "";
      speaker.textContent = cue?.speaker || "";
      cueTime.textContent = cue ? clock(cue.start) : "";
      transcript.scrollTop = 0;
      replay.dataset.seek = String(i);
    }
    film.sync(forceSeek);
    clearTimeout(boundaryTimer);
    if (!audio.paused && !document.hidden) {
      const boundary = Math.min(
        replayEnd ?? Infinity,
        cue?.end ?? ep.turns.find(t => t.start > now)?.start ?? ep.duration,
      );
      const wait = ((boundary - now) / audio.playbackRate) * 1000;
      if (wait > 0 && Number.isFinite(wait))
        boundaryTimer = setTimeout(() => sync(), wait + 8);
    }
  }
  on(audio, "timeupdate", () => sync());
  on(audio, "seeked", () => sync(true));
  on(audio, "ratechange", () => sync());
  on(audio, "loadedmetadata", () => sync(true));
  for (const event of ["play", "pause", "ended"])
    on(audio, event, () => sync());
  sync();
  on(audio, "play", () => {
    play.innerHTML = icon("pause");
    play.setAttribute("aria-label", "暂停节目");
  });
  on(audio, "pause", () => {
    play.innerHTML = icon("play");
    play.setAttribute("aria-label", "播放节目");
    save();
  });
  on(audio, "error", () => {
    status.textContent = "音频暂时无法读取，请检查网络。";
  });
  play.onclick = () => {
    replayEnd = null;
    return audio.paused ? start() : audio.pause();
  };
  bar.oninput = () => seek(Number(bar.value));
  bar.onchange = save;
  for (const b of box.querySelectorAll("[data-jump]"))
    b.onclick = () => seek(audio.currentTime + Number(b.dataset.jump));
  box.querySelector("[data-rate]").onchange = (e) => {
    audio.playbackRate = Number(e.target.value);
  };
  on(box, "backgroundplay", () => {
    audio.pause();
    void save();
    if (events.signal.aborted) return;
    const query = new URLSearchParams({
      id: ep.id,
      start: String(audio.currentTime || 0),
      title: title(ep),
      speed: String(audio.playbackRate),
    });
    location.href = "speakflow-audio://play?" + query;
  });
  replay.onclick = () => {
    const cue = ep.turns[activeTurn];
    if (!cue) return;
    seek(cue.start);
    replayEnd = cue.end;
    void start();
    sync(true);
  };
  on(document, "speakflow:wordlookup", () => audio.pause());
  on(document, "visibilitychange", () => {
    if (document.hidden) save();
  });
  on(window, "pagehide", save);
  const session = navigator.mediaSession;
  const handlers = {
    play: start,
    pause: () => audio.pause(),
    seekbackward: () => seek(audio.currentTime - 10),
    seekforward: () => seek(audio.currentTime + 10),
    seekto: (e) => seek(e.seekTime),
  };
  if (session && typeof MediaMetadata === "function") {
    session.metadata = new MediaMetadata({
      title: title(ep),
      artist: "Emma & Alex",
      album: names[ep.channel] || "SpeakFlow",
      artwork: [{ src: cover(ep) }],
    });
    for (const [name, fn] of Object.entries(handlers)) {
      try {
        session.setActionHandler(name, fn);
      } catch {}
    }
  }
  audio.src = ep.audioUrl || base + "/audio";
  return () => {
    save();
    events.abort();
    clearTimeout(boundaryTimer);
    film.dispose();
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    if (session) {
      session.metadata = null;
      for (const name of Object.keys(handlers)) {
        try {
          session.setActionHandler(name, null);
        } catch {}
      }
    }
  };
}
