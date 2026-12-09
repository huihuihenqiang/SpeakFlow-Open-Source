package app.speakflow.mobile;

import android.content.Context;
import android.webkit.CookieManager;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.List;
import javax.net.ssl.HttpsURLConnection;
import org.json.*;

final class ServiceClient {
    // Reserved origin for a first-time, unconfigured, local workspace. Never sent to the network.
    static final String LOCAL_ONLY = "https://speakflow.invalid";
    private static String bundledOrigin;
    private static synchronized String initialOrigin(Context context) {
        if (bundledOrigin == null) {
            bundledOrigin = LOCAL_ONLY;
            try (BufferedReader r = new BufferedReader(new InputStreamReader(
                context.getAssets().open("default-origin.txt"), StandardCharsets.UTF_8))) {
                String configured = r.readLine();
                if (configured != null && !configured.trim().isEmpty()) bundledOrigin = origin(configured);
            } catch (Exception ignored) { /* A distribution may omit the optional initial address. */ }
        }
        return bundledOrigin;
    }
    static String base(Context context) {
        android.content.SharedPreferences settings = context.getSharedPreferences("connection", 0);
        String saved = settings.getString("origin", null);
        if (saved != null) return saved;
        String first = initialOrigin(context);
        if (!LOCAL_ONLY.equals(first)) settings.edit().putString("origin", first).apply();
        return first;
    }
    static String origin(String value) throws Exception {
        URI uri = new URI(value.trim());
        if (!"https".equalsIgnoreCase(uri.getScheme()) || uri.getHost()==null || uri.getRawUserInfo()!=null ||
                uri.getQuery()!=null || uri.getFragment()!=null || !(uri.getPath().isEmpty() || uri.getPath().equals("/")))
            throw new IllegalArgumentException("请输入 HTTPS 服务地址，例如 https://example.com");
        return "https://" + uri.getRawAuthority();
    }
    static boolean sameOrigin(String root, String address) {
        try {
            URL a=new URL(root), b=new URL(address);
            return b.getUserInfo()==null && "https".equals(b.getProtocol()) && a.getHost().equalsIgnoreCase(b.getHost())
                    && (a.getPort()<0?443:a.getPort())==(b.getPort()<0?443:b.getPort());
        } catch(Exception ignored){return false;}
    }

    static final class NeedsLogin extends IOException {}
    static Object request(String root, String path, String method) throws Exception {
        return request(root,path,method,null);
    }
    static Object request(String root,String path,String method,JSONObject body) throws Exception {
        if (!path.startsWith("/api/")) throw new IllegalArgumentException();
        String address=root+path;
        HttpsURLConnection conn=(HttpsURLConnection)new URL(address).openConnection();
        try {
            conn.setInstanceFollowRedirects(false);
            conn.setConnectTimeout(6500); conn.setReadTimeout(12000);
            conn.setUseCaches(false); conn.setRequestMethod(method);
            conn.setRequestProperty("Accept","application/json");
            conn.setRequestProperty("Origin",root);
            String cookie=CookieManager.getInstance().getCookie(address);
            if (cookie!=null) conn.setRequestProperty("Cookie",cookie);
            if(body!=null) {
                byte[] payload=body.toString().getBytes(StandardCharsets.UTF_8);
                conn.setDoOutput(true);conn.setRequestProperty("Content-Type","application/json");conn.setFixedLengthStreamingMode(payload.length);
                try(OutputStream out=conn.getOutputStream()){out.write(payload);}
            }
            int code=conn.getResponseCode();
            for(java.util.Map.Entry<String,List<String>> header:conn.getHeaderFields().entrySet()) {
                if ("Set-Cookie".equalsIgnoreCase(header.getKey()))
                    for(String line:header.getValue()) CookieManager.getInstance().setCookie(address,line);
            }
            if(code==401 || code==403 || code/100==3) throw new NeedsLogin();
            if(code==204) return JSONObject.NULL;
            if(code/100!=2) throw new IOException("服务返回 "+code);
            if(conn.getContentType()==null || !conn.getContentType().contains("json")) throw new NeedsLogin();
            try(BufferedReader reader=new BufferedReader(new InputStreamReader(conn.getInputStream(),StandardCharsets.UTF_8))) {
                StringBuilder text=new StringBuilder(); char[] buf=new char[8192]; int n;
                while((n=reader.read(buf))!=-1) text.append(buf,0,n);
                return new JSONTokener(text.toString()).nextValue();
            }
        } finally {conn.disconnect();}
    }
}
