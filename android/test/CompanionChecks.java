package app.sld.local;

import java.io.IOException;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;

/** JVM checks for the actual Android parser, mobile confirmation state and wire format. */
public final class CompanionChecks {
    private static void require(boolean test) {
        if (!test) throw new AssertionError();
    }

    private static void updates() throws Exception {
        String hash = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
        String metadata = "1.22.3 123 3 "+hash;
        Release good = Release.parse(metadata+"\n");
        require(good.code == 123 && good.metadata().equals(metadata));
        good.verify("abc".getBytes(StandardCharsets.US_ASCII));
        for (String input : new String[]{metadata+" x", metadata.replace("1.22.3","../app"),
                metadata.replace(" 3 ", " 8388609 "), metadata.replace(" 3 ", " 0 "),
                metadata.replace(" 123 ", " -4 "), "", metadata.substring(0,52)}) {
            try { Release.parse(input); throw new AssertionError(input); }
            catch (IOException expected) {}
        }
        for (byte[] input : new byte[][]{{1}, {1,2,3}}) {
            try { good.verify(input); throw new AssertionError(); }
            catch (IOException expected) {}
        }
    }

    private static void prompts() {
        PowerLink link = new PowerLink();
        byte[] offer = new byte[35], second = new byte[35], countdown = new byte[35], end = new byte[35];
        second[0] = 5;
        countdown[32] = PowerLink.COUNTDOWN;
        countdown[33] = 60;
        end[32] = PowerLink.CLOSED;
        end[34] = 3;
        require(link.poll(offer, 10) == PowerLink.IDLE);
        link.cancel(link.view(15).id,20);
        require(!link.request(link.view(25).id,30));
        require(link.poll(offer, 35) == PowerLink.CANCEL);
        link.reset();
        require(link.poll(countdown, 50) == PowerLink.CANCEL);
        require(link.poll(offer, 100) == PowerLink.IDLE);
        String id = link.view(120).id;
        require(!link.request("bad", 150));
        require(link.request(id, 180));
        require(!link.request(id, 190));
        require(link.poll(second, 200) == PowerLink.CANCEL);
        require(link.poll(offer, 210) == PowerLink.REQUEST);
        require(link.poll(countdown, 220) == PowerLink.REQUEST);
        require(link.view(230).pending && link.view(230).label.contains("60"));
        link.cancel(id, 250);
        require(link.poll(countdown, 260) == PowerLink.CANCEL);
        require(link.poll(end, 280) == PowerLink.IDLE);
        require(!link.view(300).message.isEmpty() && link.view(300).label.isEmpty());
        require(link.view(9200).message.isEmpty());
        require(link.poll(second, 9300) == PowerLink.IDLE);
        require(!link.request(id, 9500));
        require(link.request(link.view(9600).id, 9700));
        require(link.view(20000).label.isEmpty());
        require(link.poll(second, 20001) == PowerLink.IDLE);
        require(link.request(link.view(20002).id, 20003));
        link.reset();
        require(!link.view(20004).pending);
        require(link.poll(offer, 30000) == PowerLink.IDLE);
        require(link.request(link.view(30001).id, 30002));
        for (int i=1; i<=75; ++i)
            require(link.poll(countdown, 30002+1000*i) == PowerLink.REQUEST);
        require(link.poll(countdown, 106000) == PowerLink.CANCEL);
    }

    private static void protocol() throws Exception {
        String key = "1234abcd1234abcd1234abcd1234abcd";
        PowerLink link = new PowerLink();
        try (ServerSocket server = new ServerSocket(0, 6, InetAddress.getByName("127.0.0.1"))) {
            server.setSoTimeout(10000);
            System.out.println(server.getLocalPort());
            for (int i=0; i<6; i++) {
                final int index = i;
                try (Socket sock = server.accept()) {
                    Protocol.receive(sock, key, (kind, level, data) -> {
                        throw new AssertionError("Poll must not deliver a notification");
                    }, body -> {
                        if (index == 0) throw new AssertionError("Unauthenticated poll accepted");
                        return link.poll(body, 3000+index*1000);
                    });
                }
                if (i == 1) require(link.request(link.view(4100).id, 4200));
                if (i == 3) link.cancel(link.view(6100).id, 6200);
            }
            for (boolean allowed : new boolean[]{true,false,true}) {
                try (Socket sock = server.accept()) {
                    Protocol.receive(sock, key, (kind, level, data) -> {
                        require(kind == 6 && level == 2 && data == null);
                        return allowed;
                    });
                }
            }
        }
        require(!link.view(8100).pending);
        System.out.println("verified");
    }

    public static void main(String[] args) throws Exception {
        require(Reception.resume(false,false,true,true));
        require(!Reception.resume(false,false,false,true));
        require(!Reception.resume(true,false,true,true));
        require(!Reception.resume(true,true,true,false));
        require(Reception.resume(true,true,false,true));
        require(Reception.state(false,true,true)==Reception.OFF);
        require(Reception.state(true,false,true)==Reception.WAITING);
        require(Reception.state(true,true,true)==Reception.READY);
        require(Reception.state(true,true,false)==Reception.BLOCKED);
        require(Reception.READY.background != Reception.OFF.background);
        String history = RecentHistory.migrate("旧记录");
        require(RecentHistory.migrate("07:12 SLD 测试通知").isEmpty());
        history = RecentHistory.append(history,"一\n二\t三","10:00 · 普通");
        require(history.equals("旧记录\t旧版提醒\n一 二 三\t10:00 · 普通"));
        for (int i=0;i<35;i++) history = RecentHistory.append(history,"Task "+i,"Silent");
        require(history.split("\n").length==30 && history.startsWith("Task 5\t")
                && history.endsWith("Task 34\tSilent"));
        Reception.Peer peer = new Reception.Peer();
        require(peer.current("a",0).isEmpty());
        InetAddress local = InetAddress.getByName("192.168.0.2"), desktop = InetAddress.getByName("192.168.1.4");
        require(local.equals(Reception.parseIPv4(" 192.168.0.2 ")));
        for (String invalid : new String[]{"", "localhost", "1.2.3.", "1.2.3.256", "1.2.03.4", "::1"})
            require(Reception.parseIPv4(invalid)==null);
        String ip = local.getHostAddress();
        peer.record(local,desktop,24,5);
        require(peer.current(ip,5000).equals("192.168.1.4"));
        require(peer.subnet(ip,5000).equals("跨网段"));
        require(peer.current("b",6000).isEmpty());
        require(peer.current(ip,15006).isEmpty());
        require(peer.subnet(ip,15006).equals("网段待验证"));
        peer.record(local,desktop,23,16000);
        require(peer.subnet(ip,16001).equals("同网段"));
        peer.record(local,desktop,0,16002);
        require(peer.subnet(ip,16003).equals("网段未知"));
        peer.clear();
        require(peer.current(ip,16004).isEmpty());
        updates();
        prompts();
        if (args.length > 0 && args[0].equals("public")) {
            Release info = Release.latest();
            byte[] data = info.download();
            require(data[0]=='P' && data[1]=='K');
            System.out.println(info.metadata());
        } else protocol();
    }
}
