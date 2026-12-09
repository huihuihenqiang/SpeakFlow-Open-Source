package app.speakflow.mobile;

import android.Manifest;
import android.app.*;
import android.content.*;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.speech.tts.TextToSpeech;
import android.view.*;
import android.webkit.*;
import android.window.OnBackInvokedDispatcher;
import android.widget.*;
import java.util.Locale;

public class StudyActivity extends Activity {
    private WebView web;
    private volatile String base;
    private String route;
    private PermissionRequest pending;
    private boolean permissionDialog, foreground, workspace;
    private BundledWeb bundle;
    private NativeMic capture;
    private AlertDialog connectionError;
    private TextToSpeech speech;
    private boolean voiceReady;
    private boolean loadedRequested,resetOriginHistory,backPending;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        base=ServiceClient.base(this);
        workspace=getIntent().getBooleanExtra("workspace",false);
        bundle=new BundledWeb(getApplicationContext());
        route=getIntent().getStringExtra("route");
        if(route==null || !route.startsWith("/") || route.startsWith("//")) { finish(); return; }
        LinearLayout root=new LinearLayout(this);root.setOrientation(1);root.setBackgroundColor(Color.WHITE);
        MainActivity.insets(this,root);
        LinearLayout bar=new LinearLayout(this);bar.setGravity(Gravity.CENTER_VERTICAL);bar.setPadding(dp(8),0,dp(16),0);
        TextView back=MainActivity.text(this,"‹  返回",15,Color.BLACK,true);
        back.setPadding(dp(10),0,dp(14),0);back.setGravity(Gravity.CENTER);back.setOnClickListener(v->onBackPressed());bar.addView(back,-2,dp(44));
        TextView title=MainActivity.text(this,getIntent().getStringExtra("title"),15,0xff303034,true);bar.addView(title);
        root.addView(bar,-1,dp(44));
        if(workspace)bar.setVisibility(View.GONE);
        web=new WebView(this);root.addView(web,new LinearLayout.LayoutParams(-1,0,1));setContentView(root);
        WebSettings settings=web.getSettings();settings.setDomStorageEnabled(true);settings.setJavaScriptEnabled(true);
        settings.setAllowFileAccess(false);settings.setAllowContentAccess(false);settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setUserAgentString(settings.getUserAgentString()+" SpeakFlowAndroid/1 SpeakFlowNativeMic/1 SpeakFlowBundled/1"+(workspace?" SpeakFlowWorkspace/1":""));
        CookieManager.getInstance().setAcceptCookie(true);
        web.setWebChromeClient(new WebChromeClient(){
            @Override public Bitmap getDefaultVideoPoster() {
                return Bitmap.createBitmap(1, 1, Bitmap.Config.ARGB_8888);
            }
            public void onPermissionRequest(PermissionRequest req) {
                if(!trustedAudio(req)){req.deny();return;}
                releasePlayback();
                if(checkSelfPermission(Manifest.permission.RECORD_AUDIO)==PackageManager.PERMISSION_GRANTED){
                    req.grant(new String[]{PermissionRequest.RESOURCE_AUDIO_CAPTURE});return;
                }
                if(pending!=null && pending!=req)pending.deny();
                pending=req;
                if(!permissionDialog){
                    permissionDialog=true;
                    requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO},32);
                }
            }
            public void onPermissionRequestCanceled(PermissionRequest req) {if(req==pending)pending=null;}
        });
        installWorkerAssets();
        web.setWebViewClient(new WebViewClient(){
            @Override public WebResourceResponse shouldInterceptRequest(WebView view,WebResourceRequest req){
                return bundle.intercept(base, req);
            }
            public boolean shouldOverrideUrlLoading(WebView view,WebResourceRequest req) {
                Uri u=req.getUrl();String host=u.getHost();
                if("speakflow-device".equals(u.getScheme())) {
                    if(req.isForMainFrame() && req.hasGesture() && trustedPage()) {
                        if("settings".equals(host))deviceSettings();
                        if("microphone".equals(host))startCapture(u);
                    }
                    return true;
                }
                if("speakflow-audio".equals(u.getScheme())) {
                    if(req.isForMainFrame() && "play".equals(host) && ServiceClient.sameOrigin(base,view.getUrl())) {
                        String id=u.getQueryParameter("id");
                        if(id!=null && id.matches("[0-9a-fA-F-]{36}") && ("/listen/"+id).equals(Uri.parse(view.getUrl()).getFragment())) {
                            try {
                                String speed=u.getQueryParameter("speed"),start=u.getQueryParameter("start");
                                float rate=speed==null?1:Float.parseFloat(speed);
                                double seconds=start==null?0:Double.parseDouble(start);
                                if(!Double.isFinite(seconds) || !Float.isFinite(rate))return true;
                                Intent play=new Intent(StudyActivity.this,PodcastService.class).setAction("playEpisode")
                                    .putExtra("id",id).putExtra("title",u.getQueryParameter("title")).putExtra("seconds",seconds).putExtra("rate",rate);
                                startForegroundService(play);if(workspace)web.loadUrl(bundle.address(base,"/listen"));else finish();
                            } catch(RuntimeException e){Toast.makeText(StudyActivity.this,"暂时无法切换至后台播放",Toast.LENGTH_SHORT).show();}
                        }
                    }
                    return true;
                }
                if("speakflow-tts".equals(u.getScheme())) {
                    if(req.isForMainFrame() && "say".equals(host) && ServiceClient.sameOrigin(base,view.getUrl())) speak(u.getQueryParameter("word"));
                    return true;
                }
                // The private preview gateway may redirect to a verified identity provider.
                if(ServiceClient.sameOrigin(base,u.toString())) return false;
                if("https".equals(u.getScheme()) && host!=null && (host.equals("chatgpt.com") || host.endsWith(".chatgpt.com") || host.equals("auth.openai.com") || host.equals("accounts.google.com") || host.equals("appleid.apple.com") || host.equals("login.microsoftonline.com"))) return false;
                if(req.isForMainFrame() && req.hasGesture() && "https".equals(u.getScheme())) {
                    try{startActivity(new Intent(Intent.ACTION_VIEW,u));}catch(Exception ignored){}
                }
                return true;
            }
            public void onPageStarted(WebView v,String url,android.graphics.Bitmap icon){
                super.onPageStarted(v,url,icon);stopCapture();cancelPending();
            }
            public boolean onRenderProcessGone(WebView v,RenderProcessGoneDetail detail){
                stopCapture();cancelPending();finish();return true;
            }
            public void onPageFinished(WebView v,String url){
                super.onPageFinished(v,url);
                if(resetOriginHistory && ServiceClient.sameOrigin(base,url)){resetOriginHistory=false;v.clearHistory();}
            }
            public void doUpdateVisitedHistory(WebView v,String url,boolean reload) {
                super.doUpdateVisitedHistory(v,url,reload);
                if(capture!=null && !capture.matches(url))stopCapture();
                if(!ServiceClient.sameOrigin(base,url))return;
                String hash=Uri.parse(url).getFragment();
                if(hash!=null && (hash.equals(route)||hash.startsWith("/live/")||hash.startsWith("/review/"))) loadedRequested=true;
                if(!workspace && loadedRequested && ("/today".equals(hash)||"/history".equals(hash))) finish();
                boolean live=hash!=null && hash.startsWith("/live/");
                bar.setVisibility(workspace || live?View.GONE:View.VISIBLE);
            }
            public void onReceivedHttpError(WebView v,WebResourceRequest req,WebResourceResponse response){
                if(req.isForMainFrame() && ServiceClient.sameOrigin(base,req.getUrl().toString())
                    && response.getStatusCode()>=400) {
                    final int code=response.getStatusCode();
                    showConnectionError(code==401 || code==403 ? "此服务需要授权" : "无法打开服务（"+code+"）");
                }
            }
            public void onReceivedSslError(WebView v,SslErrorHandler handler,android.net.http.SslError e){
                handler.cancel();
                if(v.getUrl()!=null && Uri.parse(v.getUrl()).buildUpon().fragment(null).build().toString().equals(e.getUrl()))
                    showConnectionError("此服务的 HTTPS 证书无法验证");
            }
            public void onReceivedError(WebView v,WebResourceRequest req,WebResourceError e){
                if(req.isForMainFrame())showConnectionError("无法连接练习服务");
            }
        });
        if(Build.VERSION.SDK_INT>=33)
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::handleBack);
        if(route.startsWith("/listen") || route.startsWith("/prepare") || route.startsWith("/live/"))releasePlayback();
        web.loadUrl(bundle.address(base,route));
    }
    private void installWorkerAssets(){
        // Prior WebView sessions may still have a service worker registered on this origin.
        // Keep its public asset requests local as well, without retaining this Activity.
        final Context app=getApplicationContext();
        final BundledWeb files=bundle;
        ServiceWorkerController.getInstance().setServiceWorkerClient(new ServiceWorkerClient(){
            @Override public WebResourceResponse shouldInterceptRequest(WebResourceRequest req){
                return files.intercept(ServiceClient.base(app),req);
            }
        });
    }
    private boolean trustedPage(){
        return !isDestroyed() && !isFinishing() && foreground && web!=null && ServiceClient.sameOrigin(base,web.getUrl());
    }
    private boolean trustedAudio(PermissionRequest request){
        return trustedPage() && ServiceClient.sameOrigin(base,request.getOrigin().toString())
            && java.util.Arrays.asList(request.getResources()).contains(PermissionRequest.RESOURCE_AUDIO_CAPTURE);
    }
    private void cancelPending(){if(pending!=null){PermissionRequest old=pending;pending=null;old.deny();}}
    private void releasePlayback(){
        if(speech!=null)speech.stop();
        stopService(new Intent(this,PodcastService.class));
    }
    private void stopCapture(){if(capture!=null){capture.close();capture=null;}}
    private void startCapture(Uri request){
        final String nonce=request.getQueryParameter("request"), attempt=request.getQueryParameter("attempt");
        if(nonce==null || !nonce.matches("[a-fA-F0-9-]{36}") || attempt==null || !attempt.matches("[a-zA-Z0-9_-]{1,100}"))return;
        String document=web.getUrl();
        if(!("/live/"+attempt).equals(Uri.parse(document).getFragment()))return;
        // Only a fresh, user-initiated main-frame action at the configured HTTPS origin reaches here.
        stopCapture();releasePlayback();
        capture=new NativeMic(this,web,base,document);
        capture.open(nonce);
    }
    private void deviceSettings(){
        new AlertDialog.Builder(this).setTitle("设备设置")
            .setItems(new String[]{"更改服务地址","麦克风系统权限","离线播客","离线练前素材"},(dialog,which)->{
                if(which==1){
                    startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,Uri.parse("package:"+getPackageName())));
                    return;
                }
                if(which==2){startActivity(new Intent(this,BuiltinPodcastActivity.class));return;}
                if(which==3){startActivity(new Intent(this,BuiltinPreparationActivity.class)
                    .putExtra("sid","seed-everyday-luggage-guided"));return;}
                EditText input=new EditText(this);
                input.setSingleLine(true);input.setHint("https://speaking.example.com");input.setText(ServiceClient.LOCAL_ONLY.equals(base)?"":base);
                AlertDialog endpoint=new AlertDialog.Builder(this).setTitle("SpeakFlow 服务地址")
                    .setView(input).setNegativeButton("取消",null).setPositiveButton("保存",null).create();
                endpoint.setOnShowListener(v->endpoint.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(button->{
                    try{
                        String origin=ServiceClient.origin(input.getText().toString());
                        getSharedPreferences("connection",0).edit().putString("origin",origin).apply();
                        stopCapture();cancelPending();releasePlayback();resetOriginHistory=true;
                        base=origin;route="/today";loadedRequested=false;web.loadUrl(bundle.address(base,route));endpoint.dismiss();
                    }catch(Exception e){input.setError("请输入有效的 HTTPS 服务地址");}
                }));
                endpoint.show();
            }).setNegativeButton("关闭",null).show();
    }
    private void showConnectionError(String title){
        if(isFinishing() || isDestroyed() || (connectionError!=null && connectionError.isShowing()))return;
        connectionError=new AlertDialog.Builder(this).setTitle(title)
            .setMessage("请检查网络或 SpeakFlow 服务地址。")
            .setPositiveButton("重试",(d,i)->web.loadUrl(bundle.address(base,route)))
            .setNeutralButton("设备设置",(d,i)->deviceSettings())
            .setNegativeButton("返回",(d,i)->finish()).show();
    }
    private void speak(String word){
        if(capture!=null && capture.isClosed())capture=null;
        if(word==null || word.length()>250 || word.trim().isEmpty() || capture!=null)return;
        if(speech==null){
            speech=new TextToSpeech(getApplicationContext(),status->runOnUiThread(()->{
                if(isDestroyed() || speech==null)return;
                voiceReady=status==TextToSpeech.SUCCESS && speech.setLanguage(Locale.US)>=TextToSpeech.LANG_AVAILABLE;
                if(foreground && capture==null)sayWord(word);
            }));
        }else sayWord(word);
    }
    private void sayWord(String word){
        if(!voiceReady || speech.speak(word,TextToSpeech.QUEUE_FLUSH,null,"dictionary")==TextToSpeech.ERROR)
            Toast.makeText(this,"系统英文朗读不可用，请在文字转语音设置中安装英文语音。",Toast.LENGTH_LONG).show();
    }
    private int dp(int n){return MainActivity.dp(this,n);}
    public void onRequestPermissionsResult(int code,String[] perms,int[] res) {
        super.onRequestPermissionsResult(code,perms,res);
        if(code!=32)return;
        permissionDialog=false;
        if(pending==null)return;
        PermissionRequest r=pending;pending=null;
        if(res.length>0 && res[0]==PackageManager.PERMISSION_GRANTED && trustedAudio(r))r.grant(new String[]{PermissionRequest.RESOURCE_AUDIO_CAPTURE});
        else {r.deny();if(foreground && checkSelfPermission(Manifest.permission.RECORD_AUDIO)!=PackageManager.PERMISSION_GRANTED && !shouldShowRequestPermissionRationale(Manifest.permission.RECORD_AUDIO))
            new AlertDialog.Builder(this).setMessage("在应用信息的「权限 → 麦克风」中允许 SpeakFlow 收音。").setPositiveButton("应用信息",(d,i)->startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,Uri.parse("package:"+getPackageName())))).setNegativeButton("稍后",null).show();}
    }
    @Override public void onBackPressed(){handleBack();}
    private void handleBack(){
        if(backPending || isFinishing())return;
        if(web==null){finish();return;}
        if(!ServiceClient.sameOrigin(base,web.getUrl())){
            if(web.canGoBack())web.goBack();
            else finish();
            return;
        }
        backPending=true;
        web.evaluateJavascript("typeof window.speakflowBack==='function' ? window.speakflowBack() : null",answer->{
            backPending=false;
            if(isDestroyed() || isFinishing() || "true".equals(answer))return;
            if("false".equals(answer)){finish();return;}
            // The workspace may still be loading its module entry point.
            String fragment=Uri.parse(web.getUrl()).getFragment();
            if(fragment==null || fragment.matches("/?(?:today|listen|history|settings(?:/[^?]+)?)?(?:\\?.*)?")){
                finish();
            }else if(web.canGoBack())web.goBack();
            else if(workspace)web.loadUrl(bundle.address(base,"/today"));
            else finish();
        });
    }
    @Override protected void onPause(){
        if(capture!=null && !capture.isClosed()){
            stopCapture();
            if(web!=null && ServiceClient.sameOrigin(base,web.getUrl()))
                web.evaluateJavascript("window.dispatchEvent(new Event('pagehide'))",null);
        }
        super.onPause();
    }
    @Override protected void onStop(){ foreground=false;stopCapture();cancelPending();if(speech!=null)speech.stop(); if(web!=null){
        if(ServiceClient.sameOrigin(base,web.getUrl()))web.evaluateJavascript("window.dispatchEvent(new Event('pagehide'))",null);
        web.onPause();
    }super.onStop();}
    @Override protected void onStart(){super.onStart();foreground=true;if(web!=null)web.onResume();}
    @Override protected void onDestroy(){stopCapture();cancelPending();if(speech!=null)speech.shutdown();if(web!=null){((ViewGroup)web.getParent()).removeView(web);web.destroy();}super.onDestroy();}
}
