package app.sld.local;

import java.io.ByteArrayInputStream;
import java.io.DataInputStream;
import java.security.KeyStore;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLException;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.TrustManagerFactory;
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

    // Accept TCP on the phone but use the platform TLS client. No AndroidKeyStore
    // signing or persistent certificate is needed. The user checks the final code.
    static SSLSocket pairingClient(Socket tcp) throws Exception {
        tcp.setSoTimeout(12000);
        tcp.getOutputStream().write(new byte[]{'S','L','D','6'});
        tcp.getOutputStream().flush();
        DataInputStream in = new DataInputStream(tcp.getInputStream());
        int length = in.readUnsignedShort();
        if (length < 128 || length > 4096) throw new SSLException("Invalid certificate length");
        byte[] der = new byte[length];
        in.readFully(der);
        X509Certificate pin = (X509Certificate) CertificateFactory.getInstance("X.509")
                .generateCertificate(new ByteArrayInputStream(der));
        pin.checkValidity();
        pin.verify(pin.getPublicKey());
        KeyStore store = KeyStore.getInstance(KeyStore.getDefaultType());
        store.load(null, null);
        store.setCertificateEntry("one-time", pin);
        TrustManagerFactory trust = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        trust.init(store);
        SSLContext ctx = SSLContext.getInstance("TLS");
        ctx.init(null, trust.getTrustManagers(), null);
        SSLSocket tls = (SSLSocket) ctx.getSocketFactory().createSocket(tcp, "sld.local", tcp.getPort(), true);
        try {
            tls.setUseClientMode(true);
            tls.setSoTimeout(12000);
            java.util.List<String> protocols = java.util.Arrays.asList(tls.getSupportedProtocols());
            tls.setEnabledProtocols(protocols.contains("TLSv1.3")
                    ? new String[]{"TLSv1.3","TLSv1.2"} : new String[]{"TLSv1.2"});
            tls.startHandshake();
            if (!MessageDigest.isEqual(der, tls.getSession().getPeerCertificates()[0].getEncoded()))
                throw new SSLException("Pairing certificate mismatch");
            return tls;
        } catch (Exception e) {
            tls.close();
            throw e;
        }
    }

    static String pairingCheck(javax.net.ssl.SSLSocket client) throws Exception {
        return pairingCheck(client, null);
    }

    static String pairingCheck(javax.net.ssl.SSLSocket client, byte[] certificate) throws Exception {
        client.setSoTimeout(12000);
        if (certificate == null) client.startHandshake();
        byte[] remote = new byte[16], local = new byte[16];
        new DataInputStream(client.getInputStream()).readFully(remote);
        RANDOM.nextBytes(local);
        client.getOutputStream().write(local);
        client.getOutputStream().flush();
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

    static byte[] keyBytes(String code) {
        byte[] key = new byte[16];
        for (int i = 0; i < key.length; i++)
            key[i] = (byte)Integer.parseInt(code.substring(2*i, 2*i+2), 16);
        return key;
    }

    interface PowerPoll {
        byte poll(byte[] payload);
    }

    static void receive(Socket client, String code, Delivery delivery) throws Exception {
        receive(client, code, delivery, null);
    }

    static void receive(Socket client, String code, Delivery delivery, PowerPoll power) throws Exception {
        client.setSoTimeout(2500);
        byte[] key = keyBytes(code);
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
        if (kind == 5 && level == 2 && power != null) {
            byte[] body = new byte[35], proof = new byte[32];
            in.readFully(body);
            in.readFully(proof);
            mac.update("power1".getBytes("US-ASCII"));
            mac.update(tag);
            if (!MessageDigest.isEqual(proof, mac.doFinal(body))) return;
            byte answer = power.poll(body);
            mac.update("power2".getBytes("US-ASCII"));
            mac.update(proof);
            mac.update(answer);
            out.write(answer);
            out.write(mac.doFinal());
            return;
        }
        if ((kind < 0 || kind > 4 || level < 2 || level > 5) && !(kind == 6 && level == 2)) return;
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
