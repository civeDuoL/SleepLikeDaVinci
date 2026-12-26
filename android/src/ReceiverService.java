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
    static volatile boolean ringing;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Runnable silence = this::mute;
    private volatile boolean closed;
    private volatile ServerSocket server;
    private Thread worker;
    private MediaPlayer player;
    private NotificationManager notifications;
    private SharedPreferences prefs;

    static InetAddress wifi(Context context) {
        ConnectivityManager cm = context.getSystemService(ConnectivityManager.class);
        for (Network network : cm.getAllNetworks()) {
            NetworkCapabilities caps = cm.getNetworkCapabilities(network);
            LinkProperties links = cm.getLinkProperties(network);
            if (caps == null || links == null || !caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) continue;
            for (LinkAddress link : links.getLinkAddresses()) {
                InetAddress ip = link.getAddress();
                if (ip instanceof Inet4Address && ip.isSiteLocalAddress()) return ip;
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
        if (STOP.equals(cmd) || MUTE.equals(cmd)) {
            mute();
            if (STOP.equals(cmd) || server == null) stopSelf();
            return START_NOT_STICKY;
        }
        startForeground(1, notice("listener", "SLD 正在接收", "仅接收已配对电脑的局域网提醒")
                .setOngoing(true).addAction(0, "关闭接收", action(STOP)).build());
        if (worker == null) {
            error = "";
            worker = new Thread(this::listen, "sld-wifi");
            worker.start();
        }
        return START_NOT_STICKY;
    }

    private final Runnable checkNetwork = new Runnable() {
        @Override public void run() {
            InetAddress host = wifi(ReceiverService.this);
            if (host == null || !listening.equals(host.getHostAddress())) {
                error = "网络已变更，请重新开启接收";
                stopSelf();
            } else main.postDelayed(this, 5000);
        }
    };

    private void listen() {
        try {
            InetAddress host = wifi(this);
            if (host == null) throw new SocketException();
            try (ServerSocket listener = new ServerSocket(Protocol.PORT, 8, host)) {
                server = listener;
                main.post(() -> {
                    if (closed) return;
                    listening = host.getHostAddress();
                    main.postDelayed(checkNetwork, 5000);
                });
                while (!closed) {
                    Socket incoming = listener.accept();
                    try (Socket client = incoming) {
                        if (!client.getInetAddress().isSiteLocalAddress()) continue;
                        String key = prefs.getString("key", "");
                        Protocol.receive(client, key, (kind, level, data) -> {
                            if (kind == 3) return !closed && key.equals(prefs.getString("key", ""))
                                    && Upgrade.stage(this, data);
                            String project = kind == 4 ? new String(data, java.nio.charset.StandardCharsets.UTF_8) : "";
                            FutureTask<Boolean> task = new FutureTask<>(() -> !closed &&
                                    key.equals(prefs.getString("key", "")) && deliver(kind, level, project));
                            main.post(task);
                            try { return task.get(3, TimeUnit.SECONDS); }
                            finally { task.cancel(false); }
                        });
                    } catch (Exception ignored) {
                        // Invalid or incomplete clients do not produce notifications.
                    }
                }
            }
        } catch (Exception e) {
            main.post(() -> {
                if (closed) return;
                error = "无法监听，请检查 Wi-Fi 后重试";
                stopSelf();
            });
        }
    }

    private String channelId(int level) {
        return level == 3 ? "normal-popup" : "level" + level;
    }

    private boolean deliver(int kind, int level, String project) {
        String time = DateFormat.getTimeInstance().format(new Date());
        if (kind == 0) {
            prefs.edit().putString("last", time + "   已验证电脑").apply();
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
        SharedPreferences.Editor edit = prefs.edit().putString("last", time + "   " + title + " · " + LABELS[level]
                + (ok ? "" : " · 无法播放铃声"));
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
        main.removeCallbacks(checkNetwork);
        try { if (server != null) server.close(); } catch (Exception ignored) {}
        listening = "";
        mute();
        stopForeground(STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }
}
