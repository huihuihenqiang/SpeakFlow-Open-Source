package app.speakflow.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.*;
import android.content.res.ColorStateList;
import android.graphics.*;
import android.graphics.drawable.GradientDrawable;
import android.os.*;
import android.speech.tts.TextToSpeech;
import android.text.*;
import android.text.method.LinkMovementMethod;
import android.text.style.ClickableSpan;
import android.view.*;
import android.widget.*;
import java.util.*;
import java.util.regex.*;
import org.json.*;

public final class BuiltinPodcastActivity extends Activity {
    private static final int INK=0xff1a1b1c, MUTED=0xff5b5d62;
    private static final float[] SPEEDS={.75f,1f,1.25f,1.5f};
    private static final Pattern ENGLISH=Pattern.compile("[A-Za-z]+(?:['’-][A-Za-z]+)*");
    private final Handler clock=new Handler(Looper.getMainLooper());
    private final List<LinearLayout> cues=new ArrayList<>();
    private final List<TextView> texts=new ArrayList<>();
    private PodcastService player;
    private ScrollView scroll;
    private SeekBar scrub;
    private TextView speed,elapsed,total;
    private Control play;
    private JSONArray lines;
    private JSONObject words,episode;
    private TextToSpeech voice;
    private boolean voiceReady,bound,dragging;
    private int duration,position,active=-1,speedIndex=1;
    private final ServiceConnection connection=new ServiceConnection(){
        public void onServiceConnected(ComponentName name,IBinder binder){
            if(binder instanceof PodcastService.PlayerBinder){player=((PodcastService.PlayerBinder)binder).service();update();}
        }
        public void onServiceDisconnected(ComponentName name){player=null;}
    };
    private final Runnable tick=new Runnable(){public void run(){update();clock.postDelayed(this,300);}};
    private int dp(int n){return MainActivity.dp(this,n);}
    private LinearLayout column(){LinearLayout l=new LinearLayout(this);l.setOrientation(LinearLayout.VERTICAL);return l;}
    private LinearLayout row(){LinearLayout l=new LinearLayout(this);l.setGravity(Gravity.CENTER_VERTICAL);return l;}
    private LinearLayout.LayoutParams weight(int height){return new LinearLayout.LayoutParams(0,dp(height),1);}
    private TextView label(String s,int size,int color,boolean bold){return MainActivity.text(this,s,size,color,bold);}

