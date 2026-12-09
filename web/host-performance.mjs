import { faceMatrix, gates } from "./host-rig.mjs";

// All positions are in the 1672 × 941 master puppet set. The renderer that
// animated head and shoulder planes also defines the per-actor projection.
const ACTORS = [
  { name: "Emma", mouth: [477, 299, 150, 127], eyes: [423, 200, 188, 107], brow: [415, 151, 190, 106] },
  { name: "Alex", mouth: [1044, 307, 145, 139], eyes: [1053, 198, 176, 116], brow: [1063, 164, 177, 105] },
];
const TILE_W = 208, TILE_H = 144, LAST_POSE = 8;
const ROUND_ROWS = 5, ACTOR_ROWS = ROUND_ROWS + 2;
const frameInterval = 1000 / 30;
const rest = { opening: 0, rounding: 0, stress: 0 };
const clamp = (x) => Math.max(0, Math.min(1, x));
const follow = (value, target, elapsed, time) =>
  value + (target - value) * (1 - Math.exp(-elapsed / time));
function smoothRange(low, high, value) {
  const x = clamp((value - low) / (high - low));
  return x * x * (3 - 2 * x);
}

// Different blink rhythms for the two puppets. A held top pose and a slower
// reopening suit the tactile materials and remain continuous across edits.
function blink(time, index) {
  const period = index ? 9.23 : 10.81;
  const phase = (time + (index ? .64 : 2.71)) % period;
  const offsets = index ? [1.6, 5.41] : [2.23, 6.42, 6.79];
  for (const offset of offsets) {
    const t = phase - offset;
    if (t >= 0 && t < .067) return t/.067;
    if (t >= .067 && t < .103) return 1;
    if (t >= .103 && t < .23) return (1 - (t-.103)/.127) ** 1.3;
  }
  return 0;
}

// The jaw follows the syllable energy; the lips move on a separate, softer
// curve. This keeps rounded vowels from snapping as the spectrum shifts.
function speechProbe() {
  let samples, spectrum, opening = 0, rounding = 0, stress = 0, quiet = 0;
  function reset() {
    opening = rounding = stress = quiet = 0;
  }
  function read(node, dt) {
    if (!node || node.context.state !== "running") {
      reset();
      return rest;
    }
    if (samples?.length !== node.fftSize) {
      samples = new Float32Array(node.fftSize);
      spectrum = new Float32Array(node.frequencyBinCount);
    }
    node.getFloatTimeDomainData(samples);
    let sum = 0, peak = 0;
    for (const x of samples) {
      sum += x * x;
      peak = Math.max(peak, Math.abs(x));
    }
    const rms = Math.sqrt(sum / samples.length);
    const elapsed = Math.min(dt, 75);
    if (rms <= .006 || peak <= .012) {
      quiet += elapsed;
      if (quiet >= 62 || opening < .035) {
        reset();
        return rest;
      }
      opening = follow(opening, 0, elapsed, 18);
      rounding = follow(rounding, 0, elapsed, 55);
      stress = follow(stress, 0, elapsed, 165);
      return { opening, rounding, stress };
    }
    quiet = 0;
    node.getFloatFrequencyData(spectrum);
    const hz = node.context.sampleRate / node.fftSize;
    let low = 0, mid = 0, hiss = 0, formantLow = 0, formantHigh = 0;
    for (let i = 1; i < spectrum.length && i * hz < 7900; i++) {
      const power = 10 ** (spectrum[i] / 10);
      if (i * hz >= 450 && i * hz < 1200) formantLow += power;
      if (i * hz >= 1200 && i * hz < 2800) formantHigh += power;
      if (i * hz < 900) low += power;
      else if (i * hz < 3200) mid += power;
      else hiss += power;
    }
    const voice = (low + mid) / (low + mid + hiss + 1e-12);
    const vowel = smoothRange(.35, .87, voice);
    const level = 1 - Math.exp(-(rms - .005) * 11);
    const formantBalance = formantLow / (formantLow + formantHigh + hiss * .35 + 1e-12);
    const roundTarget = smoothRange(.65, .985, formantBalance) *
      smoothRange(.012, .055, rms) * vowel;
    rounding = follow(rounding, roundTarget, elapsed, roundTarget > rounding ? 72 : 52);
    // Consonants with mainly high-frequency energy keep a smaller aperture.
    const target = level * (.22 + .78 * vowel) * (1 - .16 * rounding);
    opening = follow(opening, target, elapsed, target > opening ? 31 : (vowel < .35 ? 22 : 46));
    const accent = smoothRange(.34, .78, level) * vowel;
    stress = follow(stress, accent, elapsed, accent > stress ? 160 : 325);
    return { opening, rounding, stress };
  }
  return { reset, read };
}

/** Paint over the displayed plate; the caller owns the audio element and graph.
 * speaker() returns the single active cue at audio.currentTime, or null in gaps.
 * frame() and shot() describe the visible plate, including poster fallback.
 */
