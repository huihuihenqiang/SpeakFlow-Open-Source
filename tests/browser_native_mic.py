"""Chromium fallback transport regression using a local simulated Android message port.

The source packets contain a synthetic 523 Hz tone. The real helper decodes them
into an audio MediaStreamTrack. Check measured output before and after mute, and
immediate resource release on pagehide. No provider or phone is contacted.
"""
import functools
import json
import os
import shutil
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[1]

class Host(SimpleHTTPRequestHandler):
    def log_message(self,*args):
        pass


HTML="""<button id='go'>start microphone</button><script type='module'>
import {systemMicrophone} from '/native-mic.mjs';
location.hash='/live/t';
const nonce='00000000-0000-0000-0000-000000000000';
crypto.getRandomValues = array => {array.fill(0);return array;};
window.observed={sent:0,acks:0,stop:false};
window.testNativeNavigation=url=>{observed.request=url;};
let phase=0;
go.onclick=async()=>{
  const mic=window.fixtureMic=systemMicrophone('t');
  const ch=new MessageChannel();
  let timer,enabled=false;
  ch.port1.onmessage=ev=>{
    if(ev.data==='start'){
      ch.port1.postMessage('ready:16000:plain');
      timer=setInterval(()=>{
        if(!enabled)return;
        let raw='';
        for(let i=0;i<640;i++){
          const f=Math.round(Math.sin(phase)*22000);phase+=2*Math.PI*523/16000;
          raw+=String.fromCharCode(f&255,(f>>8)&255);
        }
        observed.sent++;ch.port1.postMessage('pcm:'+btoa(raw));
      },40);
    }else if(ev.data==='enable')enabled=true;
    else if(ev.data==='disable')enabled=false;
    else if(ev.data==='ack')observed.acks++;
    else if(ev.data==='stop'){clearInterval(timer);observed.stop=true;ch.port1.close();}
  };
  ch.port1.start();
  window.postMessage('speakflow-microphone/'+nonce, location.origin, [ch.port2]);
  const stream=await mic.stream();
  const track=stream.getAudioTracks()[0];
  window.initiallyBlocked=!track.enabled;
  track.enabled=true;
  const analyser=mic.context.createAnalyser(),samples=new Float32Array(2048);
  mic.context.createMediaStreamSource(stream).connect(analyser);
  window.rms=()=>{analyser.getFloatTimeDomainData(samples);return Math.sqrt(samples.reduce((s,n)=>s+n*n,0)/samples.length);};
  mic.setEnabled(true);
  const left=new RTCPeerConnection(window.testIce || {}),right=new RTCPeerConnection(window.testIce || {});
  window.testPeers=[left,right];
  const inbound=mic.context.createAnalyser();
  right.ontrack=e=>{
    const sink=window.testReceiver=new Audio();
    sink.srcObject=new MediaStream([e.track]);sink.muted=true;sink.play().catch(()=>{});
    window.testSource=mic.context.createMediaStreamSource(sink.srcObject);
    window.testSource.connect(inbound);
  };
  left.addTrack(track,stream);
  const complete=pc=>new Promise(resolve=>{
    const check=()=>{if(pc.iceGatheringState==="complete"){pc.removeEventListener('icegatheringstatechange',check);resolve();}};
    pc.addEventListener('icegatheringstatechange',check);check();
  });
  await left.setLocalDescription(await left.createOffer());await complete(left);
  await right.setRemoteDescription(left.localDescription);
  await right.setLocalDescription(await right.createAnswer());await complete(right);
  await left.setRemoteDescription(right.localDescription);
  window.remoteRms=()=>{inbound.getFloatTimeDomainData(samples);return Math.sqrt(samples.reduce((s,n)=>s+n*n,0)/samples.length);};
  window.remoteBytes=async()=>{let n=0;for(const v of (await right.getStats()).values()){if(v.type==="inbound-rtp")n+=v.bytesReceived || 0;}return n;};
};
</script>"""

def main():
    server=ThreadingHTTPServer(('127.0.0.1',0),functools.partial(Host,directory=str(ROOT/'web')))
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or shutil.which("chromium"))
            ctx=browser.new_context(user_agent="Android SpeakFlowAndroid/1 SpeakFlowNativeMic/1")
            if relay:=os.getenv("TEST_TURN_URL"):
                ice={"urls":[relay],"username":"fixture","credential":"local-audio-loop-test"}
                ctx.add_init_script("window.testIce="+json.dumps({"iceServers":[ice],"iceTransportPolicy":"relay"}))
            page=ctx.new_page()
            page.on("pageerror",lambda e:print("Page error",e,flush=True))
            # Stand in for Android WebViewClient's interception of the special
            # scheme. Stock headless Chrome would navigate to an unknown URL.
            module=(ROOT/'web/native-mic.mjs').read_text()
            assert module.count('location.assign(')==1
            page.route("**/native-mic.mjs",lambda r:r.fulfill(content_type="text/javascript",body=module.replace('location.assign(', 'window.testNativeNavigation(')))
            page.route("**/probe",lambda r:r.fulfill(content_type="text/html",body=HTML))
            page.goto("http://127.0.0.1:"+str(server.server_port)+"/probe")
            page.click("#go")
            page.wait_for_function("window.rms && rms() > .1 && observed.acks>2")
            assert page.evaluate("observed.request==='speakflow-device://microphone?request=00000000-0000-0000-0000-000000000000&attempt=t'")
            assert page.evaluate("initiallyBlocked && fixtureMic.receivedSamples()>1000 && observed.acks<=observed.sent")
            try:
                page.wait_for_function("window.remoteRms && remoteRms()>.05",timeout=14000)
            except Exception:
                print(page.evaluate("""async()=>({status:testPeers.map(p=>[p.iceGatheringState,p.connectionState]), local:rms(), rms:window.remoteRms?.(), bytes:window.remoteBytes?await remoteBytes():0, samples:fixtureMic.receivedSamples()})"""))
                raise
            assert page.evaluate("remoteBytes()")>100
            page.evaluate("fixtureMic.setEnabled(false)")
            page.wait_for_function("rms()<.001 && remoteRms()<.001")
            page.evaluate("fixtureMic.setEnabled(true)")
            page.wait_for_function("rms()>.1 && remoteRms()>.05")
            page.evaluate("window.dispatchEvent(new Event('pagehide'))")
            page.wait_for_function("observed.stop && fixtureMic.context.state==='closed'")
            assert not page.evaluate("document.querySelector('audio')")
            browser.close()
            print("PASS: permissioned bridge track initially disabled; PCM-to-track delivery over decoded WebRTC RTP, mute, resume and pagehide release")
    finally:
        server.shutdown()

if __name__=="__main__":
    main()