    @Override protected void onCreate(Bundle state){
        super.onCreate(state);
        episode=BuiltinContent.read(this,"episode.json");words=BuiltinContent.read(this,"words.json");
        lines=episode.optJSONArray("lines");
        if(lines==null || lines.length()==0){Toast.makeText(this,"安装包缺少节目内容。",Toast.LENGTH_LONG).show();finish();return;}
        duration=(int)(1000*episode.optDouble("duration",lines.optJSONObject(lines.length()-1).optDouble("end",0)));
        position=getSharedPreferences("podcasts",0).getInt("builtinPosition",0);
        speedIndex=Math.max(0,Math.min(3,getSharedPreferences("podcasts",0).getInt("builtinSpeed",1)));
        LinearLayout root=column();root.setBackgroundColor(Color.WHITE);MainActivity.insets(this,root);setContentView(root);
        LinearLayout header=row();header.setPadding(dp(12),0,dp(12),0);root.addView(header,-1,dp(60));
        header.addView(new Control("back","返回节目库",this::finish),dp(44),dp(44));
        TextView title=label(episode.optString("title","英语播客"),18,INK,true);title.setGravity(Gravity.CENTER);
        title.setMaxLines(2);title.setEllipsize(TextUtils.TruncateAt.END);header.addView(title,weight(58));
        header.addView(new Control("more","更多节目选项",this::showInfo),dp(44),dp(44));

        scroll=new ScrollView(this);scroll.setVerticalScrollBarEnabled(false);
        root.addView(scroll,new LinearLayout.LayoutParams(-1,0,1));
        LinearLayout transcript=column();transcript.setPadding(dp(23),dp(8),dp(23),dp(24));scroll.addView(transcript);
        buildTranscript(transcript);

        View rule=new View(this);rule.setBackgroundColor(0xffececee);root.addView(rule,-1,dp(1));
        LinearLayout dock=column();dock.setPadding(dp(18),0,dp(18),dp(9));root.addView(dock,-1,-2);
        LinearLayout progress=row();dock.addView(progress,-1,dp(34));
        elapsed=label("",11,MUTED,false);total=label(BuiltinContent.time(duration/1000.),11,MUTED,false);
        progress.addView(elapsed);scrub=new SeekBar(this);scrub.setContentDescription("播放进度");scrub.setMax(duration);
        scrub.setProgressTintList(ColorStateList.valueOf(INK));scrub.setProgressBackgroundTintList(ColorStateList.valueOf(0xffe3e4e5));
        GradientDrawable thumb=new GradientDrawable();thumb.setColor(INK);thumb.setShape(GradientDrawable.OVAL);thumb.setSize(dp(10),dp(10));scrub.setThumb(thumb);
        progress.addView(scrub,weight(34));progress.addView(total);
        scrub.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener(){
            public void onProgressChanged(SeekBar bar,int ms,boolean user){if(user)elapsed.setText(BuiltinContent.time(ms/1000.));}
            public void onStartTrackingTouch(SeekBar b){dragging=true;}
            public void onStopTrackingTouch(SeekBar b){dragging=false;seek(b.getProgress());}
        });
        LinearLayout controls=row();dock.addView(controls,-1,dp(52));
        speed=label(rate(),16,INK,true);speed.setGravity(Gravity.CENTER);speed.setContentDescription("播放速度");
        speed.setFocusable(true);speed.setOnClickListener(v->chooseSpeed());controls.addView(speed,weight(48));
        controls.addView(new Control("rewind","后退10秒",()->seek(position-10000)),weight(48));
        play=new Control("play","播放节目",this::toggle);controls.addView(play,weight(48));
        controls.addView(new Control("forward","前进10秒",()->seek(position+10000)),weight(48));
        voice=new TextToSpeech(this,status->{if(status==TextToSpeech.SUCCESS && voice!=null)voiceReady=voice.setLanguage(Locale.US)>=TextToSpeech.LANG_AVAILABLE;});
        update();
    }
    private void showInfo(){
        String description=episode.optString("description","");
        new AlertDialog.Builder(this).setTitle(episode.optString("title")).setMessage("Daily Life · AI 合成语音 · 虚构情景\n\n"+description).setPositiveButton("完成",null).show();
    }
    private String rate(){return (SPEEDS[speedIndex]==1f?"1":String.valueOf(SPEEDS[speedIndex]))+"×";}
    private void chooseSpeed(){
        String[] labels={"0.75×","1×","1.25×","1.5×"};
        new AlertDialog.Builder(this).setTitle("播放速度").setSingleChoiceItems(labels,speedIndex,(dialog,which)->{
            speedIndex=which;getSharedPreferences("podcasts",0).edit().putInt("builtinSpeed",which).apply();
            if(player!=null)player.setBuiltinSpeed(SPEEDS[which]);speed.setText(rate());dialog.dismiss();
        }).show();
    }
    private void toggle(){
        if(player!=null && player.currentBuiltin()){player.toggleBuiltin();update();return;}
        startForegroundService(new Intent(this,PodcastService.class).setAction("playBuiltin").putExtra("title",episode.optString("title")).putExtra("seconds",position/1000.).putExtra("rate",SPEEDS[speedIndex]));
    }
    private void seek(int ms){
        position=Math.max(0,Math.min(duration,ms));
        if(player!=null && player.currentBuiltin())player.seekBuiltin(position);
        else getSharedPreferences("podcasts",0).edit().putInt("builtinPosition",position).apply();
        renderPosition(true);
    }
    private void update(){
        if(scrub==null)return;
        if(player!=null){
            position=player.positionBuiltin();int actual=player.durationBuiltin();
            if(actual>0 && actual!=duration){duration=actual;scrub.setMax(actual);total.setText(BuiltinContent.time(actual/1000.));}
        }
        boolean playing=player!=null && player.isPlayingBuiltin();
        if(playing!=play.playing){play.playing=playing;play.setContentDescription(playing?"暂停节目":"播放节目");play.invalidate();}
        if(!dragging)renderPosition(active<0 || playing);
    }
    private void renderPosition(boolean follow){
        scrub.setProgress(position);elapsed.setText(BuiltinContent.time(position/1000.));
        int i=lines.length()-1;while(i>0 && lines.optJSONObject(i).optDouble("start")*1000>position+25)i--;
        if(i==active)return;
        if(active>=0)texts.get(active).setTextColor(MUTED);
        active=i;texts.get(i).setTextColor(INK);LinearLayout current=cues.get(i);
        if(follow)scroll.post(()->{
            int top=current.getTop(),bottom=top+current.getHeight();
            if(top<scroll.getScrollY() || bottom>scroll.getScrollY()+scroll.getHeight())scroll.smoothScrollTo(0,Math.max(0,top-dp(12)));
        });
    }
    private void buildTranscript(LinearLayout transcript){
        for(int i=0;i<lines.length();i++){
            JSONObject line=lines.optJSONObject(i);LinearLayout item=column();cues.add(item);item.setPadding(0,0,0,dp(18));transcript.addView(item);
            TextView at=label(line.optString("speaker")+"    "+BuiltinContent.time(line.optDouble("start")),13,MUTED,true);
            at.setGravity(Gravity.CENTER_VERTICAL);at.setFocusable(true);at.setOnClickListener(v->seek((int)(line.optDouble("start")*1000)));item.addView(at,-1,dp(44));
            String phrase=line.optString("text");SpannableString rich=new SpannableString(phrase);Matcher tokens=ENGLISH.matcher(phrase);
            while(tokens.find()){
                String word=tokens.group();
                rich.setSpan(new ClickableSpan(){
                    public void onClick(View v){dictionary(word);}
                    public void updateDrawState(TextPaint paint){paint.setUnderlineText(false);}
                },tokens.start(),tokens.end(),Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
            }
            TextView body=label("",19,MUTED,false);body.setLineSpacing(dp(3),1f);body.setText(rich);body.setMovementMethod(LinkMovementMethod.getInstance());
            item.addView(body);texts.add(body);
        }
    }
    private void pronounce(String word){
        if(!voiceReady || voice.speak(word,TextToSpeech.QUEUE_FLUSH,null,"word")==TextToSpeech.ERROR)
            Toast.makeText(this,"请在系统文字转语音设置中安装英文语音。",Toast.LENGTH_SHORT).show();
    }
    private void dictionary(String word){
        if(player!=null && player.isPlayingBuiltin())player.toggleBuiltin();
        String key=word.toLowerCase(Locale.ROOT).replace('’','\'');String definition=words.optString(key,"");
        AlertDialog dialog=new AlertDialog.Builder(this).setTitle(word).setMessage(definition.isEmpty()?"随包词表暂未收录此词。":definition)
            .setPositiveButton("完成",null).setNeutralButton("朗读单词",null).create();
        dialog.setOnShowListener(d->{dialog.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener(v->pronounce(word));pronounce(word);});
        dialog.show();
    }
    private final class Control extends View {
        private final String kind;
        private final Paint pen=new Paint(Paint.ANTI_ALIAS_FLAG);
        private boolean playing;
        Control(String kind,String label,Runnable act){
            super(BuiltinPodcastActivity.this);this.kind=kind;setContentDescription(label);setFocusable(true);setOnClickListener(v->act.run());
        }
        @Override public CharSequence getAccessibilityClassName(){return Button.class.getName();}
        @Override protected void onDraw(Canvas canvas){
            super.onDraw(canvas);canvas.save();canvas.translate(getWidth()/2f,getHeight()/2f);
            float density=getResources().getDisplayMetrics().density;canvas.scale(density,density);
            pen.setColor(INK);pen.setStrokeWidth(1.8f);pen.setStrokeCap(Paint.Cap.ROUND);pen.setStrokeJoin(Paint.Join.ROUND);pen.setStyle(Paint.Style.STROKE);
            Path path=new Path();
            if(kind.equals("back")){
                canvas.drawLine(-7,0,8,0,pen);path.moveTo(-1,-6);path.lineTo(-7,0);path.lineTo(-1,6);canvas.drawPath(path,pen);
            }else if(kind.equals("more")){
                pen.setStyle(Paint.Style.FILL);for(int i=-1;i<=1;i++)canvas.drawCircle(i*5.5f,0,1.65f,pen);
            }else if(kind.equals("play")){
                pen.setStyle(Paint.Style.FILL);canvas.drawCircle(0,0,23,pen);pen.setColor(Color.WHITE);
                if(playing){canvas.drawRoundRect(-6,-7,-2,7,1,1,pen);canvas.drawRoundRect(2,-7,6,7,1,1,pen);}
                else{path.moveTo(-4,-7);path.lineTo(7,0);path.lineTo(-4,7);path.close();canvas.drawPath(path,pen);}
            }else{
                boolean forward=kind.equals("forward");canvas.save();if(forward)canvas.scale(-1,1);
                canvas.drawArc(-9,-8,9,10,-110,315,false,pen);
                path.moveTo(-3,-12);path.lineTo(-7,-8);path.lineTo(-2,-5);canvas.drawPath(path,pen);canvas.restore();
                pen.setStyle(Paint.Style.FILL);pen.setTextAlign(Paint.Align.CENTER);pen.setTypeface(Typeface.DEFAULT_BOLD);pen.setTextSize(9);canvas.drawText("10",0,4,pen);
            }
            canvas.restore();
        }
    }
    @Override protected void onStart(){super.onStart();if(scrub!=null){bound=bindService(new Intent(this,PodcastService.class),connection,BIND_AUTO_CREATE);clock.post(tick);}}
    @Override protected void onStop(){clock.removeCallbacks(tick);if(voice!=null)voice.stop();if(bound){unbindService(connection);bound=false;player=null;}super.onStop();}
    @Override protected void onDestroy(){if(voice!=null)voice.shutdown();super.onDestroy();}
}
