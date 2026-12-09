package app.speakflow.mobile;

import android.app.Activity;
import android.app.Dialog;
import android.content.Intent;
import android.content.res.AssetFileDescriptor;
import android.content.res.ColorStateList;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import android.speech.tts.Voice;
import android.text.SpannableString;
import android.text.Spanned;
import android.text.TextPaint;
import android.text.method.LinkMovementMethod;
import android.text.style.ClickableSpan;
import android.view.Gravity;
import android.view.View;
import android.view.Window;
import android.view.accessibility.AccessibilityNodeInfo;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Packaged, offline reader. All network-backed practices open in StudyActivity. */
public final class BuiltinPreparationActivity extends Activity {
    private static final int INK=0xff1c1c1f, MUTED=0xff606167, LIGHT=0xfff4f4f5, ACTIVE=0xffedf4fa;
    private static final String[] KINDS={"phrase","sentence","passage"}, LABELS={"短语","句型","段落"};
    private static final Pattern WORD=Pattern.compile("[A-Za-z]+(?:['’–-][A-Za-z]+)*");
    private final Handler main=new Handler(Looper.getMainLooper());
    private final Map<Integer,LinearLayout> lineViews=new HashMap<>();
    private final Map<Integer,PlayButton> rowButtons=new HashMap<>();
    private final TextView[] tabs=new TextView[3];
    private LinearLayout content, rows;
    private TextView readAll, feedback;
    private ScrollView scroll;
    private JSONArray items=new JSONArray();
    private JSONObject words=new JSONObject();
    private String sid;
    private int section, selected=-1, generation, offset;
    private boolean playing, continuous, ttsReady, mediaReady;
    private MediaPlayer media;
    private TextToSpeech tts;
    private Voice localVoice;
    private AudioManager sounds;
    private final AudioManager.OnAudioFocusChangeListener focusChange = change -> {
        if(change < 0) main.post(this::stopForInterruption);
    };
    @Override protected void onCreate(Bundle state){
        super.onCreate(state);
        sid=getIntent().getStringExtra("sid");
        if(sid==null || sid.isEmpty()){finish();return;}
        sounds=(AudioManager)getSystemService(AUDIO_SERVICE);
        LinearLayout root=column();root.setBackgroundColor(Color.WHITE);MainActivity.insets(this,root);
        LinearLayout bar=new LinearLayout(this);bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setPadding(dp(12),0,dp(16),0);
        TextView back=button("‹  返回",false,this::finish);
        bar.addView(back,-2,dp(44));
        TextView pageTitle=text("口语素材",16,INK,true);
        pageTitle.setPadding(dp(12),0,0,0);bar.addView(pageTitle);root.addView(bar,-1,dp(56));
        scroll=new ScrollView(this);scroll.setFillViewport(true);scroll.setVerticalScrollBarEnabled(false);
        content=column();content.setPadding(dp(20),dp(12),dp(20),dp(24));scroll.addView(content);
        root.addView(scroll,new LinearLayout.LayoutParams(-1,0,1));setContentView(root);
        content.addView(text("正在读取随包素材…",15,MUTED,false));
        new Thread(()->{
            JSONObject lesson=BuiltinContent.read(this,"preparations.json").optJSONObject(sid);
            JSONObject definitions=BuiltinContent.read(this,"words.json");
            runOnUiThread(()->{
                if(isFinishing()||isDestroyed())return;
                words=definitions;build(lesson);
            });
        },"offline-reader-load").start();
        tts=new TextToSpeech(getApplicationContext(), status->main.post(()->initSpeech(status)));
    }

