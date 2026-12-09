// Manual microphone and audible-output levels follow ElevenLabs UI's Orb pattern.
export function voiceFigure(surface) {
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  let previous = "";
  function update(mic, speaker) {
    const level = (v) =>
      reduced.matches
        ? 0
        : Math.round(Math.min(1, Math.max(0, v) * 6) * 32) / 32;
    const a = level(mic),
      b = level(speaker),
      key = a + "/" + b;
    if (previous === key) return;
    previous = key;
    surface.style.setProperty(
      "--voice-scale",
      String(1 + 0.045 * a + 0.025 * b),
    );
    surface.style.setProperty("--cloud-shift", 4 * a - 8 * b + "px");
  }
  return {
    update,
    dispose: () => {
      surface.removeAttribute("style");
    },
  };
}

// Canvas bars adapted from ElevenLabs UI Waveform (MIT, see licenses/ElevenLabs-UI.txt).
// null means this audio path is closed. Zero means an open path measured silence.
export function voiceMeter(canvas, color) {
  const ctx = canvas.getContext("2d");
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  let bars = [],
    lastSample = 0,
    width = 0,
    height = 0;
  function paint() {
    if (!ctx || !width || !height) return;
    ctx.clearRect(0, 0, width, height);
    const step = 4;
    ctx.fillStyle = color;
    bars.forEach((value, index) => {
      const bar = Math.max(1, value * height);
      if (!value) return;
      ctx.beginPath();
      ctx.roundRect(index * step, (height - bar) / 2, 2.4, bar, 1.2);
      ctx.fill();
    });
  }
  const observer = new ResizeObserver(() => {
    const rect = canvas.getBoundingClientRect();
    width = rect.width;
    height = rect.height;
    const scale = Math.min(devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    ctx?.setTransform(scale, 0, 0, scale, 0, 0);
    bars = Array(Math.max(1, Math.floor(width / 4))).fill(0);
    paint();
  });
  observer.observe(canvas);
  function sample(value, t) {
    if (value === null || reduced.matches) {
      if (bars.some(Boolean)) {
        bars.fill(0);
        paint();
      }
      return;
    }
    if (!width || t - lastSample < 90) return;
    lastSample = t;
    bars.shift();
    bars.push(Math.min(1, Math.max(0, value) * 6));
    paint();
  }
  return { sample, dispose: () => observer.disconnect() };
}
