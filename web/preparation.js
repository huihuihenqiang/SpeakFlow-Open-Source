import {api, esc, icon, idPath} from "./common.js";
import {beginConversation} from "./practice-home.js";

const sections = {phrase: "短语", sentence: "句型", passage: "段落"};
const pauseIcon = '<svg class="icon" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="7" y="5" width="3" height="14" rx="1"/><rect x="14" y="5" width="3" height="14" rx="1"/></svg>';
export function preparation(root, ctx, sid, reviewItem) {
  const endpoint = "/api/preparations/" + idPath(sid);
  let scene = {id: sid}, reader = null, section = "phrase";
  let selected = -1, continuous = false, wantsPlay = false, alive = true, sequence = 0;
  let loaded = "", generating = false, leaving = false;
  const clipRequests = new Map();
  const buffers = new Map();
  let verified = new Set(), editionController = new AbortController();
  const audio = new Audio();
  audio.preload = "auto";
  root.innerHTML = `<article class="prep-page">
    <header class="prep-heading"><button data-back class="textbtn">${icon("back")} 今日练习</button>
    <div class="prep-meta"><span>练前素材</span><span>${icon("clock")} 约 5 分钟</span></div>
    <h1 data-title>练前素材</h1><p data-question lang="en" data-lookup></p></header>
    <div class="prep-actions"><button data-conversation class="btn primary">${icon("mic")} 跳过，直接对话</button>
    <button data-generate class="textbtn" hidden>${icon("retry")} 重新生成</button></div>
    <p data-progress class="prep-message" role="status">正在读取素材…</p>
    <div data-reader hidden>
      <div class="prep-toolbar">
        <div class="prep-tabs" role="group" aria-label="素材类型">${Object.entries(sections).map(([k,v]) => `<button data-section="${k}" aria-pressed="${k==="phrase"}">${v}</button>`).join("")}</div>
        <button data-all class="prep-read-all" aria-pressed="false"></button>
      </div>
      <p data-audio-status class="prep-audio-status" role="status"></p>
      <div class="prep-items" data-items></div>
    </div></article>`;
  const $ = name => root.querySelector("[data-" + name + "]");
  const connected = () => alive && root.isConnected;

  function message(text) {
    $("progress").textContent = text;
    $("progress").hidden = !text;
  }
  function renderItems() {
    if (!reader) return;
    for (const b of root.querySelectorAll("[data-section]")) {
      b.setAttribute("aria-pressed", String(b.dataset.section === section));
    }
    $("items").innerHTML = reader.items.map((entry, i) => {
      if (entry.kind !== section) return "";
      const content = '<p lang="en" data-lookup>' + esc(entry.text) + '</p>';
      const playButton = '<button data-play="' + i + '" class="prep-circle"></button>';
      if (section === "passage") {
        return '<div class="prep-line prep-passage" data-line="' + i + '">' + playButton + content + '</div>';
      }
      return '<div class="prep-line" data-line="' + i + '">' + content + playButton + '</div>';
    }).join("");
    controls();
  }
  function controls() {
    if (!reader || !connected()) return;
    for (const b of root.querySelectorAll("[data-play]")) {
      const i = Number(b.dataset.play), active = i === selected;
      const playing = active && wantsPlay;
      b.closest("[data-line]").classList.toggle("current", active);
      b.innerHTML = playing ? pauseIcon : icon("play");
      b.setAttribute("aria-label", (playing ? "暂停" : "朗读") + sections[reader.items[i].kind] + "：" + reader.items[i].text);
    }
    const all = $("all");
    all.innerHTML = (continuous && wantsPlay ? pauseIcon : icon("play")) +
      (continuous ? (wantsPlay ? "暂停连读" : "继续连读") : "全部连读");
    all.setAttribute("aria-pressed", String(continuous && wantsPlay));
  }
  function pause() {
    sequence++;
    wantsPlay = false;
    audio.pause();
    controls();
  }
  function resetAudio() {
    pause();
    loaded = "";
    selected = -1;
    audio.removeAttribute("src");
    audio.load();
    $("audio-status").textContent = "";
    controls();
  }
  // Private WAV files only live in the current reader. Leaving it or regenerating
  // releases every blob. The authenticated SQLite copy survives page reloads.
  function discardBuffers() {
    editionController.abort();
    editionController = new AbortController();
    clipRequests.clear();
    for (const url of buffers.values()) URL.revokeObjectURL(url);
    buffers.clear();
  }
  async function fetchClip(i, cachedOnly) {
    if (buffers.has(i)) return buffers.get(i);
    if (clipRequests.has(i)) return clipRequests.get(i);
    const cached = verified.has(i);
    if (cachedOnly && !cached) return null;
    const controller = editionController;
    const revision = reader.revision;
    const request = async () => {
      const route = cached ? endpoint + "/revisions/" + revision + "/audio/" + i + ".wav" : endpoint + "/audio.wav";
      const abort = new AbortController();
      const cancel = () => abort.abort();
      controller.signal.addEventListener("abort", cancel, {once:true});
      const deadline = setTimeout(cancel, 175000);
      try {
        const options = {method:cached ? "GET" : "POST", credentials:"same-origin",cache:"no-store",signal:abort.signal,
          headers:{Accept:"audio/wav"}};
        if (!cached) {
          options.headers["Content-Type"] = "application/json";
          options.body = JSON.stringify({revision,index:i,accent:"us"});
        }
        const result = await fetch(route,options);
        if (cached && result.status === 404) { verified.delete(i); return null; }
        if (!result.ok) {
          if (result.status===401) window.dispatchEvent(new Event("session-expired"));
          const detail=await result.json().catch(()=>({}));
          throw new Error(typeof detail.detail==="string" ? detail.detail : "朗读暂时不可用（HTTP " + result.status + "）。");
        }
        const bytes=await result.blob();
        if (!connected() || controller.signal.aborted) return null;
        if (!bytes.size || !bytes.type.includes("audio/")) throw new Error("未收到可播放的音频，请重试。");
        const url=URL.createObjectURL(bytes);
        buffers.set(i,url);
        verified.add(i);
        return url;
      } finally {
        clearTimeout(deadline);
        controller.signal.removeEventListener("abort",cancel);
        if (controller===editionController) clipRequests.delete(i);
      }
    };
    const task=request();
    clipRequests.set(i,task);
    return task;
  }
  function warmVerified(i) {
    if (verified.has(i) && !navigator.connection?.saveData) void fetchClip(i,true).catch(()=>{});
  }
  async function play(i, all = false) {
    if (!reader || !reader.items[i]) return;
    const token = ++sequence;
    const key = reader.revision + "/" + i;
    selected = i;
    continuous = all;
    wantsPlay = true;
    if (section !== reader.items[i].kind) {
      section = reader.items[i].kind;
      renderItems();
    }
    controls();
    try {
      if (key !== loaded) {
        audio.pause();
        let url = buffers.get(i);
        if (!url) {
          $("audio-status").textContent = verified.has(i) ? "正在读取朗读…" : "正在生成并核对朗读…";
          url = await fetchClip(i,false);
          if (token !== sequence || !connected()) return;
          // An index may have become stale after deletion. Only this explicit
          // playback request may generate it and the server rechecks consent.
          if (!url) url = await fetchClip(i,false);
          if (token !== sequence || !connected() || !url) return;
        }
        audio.src = url;
        loaded = key;
      }
      if (audio.ended) audio.currentTime = 0;
      await audio.play();
      if (token === sequence && connected()) {
        $("audio-status").textContent = "";
        if (all) warmVerified(i+1);
      }
    } catch (error) {
      if (token !== sequence || !connected()) return;
      wantsPlay = false;
      $("audio-status").textContent = error.name === "NotAllowedError" ? "音频已就绪，点播放继续。" :
        error.name === "AbortError" ? "音频读取超时，点播放重试。" : error.message;
      controls();
    }
  }
  async function generate(previous = null) {
    if (generating) return;
    generating = true;
    $("generate").disabled = true;
    message("正在为这次对话整理英语素材…");
    try {
      const data = await api(endpoint, "POST", {previous_revision: previous});
      if (connected()) show(data);
    } catch (error) {
      if (connected()) {
        message(error.message);
        $("generate").hidden = false;
        $("generate").textContent = reader ? "重新生成" : "重试生成";
      }
    } finally {
      generating = false;
      if (connected()) $("generate").disabled = false;
    }
  }
  function show(data) {
    scene = data.scenario;
    $("title").textContent = scene.titleZh;
    $("question").textContent = scene.openerEn || "";
    const next = data.preparation;
    if (!next) return;
    resetAudio();
    discardBuffers();
    continuous = false;
    reader = next;
    verified = new Set(next.verifiedAudio || []);
    $("reader").hidden = false;
    $("generate").hidden = false;
    $("generate").textContent = "重新生成";
    $("conversation").innerHTML = icon("mic") + " 进入对话";
    message("");
    renderItems();
    warmVerified(reader.items.findIndex(item=>item.kind===section));
  }
  $("back").onclick = () => ctx.back("/today");
  $("conversation").onclick = async event => {
    pause();
    const button = event.currentTarget;
    button.disabled = true;
    leaving = true;
    try { await beginConversation(ctx, scene, reviewItem, button, reader?.revision); }
    catch (error) { if (connected()) message(error.message); }
    finally { leaving = false; if (connected()) button.disabled = false; }
  };
  root.querySelector(".prep-tabs").onclick = event => {
    const button = event.target.closest("[data-section]");
    if (button) { section = button.dataset.section; renderItems(); warmVerified(reader.items.findIndex(item=>item.kind===section)); }
  };
  $("items").onclick = event => {
    const b = event.target.closest("[data-play]");
    if (!b) return;
    const i = Number(b.dataset.play);
    if (selected === i && wantsPlay) pause();
    else void play(i);
  };
  $("all").onclick = () => {
    if (continuous && wantsPlay) pause();
    else if (continuous && selected>=0) void play(selected,true);
    else { if (selected===0 && !audio.paused) audio.currentTime=0; void play(0,true); }
  };
  $("generate").onclick = () => generate(reader?.revision);
  audio.onerror = () => {
    if (!connected() || !loaded || !audio.error) return;
    if (buffers.has(selected)) URL.revokeObjectURL(buffers.get(selected));
    buffers.delete(selected);
    loaded = "";
    pause();
    $("audio-status").textContent = "音频读取失败，点播放重试。";
  };
  audio.onended = () => {
    if (!connected() || !wantsPlay) return;
    if (continuous && selected + 1 < reader.items.length) return void play(selected + 1, true);
    continuous = false;
    wantsPlay = false;
    controls();
  };
  const onWord = () => { if (wantsPlay) { pause(); $("audio-status").textContent = ""; } };
  document.addEventListener("speakflow:wordlookup", onWord);
  api(endpoint).then(data => {
    if (!connected()) return;
    show(data);
    if (!reader && !leaving) void generate();
  }).catch(error => {
    if (connected()) {message(error.message); $("generate").textContent = "重试"; $("generate").hidden = false;}
  });
  return () => {
    alive = false;
    document.removeEventListener("speakflow:wordlookup", onWord);
    pause();
    audio.removeAttribute("src");
    audio.load();
    discardBuffers();
  };
}