    private void initSpeech(int status){
        if(isDestroyed() || tts==null || status!=TextToSpeech.SUCCESS)return;
        try{
            if(tts.getVoices()!=null) for(Voice voice:tts.getVoices()){
                if(!"en".equals(voice.getLocale().getLanguage()) || voice.isNetworkConnectionRequired()
                    || voice.getFeatures()!=null && voice.getFeatures().contains(TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED))continue;
                if(localVoice==null || Locale.US.equals(voice.getLocale()))localVoice=voice;
            }
            ttsReady=localVoice!=null && tts.setVoice(localVoice)==TextToSpeech.SUCCESS;
            tts.setOnUtteranceProgressListener(new UtteranceProgressListener(){
                @Override public void onStart(String id){}
                @Override public void onRangeStart(String id,int start,int end,int frame){
                    main.post(()->{
                        if(id.equals("line-"+generation) && playing && selected>=0){
                            offset=Math.min(item(selected).optString("text").length(),speechBase+start);
                        }
                    });
                }
                @Override public void onDone(String id){
                    main.post(()->{
                        if(id.equals("line-"+generation) && playing)completed();
                        else if(id.equals("word-"+generation))releaseFocus();
                    });
                }
                @Override public void onError(String id){
                    main.post(()->{
                        if(id.equals("line-"+generation) || id.equals("word-"+generation)){
                            pause();sayStatus("设备朗读未能完成，请检查系统英语语音。");
                        }
                    });
                }
            });
        }catch(RuntimeException ignored){ttsReady=false;}
    }

    private void build(JSONObject lesson){
        content.removeAllViews();
        if(lesson==null || lesson.optJSONArray("items")==null || lesson.optJSONArray("items").length()==0){
            content.addView(text("此题暂无随包素材",23,INK,true));gap(content,12);
            content.addView(button("查看在线素材",true,this::online),-1,dp(48));return;
        }
        items=lesson.optJSONArray("items");
        content.addView(text("随包素材  ·  约 5 分钟",13,MUTED,false));gap(content,10);
        content.addView(text(lesson.optString("title","练前素材"),28,INK,true));gap(content,18);
        LinearLayout actions=new LinearLayout(this);actions.addView(button("进入在线练习",true,this::online),-2,dp(46));
        content.addView(actions);gap(content,24);
        LinearLayout toolbar=new LinearLayout(this);toolbar.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout tabRow=new LinearLayout(this);tabRow.setPadding(dp(3),dp(3),dp(3),dp(3));
        tabRow.setBackground(surface(LIGHT,26));toolbar.addView(tabRow,new LinearLayout.LayoutParams(0,-2,1));
        for(int i=0;i<3;i++){
            final int n=i;tabs[i]=button(LABELS[i],false,()->showSection(n));
            tabs[i].setPadding(0,0,0,0);
            tabRow.addView(tabs[i],new LinearLayout.LayoutParams(0,dp(44),1));
        }
        readAll=button("全部连读",false,()->{
            if(playing && continuous)pause();
            else if(continuous && selected>=0)start(selected,true,false);
            else start(0,true,true);
        });
        LinearLayout.LayoutParams readParams=new LinearLayout.LayoutParams(-2,dp(44));
        readParams.leftMargin=dp(8);toolbar.addView(readAll,readParams);content.addView(toolbar,-1,-2);
        feedback=text("",13,MUTED,false);feedback.setVisibility(View.GONE);content.addView(feedback);
        rows=column();content.addView(rows,-1,-2);
        showSection(0);
    }

    private JSONObject item(int index){return items.optJSONObject(index);}
    private int kind(int index){
        String key=item(index).optString("kind");return "sentence".equals(key)?1:"passage".equals(key)?2:0;
    }

