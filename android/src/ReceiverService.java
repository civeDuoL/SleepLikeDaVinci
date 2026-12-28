package app.sld.local;

import android.app.*;
import android.content.*;
import android.media.*;
import android.net.*;
import android.os.*;
import java.net.*;
import java.text.DateFormat;
import java.util.Date;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;

public final class ReceiverService extends Service {
    static final String MUTE = "app.sld.local.MUTE";
    static final String STOP = "app.sld.local.STOP";
    static final String[] LABELS = {"", "", "静默", "普通", "高", "紧急"};
    static volatile String listening = "";
    static volatile String error = "";
    static final Reception.Peer PEER = new Reception.Peer();
    static final PowerLink POWER = new PowerLink();
    private static volatile String pairStatus = "";
    private static volatile long pairUntil;

    static void pairingNote(String text) {
        pairUntil = SystemClock.elapsedRealtime()+6500;
        pairStatus = text;
    }

    static String pairingNote() {
        return SystemClock.elapsedRealtime() < pairUntil ? pairStatus : "";
    }
    static volatile boolean enabled;
    static volatile boolean ringing;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Runnable silence = this::mute;
    private volatile boolean closed;
    private volatile ServerSocket server;
    private volatile DatagramSocket discovery;
    private Thread worker;
    private MediaPlayer player;
    private NotificationManager notifications;
    private SharedPreferences prefs;

    private static final class Link {
        final Network wifi;
        final InetAddress address;
        final int prefix;
        Link(Network network, LinkAddress link) {
            wifi = network;
            address = link.getAddress();
            prefix = link.getPrefixLength();
        }
    }

    static InetAddress wifi(Context context) {
        Link link = wifiLink(context);
        return link == null ? null : link.address;
    }

    private static Link wifiLink(Context context) {
        ConnectivityManager cm = context.getSystemService(ConnectivityManager.class);
        for (Network network : cm.getAllNetworks()) {
            NetworkCapabilities caps = cm.getNetworkCapabilities(network);
            LinkProperties links = cm.getLinkProperties(network);
            if (caps == null || links == null || !caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
                    || caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) continue;
            for (LinkAddress link : links.getLinkAddresses()) {
                InetAddress ip = link.getAddress();
                if (ip instanceof Inet4Address && ip.isSiteLocalAddress()) return new Link(network, link);
            }
        }
        return null;
    }

    @Override public IBinder onBind(Intent i) { return null; }

    private PendingIntent action(String name) {
        return PendingIntent.getService(this, 0,
                new Intent(this, ReceiverService.class).setAction(name), PendingIntent.FLAG_IMMUTABLE);
    }

