package app.speakflow.mobile;

import android.app.Activity;
import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Build;
import android.os.Bundle;
import android.view.View;
import android.view.WindowInsets;
import android.widget.TextView;

public final class MainActivity extends StudyActivity {
    @Override public void onCreate(Bundle saved) {
        // The exported launcher always opens the home workspace and ignores incoming route extras.
        getIntent().replaceExtras(new Bundle()).putExtra("route", "/today")
            .putExtra("title", "今日练习").putExtra("workspace", true);
        super.onCreate(saved);
    }
    static int dp(Context c,float n){return Math.round(c.getResources().getDisplayMetrics().density*n);}
    static TextView text(Context c,String value,int size,int color,boolean bold){
        TextView t=new TextView(c);t.setText(value);t.setTextSize(size);t.setTextColor(color);t.setTypeface(Typeface.create("sans-serif",bold?Typeface.BOLD:Typeface.NORMAL));t.setIncludeFontPadding(false);return t;
    }
    static void insets(Activity a,View root) {
        a.getWindow().setStatusBarColor(Color.WHITE);a.getWindow().setNavigationBarColor(Color.WHITE);
        a.getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR|View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        // API 35 enforces edge-to-edge. Old Android already insets the decor.
        if(Build.VERSION.SDK_INT>=35) root.setOnApplyWindowInsetsListener((v,w)->{
            android.graphics.Insets i=w.getInsets(WindowInsets.Type.systemBars()|WindowInsets.Type.displayCutout());
            v.setPadding(i.left,i.top,i.right,i.bottom);return w;
        });
    }
}
