package app.sld.local;

import android.app.*;
import android.content.Context;
import android.widget.Button;
import android.widget.Toast;
import java.net.*;
import java.io.IOException;
import android.view.WindowManager;
import java.util.concurrent.*;
import javax.net.ssl.*;

final class QuickPair {
    private final Activity activity;
    private final Button button;
    private volatile boolean cancelled;
    private volatile ServerSocket listener;
    private volatile Socket socket;
    private static volatile QuickPair ready;
    private volatile String host;
    private volatile long deadline;
    private boolean active;
    boolean isActive() { return active; }
    boolean matches(String ip) { return host == null || host.equals(ip); }
    static boolean available(String ip) {
        QuickPair pair = ready;
        return pair != null && !pair.cancelled && ip.equals(pair.host);
    }
    private AlertDialog dialog;
    private final CountDownLatch decision = new CountDownLatch(1);
    private volatile boolean approved;
    private String stage = "准备配对";

    QuickPair(Activity activity, Button button) {
        this.activity = activity;
        this.button = button;
    }

    void begin() {
        active = true;
        button.setText("准备中…");
        button.setEnabled(false);
        activity.getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        new Thread(() -> {
            ReceiverService.pairingNote("");
            String result;
            try {
                result = exchange() ? "已确认，请查看电脑端配对结果" : "已取消配对";
            } catch (SocketTimeoutException e) {
                result = stage.equals("等待手机确认") ? "未在 60 秒内确认，请重新配对"
                        : stage + "超时，请核对手机当前 IP，重新在两端发起配对";
            } catch (BindException e) {
                result = "配对端口被占用，请关闭接收再开启";
            } catch (java.security.cert.CertificateExpiredException | java.security.cert.CertificateNotYetValidException e) {
                result = "证书时间无效，请校准手机和电脑的系统时间";
            } catch (Exception e) {
                result = stage + "失败（" + e.getClass().getSimpleName() + "），可在右上角复制备用长码";
            }
            if (ready == this) ready = null;
            String message = result;
            activity.runOnUiThread(() -> {
                if (!cancelled) {
                    ReceiverService.pairingNote(message);
                    reset();
                    Toast.makeText(activity, message, Toast.LENGTH_LONG).show();
                }
            });
        }, "sld-pair").start();
    }

    private boolean exchange() throws Exception {
        InetAddress ip = ReceiverService.wifi(activity);
        if (ip == null || !ip.getHostAddress().equals(ReceiverService.listening))
            throw new SocketException("Wi-Fi unavailable");
        host = ip.getHostAddress();
        stage = "打开配对端口";
        try (ServerSocket server = new ServerSocket()) {
            listener = server;
            if (cancelled) return false;
            server.setReuseAddress(true);
            server.bind(new InetSocketAddress(ip, Protocol.PORT+1), 1);
            server.setSoTimeout(90000);
            stage = "等待电脑连接";
            deadline = android.os.SystemClock.elapsedRealtime() + 90000;
            ready = this;
            activity.runOnUiThread(this::refresh);
            try (Socket tcp = server.accept()) {
                if (ready == this) ready = null;
                socket = tcp;
                if (cancelled || !tcp.getInetAddress().isSiteLocalAddress()) return false;
                stage = "手机与电脑握手";
                activity.runOnUiThread(() -> {
                    if (!cancelled) button.setText("正在建立安全连接 · 点此取消");
                });
                try (SSLSocket client = Protocol.pairingClient(tcp)) {
                    byte[] certificate = client.getSession().getPeerCertificates()[0].getEncoded();
                    String check = Protocol.pairingCheck(client, certificate);
                    stage = "等待手机确认";
                    activity.runOnUiThread(() -> confirm(check));
                    if (!decision.await(60, TimeUnit.SECONDS)) throw new SocketTimeoutException();
                    if (!approved || cancelled || !host.equals(ReceiverService.listening)) return false;
                    stage = "传送配对信息";
                    String key = activity.getSharedPreferences("sld", Context.MODE_PRIVATE).getString("key", "");
                    client.getOutputStream().write(key.getBytes("US-ASCII"));
                    client.getOutputStream().flush();
                    return true;
                }
            }
        }
    }

    private void confirm(String check) {
        if (cancelled) return;
        dialog = new AlertDialog.Builder(activity).setTitle(check.substring(0,4)+"   "+check.substring(4))
                .setMessage("请核对电脑窗口中的校验码。只有两端完全一致且由你发起时才允许配对。")
                .setPositiveButton("一致，允许配对", (d,w) -> { approved = true; decision.countDown(); })
                .setNegativeButton("拒绝", (d,w) -> decision.countDown())
                .setOnCancelListener(d -> decision.countDown()).show();
    }

    void refresh() {
        if (ready != this || cancelled) return;
        long seconds = Math.max(0, (deadline - android.os.SystemClock.elapsedRealtime() + 999) / 1000);
        button.setText("等待电脑连接 · " + seconds + " 秒 · 点此取消");
        button.setEnabled(true);
    }

    private void reset() {
        active = false;
        activity.getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        if (dialog != null) dialog.dismiss();
        button.setText("快速配对");
        button.setEnabled(true);
    }

    void cancel() {
        if (!active) return;
        cancelled = true;
        if (ready == this) ready = null;
        decision.countDown();
        reset();
        new Thread(() -> {
            try { if (listener != null) listener.close(); } catch (IOException ignored) {}
            try { if (socket != null) socket.close(); } catch (IOException ignored) {}
        }).start();
    }
}