    private void showSection(int value){
        section=value;rows.removeAllViews();lineViews.clear();rowButtons.clear();
        for(int i=0;i<tabs.length;i++){
            boolean on=i==section;tabs[i].setTextColor(on?Color.WHITE:MUTED);
            tabs[i].setSelected(on);tabs[i].setBackground(ripple(on?INK:LIGHT,24));
        }
        for(int i=0;i<items.length();i++){
            if(item(i)==null || kind(i)!=section)continue;
            final int n=i;
            LinearLayout line=new LinearLayout(this);line.setPadding(dp(7),dp(9),dp(4),dp(9));
            TextView phrase=text("",section==2?18:19,INK,false);
            phrase.setLineSpacing(dp(3),1);linkWords(phrase,item(i).optString("text"));
            PlayButton play=new PlayButton();
            play.setOnClickListener(v->{if(n==selected && playing)pause();else start(n,false,false);});
            if(section==2){
                line.setOrientation(LinearLayout.VERTICAL);
                LinearLayout heading=new LinearLayout(this);heading.setGravity(Gravity.CENTER_VERTICAL);
                TextView label=text("段落 "+(lineViews.size()+1),13,MUTED,true);
                heading.addView(label,new LinearLayout.LayoutParams(0,-2,1));heading.addView(play,dp(44),dp(44));
                line.addView(heading);line.addView(phrase,-1,-2);
            }else{
                line.setGravity(Gravity.CENTER_VERTICAL);
                line.addView(phrase,new LinearLayout.LayoutParams(0,-2,1));line.addView(play,dp(44),dp(44));
            }
            rows.addView(line,-1,-2);lineViews.put(i,line);rowButtons.put(i,play);
            View rule=new View(this);rule.setBackgroundColor(0xffeeeeef);rows.addView(rule,-1,dp(1));
        }
        update();
    }

