package app.speakflow.mobile;

import android.app.*;
import android.content.*;
import android.content.res.AssetFileDescriptor;
import android.media.*;
import android.media.session.*;
import android.os.*;
import android.webkit.CookieManager;
import android.widget.Toast;
import java.util.concurrent.*;
import org.json.JSONObject;

public final class PodcastService extends Service {
    private static final String CHANNEL="episodes";
    private static final int NOTICE=429;
    private final Handler main=new Handler(Looper.getMainLooper());
    private final ExecutorService writes=Executors.newSingleThreadExecutor();
    private MediaSession session;
    private MediaPlayer player;
    private EpisodeSource source;
    private AudioManager audio;
    private AudioFocusRequest focus;
    static final String BUILTIN="builtin-episode";
    private String id,base,title="SpeakFlow";
    final class PlayerBinder extends Binder {PodcastService service(){return PodcastService.this;}}
    boolean currentBuiltin(){return BUILTIN.equals(id);}
    boolean isPlayingBuiltin(){return currentBuiltin() && ready && player!=null && player.isPlaying();}
    int positionBuiltin(){return currentBuiltin() && ready && player!=null?player.getCurrentPosition():getSharedPreferences("podcasts",0).getInt("builtinPosition",0);}
    int durationBuiltin(){return currentBuiltin() && ready && player!=null?player.getDuration():0;}
    void setBuiltinSpeed(float speed){
        if(!currentBuiltin())return;
        rate=speed;
        if(isPlayingBuiltin())try{player.setPlaybackParams(player.getPlaybackParams().setSpeed(rate));refresh();}catch(RuntimeException ignored){}
    }
    void toggleBuiltin(){if(currentBuiltin() && ready){if(isPlayingBuiltin())pause();else play();}}
    void seekBuiltin(int milliseconds){if(currentBuiltin() && ready){seek(milliseconds);main.postDelayed(()->{if(currentBuiltin() && ready)save();},350);}}

