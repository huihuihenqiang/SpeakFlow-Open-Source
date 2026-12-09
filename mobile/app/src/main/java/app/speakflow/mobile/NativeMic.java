package app.speakflow.mobile;

import android.Manifest;
import android.app.Activity;
import android.content.pm.PackageManager;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.media.audiofx.AcousticEchoCanceler;
import android.media.audiofx.NoiseSuppressor;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Base64;
import android.webkit.WebMessage;
import android.webkit.WebMessagePort;
import android.webkit.WebView;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * User-selected fallback when WebView cannot initialize its microphone. One private
 * message port is transferred to the initiating HTTPS document. The microphone
 * never reaches unrelated WebView pages and nothing is recorded to disk.
 */
final class NativeMic {
    private final Activity activity;
    private final WebView web;
    private final String origin, document;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final AtomicInteger outstanding = new AtomicInteger();
    private WebMessagePort port;
    private volatile boolean closed, enabled;
    private volatile long lastContact;
    private volatile AudioRecord recorder;
    private boolean starting;

    NativeMic(Activity activity,WebView web,String origin,String document){
        this.activity=activity;this.web=web;this.origin=origin;this.document=document;
    }
    boolean isClosed(){return closed;}
    boolean matches(String url){return url!=null && document.equals(url) && ServiceClient.sameOrigin(origin,url);}

    void open(String request){
        lastContact=SystemClock.elapsedRealtime();
        WebMessagePort[] channel=web.createWebMessageChannel();
        port=channel[0];
        port.setWebMessageCallback(new WebMessagePort.WebMessageCallback(){
            @Override public void onMessage(WebMessagePort receiving,WebMessage msg){
                if(closed || !matches(web.getUrl())){close();return;}
                String command=msg.getData();
                lastContact=SystemClock.elapsedRealtime();
                if("start".equals(command) && !starting){
                    starting=true;
                    if(activity.checkSelfPermission(Manifest.permission.RECORD_AUDIO)!=PackageManager.PERMISSION_GRANTED){
                        fail("permission");return;
                    }
                    new Thread(()->capture(),"speakflow-microphone").start();
                }else if("ack".equals(command)){
                    outstanding.updateAndGet(n->Math.max(0,n-1));
                }else if("enable".equals(command))enabled=true;
                else if("disable".equals(command))enabled=false;
                else if("stop".equals(command))close();
            }
        });
        web.postWebMessage(new WebMessage("speakflow-microphone/"+request,new WebMessagePort[]{channel[1]}),Uri.parse(origin));
        ui.postDelayed(watchdog,2000);
    }
    private final Runnable watchdog=new Runnable(){
        @Override public void run(){
            if(closed)return;
            if(!matches(web.getUrl()) || SystemClock.elapsedRealtime()-lastContact>7000){close();return;}
            ui.postDelayed(this,2000);
        }
    };
    private void send(String data){
        if(closed || port==null)return;
        if(!matches(web.getUrl())){close();return;}
        try{port.postMessage(new WebMessage(data));}
        catch(IllegalStateException e){close();}
    }
    private void fail(String code){send("error:"+code);close();}

    private AudioRecord openRecorder(){
        for(int source:new int[]{MediaRecorder.AudioSource.VOICE_COMMUNICATION,MediaRecorder.AudioSource.MIC}){
            for(int hz:new int[]{48000,16000,44100}){
                if(closed)return null;
                int min=AudioRecord.getMinBufferSize(hz,AudioFormat.CHANNEL_IN_MONO,AudioFormat.ENCODING_PCM_16BIT);
                if(min<=0)continue;
                AudioRecord candidate=null;boolean opened=false;
                try{
                    candidate=new AudioRecord(source,hz,AudioFormat.CHANNEL_IN_MONO,AudioFormat.ENCODING_PCM_16BIT,
                        Math.max(min*2,hz/5));
                    if(candidate.getState()==AudioRecord.STATE_INITIALIZED){
                        candidate.startRecording();
                        if(candidate.getRecordingState()==AudioRecord.RECORDSTATE_RECORDING){opened=true;return candidate;}
                    }
                }catch(IllegalStateException | IllegalArgumentException e){/* Try the next hardware-supported route. */}
                finally{if(candidate!=null && !opened)candidate.release();}
            }
        }
        return null;
    }

    private void capture(){
        android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_AUDIO);
        AudioRecord input=null;
        AcousticEchoCanceler echo=null;
        NoiseSuppressor noise=null;
        try{
            input=openRecorder();
            if(input==null){if(!closed)ui.post(()->fail("unavailable"));return;}
            recorder=input;
            if(closed)return;
            final int hz=input.getSampleRate(), frames=hz/25;
            // Hardware AEC is optional. The primary WebRTC capture path uses WebRTC processing.
            try{
                if(AcousticEchoCanceler.isAvailable())echo=AcousticEchoCanceler.create(input.getAudioSessionId());
                if(echo!=null)echo.setEnabled(true);
                if(NoiseSuppressor.isAvailable())noise=NoiseSuppressor.create(input.getAudioSessionId());
                if(noise!=null)noise.setEnabled(true);
            }catch(RuntimeException ignored){}
            short[] samples=new short[frames];
            byte[] pcm=new byte[frames*2];
            boolean ready=false;
            while(!closed){
                int n=input.read(samples,0,samples.length,AudioRecord.READ_BLOCKING);
                if(closed)break;
                if(n<=0){ui.post(()->fail("read"));break;}
                if(!ready){
                    ready=true;
                    final boolean aec=echo!=null && echo.getEnabled();
                    ui.post(()->send("ready:"+hz+":"+(aec?"aec":"plain")));
                }
                // Keep at most four 40-ms packets across UI/renderer stalls. Inputs
                // during preparation/mute and excess backlog are never forwarded.
                if(!enabled || outstanding.get()>=4)continue;
                for(int i=0;i<n;i++){pcm[i*2]=(byte)samples[i];pcm[i*2+1]=(byte)(samples[i]>>8);}
                final String packet=Base64.encodeToString(pcm,0,n*2,Base64.NO_WRAP);
                outstanding.incrementAndGet();
                ui.post(()->{
                    if(!enabled || closed){outstanding.updateAndGet(v->Math.max(0,v-1));return;}
                    send("pcm:"+packet);
                });
            }
        }catch(SecurityException e){ui.post(()->fail("permission"));}
        catch(RuntimeException e){ui.post(()->fail("unavailable"));}
        finally{
            if(echo!=null)echo.release();
            if(noise!=null)noise.release();
            recorder=null;
            if(input!=null){
                try{input.stop();}catch(IllegalStateException ignored){}
                input.release();
            }
        }
    }
    void close(){
        if(closed)return;
        closed=true;enabled=false;ui.removeCallbacks(watchdog);
        if(port!=null){try{port.close();}catch(IllegalStateException ignored){}port=null;}
        AudioRecord current=recorder;
        if(current!=null){
            try{current.stop();}catch(IllegalStateException ignored){}
        }
    }
}
