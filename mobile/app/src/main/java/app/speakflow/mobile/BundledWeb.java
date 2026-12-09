package app.speakflow.mobile;

import android.content.Context;
import android.content.pm.PackageManager;
import android.content.res.AssetFileDescriptor;
import android.content.res.AssetManager;
import android.net.Uri;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import java.io.ByteArrayInputStream;
import java.io.FilterInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.HashMap;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Serves APK files at a reserved path on the user's configured HTTPS origin. */
final class BundledWeb {
    private static final String ROOT = "/_speakflow_app/";
    private static final Pattern SAFE = Pattern.compile("[A-Za-z0-9_./-]+");
    private static final Pattern RANGE = Pattern.compile("bytes=(\\d*)-(\\d*)");
    private static final String CSP = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        + "img-src 'self' data:; font-src 'self'; connect-src 'self'; media-src 'self' blob:; "
        + "worker-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'";
    private final AssetManager assets;
    private final String mount;

    BundledWeb(Context context) {
        assets = context.getAssets();
        try {
            int version = context.getPackageManager().getPackageInfo(context.getPackageName(), 0).versionCode;
            mount = ROOT + "v" + version + "/";
        } catch (PackageManager.NameNotFoundException e) {
            throw new IllegalStateException(e);
        }
    }

    String address(String origin, String route) {
        return origin + mount + "index.html#" + route;
    }

    WebResourceResponse intercept(String origin, WebResourceRequest req) {
        Uri uri = req.getUrl();
        String path = uri.getEncodedPath();
        if (path == null || !ServiceClient.sameOrigin(origin, uri.toString())) return null;
        if (origin.equals(ServiceClient.LOCAL_ONLY) && path.startsWith("/api/")) {
            byte[] body = "{\"detail\":\"请在设备设置中填写练习服务的 HTTPS 地址。\"}".getBytes(java.nio.charset.StandardCharsets.UTF_8);
            return new WebResourceResponse("application/json", "UTF-8", 503, "Service Unconfigured",
                java.util.Collections.singletonMap("Cache-Control", "no-store"), new ByteArrayInputStream(body));
        }
        boolean mounted = path.startsWith(ROOT);
        // These two public directories can also be referenced by server-returned JSON.
        if (!mounted && !path.startsWith("/samples/") && !path.startsWith("/art/")) return origin.equals(ServiceClient.LOCAL_ONLY) ? error(404) : null;
        if (mounted && !path.startsWith(mount)) return error(404);
        if (!"GET".equals(req.getMethod())) return mounted ? error(405) : null;
        String relative = path.substring(mounted ? mount.length() : 1);
        if (!SAFE.matcher(relative).matches() || relative.contains("//") || relative.contains("..")) return error(404);
        String name = "www/" + relative;
        String mime = mimeType(relative);
        Map<String, String> headers = new HashMap<>();
        headers.put("X-Content-Type-Options", "nosniff");
        headers.put("Cache-Control", mounted ? "public, max-age=31536000, immutable" : "no-cache");
        if (mime.equals("text/html")) {
            headers.put("Content-Security-Policy", CSP);
            headers.put("Permissions-Policy", "microphone=(self), camera=(), geolocation=()");
            headers.put("Referrer-Policy", "same-origin");
        }
        try {
            if (mime.startsWith("audio/") || mime.startsWith("video/")) {
                String range = null;
                for (Map.Entry<String,String> header : req.getRequestHeaders().entrySet())
                    if ("range".equalsIgnoreCase(header.getKey())) range = header.getValue();
                return media(name, mime, range, headers);
            }
            InputStream stream = assets.open(name, AssetManager.ACCESS_STREAMING);
            String encoding = mime.startsWith("text/") || mime.contains("javascript") || mime.contains("json") ? "UTF-8" : null;
            return new WebResourceResponse(mime, encoding, 200, "OK", headers, stream);
        } catch (IOException e) {
            return mounted || origin.equals(ServiceClient.LOCAL_ONLY) ? error(404) : null;
        }
    }