    private boolean ready,focused;
    private int firstPosition;
    private float rate;
    private final Runnable heartbeat=new Runnable(){
        public void run(){if(player!=null && ready){if(player.isPlaying())save();state();}main.postDelayed(this,8000);}
    };
    private final BroadcastReceiver unplugged=new BroadcastReceiver(){public void onReceive(Context c,Intent i){pause();}};
    public void onCreate(){
        super.onCreate();
        NotificationManager manager=getSystemService(NotificationManager.class);
        manager.createNotificationChannel(new NotificationChannel(CHANNEL,"播客播放",NotificationManager.IMPORTANCE_LOW));
        audio=getSystemService(AudioManager.class);
        focus=new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
            .setAudioAttributes(attributes()).setWillPauseWhenDucked(true)
            .setOnAudioFocusChangeListener(change->{if(change<0)pause();},main).build();
        session=new MediaSession(this,"SpeakFlow podcast");
        session.setCallback(new MediaSession.Callback(){
            public void onPlay(){play();}
            public void onPause(){pause();}
            public void onStop(){end();}
            public void onSeekTo(long pos){seek(pos);}
            public void onFastForward(){jump(10000);}
            public void onRewind(){jump(-10000);}
        });
        if(Build.VERSION.SDK_INT>=33)registerReceiver(unplugged,new IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY),RECEIVER_NOT_EXPORTED);
        else registerReceiver(unplugged,new IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY));
        main.postDelayed(heartbeat,8000);
    }
    private AudioAttributes attributes(){return new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build();}
    @Override public int onStartCommand(Intent intent,int flags,int startId){
        if(intent==null){stopSelf();return START_NOT_STICKY;}
        String action=intent.getAction();
        boolean local="playBuiltin".equals(action);
        if(local || "playEpisode".equals(action)){
            releasePlayer();
            id=local?BUILTIN:intent.getStringExtra("id");if(!local && (id==null || !id.matches("[a-fA-F0-9-]{36}"))){stopSelf();return START_NOT_STICKY;}
            base=ServiceClient.base(this);String heading=intent.getStringExtra("title");title=heading==null?"SpeakFlow 播客":heading;
            firstPosition=(int)(1000*Math.max(0,Math.min(3600,intent.getDoubleExtra("seconds",0))));
            rate=Math.max(.75f,Math.min(1.5f,intent.getFloatExtra("rate",1)));
            session.setActive(true);startForeground(NOTICE,notice());
            try{
                final MediaPlayer p=new MediaPlayer();player=p;p.setWakeMode(this,PowerManager.PARTIAL_WAKE_LOCK);p.setAudioAttributes(attributes());
                p.setOnPreparedListener(done->{if(player!=done)return;ready=true;
                    session.setMetadata(new MediaMetadata.Builder().putString(MediaMetadata.METADATA_KEY_TITLE,title)
                        .putString(MediaMetadata.METADATA_KEY_ARTIST,"Emma & Alex").putLong(MediaMetadata.METADATA_KEY_DURATION,p.getDuration()).build());
                    if(firstPosition>0 && firstPosition<p.getDuration()-1000)p.seekTo(firstPosition);
                    play();
                });
                p.setOnErrorListener((dead,what,extra)->{if(dead==player)fail();return true;});
                p.setOnCompletionListener(done->{if(done==player){
                    if(currentBuiltin())getSharedPreferences("podcasts",0).edit().putInt("builtinPosition",0).apply();
                    else save();
                    ready=false;end();
                }});
                if(local){
                    String file=BuiltinContent.read(this,"episode.json").getString("audio");
                    if(!file.matches("[A-Za-z0-9_.-]+"))throw new IllegalArgumentException();
                    try(AssetFileDescriptor fd=getAssets().openFd("builtin/"+file)){
                        p.setDataSource(fd.getFileDescriptor(),fd.getStartOffset(),fd.getLength());
                    }
                    p.prepareAsync();
                }else{
                    String path=base+"/api/podcasts/"+id+"/audio";
                    final EpisodeSource src=new EpisodeSource(path,CookieManager.getInstance().getCookie(path));source=src;
                    new Thread(()->{
                        try{src.getSize();main.post(()->{
                            if(player!=p)return;
                            try{p.setDataSource(src);p.prepareAsync();}catch(Exception e){fail();}
                        });}catch(Exception e){main.post(()->{if(player==p)fail();});}
                    },"episode-open").start();
                }
            }catch(Exception e){fail();}
        }else if("stop".equals(action)){end();}
        else if("toggle".equals(action) && ready){if(player.isPlaying())pause();else play();}
        else if("next".equals(action)){jump(10000);}
        else if("prev".equals(action)){jump(-10000);}
        return START_NOT_STICKY;
    }
    private void seek(long pos){if(ready&&player!=null)player.seekTo((int)Math.min(player.getDuration(),Math.max(0,pos)));}
    private void jump(int ms){if(ready&&player!=null)seek(player.getCurrentPosition()+ms);}
    private void play(){
        if(!ready||player==null)return;
        if(!focused && audio.requestAudioFocus(focus)!=AudioManager.AUDIOFOCUS_REQUEST_GRANTED){pause();return;}
        focused=true;
        try{player.start();player.setPlaybackParams(player.getPlaybackParams().setSpeed(rate));refresh();}
        catch(IllegalStateException|IllegalArgumentException e){fail();}
    }
    private void pause(){if(id==null)return;if(ready && player!=null && player.isPlaying()){player.pause();save();}abandon();refresh();}
    private void abandon(){if(focused){focused=false;audio.abandonAudioFocusRequest(focus);}}
    private void state(){
        boolean playing=ready&&player!=null&&player.isPlaying();long where=ready&&player!=null?player.getCurrentPosition():0;
        long actions=PlaybackState.ACTION_SEEK_TO|PlaybackState.ACTION_STOP|PlaybackState.ACTION_REWIND|PlaybackState.ACTION_FAST_FORWARD|PlaybackState.ACTION_PLAY_PAUSE|PlaybackState.ACTION_PLAY|PlaybackState.ACTION_PAUSE;
        session.setPlaybackState(new PlaybackState.Builder().setActions(actions)
            .setState(!ready?PlaybackState.STATE_BUFFERING:playing?PlaybackState.STATE_PLAYING:PlaybackState.STATE_PAUSED,where,playing?rate:0f).build());
    }
    private void refresh(){state();getSystemService(NotificationManager.class).notify(NOTICE,notice());}
    private PendingIntent command(String name){
        return PendingIntent.getService(this,0,new Intent(this,PodcastService.class).setAction(name),PendingIntent.FLAG_UPDATE_CURRENT|PendingIntent.FLAG_IMMUTABLE);
    }
    private Notification notice(){
        boolean playing=player!=null&&ready&&player.isPlaying();
        return new Notification.Builder(this,CHANNEL).setSmallIcon(android.R.drawable.ic_media_play).setContentTitle(title).setContentText("SpeakFlow · 英语播客").setOnlyAlertOnce(true)
            .setContentIntent(PendingIntent.getActivity(this,0,new Intent(this,MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),PendingIntent.FLAG_UPDATE_CURRENT|PendingIntent.FLAG_IMMUTABLE))
            .addAction(android.R.drawable.ic_media_rew,"后退10秒",command("prev"))
            .addAction(playing?android.R.drawable.ic_media_pause:android.R.drawable.ic_media_play,playing?"暂停":"播放",command("toggle"))
            .addAction(android.R.drawable.ic_media_ff,"前进10秒",command("next"))
            .addAction(android.R.drawable.ic_delete,"结束",command("stop"))
            .setStyle(new Notification.MediaStyle().setMediaSession(session.getSessionToken()).setShowActionsInCompactView(0,1,2)).build();
    }
    private void save(){
        if(!ready||player==null)return;
        if(currentBuiltin()){getSharedPreferences("podcasts",0).edit().putInt("builtinPosition",player.getCurrentPosition()).apply();return;}
        String origin=base,path="/api/podcasts/"+id+"/progress";
        double pos=player.getCurrentPosition()/1000.0;
        writes.execute(()->{try{ServiceClient.request(origin,path,"PUT",new JSONObject().put("position",pos));}catch(Exception ignored){}});
    }
    private void end(){releasePlayer();id=null;session.setActive(false);stopForeground(STOP_FOREGROUND_REMOVE);stopSelf();}
    private void fail(){Toast.makeText(this,currentBuiltin()?"内置音频无法播放。":"播客音频无法播放，请检查服务连接。",Toast.LENGTH_LONG).show();end();}
    private void releasePlayer(){
        if(player!=null){if(ready)try{save();}catch(IllegalStateException ignored){}ready=false;player.reset();player.release();player=null;}
        if(source!=null){source.close();source=null;}abandon();
    }
    @Override public void onDestroy(){main.removeCallbacks(heartbeat);releasePlayer();session.release();unregisterReceiver(unplugged);writes.shutdown();stopForeground(STOP_FOREGROUND_REMOVE);super.onDestroy();}
    @Override public IBinder onBind(Intent i){return new PlayerBinder();}
}
