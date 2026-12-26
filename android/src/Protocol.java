package app.sld.local;

import java.io.DataInputStream;
import java.io.OutputStream;
import java.net.Socket;
import java.security.MessageDigest;
import java.security.SecureRandom;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

final class Protocol {
    static final int PORT = 47861;
    static final SecureRandom RANDOM = new SecureRandom();
    interface Delivery {
        boolean accept(int kind, int level, byte[] apk) throws Exception;
    }

    static String pairingCheck(javax.net.ssl.SSLSocket client) throws Exception {
        return pairingCheck(client, null);
    }

    static String pairingCheck(javax.net.ssl.SSLSocket client, byte[] certificate) throws Exception {
        client.setSoTimeout(12000);
        client.startHandshake();
        byte[] remote = new byte[16], local = new byte[16];
        new DataInputStream(client.getInputStream()).readFully(remote);
        RANDOM.nextBytes(local);
        client.getOutputStream().write(local);
        MessageDigest hash = MessageDigest.getInstance("SHA-256");
        hash.update(certificate != null ? certificate : client.getSession().getLocalCertificates()[0].getEncoded());
        hash.update(remote);
        return String.format(java.util.Locale.ROOT, "%08X", java.nio.ByteBuffer.wrap(hash.digest(local)).getInt());
    }

    static String newKey() {
        byte[] key = new byte[16];
        RANDOM.nextBytes(key);
        StringBuilder text = new StringBuilder();
        for (byte b : key) text.append(Integer.toHexString((b & 255) + 256).substring(1));
        return text.toString();
    }

    static void receive(Socket client, String code, Delivery delivery) throws Exception {
        client.setSoTimeout(2500);
        byte[] key = new byte[16];
        for (int i = 0; i < key.length; i++)
            key[i] = (byte)Integer.parseInt(code.substring(2*i, 2*i+2), 16);
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(key, "HmacSHA256"));
        byte[] challenge = new byte[20];
        RANDOM.nextBytes(challenge);
        System.arraycopy(new byte[]{'S','L','D','2'}, 0, challenge, 0, 4);
        System.arraycopy(new byte[]{'S','L','D','4'}, 0, challenge, 4, 4);
        OutputStream out = client.getOutputStream();
        out.write(challenge);
        DataInputStream in = new DataInputStream(client.getInputStream());
        byte[] command = new byte[2], tag = new byte[32];
        in.readFully(command);
        in.readFully(tag);
        mac.update(challenge);
        if (!MessageDigest.isEqual(tag, mac.doFinal(command))) return;
        int kind = command[0], level = command[1];
        if (kind < 0 || kind > 4 || level < 2 || level > 5) return;
        byte[] data = null;
        if (kind == 4) {
            mac.update(new byte[]{'p','h','o','n','e'});
            out.write(mac.doFinal(tag));
        }
        if (kind == 3 || kind == 4) {
            int size = in.readInt();
            if (size <= 0 || size > (kind == 4 ? 400 : 8*1024*1024)) return;
            data = new byte[size];
            in.readFully(data);
            byte[] signature = new byte[32];
            in.readFully(signature);
            mac.update(tag);
            if (!MessageDigest.isEqual(signature, mac.doFinal(data))) return;
        }
        byte status = (byte)(delivery.accept(kind, level, data) ? 0 : 1);
        mac.update(new byte[]{'a','c','k'});
        mac.update(tag);
        mac.update(status);
        out.write(status);
        out.write(mac.doFinal());
    }
}
