import { systemMicrophone } from "./native-mic.mjs";
import { guideList } from "./mic-permission.js";
import { LivePeer, errorText } from "./rtc.mjs";
import { editProjectKey } from "./key-editor.js";
import { voiceFigure, voiceMeter } from "./voice-figure.js";

const icons = {
  back: '<path d="m14 5-7 7 7 7"/>',
  mic: '<rect x="9" y="2.5" width="6" height="12" rx="3"/><path d="M5 10v1a7 7 0 0 0 14 0v-1m-7 8v4m-4 0h8"/>',
  muted:
    '<path d="m3 3 18 18m-12-9v-2m0-3V6a3 3 0 0 1 6 0v6m-10-2v1a7 7 0 0 0 12 5m2-6v1m-7 7v3m-4 0h8"/>',
  hand: '<path d="M8 12V7a1.4 1.4 0 0 1 2.8 0v4-6a1.4 1.4 0 0 1 2.8 0v6-5a1.4 1.4 0 0 1 2.8 0v6-3a1.4 1.4 0 0 1 2.8 0v6a7 7 0 0 1-12 5l-4-6a1.5 1.5 0 0 1 2.4-1.8L8 15z"/>',
  pause: '<path d="M8 5v14m8-14v14" stroke-width="3"/>',
  end: '<path d="m6 6 12 12M18 6 6 18" stroke-width="2.5"/>',
  cc: '<rect x="2" y="4" width="20" height="16" rx="4"/><path d="M10 9a3.1 3.1 0 1 0 0 6m8-6a3.1 3.1 0 1 0 0 6"/>',
  play: '<path d="M8 4.5 19 12 8 19.5z"/>',
  cue: '<path d="M5 4h14v16H5zm3 5h8m-8 4h6"/>',
  expand: '<path d="M8 4H4v4m12-4h4v4M4 16v4h4m12-4v4h-4"/>',
  bulb: '<path d="M8.5 16c0-2-3-3.3-3-7a6.5 6.5 0 0 1 13 0c0 3.7-3 5-3 7zm1 3h5m-4 2h3"/>',
};
const svg = (name) =>
  '<svg aria-hidden="true" viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">' +
  (icons[name] || "") +
  "</svg>";
const btn = (id, name, label) =>
  '<button type="button" class="sf-control" data-id="' +
  id +
  '">' +
  svg(name) +
  "<span>" +
  label +
  "</span></button>";
const fmt = (n) => {
  const s = Math.max(0, Math.ceil(Number(n) || 0));
  return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
};
const gated = (gate) => ["floor", "monologue", "prep"].includes(gate);
const stageControls = {
  monologue: { action: "monologue_done", label: "结束独白" },
  hint: { action: "resume_monologue", label: "继续独白" },
  floor: { action: "release_floor", label: "恢复对话" },
};

async function fetchLive(path, body, options, onSessionExpired) {
  const resp = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    credentials: "same-origin",
    cache: "no-store",
    ...(body === undefined
      ? {}
      : {
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }),
    signal: AbortSignal.timeout(45000),
    ...options,
  });
  const obj = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    let message = obj.detail ?? obj.message;
    if (typeof message !== "string") message = message?.message;
    // Older servers also used 401 for OpenAI authentication failures on
    // creation. Only the app's own refusal should clear the signed-in page.
    const legacyProviderAuth = path === "/api/live" && resp.status === 401 &&
      message?.startsWith("OpenAI GPT-Live 返回 HTTP 401");
    if (resp.status === 401 && !legacyProviderAuth) onSessionExpired();
    const problem = new Error(
      message ||
        {
          401: "登录已过期，请返回首页重新登录。",
          402: "本账期预算不足。请在设置中查看用量。",
          409: "练习状态已更新，或旧会话仍在关闭。请稍后继续。",
          429: "请求过于频繁或额度受限，请稍后再试。",
          503: "语音服务暂时不可用，请检查服务端配置。",
        }[resp.status] ||
        "请求失败（HTTP " + resp.status + "）。",
    );
    // An old server may already have allocated a lease before sideband failed.
    problem.status = legacyProviderAuth ? 502 : resp.status;
    throw problem;
  }
  return obj;
}

