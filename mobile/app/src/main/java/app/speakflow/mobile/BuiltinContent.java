package app.speakflow.mobile;

import android.content.Context;
import java.io.*;
import org.json.*;

final class BuiltinContent {
    static JSONObject read(Context context,String name) {
        try(BufferedReader r=new BufferedReader(new InputStreamReader(context.getAssets().open("builtin/"+name),"UTF-8"))){
            StringBuilder out=new StringBuilder();char[] buf=new char[2048];int n;
            while((n=r.read(buf))!=-1)out.append(buf,0,n);
            return new JSONObject(out.toString());
        }catch(IOException|JSONException e){return new JSONObject();}
    }
    static int dp(Context c,int n){return MainActivity.dp(c,n);}
    static String time(double t){int sec=(int)Math.max(0,t);return String.format(java.util.Locale.ROOT,"%d:%02d",sec/60,sec%60);}
}