    private void linkWords(TextView view,String value){
        SpannableString result=new SpannableString(value);Matcher matcher=WORD.matcher(value);
        while(matcher.find()){
            final String word=matcher.group();
            result.setSpan(new ClickableSpan(){
                @Override public void onClick(View v){definition(word);}
                @Override public void updateDrawState(TextPaint paint){paint.setColor(INK);paint.setUnderlineText(false);}
            },matcher.start(),matcher.end(),Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        }
        view.setText(result);view.setMovementMethod(LinkMovementMethod.getInstance());view.setHighlightColor(ACTIVE);
    }

    private void definition(String word){
        pause();String key=word.toLowerCase(Locale.ROOT).replace('’','\'');
        String meaning=words.optString(key,"本机词典未收录这个词。").replace("\\r","").trim();
        Dialog dialog=new Dialog(this);
        dialog.requestWindowFeature(Window.FEATURE_NO_TITLE);
        LinearLayout box=column();box.setPadding(dp(22),dp(16),dp(18),dp(16));box.setBackground(surface(Color.WHITE,24));
        LinearLayout header=new LinearLayout(this);header.setGravity(Gravity.CENTER_VERTICAL);
        header.addView(text(word,23,INK,true),new LinearLayout.LayoutParams(0,-2,1));
        TextView close=button("×",false,dialog::dismiss);close.setTextSize(23);close.setContentDescription("关闭词典");
        close.setBackground(ripple(LIGHT,22));close.setPadding(0,0,0,0);header.addView(close,dp(44),dp(44));box.addView(header);
        gap(box,14);TextView body=text(meaning,16,INK,false);body.setLineSpacing(dp(5),1);box.addView(body);
        gap(box,12);if(words.has(key))box.addView(text("ECDICT · 常见释义",12,MUTED,false));
        gap(box,10);TextView hint=text("",13,MUTED,false);
        TextView replay=button("朗读单词",false,()->speakWord(word,hint));replay.setBackground(ripple(LIGHT,22));
        box.addView(replay,-2,dp(44));box.addView(hint);
        ScrollView card=new ScrollView(this);card.setBackground(surface(Color.WHITE,24));card.setClipToOutline(true);card.addView(box);
        dialog.setContentView(card);dialog.setCanceledOnTouchOutside(true);
        dialog.setOnDismissListener(d->{generation++;if(tts!=null)tts.stop();releaseFocus();});
        dialog.show();Window window=dialog.getWindow();
        if(window!=null){
            window.setBackgroundDrawableResource(android.R.color.transparent);window.setDimAmount(.3f);
            int width=getResources().getDisplayMetrics().widthPixels;
            window.setLayout(Math.min(dp(420),width-dp(32)),LinearLayout.LayoutParams.WRAP_CONTENT);
        }
        speakWord(word,hint);
    }

    private void speakWord(String word,TextView hint){
        if(!ttsReady){hint.setText("请在系统文字转语音设置中安装英语语音。");return;}
        if(!requestFocus())return;
        tts.setSpeechRate(.92f);int result=tts.speak(word,TextToSpeech.QUEUE_FLUSH,null,"word-"+(++generation));
        if(result==TextToSpeech.ERROR){hint.setText("系统英语语音暂不可用。");releaseFocus();}
    }

    private boolean requestFocus(){
        return sounds==null || sounds.requestAudioFocus(focusChange,AudioManager.STREAM_MUSIC,AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)==AudioManager.AUDIOFOCUS_REQUEST_GRANTED;
    }
    private void releaseFocus(){if(sounds!=null)sounds.abandonAudioFocus(focusChange);}
    private void stopForInterruption(){if(playing)pause();else if(tts!=null)tts.stop();}
    private void releaseMedia(){
        mediaReady=false;
        if(media!=null){media.release();media=null;}
    }

    private int speechBase;
    private void start(int index,boolean all,boolean restart){
        if(index<0 || index>=items.length() || item(index)==null)return;
        stopService(new Intent(this,PodcastService.class));
        if(!requestFocus()){sayStatus("暂时不能播放，请稍后再试。");return;}
        final boolean resume=index==selected && !restart;
        generation++;int token=generation;
        if(tts!=null)tts.stop();
        if(!resume){releaseMedia();offset=0;}
        selected=index;continuous=all;playing=true;
        if(section!=kind(index))showSection(kind(index));else update();
        if(resume && mediaReady){
            try{media.start();return;}
            catch(RuntimeException ignored){releaseMedia();}
        }
        String filename=item(index).optString("audio");
        if(!filename.isEmpty()){
            releaseMedia();sayStatus("");
            try{
                String path=filename.startsWith("builtin/")?filename:"builtin/"+filename;
                try(AssetFileDescriptor fd=getAssets().openFd(path)){
                    MediaPlayer p=new MediaPlayer();media=p;
                    p.setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build());
                    p.setDataSource(fd.getFileDescriptor(),fd.getStartOffset(),fd.getLength());
                    p.setOnPreparedListener(player->{
                        if(player!=media || token!=generation || !playing)return;
                        mediaReady=true;player.start();update();
                    });
                    p.setOnCompletionListener(player->{if(player==media && playing)completed();});
                    p.setOnErrorListener((player,w,e)->{
                        if(player==media){releaseMedia();if(playing)speakLine("录音无法播放，改用设备英语语音。");}
                        return true;
                    });
                    p.prepareAsync();return;
                }
            }catch(Exception ignored){releaseMedia();speakLine("录音无法播放，改用设备英语语音。");return;}
        }
        speakLine("设备英语语音");
    }

    private void speakLine(String label){
        if(!ttsReady){pause();sayStatus("此条使用设备朗读。请在系统文字转语音设置中安装英语语音。");return;}
        String line=item(selected).optString("text");if(offset>=line.length())offset=0;
        speechBase=offset;tts.setSpeechRate(1f);
        int result=tts.speak(line.substring(offset),TextToSpeech.QUEUE_FLUSH,null,"line-"+generation);
        if(result==TextToSpeech.ERROR){pause();sayStatus("设备英语语音暂不可用。");}
        else {sayStatus(label);update();}
    }
    private void completed(){
        releaseMedia();offset=0;
        if(continuous && selected+1<items.length()){start(selected+1,true,true);return;}
        playing=false;continuous=false;releaseFocus();sayStatus("");update();
    }
    private void pause(){
        generation++;playing=false;
        if(mediaReady && media!=null){try{if(media.isPlaying())media.pause();}catch(IllegalStateException ignored){releaseMedia();}}
        else if(media!=null)releaseMedia();
        if(tts!=null)tts.stop();releaseFocus();update();
    }

