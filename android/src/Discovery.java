package app.sld.local;

import java.io.IOException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.function.BooleanSupplier;
import java.util.function.Supplier;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/** Optional discovery. UDP can suggest an address, never authorize a new phone. */
final class Discovery {
    static final int PORT = Protocol.PORT + 2;

    static byte[] reply(byte[] request, InetAddress address, String key, boolean pairing) throws Exception {
        if (request.length != 21 && request.length != 53) return null;
        String header = new String(request, 0, 5, StandardCharsets.US_ASCII);
        boolean open = header.equals("SLD6Q") && request.length == 21;
        if (open && !pairing) return null;
        Mac mac = null;
        if (!open) {
            if (!header.equals("SLD6F") || request.length != 53) return null;
            mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(Protocol.keyBytes(key), "HmacSHA256"));
            byte[] expected = mac.doFinal(Arrays.copyOf(request, 21));
            if (!MessageDigest.isEqual(expected, Arrays.copyOfRange(request, 21, 53))) return null;
        }
        byte[] result = Arrays.copyOf(request, open ? 25 : 57);
        result[4] = (byte)(open ? 'P' : 'R');
        System.arraycopy(address.getAddress(), 0, result, 21, 4);
        if (!open) System.arraycopy(mac.doFinal(Arrays.copyOf(result, 25)), 0, result, 25, 32);
        return result;
    }

    static boolean sameSubnet(InetAddress a, InetAddress b, int prefix) {
        byte[] left = a.getAddress(), right = b.getAddress();
        if (left.length != 4 || right.length != 4 || prefix < 1 || prefix > 32) return false;
        for (int bit = 0; bit < prefix; bit++)
            if (((left[bit/8] ^ right[bit/8]) & (0x80 >> (bit % 8))) != 0) return false;
        return true;
    }

    static void serve(DatagramSocket socket, InetAddress address, int prefix,
                      Supplier<String> key, BooleanSupplier pairing) throws IOException {
        byte[] buf = new byte[64];
        while (!socket.isClosed()) {
            DatagramPacket request = new DatagramPacket(buf, buf.length);
            socket.receive(request);
            InetAddress peer = request.getAddress();
            if (!peer.isSiteLocalAddress() || !sameSubnet(peer, address, prefix)) continue;
            try {
                byte[] data = reply(Arrays.copyOf(buf, request.getLength()), address,
                        key.get(), pairing.getAsBoolean());
                if (data != null)
                    socket.send(new DatagramPacket(data, data.length, peer, request.getPort()));
            } catch (Exception ignored) {
                // A bad packet must not affect notification delivery or the next query.
            }
        }
    }
}