export function createHostPerformance(layer, { audio, frame, shot, analyser, speaker }) {
  const ctx = layer.getContext("2d", { alpha: true });
  if (!ctx) return { refresh() {}, dispose() {} };
  const image = new Image(), probe = speechProbe();
  const mouthLayer = document.createElement("canvas");
  mouthLayer.width = TILE_W;
  mouthLayer.height = TILE_H;
  const mouthContext = mouthLayer.getContext("2d", {alpha: true});
  if (mouthContext) mouthContext.globalCompositeOperation = "lighter";
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const events = new AbortController();
  let ready = false, disposed = false, buffering = false, painted = false;
  let raf = 0, lastPaint = NaN, lastHost = null, plate = null;
  let width = 0, height = 0, settleUntil = 0;
  function clear() {
    if (painted) ctx.clearRect(0, 0, width, height);
    painted = false;
  }
  function stop() {
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    lastPaint = NaN;
    lastHost = null;
    probe.reset();
    clear();
  }
  function playing() {
    return ready && !disposed && !document.hidden && !audio.paused && !audio.ended &&
      !audio.seeking && !buffering && audio.readyState >= 2 && width > 0 && height > 0;
  }
  function activeHost() {
    return audio.muted || audio.volume === 0 ? null : speaker();
  }
  function discardAudioWindow() {
    probe.reset();
    const node = analyser();
    // FFT samples precede the display clock. A contiguous change of speaker or
    // a seek must never transfer a previous speaker's remaining audio to a face.
    settleUntil = performance.now() + (node ? 1000 * node.fftSize / node.context.sampleRate : 0);
  }
  function refresh() {
    if (!playing()) {
      stop();
      return;
    }
    const next = frame();
    const host = activeHost();
    if (next !== plate || host !== lastHost) {
      clear();
      if (host !== lastHost) discardAudioWindow();
      lastHost = host;
      lastPaint = NaN;
    }
    plate = next;
    if (!raf) raf = requestAnimationFrame(draw);
  }
  function resize() {
    const rect = layer.getBoundingClientRect();
    width = rect.width;
    height = rect.height;
    const dpr = Math.min(devicePixelRatio || 1, 1.6);
    layer.width = Math.round(width * dpr);
    layer.height = Math.round(height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    painted = false;
    refresh();
  }
  function paint(now, dt) {
    clear();
    const view = shot();
    plate = frame();
    if (!plate || !Object.hasOwn(gates, view)) return;
    const time = audio.currentTime;
    const host = activeHost();
    if (host !== lastHost) discardAudioWindow();
    lastHost = host;
    const shape = host && now >= settleUntil ? probe.read(analyser(), dt) : rest;
    const clipTime = plate.tagName === "VIDEO" ? plate.currentTime || 0 : 0;
    function tile(box, row, pose, opacity = 1) {
      if (pose <= 0 || opacity <= .005) return;
      const [x, y, w, h] = box;
      ctx.globalAlpha = opacity;
      ctx.drawImage(image, pose * TILE_W, row * TILE_H, w, h, x, y, w, h);
      painted = true;
    }
    function mouth(box, firstRow) {
      const y = shape.rounding * (ROUND_ROWS - 1);
      const x = shape.opening * LAST_POSE;
      const row = Math.floor(y), column = Math.floor(x);
      if (!mouthContext) {
        tile(box, firstRow + Math.round(y), Math.round(x));
        return;
      }
      const [left, top, w, h] = box;
      mouthContext.clearRect(0, 0, w, h);
      // Pre-multiply neighbouring sculpts into one small patch. Layering the
      // transparent tiles directly on the video leaves doubled lip contours.
      function blend(r, c, weight) {
        if (!c || weight <= .004) return;
        mouthContext.globalAlpha = weight;
        mouthContext.drawImage(image, c * TILE_W, (firstRow + r) * TILE_H, w, h, 0, 0, w, h);
      }
      const a = x - column, b = y - row;
      blend(row, column, (1 - a) * (1 - b));
      blend(row, column + 1, a * (1 - b));
      blend(row + 1, column, (1 - a) * b);
      blend(row + 1, column + 1, a * b);
      ctx.globalAlpha = 1;
      ctx.drawImage(mouthLayer, 0, 0, w, h, left, top, w, h);
      painted = true;
    }
    for (let i = 0; i < ACTORS.length; i++) {
      const actor = ACTORS[i], row = i * ACTOR_ROWS;
      if (view !== "wide" && view !== actor.name.toLowerCase()) continue;
      const speaking = actor.name === host && shape.opening > 0;
      const closure = reduced.matches ? 0 : Math.round(LAST_POSE * blink(time, i));
      if (!speaking && !closure) continue;
      ctx.save();
      ctx.transform(...faceMatrix(actor.name, view, width, height, clipTime));
      if (speaking) mouth(actor.mouth, row);
      tile(actor.eyes, row + ROUND_ROWS, closure);
      if (speaking && !reduced.matches) {
        tile(actor.brow, row + ROUND_ROWS + 1, Math.round(LAST_POSE * shape.stress));
      }
      ctx.restore();
    }
    ctx.globalAlpha = 1;
  }
  function draw(now) {
    raf = 0;
    if (!playing()) {
      stop();
      return;
    }
    const elapsed = Number.isFinite(lastPaint) ? now - lastPaint : frameInterval;
    if (elapsed >= frameInterval - .25) {
      paint(now, elapsed);
      lastPaint = now;
    }
    raf = requestAnimationFrame(draw);
  }
  function resetAfterSeek() {
    stop();
    discardAudioWindow();
    buffering = false;
    refresh();
  }
  const observer = new ResizeObserver(resize);
  observer.observe(layer);
  const on = (target, event, handler) => target.addEventListener(event, handler, { signal: events.signal });
  for (const event of ["pause", "seeking", "ended", "emptied", "loadstart"]) on(audio, event, stop);
  on(audio, "waiting", () => { buffering = true; stop(); });
  on(audio, "playing", () => { buffering = false; refresh(); });
  on(audio, "seeked", resetAfterSeek);
  on(audio, "play", refresh);
  on(audio, "volumechange", refresh);
  on(document, "visibilitychange", refresh);
  image.onload = () => { if (!disposed) { ready = true; refresh(); } };
  image.src = new URL("./studio/host-v2-expressions.webp?v=3", import.meta.url).href;
  resize();
  return {
    refresh,
    dispose() {
      disposed = true;
      stop();
      observer.disconnect();
      events.abort();
      image.onload = null;
    },
  };
}