    private WebResourceResponse media(String file, String mime, String range, Map<String,String> headers) throws IOException {
        AssetFileDescriptor fd = assets.openFd(file);
        try {
            long length = fd.getLength(), start = 0, end = length - 1;
            if (range != null) {
                Matcher parts = RANGE.matcher(range);
                if (!parts.matches() || (parts.group(1).isEmpty() && parts.group(2).isEmpty())) return unsatisfiable(length);
                try {
                    if (parts.group(1).isEmpty()) start = Math.max(0, length - Long.parseLong(parts.group(2)));
                    else {
                        start = Long.parseLong(parts.group(1));
                        if (!parts.group(2).isEmpty()) end = Math.min(end, Long.parseLong(parts.group(2)));
                    }
                } catch (NumberFormatException e) { return unsatisfiable(length); }
                if (start > end || start >= length) return unsatisfiable(length);
                headers.put("Content-Range", "bytes " + start + "-" + end + "/" + length);
            }
            long count = end - start + 1;
            headers.put("Content-Length", Long.toString(count));
            headers.put("Accept-Ranges", "bytes");
            InputStream stream = fd.createInputStream();
            long toSkip = start;
            while (toSkip > 0) {
                long skipped = stream.skip(toSkip);
                if (skipped <= 0) throw new IOException("Unable to seek APK media");
                toSkip -= skipped;
            }
            fd = null; // The owning AutoCloseInputStream is handed to WebView.
            return new WebResourceResponse(mime, null, range == null ? 200 : 206,
                range == null ? "OK" : "Partial Content", headers, new Slice(stream, count));
        } finally { if (fd != null) fd.close(); }
    }

    private static final class Slice extends FilterInputStream {
        private long remaining;
        Slice(InputStream stream, long count) {super(stream); remaining = count;}
        @Override public int read() throws IOException {
            if (remaining == 0) return -1;
            int value = super.read(); if (value >= 0) remaining--; return value;
        }
        @Override public int read(byte[] bytes, int offset, int count) throws IOException {
            if (count == 0) return 0;
            if (remaining == 0) return -1;
            int n = super.read(bytes, offset, (int)Math.min(count, remaining));
            if (n > 0) remaining -= n;
            return n;
        }
        @Override public long skip(long count) throws IOException {
            long n = super.skip(Math.min(count, remaining)); remaining -= n; return n;
        }
        @Override public int available() throws IOException {
            return (int) Math.min(remaining, super.available());
        }
    }
    private static WebResourceResponse unsatisfiable(long length) {
        Map<String,String> headers = new HashMap<>();
        headers.put("Content-Range", "bytes */" + length);
        return new WebResourceResponse("text/plain", "UTF-8", 416, "Range Not Satisfiable", headers, new ByteArrayInputStream(new byte[0]));
    }
    private static WebResourceResponse error(int code) {
        return new WebResourceResponse("text/plain", "UTF-8", code, code == 405 ? "Method Not Allowed" : "Not Found",
            java.util.Collections.emptyMap(), new ByteArrayInputStream(new byte[0]));
    }
    private static String mimeType(String name) {
        int dot = name.lastIndexOf('.');
        switch (dot < 0 ? "" : name.substring(dot + 1)) {
            case "html": return "text/html";
            case "js": case "mjs": return "application/javascript";
            case "css": return "text/css";
            case "json": case "gltf": return "application/json";
            case "webmanifest": return "application/manifest+json";
            case "svg": return "image/svg+xml";
            case "png": return "image/png";
            case "jpg": case "jpeg": return "image/jpeg";
            case "webp": return "image/webp";
            case "woff2": return "font/woff2";
            case "mp4": return "video/mp4";
            case "webm": return "video/webm";
            case "mp3": return "audio/mpeg";
            case "m4a": return "audio/mp4";
            case "wav": return "audio/wav";
            case "glb": return "model/gltf-binary";
            case "md": case "txt": return "text/plain";
            default: return "application/octet-stream";
        }
    }
}
