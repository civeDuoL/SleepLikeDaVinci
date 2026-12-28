package app.sld.local;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import javax.net.ssl.HttpsURLConnection;

/** Public release feed. No device IDs, permissions, pairing material or project data. */
final class Release {
    static final String ORIGIN = "https://sleep-like-davinci.pages.dev/";
    static final int MAX_APK = 8*1024*1024;
    final String version, sha256;
    final int code, size;

    private Release(String name, int versionCode, int length, String hash) {
        version = name;
        code = versionCode;
        size = length;
        sha256 = hash;
    }

    static Release parse(String metadata) throws IOException {
        if (metadata == null || metadata.length() > 256 ||
                !metadata.matches("[0-9]{1,4}\\.[0-9]{1,4}\\.[0-9]{1,4} [1-9][0-9]{0,8} [1-9][0-9]{0,7} [a-f0-9]{64}\\r?\\n?"))
            throw new IOException("Invalid version manifest");
        String[] f = metadata.trim().split(" ");
        int length = Integer.parseInt(f[2]);
        if (length > MAX_APK) throw new IOException("File too large");
        return new Release(f[0], Integer.parseInt(f[1]), length, f[3]);
    }

    String metadata() {
        return version+" "+code+" "+size+" "+sha256;
    }

    private static byte[] fetch(String path, int maximum) throws Exception {
        HttpsURLConnection con = (HttpsURLConnection) new URL(ORIGIN+path).openConnection();
        con.setInstanceFollowRedirects(false);
        con.setConnectTimeout(6500);
        con.setReadTimeout(10000);
        con.setUseCaches(false);
        con.setRequestProperty("User-Agent", "SleepLikeDaVinci-Android");
        con.setRequestProperty("Accept-Encoding", "identity");
        try {
            if (con.getResponseCode() != 200 || con.getContentLengthLong() > maximum)
                throw new IOException("Download failed");
            try (InputStream input = con.getInputStream();
                 ByteArrayOutputStream output = new ByteArrayOutputStream()) {
                byte[] buffer = new byte[16384];
                int n;
                long deadline = System.nanoTime() + 30000000000L;
                while ((n = input.read(buffer)) != -1) {
                    if (output.size()+n > maximum || System.nanoTime() > deadline)
                        throw new IOException("Download exceeds limit");
                    output.write(buffer, 0, n);
                }
                return output.toByteArray();
            }
        } finally {
            con.disconnect();
        }
    }

    static Release latest() throws Exception {
        return parse(new String(fetch("android.txt", 256), StandardCharsets.US_ASCII));
    }

    void verify(byte[] bytes) throws Exception {
        if (bytes.length != size) throw new IOException("Incorrect package length");
        StringBuilder actual = new StringBuilder();
        for (byte b : MessageDigest.getInstance("SHA-256").digest(bytes))
            actual.append(Integer.toHexString(256+(b & 255)).substring(1));
        if (!sha256.equals(actual.toString())) throw new IOException("Package hash mismatch");
    }

    byte[] download() throws Exception {
        byte[] bytes = fetch("downloads/SleepLikeDaVinci-"+version+".apk", size);
        verify(bytes);
        return bytes;
    }
}
