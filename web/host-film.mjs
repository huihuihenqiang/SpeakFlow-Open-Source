// The audio assembler stores frame-based [start,end) intervals for each voice.
// There is no dialogue baked into these three original stop-motion puppet shots.
const hosts = new Map([
  ["Emma", "emma"],
  ["Alex", "alex"],
]);
const source = (shot, extension) =>
  `/studio/host-v2-${shot === "wide" ? "room" : shot}.${extension}`;

export function cueAt(turns, time) {
  let current = -1;
  for (let i = 0; i < turns.length; i++) {
    const { start, end } = turns[i];
    if (
      !Number.isFinite(start) ||
      !Number.isFinite(end) ||
      time < start ||
      time >= end
    )
      continue;
    if (current !== -1) return -1;
    current = i;
  }
  return current;
}

export function planShots(turns, episodeId) {
  const end = Math.max(
    0,
    ...turns.map((t) => (Number.isFinite(t.end) ? t.end : 0)),
  );
  let seed = 2166136261;
  for (const letter of String(episodeId))
    seed = Math.imul(seed ^ letter.codePointAt(0), 16777619);
  function random() {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  }
  const cuts = [];
  for (const [speaker, name] of hosts) {
    const lines = turns.filter(
      (t) =>
        t.speaker === speaker &&
        Number.isFinite(t.start) &&
        Number.isFinite(t.end) &&
        t.end > t.start,
    );
    let budget = lines.reduce((n, t) => n + t.end - t.start, 0) * 0.3;
    const slots = lines
      .map((line) => ({
        begin: Math.max(1.8, line.start + 0.2),
        end: Math.min(end - 0.9, line.end - 0.2),
        order: random(),
      }))
      .filter((slot) => slot.end - slot.begin >= 1.6)
      .sort((a, b) => a.order - b.order);
    for (const slot of slots) {
      if (budget < 1.6) break;
      const duration = Math.min(5.5, budget, slot.end - slot.begin);
      const start = slot.begin + random() * (slot.end - slot.begin - duration);
      cuts.push({ start, stop: start + duration, name });
      budget -= duration;
    }
  }
  return cuts.sort((a, b) => a.start - b.start);
}

