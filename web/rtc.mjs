// The remote track has no per-answer identity. Once cut, this transport can never play again.
export class OutputGate {
  constructor(audio) {
    this.audio = audio;
    this.track = null;
    this.stream = null;
    this.open = false;
    this.sealed = false;
    this.blocked = false;
    audio.muted = true;
  }
  attach(track, stream) {
    this.track = track;
    this.stream = stream;
    track.enabled = this.open && !this.sealed;
    if (track.enabled) return this.play();
  }
  async play() {
    if (this.sealed) return false;
    this.open = true;
    if (!this.track) return true;
    this.track.enabled = true;
    this.audio.srcObject = this.stream;
    this.audio.muted = false;
    try {
      await this.audio.play();
      if (this.sealed) return false;
      this.blocked = false;
      return true;
    } catch {
      this.blocked = !this.sealed;
      return false;
    }
  }
  cut() {
    this.sealed = true;
    this.open = false;
    this.blocked = false;
    this.audio.muted = true;
    this.audio.pause();
    this.audio.srcObject = null;
    if (this.track) this.track.enabled = false;
  }
}

const kinds = new Map([
  ['session.input_transcript.delta', 'user'],
  ['session.output_transcript.delta', 'assistant'],
]);

// Live deltas may bisect words. Keep exact fragments and their approximate media times.
// Server-side sideband is the durable store. This is an in-memory live caption window.
export class Captions {
  constructor() {
    this.seen = new Set();
    this.fragments = [];
    this.pending = [];
    this.groups = [];
    this.lastVoice = -Infinity;
    this.voiceStart = null;
    this.transcriptStart = null;
  }
  add(e, outputAllowed, inputAllowed = true) {
    const role = kinds.get(e.type);
    if (!role || !e.event_id || typeof e.delta !== 'string' || this.seen.has(e.event_id)) return false;
    this.seen.add(e.event_id);
    const f = {role, id:e.event_id, text:e.delta, start:e.start_ms, end:e.end_ms};
    this.fragments.push(f);
    if (role === 'user') { if (inputAllowed) this.append(f); }
    else if (outputAllowed && f.text) this.pending.push(f);
    return true;
  }
  append(f) {
    // If my microphone already sent a caption, a late coach fragment can still
    // belong to the previous bubble. Use the service's original timestamps.
    let index = this.groups.length;
    while (index > 0 && f.start < this.groups[index - 1].start) index--;
    const previous = this.groups[index - 1];
    if (previous?.role === f.role && f.start - previous.end < 1800) {
      previous.text += f.text;
      previous.end = Math.max(previous.end, f.end);
    } else {
      this.groups.splice(index, 0, {...f});
    }
  }
  // Match the provider's fragments to the start of a locally heard burst. A
  // short tail window handles late events without running a fixed-speed typer.
  flush(now, voiced) {
    if (voiced) {
      if (now - this.lastVoice > 520) {
        this.voiceStart = now;
        this.transcriptStart = null;
      }
      this.lastVoice = now;
    }
    if (!this.pending.length || this.voiceStart === null) return false;
    if (this.transcriptStart === null) {
      if (now - this.lastVoice > 1500) return false;
      this.transcriptStart = this.pending[0].start ?? 0;
    }
    const through = this.transcriptStart + Math.min(now + 100, this.lastVoice + 380) - this.voiceStart;
    let changed = false;
    while (this.pending.length && (this.pending[0].end ?? through) <= through) {
      this.append(this.pending.shift());
      changed = true;
    }
    return changed;
  }
  suppress() {
    this.pending.length = 0;
    this.lastVoice = -Infinity;
    this.voiceStart = this.transcriptStart = null;
  }
}

export function errorText(error) {
  switch (error.name) {
    case 'NotAllowedError': return '麦克风未获允许。请查看下方的权限入口。';
    case 'NotFoundError': return '没有找到麦克风。请连接耳机或检查手机麦克风，然后重试。';
    case 'NotReadableError': return '麦克风权限已请求，但系统未能启动录音（NotReadableError）。请检查麦克风总开关、正在进行的通话和耳机连接，再重试。';
    case 'SecurityError': return '浏览器限制了麦克风访问。请用 Chrome 在独立的 HTTPS 页面打开。';
    case 'TimeoutError': return '连接超时。请检查网络和麦克风权限后继续。';
    default: return error.message || '连接中断。请检查网络后继续。';
  }
}

export function timed(promise, ms, label) {
  let timer;
  return Promise.race([promise, new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(label)), ms);
  })]).finally(() => clearTimeout(timer));
}

