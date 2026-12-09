import {test} from 'node:test';
import assert from 'node:assert/strict';
import {OutputGate, Captions, warmMicrophone} from '../web/rtc.mjs';

function equipment() {
  return {muted:false, srcObject:null, paused:true, async play(){this.paused=false;},pause(){this.paused=true;}};
}

test('explicit cut kills audible output synchronously and permanently seals that peer', async () => {
  const audio = equipment(), gate = new OutputGate(audio), mic = {enabled:true};
  const remote = {enabled:true}, stream = {};
  gate.attach(remote,stream);
  assert.equal(remote.enabled,false);
  await gate.play();
  assert.equal(audio.srcObject,stream);
  gate.cut();
  assert.equal(audio.muted,true);
  assert.equal(audio.paused,true);
  assert.equal(remote.enabled,false);
  assert.equal(audio.srcObject,null);
  assert.equal(mic.enabled,true);
  assert.equal(await gate.play(),false);
  const late = {enabled:true};
  gate.attach(late,{});
  assert.equal(late.enabled,false);
  const fresh = new OutputGate(equipment());
  fresh.attach({enabled:true},{});
  assert.equal(await fresh.play(),true);
});

test('part 2 gates remote delivery even if a track arrives after prep begins', async () => {
  const audio = equipment(), gate = new OutputGate(audio);
  gate.cut();
  const remote = {enabled:true};
  gate.attach(remote,{});
  assert.equal(await gate.play(),false);
  assert.equal(remote.enabled,false);
  assert.equal(audio.srcObject,null);
});

test('play rejection becomes a recoverable playback status; in-flight play cannot undo a cut', async () => {
  const audio = equipment(), gate = new OutputGate(audio);
  audio.play = async () => { throw new Error('browser policy'); };
  gate.attach({enabled:false},{});
  await gate.play();
  assert.equal(gate.blocked,true);
  let release;
  audio.play = () => new Promise(r => {release=r;});
  const inFlight = gate.play();
  gate.cut();
  release();
  assert.equal(await inFlight,false);
  assert.equal(audio.muted,true);
});

test('two caption streams preserve exact fragments and replay deduplication', () => {
  const c = new Captions();
  const e = (id,dir,delta,start) => ({type:'session.'+dir+'_transcript.delta',event_id:id,delta,start_ms:start,end_ms:start+40});
  const f = e('1','input',' I',12);
  c.add(f,true); c.add(f,true);
  c.add(e('2','input',' I think',56),true);
  assert.equal(c.groups[0].text,' I I think');
  c.add(e('3','output',' Yes.',90),true);
  assert.equal(c.flush(1000,false),false);
  assert.equal(c.groups.length,1);
  c.flush(1100,true);
  assert.equal(c.groups[1].text,' Yes.');
  assert.equal(c.fragments[2].start,90);
  c.add(e('4','output','old answer tail',180),true);
  c.suppress();
  c.add(e('5','output','monologue interruption',300),false);
  c.add(e('6','input',' speaking',500),false);
  c.flush(1200,true);
  assert.equal(c.groups.at(-1).text,' speaking');
  assert.equal(c.fragments.length,6);
  assert.ok(c.groups.every(g => !g.text.includes('tail') && !g.text.includes('interruption')));
});

test('late coach text completes a fast utterance after the output goes quiet', () => {
  const c = new Captions();
  const delta = (id, kind, start_ms, end_ms, text) =>
    c.add({event_id:id, type:'session.'+kind+'_transcript.delta', start_ms, end_ms, delta:text}, true);
  const phrase = 'I appreciate how you made that point clear and backed it with a specific example.';
  c.flush(1000, true); // The voice can start before the first text arrives.
  delta('a', 'output', 2000, 2210, phrase);
  assert.equal(c.flush(1200, true), true);
  c.flush(1370, true); // The last audible samples.
  delta('u', 'input', 3000, 3300, ' Thanks.');
  delta('b', 'output', 2210, 2490, ' Well done.');
  assert.equal(c.flush(1680, false), true);
  delta('c', 'output', 2490, 2500, ' Really.');
  assert.equal(c.flush(2980, false), true);
  assert.deepEqual(c.groups.map(x => x.text), [phrase + ' Well done. Really.', ' Thanks.']);
  delta('future', 'output', 3700, 4750, ' A different response.');
  assert.equal(c.flush(3020, false), false);
  c.suppress();
  assert.equal(c.flush(3100, true), false);
  assert.equal(c.groups.length, 2);
});