export function hostFilm(stage, audio, turns, episodeId, fail) {
  const events = new AbortController();
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const cuts = planShots(turns, episodeId);
  const pool = new Map();
  const layer = stage.querySelector("canvas");
  let shot = null,
    enabled = false,
    dead = false,
    waiting = false;
  let currentSpeaker = null,
    boundaryTimer = 0,
    face,
    faceWork,
    graph,
    creatingGraph;
  const on = (target, event, fn) =>
    target.addEventListener(event, fn, { signal: events.signal });
  const bounds = [
    ...new Set(
      [
        ...turns.flatMap((t) => [t.start, t.end]),
        ...cuts.flatMap((c) => [c.start, c.stop]),
      ].filter(Number.isFinite),
    ),
  ].sort((a, b) => a - b);

  function activeSpeaker() {
    if (
      !enabled ||
      audio.paused ||
      audio.ended ||
      audio.seeking ||
      waiting ||
      document.hidden
    )
      return null;
    const cue = turns[cueAt(turns, audio.currentTime)];
    return cue && hosts.has(cue.speaker) ? cue.speaker : null;
  }

  function clearVideoFrame(item) {
    const video = item.video;
    delete video.dataset.frameReady;
    item.frameStart = video.currentTime;
    if (item.frameCallback != null)
      video.cancelVideoFrameCallback?.(item.frameCallback);
    item.frameCallback = null;
  }

  function hideVideo(item) {
    item.video.hidden = true;
    clearVideoFrame(item);
    item.video.pause();
  }

  function revealVideo(item) {
    const video = item.video;
    if (
      dead || shot !== item.name || !activeSpeaker() || video.hidden ||
      video.paused || video.seeking || video.readyState < 2 || !video.videoWidth ||
      video.dataset.frameReady
    ) return;
    video.dataset.frameReady = "true";
    face?.refresh();
  }

  function expectVideoFrame(item) {
    const video = item.video;
    if (
      video.hidden || video.dataset.frameReady || item.frameCallback != null ||
      !video.requestVideoFrameCallback
    ) return;
    item.frameCallback = video.requestVideoFrameCallback(() => {
      item.frameCallback = null;
      revealVideo(item);
    });
  }

  function prepare(name) {
    if (pool.has(name)) return pool.get(name);
    const el = document.createElement("div");
    el.className = "film-shot";
    el.hidden = true;
    el.setAttribute("aria-hidden", "true");
    const image = new Image();
    image.alt = "";
    const video = document.createElement("video");
    video.muted = video.defaultMuted = true;
    video.controls = false;
    video.playsInline = true;
    video.loop = true;
    video.disablePictureInPicture = true;
    video.preload = "none";
    video.poster = source(name, "webp");
    video.hidden = true;
    const item = {
      name, el, image, video, broken: false, frameStart: 0, frameCallback: null,
    };
    pool.set(name, item);
    on(video, "error", () => {
      item.broken = true;
      sync();
    });
    on(video, "loadeddata", () => sync());
    for (const event of ["waiting", "seeking", "emptied"]) {
      on(video, event, () => {
        clearVideoFrame(item);
        face?.refresh();
      });
    }
    for (const event of ["playing", "seeked"])
      on(video, event, () => expectVideoFrame(item));
    on(video, "timeupdate", () => {
      // Some older WebViews lack a frame callback. The media clock must move
      // before the video can replace its poster on those devices.
      if (Math.abs(video.currentTime - item.frameStart) >= 0.08) revealVideo(item);
    });
    on(image, "load", () => sync());
    on(image, "error", () => {
      if (enabled && name === "wide") fail();
    });
    el.append(image, video);
    stage.insertBefore(el, layer);
    image.src = source(name, "webp");
    return item;
  }

  function frame() {
    const item = pool.get(shot);
    if (!item) return null;
    return !item.video.hidden && item.video.dataset.frameReady
      ? item.video
      : item.image.naturalWidth
        ? item.image
        : null;
  }

  function loadFace() {
    if (face || faceWork || reduced.matches || dead) return;
    faceWork = import("./host-performance.mjs")
      .then(({ createHostPerformance }) => {
        if (enabled && !dead && !reduced.matches) {
          face = createHostPerformance(layer, {
            audio,
            frame,
            shot: () => shot,
            speaker: activeSpeaker,
            analyser: () => graph?.analyser ?? null,
          });
        }
      })
      .catch(() => {})
      .finally(() => {
        faceWork = null;
      });
  }

  function sync(seek = false) {
    clearTimeout(boundaryTimer);
    if (!enabled || dead) return;
    const t = audio.currentTime;
    const cue = turns[cueAt(turns, t)];
    const speaking = activeSpeaker();
    // A cut must pass BOTH the edit plan and the live half-open voice interval.
    const target = cue && hosts.get(cue.speaker);
    const detail =
      target &&
      cuts.some((c) => c.name === target && t >= c.start && t < c.stop);
    const next = detail && prepare(target).image.naturalWidth ? target : "wide";
    const cut = shot !== next;
    const previous = pool.get(shot);
    if (cut && previous) {
      previous.el.hidden = true;
      hideVideo(previous);
    }
    if (cut || seek || currentSpeaker !== speaking) {
      // Never composite the last pixels from Emma's shot onto Alex (or vice versa).
      layer.getContext("2d")?.clearRect(0, 0, layer.width, layer.height);
    }
    currentSpeaker = speaking;
    shot = next;
    stage.dataset.shot = next;
    stage.dataset.speaker = speaking || "";
    const item = prepare(next);
    item.el.hidden = false;
    const video = item.video;
    const motion = !reduced.matches && !item.broken;
    if (speaking && motion) {
      video.hidden = false;
      if (!video.hasAttribute("src")) video.src = source(next, "mp4");
      if (
        (seek || cut) &&
        video.readyState >= 1 &&
        Number.isFinite(video.duration)
      ) {
        clearVideoFrame(item);
        video.currentTime = t % video.duration;
      }
      video.playbackRate = audio.playbackRate;
      if (video.paused) void video.play().catch(() => {});
      expectVideoFrame(item);
      loadFace();
    } else if (!video.hidden) hideVideo(item);
    face?.refresh();
    if (
      !audio.paused &&
      !audio.ended &&
      !audio.seeking &&
      !waiting &&
      !document.hidden
    ) {
      const boundary = bounds.find((b) => b > t);
      if (boundary !== undefined)
        boundaryTimer = setTimeout(
          sync,
          Math.max(4, ((boundary - t) * 1000) / audio.playbackRate),
        );
    }
  }

  // Use the programme's audible element; never request a microphone or fetch a second audio track.
  function gesture() {
    if (!enabled || reduced.matches || dead) return;
    if (graph) {
      if (!graph.analysing) {
        graph.node.connect(graph.analyser);
        graph.analysing = true;
      }
      if (graph.context.state === "suspended")
        void graph.context.resume().catch(() => {});
      return;
    }
    if (creatingGraph) return;
    const Context = window.AudioContext || window.webkitAudioContext;
    if (!Context) return;
    let context;
    try {
      context = new Context();
    } catch {
      return;
    }
    creatingGraph = context;
    context
      .resume()
      .then(() => {
        if (
          dead ||
          !enabled ||
          reduced.matches ||
          context.state !== "running"
        ) {
          void context.close();
          return;
        }
        const analyser = context.createAnalyser();
        analyser.fftSize = 1024;
        analyser.smoothingTimeConstant = 0;
        const capture = audio.captureStream || audio.mozCaptureStream;
        let stream;
        try {
          stream = capture?.call(audio);
        } catch {}
        if (stream?.getAudioTracks().length) {
          const node = context.createMediaStreamSource(stream);
          node.connect(analyser);
          graph = { context, analyser, node, stream, analysing: true };
        } else {
          const node = context.createMediaElementSource(audio);
          node.connect(analyser);
          node.connect(context.destination);
          graph = { context, analyser, node, analysing: true };
        }
        face?.refresh();
      })
      .catch(() => {
        if (context.state !== "closed") void context.close();
      })
      .finally(() => {
        creatingGraph = null;
      });
  }
  on(document, "visibilitychange", () => sync(true));
  on(reduced, "change", () => {
    if (reduced.matches) {
      face?.dispose();
      face = null;
    }
    sync(true);
  });
  on(audio, "waiting", () => {
    waiting = true;
    sync();
  });
  on(audio, "playing", () => {
    waiting = false;
    sync();
  });
  on(audio, "seeking", () => sync(true));
  return {
    sync,
    gesture,
    setMode(show) {
      enabled = show;
      stage.hidden = !show;
      if (show) {
        sync(true);
        for (const name of new Set(cuts.map((c) => c.name))) prepare(name);
      } else {
        clearTimeout(boundaryTimer);
        face?.dispose();
        face = null;
        for (const item of pool.values()) {
          item.el.hidden = true;
          hideVideo(item);
        }
        shot = currentSpeaker = null;
        stage.dataset.speaker = "";
        if (graph?.analysing) {
          graph.node.disconnect(graph.analyser);
          graph.analysing = false;
        }
      }
    },
    dispose() {
      dead = true;
      enabled = false;
      events.abort();
      clearTimeout(boundaryTimer);
      face?.dispose();
      for (const item of pool.values()) {
        hideVideo(item);
        item.video.removeAttribute("src");
        item.video.load();
        item.el.remove();
      }
      if (graph) {
        graph.stream?.getTracks().forEach((track) => track.stop());
        graph.node.disconnect();
        void graph.context.close();
      }
    },
  };
}