export async function gatherCandidates(pc, signal, timeout = 10000) {
  signal.throwIfAborted();
  if (pc.iceGatheringState === 'complete') return;
  let listener;
  try {
    await timed(new Promise((resolve,reject) => {
      listener = () => {
        if (signal.aborted) reject(signal.reason);
        else if (pc.iceGatheringState === 'complete') resolve();
      };
      pc.addEventListener('icegatheringstatechange',listener);
      signal.addEventListener('abort',listener);
      listener();
    }),timeout,'网络候选地址收集超时，请切换网络后重试。');
  } finally {
    pc.removeEventListener('icegatheringstatechange',listener);
    signal.removeEventListener('abort',listener);
  }
}

function meter(ctx, stream) {
  if (!ctx) return null;
  const media = ctx.createMediaStreamSource(stream);
  const analyser = ctx.createAnalyser();
  analyser.fftSize = 512;
  media.connect(analyser); // No connection to destination: the only audible path is OutputGate.
  const samples = new Float32Array(analyser.fftSize);
  return () => {
    analyser.getFloatTimeDomainData(samples);
    let power = 0;
    for (const sample of samples) power += sample * sample;
    return Math.sqrt(power / samples.length);
  };
}

const androidApp = () => navigator.userAgent?.includes('SpeakFlowAndroid/1');

export async function requestMicrophone(signal) {
  if (androidApp()) {
    try {
      return await navigator.mediaDevices.getUserMedia({audio:true});
    } catch (e) {
      if(e.name!=='NotReadableError')throw e;
      // A WebView AudioRecord route may still be unwinding after playback. Only
      // retry a device-open failure; a denied permission must never be re-prompted.
      await new Promise(resolve=>setTimeout(resolve,350));
      if(signal?.aborted || document.hidden)throw new DOMException('已停止请求麦克风。','AbortError');
      return navigator.mediaDevices.getUserMedia({audio:{echoCancellation:false,noiseSuppression:false,autoGainControl:false}});
    }
  }
  return navigator.mediaDevices.getUserMedia({audio:{
    echoCancellation:true, noiseSuppression:true, autoGainControl:true, channelCount:1,
  }});
}

// Started only by the explicit practice tap. Keep every track disabled until
// the active peer takes over and the server authorizes the current stage.
export function warmMicrophone() {
  if (navigator.userAgent?.includes('SpeakFlowAndroid/1')) return null;
  if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia || !window.RTCPeerConnection) return null;
  let stream, cancelled = false;
  const promise = (async () => {
    stream = await requestMicrophone();
    for (const track of stream.getTracks()) {
      track.enabled = false;
      if (cancelled) track.stop();
    }
    if (cancelled) throw new DOMException("已离开练习", "AbortError");
    return stream;
  })();
  promise.catch(() => {}); // Permission can be denied before lesson creation resolves.
  return {promise, cancel() {
    cancelled = true;
    stream?.getTracks().forEach(track => track.stop());
  }};
}

let primedContext = null, primeTimer = 0;
// Resume the browser audio graph inside the original tap, before route and API waits.
export function prepareVoiceAudio() {
  const Context = window.AudioContext || window.webkitAudioContext;
  if (!Context || document.hidden || androidApp()) return;
  try {
    if (!primedContext || primedContext.state === 'closed') primedContext = new Context();
    primedContext.resume().catch(() => {});
    clearTimeout(primeTimer);
    primeTimer = setTimeout(() => {
      primedContext?.close().catch(() => {}); primedContext = null;
    },45000);
  } catch { /* LivePeer can retry on a subsequent user gesture. */ }
}