export function mountLive(
  root, attemptId, navigate, autoConnect = false, session = {}, launch = null,
  goBack = () => navigate("/today", { replace: true }),
) {
  let initialMic = launch?.mic, systemInput = null;
  function releaseSystemInput(){systemInput?.cancel();systemInput=null;}
  const base = "/api/attempts/" + encodeURIComponent(attemptId);
  let active = true,
    peer = null,
    snapshot = null,
    phase = "loading",
    notice = "",
    keyReady = null;
  function onSessionExpired() {
    if (active) window.dispatchEvent(new Event("session-expired"));
  }
  const request = (path, body, options) => fetchLive(path, body, options, onSessionExpired);
  let dueVersion = null,
    since = 0,
    lastHeartbeat = 0,
    heartbeatPending = false,
    performing = false;
  let finishStop = null, reviewChosen = false, deciding = false;
  let orbMotion, panelMotion, captionFrame;
  let captionsMode = "off",
    preferredCaptions = "both",
    captionBusy = false,
    savedCaptions = [],
    muted = false,
    boundary = false;
  let nextFrame,
    userSpeaking = false,
    coachSpeaking = false,
    noteTimer = 0;
  let lastUserVoice = -Infinity,
    lastCoachVoice = -Infinity;
  let closing = null,
    pendingCloseId = null,
    closeEstimate = false,
    liveSequence = 0,
    holdRotation = false;
  const listeners = new AbortController();
  const listen = (el, type, fn) =>
    el.addEventListener(type, fn, { signal: listeners.signal });
  root.innerHTML = `<section class="sf-live" aria-label="实时练习">
    <header class="sf-livehead"><button data-id="back" type="button" class="sf-iconbtn" aria-label="离开练习">${svg("back")}</button>
      <div class="sf-livehead-title"><small data-id="mode">实时练习</small><h1 data-id="title">练习室</h1></div>
      <div class="sf-clock"><span data-id="clock">—</span><small>阶段剩余</small></div></header>
    <div class="sf-stagebar"><span data-id="stage">正在读取练习</span><div class="sf-stages" data-id="stages" aria-hidden="true"></div></div>
    <div class="sf-scroll"><div class="sf-studio">
      <button type="button" class="sf-orb" data-id="orb" aria-label="显示实时字幕" aria-controls="voice-transcript" aria-expanded="false"><span class="sf-sky" data-id="figure" aria-hidden="true"></span></button>
      <div class="sf-state" role="status" data-id="state">正在读取</div><div class="sf-statusline" data-id="substate"></div>
      <button type="button" class="sf-key" data-id="addKey" hidden>添加 API Key</button>
      <button data-id="unblock" class="sf-link" hidden>点按恢复声音</button>
      <button data-id="stageAction" type="button" class="sf-link" hidden></button>
    </div>
    <button type="button" class="sf-link sf-retry" data-id="retryLoad" hidden>重新读取练习</button>
    <p class="sf-notice" data-id="notice" role="status" hidden></p>
    <section class="sf-mic-permission" data-id="micHelp" hidden>
      <details data-id="micDetails"><summary>在哪里打开麦克风权限？</summary>${guideList()}</details>
      <button type="button" class="btn secondary" data-id="micRetry">重试麦克风</button>
      <button type="button" class="btn secondary" data-id="systemMic" hidden>使用 Android 系统录音</button>
    </section>
    <section class="sf-cue" data-id="cue" hidden><div class="sf-blocklabel">${svg("cue")}Part 2 · 任务卡</div><p data-id="cuePrompt" lang="en"></p><ul data-id="bullets" lang="en"></ul><label data-id="notesLabel">准备便笺<textarea data-id="notes" maxlength="2000" rows="2" placeholder="记几个关键词…"></textarea></label></section>
    <section class="sf-transcript" id="voice-transcript" data-id="transcript" aria-label="实时字幕" hidden>
      <div class="sf-captionhead"><span>实时字幕</span><div class="sf-meters" data-id="meters" hidden><span>你<canvas data-id="micMeter" aria-hidden="true"></canvas></span><span>教练<canvas data-id="coachMeter" aria-hidden="true"></canvas></span></div><button class="sf-iconbtn" data-id="drawer" aria-label="查看完整转录">${svg("expand")}</button></div>
      <div class="sf-captions" data-id="captionBox" aria-live="off"></div>
    </section></div>
    <div class="sf-controls">${btn("mic", "mic", "静音")}${btn("pause", "pause", "暂停")}${btn("finish", "end", "结束")}</div>
    <dialog class="sf-dialog" data-id="dialog" aria-labelledby="sf-dialog-title"><header><h2 data-id="dialogTitle" id="sf-dialog-title"></h2><button class="sf-iconbtn" data-id="dismiss" aria-label="关闭">×</button></header><div data-id="dialogBody"></div></dialog>
    </section>`;
  const $ = Object.fromEntries(
    [...root.querySelectorAll("[data-id]")].map((el) => [el.dataset.id, el]),
  );
  const figure = voiceFigure($.figure);
  const micMeter = voiceMeter($.micMeter, "#313131");
  const coachMeter = voiceMeter($.coachMeter, "#317598");
  function message(text) {
    notice = text;
    $.notice.textContent = text;
    $.notice.hidden = !notice;
  }
  function setText(node, value) {
    if (node.textContent !== value) node.textContent = value;
  }
  function control(el, name, label) {
    const key = name + "/" + label;
    if (el.dataset.glyph === key) return;
    el.dataset.glyph = key;
    el.innerHTML = svg(name) + "<span>" + label + "</span>";
  }
  const stableWords = new WeakMap();
  function rows(el, records) {
    if (!el.firstElementChild && el.firstChild) el.textContent = "";
    records.forEach((r, index) => {
      let row = el.children[index];
      if (!row) {
        row = document.createElement("div");
        row.append(document.createElement("small"), document.createElement("p"));
        el.append(row);
      }
      const user = r.role === "user";
      if (row.dataset.role !== r.role) {
        row.dataset.role = r.role;
        row.className = "sf-line " + (user ? "sf-user" : "sf-coach");
        setText(row.firstChild, user ? "你" : "教练");
      }
      const words = row.lastChild;
      const changed = words.textContent !== r.text;
      setText(words, r.text);
      words.lang = "en";
      if (el !== $.captionBox || index < records.length - 1 || !peer) {
        words.dataset.lookup = "";
      } else if (changed) {
        delete words.dataset.lookup;
        clearTimeout(stableWords.get(words));
        stableWords.set(words, setTimeout(() => {
          if (active && words.isConnected) words.dataset.lookup = "";
        }, 1000));
      }
    });
    while (el.children.length > records.length) el.lastElementChild.remove();
  }
  function paintCaptions() {
    if (captionsMode === "off" || captionFrame) return;
    captionFrame = requestAnimationFrame(() => {
      captionFrame = 0;
      if (!active || captionsMode === "off") return;
      const groups = [...savedCaptions, ...(peer?.captions.groups || [])]
        .filter(g => captionsMode === "both" || g.role === "assistant")
        .slice(-60);
      const box = $.captionBox;
      const atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
      if (groups.length) rows(box, groups);
      else setText(box, "有新语音时，字幕会出现在这里。");
      if (atEnd) box.scrollTop = box.scrollHeight;
    });
  }
  function paintState() {
    if (!active) return;
    const running = phase === "online";
    const msg = {
      loading: "正在读取练习",
      idle: keyReady === false ? "连接实时语音" : "准备开始",
      permission: "等待麦克风权限",
      connecting: "正在连接",
      reconnecting: "正在恢复语音",
      closing: "正在关闭会话",
      paused: "已暂停",
      error: $.micHelp.hidden ? "连接未就绪" : $.micDetails.open ? "需要麦克风权限" : "麦克风未启动",
      finished: "练习已结束",
    };
    let label = msg[phase] || "正在听";
    if (running) {
      if (snapshot?.gate === "prep") label = "准备你的陈述";
      else if (peer?.gate.blocked) label = "声音播放受限";
      else if (["monologue", "floor"].includes(snapshot?.gate))
        label = "现在由你来说";
      else if (coachSpeaking && userSpeaking) label = "双方正在说话";
      else if (coachSpeaking) label = "教练正在说";
      else if (userSpeaking) label = "你正在说";
      else if (muted) label = "麦克风已静音";
    }
    if ($.state.textContent !== label) $.state.textContent = label;
    let sub = "";
    if (running && snapshot?.gate === "prep")
      sub = "准备期间麦克风和教练声音均已关闭";
    else if (running && snapshot?.gate === "monologue")
      sub = "可以停顿思考，计时结束后自动进入下一阶段";
    else if (running && snapshot?.gate === "hint")
      sub = "听完提示后继续独白，恢复计时";
    else if (running && muted) sub = "会话仍在计费，暂停可关闭会话";
    else if (phase === "idle")
      sub =
        keyReady === false
          ? "添加项目密钥后即可开始。"
          : "点下方继续，允许使用麦克风。";
    else if (phase === "paused") sub = "已停止设备采集，继续后恢复当前练习";
    else if (phase === "connecting" || phase === "reconnecting")
      sub = "正在建立受服务端监管的语音连接";
    if (!sub && running)
      sub =
        captionsMode === "off"
          ? "轻点球体看字幕"
          : "上滑收起字幕";
    setText($.substate, sub);
    $.addKey.hidden = keyReady !== false;
    $.mic.disabled = !running || !peer?.inputAllowed;
    control($.mic, muted ? "muted" : "mic", muted ? "取消静音" : "静音");
    $.mic.setAttribute("aria-label", "麦克风静音");
    $.mic.setAttribute("aria-pressed", String(muted));
    const stageControl = stageControls[snapshot?.gate];
    $.stageAction.hidden = !running || !stageControl;
    $.stageAction.disabled = performing || boundary || snapshot?.status !== "running";
    if (stageControl) setText($.stageAction, stageControl.label);
    const resume = ["idle", "paused", "error"].includes(phase);
    $.pause.disabled =
      !!closing || (!peer && (!resume || !snapshot || !keyReady));
    const pauseText = resume && keyReady ? "继续" : "暂停";
    control($.pause, pauseText === "继续" ? "play" : "pause", pauseText);
    $.finish.disabled = !snapshot || performing;
    $.unblock.hidden = !running || !peer?.gate.blocked;
    $.orb.dataset.connected = String(running);
    $.meters.hidden = !running || !$.dialog.open || !$.dialog.contains($.meters);
  }
  function renderSnapshot(s, readyPeer = peer, observedAt = performance.now()) {
    if (!active || !s || (snapshot && s.version < snapshot.version)) return;
    const prev = snapshot;
    snapshot = s;
    since = observedAt;
    if (s.version !== dueVersion) {
      boundary = false;
      dueVersion = null;
    }
    setText($.mode,
      ({ ielts: "口语", phd: "interview", everyday: "生活情景" }[s.mode] ||
        "口语"));
    setText($.title, s.scenario?.titleZh || "实时练习");
    if (!prev) document.title = $.title.textContent + " · 实时练习 · SpeakFlow";
    setText($.stage, s.stage_label || s.stage);
    const stages = s.scenario?.stagePlan || [];
    if (!prev || prev.stage_index !== s.stage_index) {
      $.stages.replaceChildren(
        ...stages.map((_, i) => {
          const bar = document.createElement("i");
          if (i <= s.stage_index) bar.className = "on";
          return bar;
        }),
      );
    }
    const cue = s.scenario?.cueCard;
    $.cue.hidden = !cue || !["prep", "monologue"].includes(s.stage);
    if (cue && !$.cue.hidden && (!prev || prev.stage !== s.stage)) {
      $.cuePrompt.textContent = cue.promptEn;
      $.bullets.replaceChildren(
        ...(cue.bulletPointsEn || []).map((item) => {
          const li = document.createElement("li");
          li.textContent = item;
          return li;
        }),
      );
    }
    $.notesLabel.hidden = s.stage !== "prep";
    if (!prev) $.notes.value = s.notes || "";
    if (readyPeer && peer === readyPeer && !readyPeer.ended) {
      if (gated(s.gate)) readyPeer.cut();
      readyPeer.setInput(
        !!s.input_enabled &&
          !boundary &&
          readyPeer.started &&
          s.status !== "finished",
        muted,
      );
    }
    setText($.clock, fmt(s.remaining_seconds));
    paintState();
  }
  async function saveNotes() {
    clearTimeout(noteTimer);
    if (!snapshot || $.notes.value === (snapshot.notes || "")) return;
    const sent = $.notes.value;
    try {
      await request(
        base + "/notes",
        { text: sent },
        { method: "PUT", keepalive: true },
      );
      if (snapshot) snapshot.notes = sent;
    } catch (e) {
      if (active) message("便笺尚未保存。" + errorText(e));
    }
  }
  function rememberClose(id) {
    if (id) pendingCloseId = id;
  }
  async function closeRemote(id, reason, keepalive = false) {
    if (!id) return true;
    rememberClose(id);
    const result = await request(
      "/api/live/" + encodeURIComponent(id) + "/close",
      { reason },
      { keepalive },
    );
    if (
      ["closed", "rejected", "reconciled", "expired_unconfirmed"].includes(
        result.status,
      )
    ) {
      if (pendingCloseId === id) pendingCloseId = null;
      closeEstimate = ["reconciled", "expired_unconfirmed"].includes(
        result.status,
      );
      return true;
    }
    return false;
  }
  async function detach(reason, { keepalive = false, warn = true } = {}) {
    const old = peer;
    if(reason !== "rotate")releaseSystemInput();
    if (!old) return closing || !pendingCloseId;
    peer = null;
    savedCaptions = [...savedCaptions, ...old.captions.groups].slice(-60);
    old.stopDevices();
    userSpeaking = coachSpeaking = false;
    figure.update(0, 0);
    micMeter.sample(null);
    coachMeter.sample(null);
    const done = (async () => {
      try {
        let id = old.sessionId;
        if (!id && old.allocation) {
          if (active)
            message("本机音频已停止，正在等待服务端返回创建结果以关闭会话。");
          try {
            id = (await old.allocation).session_id;
          } catch (e) {
            if ([400, 401, 402, 403, 404, 409, 422, 424, 429].includes(e.status))
              return true;
            throw e;
          }
        }
        const confirmed = await closeRemote(id, reason, keepalive);
        if (active && !confirmed && warn)
          message("本机已停止收音和播放，服务端关闭待确认。请稍后点继续检查。");
        return confirmed;
      } catch {
        if (active && warn)
          message(
            "本机已停止收音和播放，服务端关闭待确认。恢复网络后可继续检查。",
          );
        return false;
      } finally {
        old.dispose();
      }
    })();
    closing = done;
    try {
      return await done;
    } finally {
      if (closing === done) closing = null;
      paintState();
    }
  }
  async function stop(reason, detail = "", hidden = false) {
    ++liveSequence;
    holdRotation = true;
    if (phase === "finished") return;
    phase = "closing";
    const needsSnapshot = Boolean(peer?.allocation || peer?.sessionId || pendingCloseId);
    const stopped = detach(reason, { keepalive: hidden });
    paintState();
    if (detail) message(detail);
    void saveNotes();
    const confirmed = await stopped;
    if (!active) return;
    phase = reason === "error" ? "error" : "paused";
    if (confirmed && !detail)
      message(
        closeEstimate
          ? "旧会话已回收，最终用量待核对。"
          : "语音已停止，本次连接已关闭。",
      );
    if (!confirmed)
      message(
        (detail ? detail + " " : "") + "已停止本机音频，服务端关闭待确认。",
      );
    if (!hidden && needsSnapshot) {
      try {
        renderSnapshot(await request(base));
      } catch {
        /* local pause remains visible offline */
      }
    }
    paintState();
  }
  async function goReview() {
    phase = "finished";
    paintState();
    const retired = await detach("finish");
    if (!active) return;
    if (!reviewChosen) return finishMenu();
    navigate(
        "/review/" +
          encodeURIComponent(attemptId) +
          "?generate=1" +
          (!retired
            ? "&close=pending"
            : closeEstimate
              ? "&close=estimated"
              : ""),
        { replace: true },
      );
    return true;
  }
  async function rotate() {
    if (!active || holdRotation || document.hidden) return;
    const sequence = ++liveSequence;
    phase = "reconnecting";
    const confirmed = await detach("rotate");
    if (!active || sequence !== liveSequence || holdRotation) return;
    if (!confirmed) {
      releaseSystemInput();
      phase = "paused";
      paintState();
      return;
    }
    await start(true);
  }
  async function onClosed(p) {
    if (peer !== p || !active || p.ended) return;
    p.cut();
    if (performing) return; // The control response owns this transition.
    try {
      const state = await request(base);
      if (peer !== p || !active || performing) return;
      renderSnapshot(state);
      if (state.status === "finished") return goReview();
      if (state.transport === "rotate") return rotate();
    } catch {
      /* errors also release the device */
    }
    await stop(
      "disconnect",
      "语音会话已结束。请确认网络及预算，点继续恢复练习。",
    );
  }
  async function pulse(p, acknowledge = true) {
    if (!active || !p?.sessionId || p.ended || peer !== p) return;
    const observedAt = performance.now();
    const r = await request(
      "/api/live/" + encodeURIComponent(p.sessionId) + "/heartbeat",
      {
        ready: acknowledge && p.started,
        version: snapshot?.version,
      },
    );
    if (!active || peer !== p || p.ended || performing) return;
    const before = snapshot?.gate;
    if (r.state?.live_id && r.state.live_id !== p.sessionId)
      return stop("disconnect", "这条连接已经失效，请返回练习记录。");
    renderSnapshot(r.state, p, observedAt);
    if (snapshot?.status === "finished") return goReview();
    if (r.reason === "rotate" || snapshot?.transport === "rotate")
      return rotate();
    if (
      ["closing", "closed", "unconfirmed", "error"].includes(r.status) ||
      (snapshot?.status === "paused" && acknowledge && phase === "online")
    ) {
      return stop(
        "disconnect",
        r.reason
          ? "服务端已停止本次语音（" + r.reason + "）。"
          : "服务端已停止本次语音。",
      );
    }
    if (p.gate.sealed && !boundary && !gated(snapshot?.gate) && !performing) {
      return stop("disconnect", "此音轨已停止播放，请点继续建立新的语音连接。");
    }
    if (
      before !== snapshot?.gate &&
      p.started &&
      snapshot?.gate === "monologue"
    )
      lastHeartbeat = 0;
  }
  async function start(recovery = false) {
    if (
      !active ||
      peer ||
      closing ||
      keyReady === false ||
      document.hidden ||
      !snapshot
    )
      return;
    $.micHelp.hidden = true;
    $.systemMic.hidden = true;
    const sequence = ++liveSequence;
    holdRotation = false;
    if (pendingCloseId) {
      phase = "closing";
      paintState();
      try {
        if (!(await closeRemote(pendingCloseId, "retry")))
          throw new Error("旧会话关闭仍待确认，请稍后重试。");
      } catch (e) {
        phase = "paused";
        message(errorText(e));
        paintState();
        return;
      }
      if (sequence !== liveSequence || !active || document.hidden) return;
    }
    closeEstimate = false;
    const p = new LivePeer({
      api: request,
      attemptId,
      onEvent: (e) => {
        if (p !== peer || !active) return;
        if (e.type === "session.input_transcript.delta") paintCaptions();
        if (e.type === "session.closed") void onClosed(p);
        if (e.type === "error") {
          // The server owns recovery and billing. A fatal channel error must not leave capture running.
          void stop(
            "error",
            "语音服务报告错误。请检查网络或服务端配置后继续。",
          );
        }
      },
      onLoss: (text) => {
        if (p === peer && !p.ended && !performing)
          void stop("disconnect", text);
      },
      onHardware: paintState,
    });
    peer = p;
    message("");
    paintCaptions();
    const mic = systemInput ? {nativeMic:systemInput} : initialMic;
    initialMic = null;
    try {
      await p.connect(
        async (bound) => {
          if (bound?.id === attemptId && bound.live_id === p.sessionId &&
              bound.status === "ready" && bound.transport === "keep" &&
              bound.version >= snapshot.version && active && peer === p && !p.ended)
            renderSnapshot({...snapshot, ...bound}, p);
          else
            await pulse(p, false);
          if (peer !== p || p.ended || !active) return;
          if (snapshot.live_id !== p.sessionId || snapshot.transport !== "keep")
            throw new Error("练习连接已变更，请点继续重新连接。");
          if (gated(snapshot.gate)) p.cut();
          else await p.gate.play();
        },
        (next) => {
          phase = recovery && next === "connecting" ? "reconnecting" : next;
          paintState();
        },
        mic,
      );
      if (peer !== p || !active || p.ended) return;
      p.setInput(!!snapshot.input_enabled, muted);
      await pulse(p, true);
      if (peer !== p || !active || p.ended) return;
      phase = "online";
      scheduleFrame();
      lastHeartbeat = performance.now();
      paintState();
    } catch (e) {
      mic?.cancel?.();
      if (peer === p && active && !p.ended) {
        if (e.name === "NotAllowedError" || e.name === "SecurityError") {
          $.micHelp.hidden = false;
          $.micDetails.open = true;
        } else if(e.name==="NotReadableError" || systemInput){
          $.micHelp.hidden=false;
          $.micDetails.open=false;
          $.systemMic.hidden=!navigator.userAgent.includes("SpeakFlowNativeMic/1");
        }
        await stop("error", errorText(e));
      }
    }
  }
  async function act(action) {
    if (!snapshot || !active || performing) return;
    const cuttingForChange =
      action === "finish_practice" ||
      (action === "advance_stage" && snapshot?.stage === "part1");
    if (cuttingForChange) {
      peer?.cut();
      peer?.setInput(false, muted);
    }
    if (action === "resume_monologue") {
      peer?.cut();
      coachSpeaking = false;
    }
    if (action === "pause_practice") return stop("pause");
    performing = true;
    paintState();
    const sequence = liveSequence;
    try {
      const s = await request(base + "/actions", {
        action,
        version: snapshot.version,
        operation_id: crypto.randomUUID(),
      });
      if (!active || sequence !== liveSequence) return;
      renderSnapshot(s);
      if (s.status === "finished") return await goReview();
      if (s.transport === "rotate") {
        performing = false;
        return await rotate();
      }
      if (s.transport === "close" || s.status === "paused")
        return await stop(action);
      if (s.status === "ready" && ["monologue", "prep"].includes(s.gate))
        lastHeartbeat = 0;
      if (action === "retry_question")
        message("已新增本题的回答尝试，整场练习继续计时。");
      return true;
    } catch (e) {
      if (active && sequence === liveSequence) {
        if (cuttingForChange || action === "resume_monologue")
          await stop("error", errorText(e));
        else message(errorText(e));
      }
    } finally {
      performing = false;
      paintState();
    }
  }
  function scheduleFrame() {
    if (active && !nextFrame) nextFrame = setTimeout(() => drawFrame(performance.now()), 34);
  }
  function drawFrame(t) {
    nextFrame = 0;
    if (!active) return;
    const p = peer;
    if (p && phase === "online" && !p.ended) {
      const left = Math.max(
        0,
        snapshot.remaining_seconds -
          (snapshot.clock_running ? (t - since) / 1000 : 0),
      );
      setText($.clock, fmt(left));
      if (snapshot.clock_running && left <= 0 && !boundary) {
        boundary = true;
        dueVersion = snapshot.version;
        // At Part 1 expiry silence and stop input before prep. At monologue expiry
        // stop capture until the fresh follow-up session is authorized by the server.
        if (["part1", "monologue", "prep"].includes(snapshot.stage)) {
          p.cut();
          p.setInput(false, muted);
        }
        lastHeartbeat = 0;
      }
      const listening = p.inputAllowed && !p.muted;
      const audible =
        p.gate.open && !p.gate.blocked && !p.audio.paused && !p.gate.sealed;
      const inLevel = listening ? p.inputLevel?.() || 0 : 0;
      const outLevel = audible ? p.outputLevel?.() || 0 : 0;
      if (!$.meters.hidden) {
        micMeter.sample(listening ? inLevel : null, t);
        coachMeter.sample(audible ? outLevel : null, t);
      }
      if (inLevel > 0.016) lastUserVoice = t;
      if (outLevel > 0.012) lastCoachVoice = t;
      const who = listening && t - lastUserVoice < 190;
      const ai = audible && t - lastCoachVoice < 190;
      figure.update(inLevel, outLevel, t);
      if (who !== userSpeaking || ai !== coachSpeaking) {
        userSpeaking = who;
        coachSpeaking = ai;
        paintState();
      }
      const usingMeter = p.outputLevel && p.context?.state === "running";
      const captionVoice = usingMeter ? outLevel > 0.005 : p.gate.track?.muted === false;
      if (audible && p.captions.flush(t, captionVoice))
        paintCaptions();
      if (!performing && !heartbeatPending && t - lastHeartbeat > 950) {
        lastHeartbeat = t;
        heartbeatPending = true;
        pulse(p)
          .catch((e) => {
            if (peer === p && active && !p.ended)
              void stop("disconnect", errorText(e) + " 最后一句可能未送达。");
          })
          .finally(() => {
            heartbeatPending = false;
          });
      }
    }
    if (peer && phase === "online") scheduleFrame();
  }
  let dialogVersion = 0;
  function openDialog(title) {
    dialogVersion++;
    $.dismiss.hidden = false;
    $.dialogTitle.textContent = title;
    $.dialogBody.replaceChildren();
    if (!$.dialog.open) $.dialog.showModal();
  }
  listen($.addKey, "click", () =>
    editProjectKey({ source: "none" }, (result) => {
      if (active) {
        keyReady = result.configured;
        paintState();
        if (autoConnect && keyReady && !document.hidden) {
          autoConnect = false;
          void start();
        }
      }
    }),
  );
  listen($.mic, "contextmenu", (e) => e.preventDefault());
  listen($.mic, "click", () => {
    if (phase !== "online" || !peer?.inputAllowed || boundary) return;
    muted = !muted;
    peer.setInput(peer.inputAllowed, muted);
    paintState();
  });
  listen($.stageAction, "click", () => {
    const control = stageControls[snapshot?.gate];
    if (control && !$.stageAction.disabled && phase === "online") void act(control.action);
  });
  listen(document, "speakflow:wordlookup", () => {
    if (peer) void stop("pause", "查词时语音已暂停，点继续可接回练习。");
  });
  listen($.micRetry, "click", () => void start());
  listen($.systemMic, "click", () => {
    if(peer || closing || pendingCloseId || !snapshot || !keyReady || document.hidden)return;
    try{
      releaseSystemInput();
      systemInput=systemMicrophone(attemptId,text=>{if(active && peer)void stop("error",text);});
      void start();
    }catch(e){releaseSystemInput();message(errorText(e));}
  });
  listen($.pause, "click", () => {
    if (peer) void stop("pause");
    else void start();
  });
  listen($.back, "click", () => {
    if (captionsMode !== "off") {
      void setCaptions(false);
      $.orb.focus({ preventScroll: true });
      return;
    }
    goBack();
  });
  function finishMenu() {
    if (!active || deciding) return;
    if (!finishStop && (peer || closing)) finishStop = stop("finish");
    openDialog("结束本场练习？");
    $.dismiss.hidden = true;
    const info = document.createElement("p");
    info.setAttribute("role", "status");
    info.textContent = "复盘会保存这场练习。直接退出会删除本场对话。";
    const actions = document.createElement("div");
    actions.className = "sf-finish-actions";
    for (const [save, label] of [[true, "复盘"], [false, "直接退出"]]) {
      const b = document.createElement("button");
      b.className = "btn " + (save ? "primary" : "secondary");
      b.textContent = label;
      b.onclick = async () => {
        if (deciding) return;
        deciding = true;
        for (const button of actions.children) button.disabled = true;
        $.dismiss.disabled = true;
        try {
          if (!save) {
            info.textContent = "正在清除本场记录…";
            const result = await request(base + "/discard", {});
            if (!active) return;
            if (!["closed", "rejected", "reconciled", "expired_unconfirmed"].includes(result.session_status))
              window.dispatchEvent(new CustomEvent("session-close-pending"));
            goBack();
            return;
          }
          info.textContent = "正在保存练习…";
          await finishStop;
          if (!active) return;
          renderSnapshot(await request(base));
          reviewChosen = true;
          if (snapshot.status === "finished") await goReview();
          else if (!(await act("finish_practice"))) throw new Error(notice || "练习尚未保存，请重试。");
        } catch (e) {
          reviewChosen = false;
          info.textContent = errorText(e);
        } finally {
          deciding = false;
          $.dismiss.disabled = false;
          for (const button of actions.children) button.disabled = false;
        }
      };
      actions.append(b);
    }
    $.dialogBody.append(info, actions);
  }
  listen($.finish, "click", finishMenu);
  listen($.dismiss, "click", () => { if (!deciding) $.dialog.close(); });
  listen($.dialog, "cancel", e => { if (deciding) e.preventDefault(); });
  listen($.dialog, "close", () => {
    finishStop = null;
    $.meters.hidden = true;
    if ($.dialog.contains($.meters)) $.drawer.before($.meters);
  });
  listen($.dialog, "click", e => {
    if (!deciding && e.target === $.dialog) $.dialog.close();
  });
  listen($.notes, "input", () => {
    clearTimeout(noteTimer);
    noteTimer = setTimeout(saveNotes, 500);
  });
  async function setCaptions(show) {
    if (captionBusy || !snapshot || show === (captionsMode !== "off")) return;
    captionBusy = true;
    try {
      if (
        show &&
        captionsMode === "off" &&
        snapshot.style === "mock" &&
        !(await act("captions_on"))
      )
        return;
      const live = $.orb.closest(".sf-live");
      const first = $.orb.getBoundingClientRect();
      const oldPanel = $.transcript.getBoundingClientRect();
      orbMotion?.cancel();
      panelMotion?.cancel();
      $.transcript.removeAttribute("style");
      captionsMode = show ? preferredCaptions : "off";
      live.dataset.captions = show ? "open" : "closed";
      $.orb.setAttribute("aria-expanded", String(show));
      $.orb.setAttribute("aria-label", show ? "收起实时字幕" : "显示实时字幕");
      $.back.setAttribute("aria-label", show ? "返回语音球" : "离开练习");
      $.transcript.inert = !show;
      $.transcript.hidden = false;
      const motion = !matchMedia("(prefers-reduced-motion: reduce)").matches;
      if (!show) {
        const parent = live.getBoundingClientRect();
        Object.assign($.transcript.style, {
          position: "absolute", left: oldPanel.left - parent.left + "px",
          top: oldPanel.top - parent.top + "px", width: oldPanel.width + "px",
          height: oldPanel.height + "px", pointerEvents: "none",
        });
      }
      paintCaptions();
      paintState();
      if (motion) {
        const last = $.orb.getBoundingClientRect();
        const dx = first.x + first.width / 2 - last.x - last.width / 2;
        const dy = first.y + first.height / 2 - last.y - last.height / 2;
        orbMotion = $.orb.animate([
          {transform: `translate(${dx}px, ${dy}px) scale(${first.width / last.width})`},
          {transform: "none"},
        ], { duration: 310, easing: "cubic-bezier(.2,.8,.2,1)" });
        const frames = [{opacity: 0, transform: "translateY(8px)"}, {opacity: 1, transform: "none"}];
        panelMotion = $.transcript.animate(show ? frames : frames.reverse(), {
          duration: show ? 240 : 150, easing: "ease-out",
        });
        if (!show) panelMotion.onfinish = () => {
          $.transcript.hidden = true;
          $.transcript.removeAttribute("style");
        };
      } else if (!show) {
        $.transcript.hidden = true;
        $.transcript.removeAttribute("style");
      }
    } finally {
      captionBusy = false;
    }
  }
  let swipedAt = -Infinity;
  for (const el of [$.orb, $.transcript]) {
    let from = null;
    listen(el, "pointerdown", (e) => {
      if (
        e.isPrimary &&
        e.button === 0 &&
        (el === $.orb || !e.target.closest("button"))
      ) {
        from = { x: e.clientX, y: e.clientY };
        if (el === $.orb) el.setPointerCapture(e.pointerId);
      }
    });
    listen(el, "pointercancel", () => {
      from = null;
    });
    listen(el, "pointerup", (e) => {
      if (!from) return;
      const up = from.y - e.clientY,
        dx = Math.abs(from.x - e.clientX);
      from = null;
      if (up > 32 && up > dx) {
        swipedAt = performance.now();
        void setCaptions(false);
      }
    });
  }
  // Native scrolling cancels pointer events on touchscreens. Let readers scroll
  // older turns and use the same upward gesture at the tail to return to voice.
  let touchStart = null;
  $.transcript.addEventListener("touchstart", e => {
    const t = e.touches[0], box = $.captionBox;
    touchStart = e.touches.length === 1 && box.scrollHeight - box.scrollTop - box.clientHeight < 4
      ? [t.clientX, t.clientY] : null;
  }, {passive:true, signal:listeners.signal});
  $.transcript.addEventListener("touchend", e => {
    const t = e.changedTouches[0];
    if (touchStart && touchStart[1] - t.clientY > Math.max(38, Math.abs(t.clientX - touchStart[0]) * 1.3))
      void setCaptions(false);
    touchStart = null;
  }, {passive:true, signal:listeners.signal});
  listen($.transcript, "touchcancel", () => { touchStart = null; });
  listen(document, "keydown", e => {
    if (e.key === "Escape" && captionsMode !== "off" && !$.dialog.open) {
      void setCaptions(false);
      $.orb.focus({preventScroll:true});
    }
  });
  listen($.orb, "click", () => {
    if (performance.now() - swipedAt > 350)
      void setCaptions(captionsMode === "off");
  });
  listen($.orb, "keydown", (e) => {
    if (e.key === "ArrowUp") {
      e.preventDefault();
      void setCaptions(false);
    }
  });
  listen($.unblock, "click", async () => {
    const p = peer;
    if (!p || p.gate.sealed) return;
    await p.context?.resume().catch(() => {});
    await p.gate.play();
    paintState();
  });
  listen($.drawer, "click", async () => {
    if (
      snapshot?.style === "mock" &&
      captionsMode === "off" &&
      !(await act("captions_on"))
    )
      return;
    openDialog("完整转录");
    const dialogAtRequest = dialogVersion;
    $.dialogBody.before($.meters);
    paintState();
    $.dialogBody.textContent = "正在读取已保存的片段…";
    try {
      const records = await request(base + "/transcript");
      if (!active || !$.dialog.open || dialogAtRequest !== dialogVersion) return;
      const visible = records.filter(
        (r) => !["not_played", "input_disabled"].includes(r.playback),
      );
      rows(
        $.dialogBody,
        visible.map((r) => ({
          role: r.role,
          text:
            r.text +
            (r.playback === "interrupted"
              ? "〔播报被打断〕"
              : r.role === "assistant" && r.playback === "playback_uncertain"
                ? "〔播放范围未确认〕"
                : ""),
        })),
      );
      if (!visible.length)
        $.dialogBody.textContent = "本场还没有可显示的转录。";
    } catch (e) {
      if (active && $.dialog.open && dialogAtRequest === dialogVersion) $.dialogBody.textContent = errorText(e);
    }
  });
  function onHidden() {
    initialMic?.cancel();
    initialMic = null;
    autoConnect = false;
    if (peer || systemInput) void stop("background", "页面已转入后台，返回后请点继续。", true);
  }
  listen(document, "visibilitychange", () => {
    if (document.hidden) onHidden();
  });
  listen(window, "pagehide", onHidden);
  listen(document, "freeze", onHidden);
  listen(window, "offline", () => {
    if (peer) void stop("disconnect", "网络已断开，最后一句可能未送达。", true);
  });
  if (navigator.mediaDevices?.addEventListener)
    listen(navigator.mediaDevices, "devicechange", () => {
      if (peer?.stream && !peer.ended)
        message("音频设备已切换。如听不到声音或麦克风无响应，请暂停后继续。");
    });
  function loadPractice() {
    phase = "loading";
    $.stage.textContent = "正在读取练习";
    paintState();
    $.retryLoad.hidden = true;
    const created = launch?.attempt;
    launch = null;
    Promise.all([created?.id === attemptId ? created : request(base), session.me || request("/api/me"), session.settings || request("/api/settings")])
      .then(([s, me, prefs]) => {
        if (!active) return;
        keyReady = !!me.configured;
        preferredCaptions = prefs.captions === "ai" ? "ai" : "both";
        captionsMode = "off";
        phase =
          s.status === "finished"
            ? "finished"
            : ["paused", "running"].includes(s.status)
              ? "paused"
              : "idle";
        renderSnapshot(s, null);
        paintCaptions();
        if (s.status === "finished") finishMenu();
        else if (autoConnect && keyReady && !document.hidden) {
          autoConnect = false;
          void start();
        }
      })
      .catch((e) => {
        if (!active) return;
        phase = "error";
        paintState();
        $.stage.textContent = "练习未载入";
        $.state.textContent =
          e.status === 404 ? "找不到这次练习" : "读取练习失败";
        $.substate.textContent =
          e.status === 404 ? "可以返回今日练习，重新选择场景。" : errorText(e);
        $.retryLoad.hidden = e.status === 404;
        if (e.status === 404) {
          $.retryLoad.hidden = false;
          $.retryLoad.textContent = "返回今日练习";
        }
        $.retryLoad.onclick = () =>
          e.status === 404 ? goBack() : loadPractice();
      });
  }
  loadPractice();
  return function unmount() {
    if (!active) return;
    active = false;
    initialMic?.cancel();
    releaseSystemInput();
    ++liveSequence;
    holdRotation = true;
    if ($.dialog.open) $.dialog.close();
    listeners.abort();
    clearTimeout(nextFrame);
    cancelAnimationFrame(captionFrame);
    orbMotion?.cancel();
    panelMotion?.cancel();
    figure.dispose();
    micMeter.dispose();
    coachMeter.dispose();
    clearTimeout(noteTimer);
    void saveNotes();
    if (peer) void detach("navigation", { keepalive: true, warn: false });
  };
}
