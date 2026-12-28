package app.sld.local;

import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicBoolean;
import javax.net.ssl.SSLSocket;

// Disposable same-machine fixture for testing the packaged Windows GUI.
// Never loads the real phone key. Accepts only traffic from this machine's own IP.
public final class LocalPhone {
    public static void main(String[] args) throws Exception {
        InetAddress ip = InetAddress.getByName(args[0]);
        if (!ip.isSiteLocalAddress() || java.net.NetworkInterface.getByInetAddress(ip) == null)
            throw new IllegalArgumentException("Use a local private IPv4 address");
        String key = Protocol.newKey();
        AtomicBoolean waiting = new AtomicBoolean(true);
        try (ServerSocket alerts = new ServerSocket(Protocol.PORT, 4, ip);
             ServerSocket pair = new ServerSocket(Protocol.PORT+1, 4, ip);
             DatagramSocket udp = new DatagramSocket(Discovery.PORT)) {
            Thread queries = new Thread(() -> {
                try { Discovery.serve(udp, ip, 32, () -> key, waiting::get); }
                catch (Exception ignored) {}
            });
            queries.setDaemon(true);
            queries.start();
            System.out.println("Ready");
            pair.setSoTimeout(300000);
            try (Socket tcp = pair.accept()) {
                if (!ip.equals(tcp.getInetAddress())) throw new IllegalArgumentException("Not local");
                waiting.set(false);
                try (SSLSocket tls = Protocol.pairingClient(tcp)) {
                    System.out.println("Compare " + Protocol.pairingCheck(tls,
                            tls.getSession().getPeerCertificates()[0].getEncoded()));
                    // No user data on this fixture. Give the GUI time to render the comparison code.
                    Thread.sleep(3500);
                    tls.getOutputStream().write(key.getBytes(StandardCharsets.US_ASCII));
                    tls.getOutputStream().flush();
                }
            }
            alerts.setSoTimeout(18000);
            try (Socket client = alerts.accept()) {
                if (!ip.equals(client.getInetAddress())) throw new IllegalArgumentException("Not local");
                Protocol.receive(client, key, (kind, level, data) -> {
                    if (kind != 0) throw new AssertionError("Expected verification only");
                    System.out.println("Verified");
                    return true;
                });
            }
            if (args.length > 1) {
                byte[] expected = java.nio.file.Files.readAllBytes(java.nio.file.Paths.get(args[1]));
                alerts.setSoTimeout(240000);
                for (int i=0; i<2; ) {
                    AtomicBoolean handled = new AtomicBoolean();
                    int expectedKind = i == 0 ? 4 : 3;
                    try (Socket client = alerts.accept()) {
                        if (!ip.equals(client.getInetAddress())) throw new IllegalArgumentException("Not local");
                        Protocol.receive(client, key, (kind, level, data) -> {
                            if (kind == 6) return true;
                            handled.set(true);
                            if (kind != expectedKind) throw new AssertionError("Unexpected command");
                            if (kind == 4 && level == 4 && new String(data, StandardCharsets.UTF_8).equals("SLD Demo"))
                                System.out.println("Project delivered");
                            else if (kind == 3 && java.util.Arrays.equals(data, expected))
                                System.out.println("APK received, bytes verified");
                            else throw new AssertionError("Unexpected content");
                            return true;
                        });
                    }
                    if (handled.get()) i++;
                }
            }
        }
    }
}