test('non-trickle SDP waits for complete ICE and cancels on teardown or timeout', async () => {
  const {gatherCandidates} = await import('../web/rtc.mjs');
  const pc = new EventTarget(), life = new AbortController();
  pc.iceGatheringState = 'gathering';
  let sent = false;
  const done = gatherCandidates(pc, life.signal).then(() => { sent = true; });
  pc.dispatchEvent(new Event('icegatheringstatechange'));
  await Promise.resolve();
  assert.equal(sent,false);
  pc.iceGatheringState = 'complete';
  pc.dispatchEvent(new Event('icegatheringstatechange'));
  await done;
  assert.equal(sent,true);
  pc.iceGatheringState = 'gathering';
  const cancelled = gatherCandidates(pc,life.signal);
  life.abort();
  await assert.rejects(cancelled);
  await assert.rejects(gatherCandidates(pc,new AbortController().signal,1),/超时/);
});

test('a late microphone grant after leaving the start screen releases all tracks', async () => {
  const oldWindow = Object.getOwnPropertyDescriptor(globalThis, 'window');
  const oldNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
  let grant;
  const track = {enabled:true, stopped:false, stop(){this.stopped=true;}};
  try {
    Object.defineProperty(globalThis, 'window', {configurable:true, value:{isSecureContext:true, RTCPeerConnection:class {}}});
    Object.defineProperty(globalThis, 'navigator', {configurable:true, value:{mediaDevices:{
      getUserMedia:() => new Promise(resolve => {grant=resolve;})
    }}});
    const prepared = warmMicrophone();
    prepared.cancel();
    grant({getTracks:()=>[track]});
    await assert.rejects(prepared.promise, {name:'AbortError'});
    assert.equal(track.enabled,false);
    assert.equal(track.stopped,true);
  } finally {
    if (oldWindow) Object.defineProperty(globalThis,'window',oldWindow); else delete globalThis.window;
    if (oldNavigator) Object.defineProperty(globalThis,'navigator',oldNavigator); else delete globalThis.navigator;
  }
});

test('Android capture retries a device-open error once, skips preload and respects cancellation', async () => {
  const {requestMicrophone,prepareVoiceAudio}=await import('../web/rtc.mjs');
  const saved = ['window','document','navigator'].map(k => [k,Object.getOwnPropertyDescriptor(globalThis,k)]);
  const attempts=[];
  let fail='NotReadableError';
  try {
    Object.defineProperty(globalThis,'navigator',{configurable:true,value:{userAgent:'Android SpeakFlowAndroid/1',mediaDevices:{
      getUserMedia:async constraints=>{attempts.push(constraints);if(fail)throw new DOMException('device',fail);return {ok:true};},
    }}});
    Object.defineProperty(globalThis,'document',{configurable:true,value:{hidden:false}});
    Object.defineProperty(globalThis,'window',{configurable:true,value:{AudioContext:class{constructor(){throw new Error('unexpected playback activation');}}}});
    assert.equal(warmMicrophone(),null);
    prepareVoiceAudio();
    await assert.rejects(requestMicrophone(),{name:'NotReadableError'});
    assert.deepEqual(attempts,[{audio:true},{audio:{echoCancellation:false,noiseSuppression:false,autoGainControl:false}}]);
    attempts.length=0;fail='NotAllowedError';
    await assert.rejects(requestMicrophone(),{name:'NotAllowedError'});
    assert.equal(attempts.length,1);
    attempts.length=0;fail='NotReadableError';
    const controller=new AbortController();
    const pending=requestMicrophone(controller.signal);
    controller.abort();
    await assert.rejects(pending,{name:'AbortError'});
    assert.equal(attempts.length,1);
    attempts.length=0;
    const retried=requestMicrophone();
    await Promise.resolve();fail=null;
    assert.deepEqual(await retried,{ok:true});
    assert.equal(attempts.length,2);
  } finally{
    for(const [key,desc] of saved){if(desc)Object.defineProperty(globalThis,key,desc);else delete globalThis[key];}
  }
});