    private void update(){
        if(readAll==null)return;
        for(Map.Entry<Integer,LinearLayout> entry:lineViews.entrySet()){
            int i=entry.getKey();boolean active=i==selected;
            entry.getValue().setBackground(surface(active?ACTIVE:Color.WHITE,15));
            rowButtons.get(i).setPlaying(active && playing,(active && playing?"暂停":"朗读")+LABELS[kind(i)]+"："+item(i).optString("text"));
        }
        readAll.setText(continuous?(playing?"暂停连读":"继续连读"):"全部连读");
        readAll.setSelected(continuous && playing);
    }
    private void sayStatus(String value){
        if(feedback!=null){feedback.setText(value);feedback.setVisibility(value.isEmpty()?View.GONE:View.VISIBLE);}
    }
    private void online(){
        pause();startActivity(new Intent(this,StudyActivity.class)
            .putExtra("route","/prepare/"+Uri.encode(sid)).putExtra("title","在线练习"));
    }
    @Override protected void onStop(){pause();super.onStop();}
    @Override protected void onDestroy(){main.removeCallbacksAndMessages(null);releaseMedia();if(tts!=null)tts.shutdown();super.onDestroy();}

    private int dp(int v){return MainActivity.dp(this,v);}
    private LinearLayout column(){LinearLayout v=new LinearLayout(this);v.setOrientation(LinearLayout.VERTICAL);return v;}
    private TextView text(String s,int size,int color,boolean bold){return MainActivity.text(this,s,size,color,bold);}
    private void gap(LinearLayout parent,int h){parent.addView(new View(this),1,dp(h));}
    private GradientDrawable surface(int color,int radius){
        GradientDrawable shape=new GradientDrawable();shape.setColor(color);shape.setCornerRadius(dp(radius));return shape;
    }
    private RippleDrawable ripple(int color,int radius){return new RippleDrawable(ColorStateList.valueOf(0x22000000),surface(color,radius),null);}
    private TextView button(String label,boolean dark,Runnable click){
        TextView b=text(label,14,dark?Color.WHITE:INK,true);b.setGravity(Gravity.CENTER);
        b.setBackground(ripple(dark?INK:Color.WHITE,25));b.setPadding(dp(15),0,dp(15),0);b.setFocusable(true);b.setOnClickListener(v->click.run());return b;
    }

    private final class PlayButton extends View{
        final Paint paint=new Paint(Paint.ANTI_ALIAS_FLAG);boolean paused=true;
        PlayButton(){super(BuiltinPreparationActivity.this);setFocusable(true);setBackground(ripple(Color.TRANSPARENT,24));}
        void setPlaying(boolean active,String description){paused=!active;setContentDescription(description);invalidate();}
        @Override public void onInitializeAccessibilityNodeInfo(AccessibilityNodeInfo info){
            super.onInitializeAccessibilityNodeInfo(info);info.setClassName("android.widget.Button");
        }
        @Override protected void onDraw(Canvas c){
            super.onDraw(c);float x=getWidth()/2f,y=getHeight()/2f,r=dp(7);paint.setColor(INK);
            if(paused){
                Path p=new Path();p.moveTo(x-r*.65f,y-r);p.lineTo(x+r,y);p.lineTo(x-r*.65f,y+r);p.close();c.drawPath(p,paint);
            }else{
                c.drawRoundRect(x-r,y-r,x-r*.25f,y+r,dp(1),dp(1),paint);c.drawRoundRect(x+r*.25f,y-r,x+r,y+r,dp(1),dp(1),paint);
            }
        }
    }
}
