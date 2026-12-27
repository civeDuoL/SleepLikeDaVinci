package app.sld.local;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.InetAddress;

// Host-only receiver for the Python integration test. No Android APIs needed.
public final class Loopback {
    // The previous address is unreachable. Answer discovery on a new loopback
    // address, verify the saved key, and accept exactly one project reminder.
    private static void handover() throws Exception {
        InetAddress ip = InetAddress.getByName("127.0.0.1");
        String key = "1234abcd1234abcd1234abcd1234abcd";
        try (ServerSocket phone = new ServerSocket(0, 4, ip);
             java.net.DatagramSocket udp = new java.net.DatagramSocket(0, ip)) {
            phone.setSoTimeout(6500);
            udp.setSoTimeout(5000);
            System.out.println(phone.getLocalPort() + " " + udp.getLocalPort());
            byte[] buf = new byte[64];
            java.net.DatagramPacket query = new java.net.DatagramPacket(buf, buf.length);
            udp.receive(query);
            byte[] answer = Discovery.reply(java.util.Arrays.copyOf(buf, query.getLength()), ip, key, false);
            if (answer == null) throw new AssertionError("No authenticated address query");
            udp.send(new java.net.DatagramPacket(answer, answer.length, ip, query.getPort()));
            for (int i = 0; i < 2; i++) {
                try (Socket client = phone.accept()) {
                    Protocol.receive(client, key, (kind, level, data) -> {
                        if (kind == 0 && level == 2 && data == null) System.out.println("verified");
                        else if (kind == 4 && level == 4 && new String(data, "UTF-8").equals("Demo"))
                            System.out.println("delivered");
                        else throw new AssertionError("Unexpected command");
                        return true;
                    });
                }
            }
            phone.setSoTimeout(300);
            try (Socket extra = phone.accept()) {
                throw new AssertionError("Duplicate notification");
            } catch (java.net.SocketTimeoutException expected) {}
        }
    }

    public static void main(String[] args) throws Exception {
        if (args.length > 0 && args[0].equals("handover")) {
            handover();
            return;
        }
        if (args.length > 0 && args[0].equals("udp")) {
            InetAddress host = InetAddress.getByName("127.0.0.1");
            if (!Discovery.sameSubnet(host, InetAddress.getByName("127.0.0.5"), 24)
                    || Discovery.sameSubnet(host, InetAddress.getByName("127.0.1.1"), 24))
                throw new AssertionError("subnet");
            try (java.net.DatagramSocket socket = new java.net.DatagramSocket(0, host)) {
                socket.setSoTimeout(5000);
                System.out.println(socket.getLocalPort());
                while (true) {
                    byte[] buf = new byte[64];
                    java.net.DatagramPacket incoming = new java.net.DatagramPacket(buf, buf.length);
                    socket.receive(incoming);
                    if (incoming.getLength() == 1) break;
                    byte[] reply = Discovery.reply(java.util.Arrays.copyOf(buf, incoming.getLength()),
                            host, "1234abcd1234abcd1234abcd1234abcd", args.length > 1);
                    if (reply != null) socket.send(new java.net.DatagramPacket(
                            reply, reply.length, incoming.getAddress(), incoming.getPort()));
                }
            }
            return;
        }
        if (args.length > 0 && args[0].equals("v6")) {
            if (Boolean.getBoolean("sld.test.conscrypt") &&
                    !"Conscrypt".equals(javax.net.ssl.SSLContext.getInstance("TLS").getProvider().getName()))
                throw new AssertionError("Conscrypt was not loaded");
            try (ServerSocket server = new ServerSocket(0, 1, InetAddress.getByName("127.0.0.1"))) {
                server.setSoTimeout(12000);
                System.out.println(server.getLocalPort());
                try (Socket tcp = server.accept();
                     javax.net.ssl.SSLSocket client = Protocol.pairingClient(tcp)) {
                    System.out.println(Protocol.pairingCheck(client,
                            client.getSession().getPeerCertificates()[0].getEncoded()));
                    if (args.length < 2) {
                        client.getOutputStream().write("1234abcd1234abcd1234abcd1234abcd".getBytes("US-ASCII"));
                        client.getOutputStream().flush();
                    }
                }
            }
            return;
        }
        if (args.length > 0) {
            try (ServerSocket server = javax.net.ssl.SSLServerSocketFactory.getDefault()
                    .createServerSocket(0, 1, InetAddress.getByName("127.0.0.1"))) {
                server.setSoTimeout(12000);
                System.out.println(server.getLocalPort());
                try (javax.net.ssl.SSLSocket client = (javax.net.ssl.SSLSocket) server.accept()) {
                    System.out.println(Protocol.pairingCheck(client));
                    client.getOutputStream().write("1234abcd1234abcd1234abcd1234abcd".getBytes("US-ASCII"));
                }
            }
            return;
        }
        try (ServerSocket server = new ServerSocket(0, 5, InetAddress.getByName("127.0.0.1"))) {
            server.setSoTimeout(12000);
            String key = new BufferedReader(new InputStreamReader(System.in)).readLine();
            System.out.println(server.getLocalPort());
            for (int i = 0; i < 9; i++) {
                try (Socket client = server.accept()) {
                    Protocol.receive(client, key, (kind, level, apk) -> {
                        if (kind == 3 && !java.util.Arrays.equals(apk, new byte[]{1,2,3})) return false;
                        if (kind == 4 && !"\u6bd5\u8bbe / SLD".equals(new String(apk, "UTF-8"))) return false;
                        System.out.println(kind + ":" + level);
                        return kind != 2 || level != 3;
                    });
                }
            }
        }
    }
}
