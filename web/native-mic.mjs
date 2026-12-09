// Android foreground fallback. No network, storage or AudioContext speaker output.
// Call synchronously from the user's system-microphone button. The APK checks
// the main-frame gesture, exact HTTPS origin, document and attempt before opening a port.
export function systemMicrophone(attemptId, onLoss) {
  if (!/^[a-zA-Z0-9_-]{1,100}$/.test(attemptId) || document.hidden ||
      window.top !== window || location.hash !== "#/live/"+attemptId ||
      !window.isSecureContext || !navigator.userAgent.includes("SpeakFlowNativeMic/1")) {
    throw new Error("请在 SpeakFlow App 的实时练习页打开系统麦克风。");
  }
  const Context = window.AudioContext || window.webkitAudioContext;
  const ctx = new Context();
  const destination = ctx.createMediaStreamDestination();
  const template = destination.stream.getAudioTracks()[0];
  template.enabled = false;
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  const hex = Array.from(bytes, b => ("0"+b.toString(16)).slice(-2)).join("");
  const nonce = [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join("-");
  let samplesReceived=0;
  let port, settled = false, closed = false, enabled = false, rate = 0, nextFrame = 0, ping;
  let recorderInfo, graphReady=false;
  let readyResolve, readyReject;
  const ready = new Promise((resolve,reject) => { readyResolve=resolve; readyReject=reject; });
  ready.catch(() => {});
  const activeSources = new Set();
  function flush() {
    activeSources.forEach(source => { try { source.stop(); } catch (_) {} source.disconnect(); });
    activeSources.clear();
    nextFrame=0;
  }
  function confirmReady() {
    if(closed || settled || !recorderInfo || !graphReady)return;
    settled=true;
    clearTimeout(timeout);
    readyResolve(recorderInfo);
  }
  function cancel() {
    if (closed) return;
    closed=true;
    clearTimeout(timeout); clearInterval(ping);
    window.removeEventListener("message", receive);
    window.removeEventListener("pagehide", cancel);
    document.removeEventListener("visibilitychange", visibility);
    if (port) {
      try { port.postMessage("stop"); } catch (_) {}
      port.close(); port=null;
    }
    flush();
    template.stop();
    ctx.close().catch(() => {});
    if (!settled) {settled=true; readyReject(new DOMException("系统麦克风已停止。","AbortError"));}
  }
  function fail(reason) {
    if(closed)return;
    const message=reason==="permission"?"系统拒绝录音。请在 SpeakFlow 应用权限中开启麦克风。":
      reason==="unavailable" || reason==="read"?"Android 录音设备未能启动或已断开。请检查系统麦克风总开关、通话及耳机连接。":
      "系统录音未能连接。请确认已安装含系统录音入口的 APK，然后重试。";
    if(!settled){ settled=true; readyReject(new Error(message)); }
    else if(onLoss)onLoss(message);
    cancel();
  }
  function setEnabled(value) {
    value=Boolean(value);
    if(closed || enabled===value)return;
    enabled=value;
    if(!value)flush();
    if(port)port.postMessage(value?"enable":"disable");
  }
  function bufferPcm(encoded) {
    if(!rate || !enabled || ctx.state!=="running" || activeSources.size>=5)return;
    const raw=atob(encoded), length=raw.length/2;
    if(!Number.isInteger(length) || length<1 || length>rate/20)return;
    samplesReceived+=length;
    const buffer=ctx.createBuffer(1,length,rate);
    const samples=buffer.getChannelData(0);
    for(let i=0;i<length;i++){
      const word=raw.charCodeAt(i*2) | (raw.charCodeAt(i*2+1)<<8);
      samples[i]=(word>=32768?word-65536:word)/32768;
    }
    const source=ctx.createBufferSource();
    source.buffer=buffer;
    source.connect(destination);
    source.onended=()=>{source.disconnect();activeSources.delete(source);};
    activeSources.add(source);
    const start=Math.max(ctx.currentTime+0.008,nextFrame);
    source.start(start);nextFrame=start+buffer.duration;
  }
  function receive(event) {
    if(closed || port || event.data!=="speakflow-microphone/"+nonce || !event.ports || event.ports.length!==1)return;
    port=event.ports[0];
    port.onmessage=msg=>{
      if(closed || typeof msg.data!=="string")return;
      const data=msg.data;
      if(data.indexOf("ready:")===0 && !settled){
        const parts=data.split(":");rate=Number(parts[1]);
        if(![16000,44100,48000].includes(rate))return fail("unavailable");
        recorderInfo={sampleRate:rate, echoCancellation:parts[2]==="aec"};
        confirmReady();
      }else if(data.indexOf("pcm:")===0){
        try{if(data.length<=6500)bufferPcm(data.slice(4));}finally{if(port)port.postMessage("ack");}
      }else if(data.indexOf("error:")===0)fail(data.slice(6));
    };
    port.start();
    port.postMessage("start");
    ping=setInterval(()=>{if(port)port.postMessage("ping");},1500);
  }
  function visibility(){if(document.hidden)cancel();}
  const timeout=setTimeout(()=>fail("timeout"),12000);
  window.addEventListener("message",receive);
  window.addEventListener("pagehide",cancel);
  document.addEventListener("visibilitychange",visibility);
  ctx.resume().then(()=>{
    graphReady=ctx.state==="running";
    if(graphReady)confirmReady();else fail("unavailable");
  }).catch(()=>fail("unavailable"));
  // Do not defer this navigation. Android validates WebResourceRequest.hasGesture().
  location.assign("speakflow-device://microphone?request="+nonce+"&attempt="+encodeURIComponent(attemptId));
  return {
    ready, setEnabled, cancel, context:ctx,
    receivedSamples:()=>samplesReceived,
    async stream(){
      await ready;
      if(closed)throw new DOMException("系统麦克风已停止。","AbortError");
      return new MediaStream([template.clone()]);
    },
  };
}