    private Notification.Builder notice(String channel, String title, String body) {
        return new Notification.Builder(this, channel).setSmallIcon(R.drawable.status)
            .setContentTitle(title).setContentText(body).setColor(0xff3952bd)
            .setContentIntent(PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class)
                    .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE));
    }

    @Override public void onCreate() {
        notifications = getSystemService(NotificationManager.class);
        prefs = getSharedPreferences("sld", MODE_PRIVATE);
        notifications.createNotificationChannel(new NotificationChannel("listener", "局域网接收状态", 2));
        for (int level = 2; level <= 5; level++) {
            NotificationChannel channel = new NotificationChannel(channelId(level), LABELS[level],
                    level == 2 ? NotificationManager.IMPORTANCE_LOW : NotificationManager.IMPORTANCE_HIGH);
            if (level == 2 || level == 5) channel.setSound(null, null);
            channel.enableVibration(level >= 4);
            notifications.createNotificationChannel(channel);
        }
    }

    @Override public int onStartCommand(Intent intent, int flags, int id) {
        String cmd = intent == null ? null : intent.getAction();
        if (STOP.equals(cmd)) {
            prefs.edit().putBoolean("receive", false).apply();
            PEER.clear();
            POWER.reset();
            mute();
            stopSelf();
            return START_NOT_STICKY;
        }
        if (MUTE.equals(cmd)) {
            mute();
            if (!enabled) stopSelf();
            return enabled ? START_STICKY : START_NOT_STICKY;
        }
        if (intent == null && !prefs.getBoolean("receive", false)) {
            stopSelf();
            return START_NOT_STICKY;
        }
        startForeground(1, notice("listener", "SLD 正在接收", "仅接收已配对电脑的局域网提醒")
                .setOngoing(true).addAction(0, "关闭接收", action(STOP)).build());
        prefs.edit().putBoolean("receive", true).apply();
        if (worker == null) {
            enabled = true;
            error = pairStatus = "";
            worker = new Thread(this::listen, "sld-wifi");
            worker.start();
        }
        return START_STICKY;
    }

    private void startDiscovery(Link link) {
        // Broadcast support varies by Wi-Fi network. A failure here never disables TCP.
        try {
            DatagramSocket udp = new DatagramSocket(null);
            discovery = udp;
            if (closed) { udp.close(); return; }
            udp.setReuseAddress(true);
            udp.bind(new InetSocketAddress(Discovery.PORT));
            link.wifi.bindSocket(udp);
            String ip = link.address.getHostAddress();
            new Thread(() -> {
                try (DatagramSocket socket = udp) {
                    Discovery.serve(socket, link.address, link.prefix, () -> prefs.getString("key", ""),
                            () -> !closed && ip.equals(listening) && QuickPair.available(ip));
                } catch (java.io.IOException ignored) {}
            }, "sld-discovery").start();
        } catch (Exception ignored) {
            if (discovery != null) discovery.close();
        }
    }

    private void listen() {
        while (!closed) {
            try {
                Link link = wifiLink(this);
                if (link == null) {
                    error = "正在等待 Wi-Fi，连接后自动恢复";
                } else {
                    try (ServerSocket listener = new ServerSocket()) {
                        server = listener;
                        if (closed) return;
                        listener.setReuseAddress(true);
                        listener.bind(new InetSocketAddress(link.address, Protocol.PORT), 8);
                        listener.setSoTimeout(3000);
                        error = "";
                        listening = link.address.getHostAddress();
                        startDiscovery(link);
                        long check = SystemClock.elapsedRealtime() + 3000;
                        while (!closed) {
                            if (SystemClock.elapsedRealtime() >= check) {
                                Link current = wifiLink(this);
                                if (current == null || !link.address.equals(current.address)
                                        || !link.wifi.equals(current.wifi) || link.prefix != current.prefix) break;
                                check = SystemClock.elapsedRealtime() + 3000;
                            }
                            try {
                                receive(listener.accept());
                            } catch (SocketTimeoutException ignored) {
                                // Recheck the network even when no client connects.
                            }
                        }
                    }
                }
            } catch (Exception e) {
                if (!closed) error = "无法监听，请检查 Wi-Fi。正在自动重试";
            } finally {
                if (discovery != null) discovery.close();
                if (!closed) {
                    listening = "";
                    PEER.clear();
                    POWER.reset();
                }
            }
            if (closed) return;
            try { Thread.sleep(1000); }
            catch (InterruptedException e) { return; }
        }
    }

    private void receive(Socket incoming) {
        try (Socket client = incoming) {
            if (closed || !client.getInetAddress().isSiteLocalAddress()) return;
            String key = prefs.getString("key", "");
            Protocol.receive(client, key, (kind, level, data) -> {
                if (kind == 6) {
                    if (closed || !enabled || !key.equals(prefs.getString("key", ""))) return false;
                    PEER.record(client.getLocalAddress().getHostAddress(),
                            client.getInetAddress().getHostAddress(), SystemClock.elapsedRealtime());
                    return notifications.areNotificationsEnabled();
                }
                if (kind == 3) return !closed && key.equals(prefs.getString("key", ""))
                        && Upgrade.stage(this, data);
                String project = kind == 4 ? new String(data, java.nio.charset.StandardCharsets.UTF_8) : "";
                FutureTask<Boolean> task = new FutureTask<>(() -> !closed &&
                        key.equals(prefs.getString("key", "")) && deliver(kind, level, project));
                main.post(task);
                try { return task.get(3, TimeUnit.SECONDS); }
                finally { task.cancel(false); }
            }, body -> !closed && enabled && key.equals(prefs.getString("key", ""))
                    ? POWER.poll(body, SystemClock.elapsedRealtime()) : PowerLink.CANCEL);
        } catch (Exception ignored) {
            // Invalid or incomplete clients do not produce notifications.
        }
    }

    private String channelId(int level) {
        return level == 3 ? "normal-popup" : "level" + level;
    }

    private boolean deliver(int kind, int level, String project) {
        pairStatus = "";
        String time = DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.MEDIUM).format(new Date());
        if (kind == 0) {
            pairingNote("配对成功，电脑已验证");
            return true;
        }
        String channel = channelId(level);
        if (!notifications.areNotificationsEnabled() ||
                notifications.getNotificationChannel(channel).getImportance() == 0) return false;
        String title = kind == 1 ? "SLD 测试通知" : (project.isEmpty() ? "Codex" : project) + " · 本轮任务已完成";
        String detail = kind == 1 ? "电脑与手机连接正常" : "请在 Codex 中查看结果";
        Notification.Builder notice = notice(channel, title, detail).setAutoCancel(true)
                .setCategory(Notification.CATEGORY_EVENT)
                .setStyle(new Notification.BigTextStyle().bigText(title + "\n" + detail));
        if (level == 5) {
            mute();
            notice.addAction(0, "停止响铃", action(MUTE)).setDeleteIntent(action(MUTE));
        }
        notifications.notify(project, 10+level, notice.build());
        boolean ok = level != 5 || ring();
        SharedPreferences.Editor edit = prefs.edit();
        if (kind == 2 || kind == 4) {
            String old = prefs.getString("history",RecentHistory.migrate(prefs.getString("last","")));
            edit.putString("history",RecentHistory.append(old, project.trim().isEmpty() ? "Codex" : project,
                    time + " · " + LABELS[level] + (ok ? "" : " · 无法播放铃声"))).remove("last");
        }
        if (level != 2) edit.putString("popupTitle", title).putString("popupBody", detail)
                .putLong("popupSeq", prefs.getLong("popupSeq", 0)+1);
        edit.apply();
        return ok;
    }

    private boolean ring() {
        try {
            player = new MediaPlayer();
            player.setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build());
            Uri sound = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM);
            player.setDataSource(this, sound);
            player.setLooping(true);
            player.setOnErrorListener((p, what, extra) -> { mute(); return true; });
            player.prepare();
            player.start();
            ringing = true;
            main.postDelayed(silence, 30000);
            return true;
        } catch (Exception e) {
            mute();
            return false;
        }
    }

    private void mute() {
        main.removeCallbacks(silence);
        if (player != null) player.release();
        player = null;
        ringing = false;
    }

    @Override public void onDestroy() {
        closed = true;
        PEER.clear();
        POWER.reset();
        enabled = false;
        if (worker != null) worker.interrupt();
        if (discovery != null) discovery.close();
        try { if (server != null) server.close(); } catch (Exception ignored) {}
        listening = error = pairStatus = "";
        mute();
        stopForeground(STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }
}
