package app.speakflow.mobile;

import android.media.MediaDataSource;
import java.io.*;
import java.net.URL;
import javax.net.ssl.HttpsURLConnection;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Small, seekable authenticated read window. Never forwards service cookies to redirects. */
final class EpisodeSource extends MediaDataSource {
    private final String address,cookie;
    private final byte[] window=new byte[256*1024];
    private long size=-1,begin=-1;
    private int buffered;
    private volatile boolean closed;
    private static final Pattern RANGE=Pattern.compile("bytes (\\d+)-(\\d+)/(\\d+)");
    EpisodeSource(String address,String cookie){this.address=address;this.cookie=cookie;}
    private void fill(long pos)throws IOException{
        HttpsURLConnection c=(HttpsURLConnection)new URL(address).openConnection();
        try{
            c.setInstanceFollowRedirects(false);c.setUseCaches(false);c.setReadTimeout(9000);c.setConnectTimeout(6000);
            c.setRequestProperty("Range","bytes="+pos+"-"+(pos+window.length-1));
            if(cookie!=null)c.setRequestProperty("Cookie",cookie);
            if(c.getResponseCode()!=206)throw new IOException("Audio unavailable");
            String header=c.getHeaderField("Content-Range");Matcher m=RANGE.matcher(header==null?"":header);
            if(!m.matches() || Long.parseLong(m.group(1))!=pos)throw new IOException("Invalid audio range");
            long end=Long.parseLong(m.group(2)),length=Long.parseLong(m.group(3));
            if(end<pos || end-pos>=window.length || end>=length)throw new IOException("Invalid audio length");
            int wanted=(int)(end-pos+1);
            try(DataInputStream in=new DataInputStream(c.getInputStream())){in.readFully(window,0,wanted);}
            size=length;begin=pos;buffered=wanted;
        }finally{c.disconnect();}
    }
    @Override public synchronized long getSize()throws IOException{if(closed)throw new IOException();if(size<0)fill(0);return size;}
    @Override public synchronized int readAt(long pos,byte[] into,int offset,int len)throws IOException{
        if(closed || pos<0)throw new IOException();if(len==0)return 0;if(size>=0&&pos>=size)return -1;
        if(pos<begin || pos>=begin+buffered)fill(pos);
        int from=(int)(pos-begin),n=Math.min(len,buffered-from);System.arraycopy(window,from,into,offset,n);return n;
    }
    @Override public void close(){closed=true;}
}