export class LivePeer {
  constructor({api, attemptId, onEvent, onLoss, onHardware}) {
    this.api = api;
    this.attemptId = attemptId;
    this.onEvent = onEvent;
    this.onLoss = onLoss;
    this.onHardware = onHardware;
    this.audio = new Audio();
    this.audio.playsInline = true;
    this.gate = new OutputGate(this.audio);
    this.captions = new Captions();
    this.stream = null;
    this.inputAllowed = false;
    this.muted = false;
    this.ended = false;
    this.started = false;
    this.sessionId = null;
    this.life = new AbortController();
    this.lossTimer = null;
    this.trackTimer = null;
  }
  unlock() {
    const Context = window.AudioContext || window.webkitAudioContext;
    if (Context) {
      this.context = primedContext || new Context();
      primedContext = null;
      clearTimeout(primeTimer);
      this.context.resume().catch(() => {});
    }
  }
  setInput(allowed, muted) {
    this.inputAllowed = allowed;
    this.muted = muted;
    this.nativeMic?.setEnabled(!this.ended && allowed && !muted);
    this.stream?.getAudioTracks().forEach(t => { t.enabled = !this.ended && allowed && !muted; });
  }
  cut() {
    this.gate.cut();
    this.captions.suppress();
  }
  stopDevices() {
    this.ended = true;
    this.life.abort();
    this.nativeMic?.setEnabled(false);
    this.cut();
    this.stream?.getTracks().forEach(track => track.stop());
    clearTimeout(this.lossTimer);
    clearTimeout(this.trackTimer);
    if (!this.nativeMic && this.context?.state !== 'closed') this.context?.close().catch(() => {});
  }
  dispose() {
    this.stopDevices();
    this.channel?.close();
    this.pc?.close();
    this.gate.track?.stop();
  }
  assertActive() {
    if (this.ended) throw new Error('本次连接已停止。');
  }
  async connect(onOffer, onState, warm = null) {
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      throw new Error('麦克风需要安全连接。请用手机 Chrome 打开 HTTPS 地址，或在本机使用 localhost。');
    }
    if (!window.RTCPeerConnection) throw new Error('当前浏览器未提供 WebRTC，请在最新版 Chrome 中打开。');
    this.nativeMic = warm?.nativeMic;
    if(this.nativeMic)this.context=this.nativeMic.context;
    else if(!androidApp())this.unlock();
    onState('permission');
    const requested = this.nativeMic ? this.nativeMic.stream() : warm?.promise || requestMicrophone(this.life.signal);
    // A late permission grant after exit/timeout must not leave a live microphone.
    requested.then(stream => { if (this.ended) stream.getTracks().forEach(t => t.stop()); }, () => {});
    this.stream = await timed(requested, 45000, '麦克风权限等待超时。请检查 Chrome 的网站权限并重试。');
    this.assertActive();
    if(!this.context && androidApp())this.unlock();
    this.setInput(this.inputAllowed, this.muted);
    this.inputLevel = meter(this.context, this.stream);
    onState('connecting');
    const pc = this.pc = new RTCPeerConnection();
    pc.onconnectionstatechange = () => {
      clearTimeout(this.lossTimer);
      if (this.ended) return;
      if (pc.connectionState === 'failed' || pc.connectionState === 'closed') this.onLoss('语音连接已断开，最后一句可能未送达。');
      if (pc.connectionState === 'disconnected') this.lossTimer = setTimeout(() => this.onLoss('语音连接中断，最后一句可能未送达。'), 3000);
    };
    pc.ontrack = e => {
      if (this.ended || e.track.kind !== 'audio') return;
      const remote = new MediaStream([e.track]);
      this.outputLevel = meter(this.context, remote);
      Promise.resolve(this.gate.attach(e.track, remote)).then(() => this.onHardware());
    };
    for (const track of this.stream.getAudioTracks()) {
      track.onended = () => { if (!this.ended) this.onLoss('麦克风已断开。请检查权限或音频设备，然后继续。'); };
      track.onmute = () => {
        clearTimeout(this.trackTimer);
        this.trackTimer = setTimeout(() => {
          if (!this.ended && track.muted && this.inputAllowed && !this.muted) this.onLoss('麦克风输入被系统中断。请检查通话或蓝牙设备，然后继续。');
        }, 3000);
      };
      track.onunmute = () => clearTimeout(this.trackTimer);
      pc.addTrack(track, this.stream);
    }
    const channel = this.channel = pc.createDataChannel('oai-events');
    let notifyStarted;
    const sessionStarted = new Promise(resolve => { notifyStarted = resolve; });
    channel.onmessage = msg => {
      if (this.ended) return;
      let e;
      try { e = JSON.parse(msg.data); } catch { return; }
      if (e.type === 'session.started') { this.started = true; notifyStarted(); }
      if (kinds.has(e.type)) {
        this.captions.add(e, this.gate.open && !this.gate.sealed, this.inputAllowed);
      }
      this.onEvent(e);
    };
    channel.onclose = () => {
      if (!this.ended) this.onLoss('语音事件通道已关闭，最后一句可能未送达。');
    };
    await pc.setLocalDescription(await pc.createOffer());
    await gatherCandidates(pc,this.life.signal);
    this.assertActive();
    this.allocation = this.api('/api/live', {attempt_id:this.attemptId, offer:pc.localDescription.sdp});
    const {session_id, answer, state} = await this.allocation;
    this.sessionId = session_id;
    if (this.ended) return; // The close path awaits allocation and retires this exact lease.
    await onOffer(state);
    this.assertActive();
    await pc.setRemoteDescription({type:'answer', sdp:answer});
    await timed(sessionStarted, 16000, '未收到 GPT-Live 启动确认。请检查网络后重试。');
    this.assertActive();
  }
}
