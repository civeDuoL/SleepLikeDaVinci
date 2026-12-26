package app.sld.local;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.InetAddress;

// Host-only receiver for the Python integration test. No Android APIs needed.
public final class Loopback {
    public static void main(String[] args) throws Exception {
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
