package app.sld.local;

import android.app.*;
import android.content.Context;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.widget.Button;
import android.widget.Toast;
import java.net.*;
import java.io.IOException;
import java.security.*;
import java.security.cert.X509Certificate;
import android.view.WindowManager;
import java.util.concurrent.*;
import javax.net.ssl.*;

final class QuickPair {
    private final Activity activity;
    private final Button button;
    private volatile boolean cancelled;
    private volatile ServerSocket listener;
    private volatile SSLSocket socket;
    private AlertDialog dialog;
    private final CountDownLatch decision = new CountDownLatch(1);
    private volatile boolean approved;
    private byte[] certificate;
    private String stage = "准备配对";

    QuickPair(Activity activity, Button button) {
        this.activity = activity;
        this.button = button;
    }

    private SSLContext context() throws Exception {
        // Key authorizations are immutable. Upgrades need a new TLS-only key.
        String alias = "sld-local-pairing-tls-v2";
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        if (!store.containsAlias(alias)) {
            KeyPairGenerator gen = KeyPairGenerator.getInstance("EC", "AndroidKeyStore");
            gen.initialize(new KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_SIGN | KeyProperties.PURPOSE_VERIFY)
                    .setAlgorithmParameterSpec(new java.security.spec.ECGenParameterSpec("secp256r1"))
                    // Conscrypt may sign an already hashed handshake transcript.
                    .setDigests(KeyProperties.DIGEST_NONE, KeyProperties.DIGEST_SHA256,
                            KeyProperties.DIGEST_SHA384, KeyProperties.DIGEST_SHA512)
                    .build());
            gen.generateKeyPair();
        }
        // Use the non-exportable AndroidKeyStore key directly. Some vendor key managers
        // cannot enumerate hardware-backed keys or return a local certificate after TLS.
        PrivateKey key = (PrivateKey)store.getKey(alias, null);
        X509Certificate cert = (X509Certificate)store.getCertificate(alias);
        if (key == null || cert == null) throw new KeyStoreException("Missing pairing key");
        certificate = cert.getEncoded();
        X509ExtendedKeyManager keys = new X509ExtendedKeyManager() {
            private boolean supports(String type) { return "EC".equals(type) || "ECDSA".equals(type); }
            public String[] getClientAliases(String t, Principal[] p) { return null; }
            public String chooseClientAlias(String[] t, Principal[] p, Socket s) { return null; }
            public String[] getServerAliases(String t, Principal[] p) { return supports(t) ? new String[]{alias} : null; }
            public String chooseServerAlias(String t, Principal[] p, Socket s) { return supports(t) ? alias : null; }
            public String chooseEngineServerAlias(String t, Principal[] p, SSLEngine e) { return supports(t) ? alias : null; }
            public X509Certificate[] getCertificateChain(String a) { return alias.equals(a) ? new X509Certificate[]{cert} : null; }
            public PrivateKey getPrivateKey(String a) { return alias.equals(a) ? key : null; }
        };
        SSLContext ctx = SSLContext.getInstance("TLS");
        ctx.init(new KeyManager[]{keys}, null, null);
        return ctx;
    }

    void begin() {
        button.setText("准备中…");
        button.setEnabled(false);
        activity.getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        new Thread(() -> {
            String result;
            try {
                result = exchange() ? "已确认，请查看电脑端配对结果" : "已取消配对";
            } catch (SocketTimeoutException e) {
                result = stage + "超时，请在电脑点「发起快速配对」，检查同一 Wi-Fi 和地址";
            } catch (BindException e) {
                result = "配对端口被占用，请关闭接收再开启";
            } catch (Exception e) {
                result = stage + "失败（" + e.getClass().getSimpleName() + "），可在右上角复制备用长码";
            }
            String message = result;
            activity.runOnUiThread(() -> {
                if (!cancelled) {
                    reset();
                    Toast.makeText(activity, message, Toast.LENGTH_LONG).show();
                }
            });
        }, "sld-pair").start();
    }

    private boolean exchange() throws Exception {
        InetAddress ip = ReceiverService.wifi(activity);
        if (ip == null) throw new SocketException("No Wi-Fi");
        stage = "初始化安全连接";
        try (ServerSocket server = context().getServerSocketFactory().createServerSocket()) {
            listener = server;
            if (cancelled) return false;
            stage = "打开配对端口";
            server.setReuseAddress(true);
            server.bind(new InetSocketAddress(ip, Protocol.PORT+1), 1);
            server.setSoTimeout(90000);
            stage = "等待电脑连接";
            activity.runOnUiThread(() -> {
                if (!cancelled) button.setText("请在电脑发起快速配对 · 90 秒");
            });
            try (SSLSocket client = (SSLSocket)server.accept()) {
                socket = client;
                if (cancelled || !client.getInetAddress().isSiteLocalAddress()) return false;
                stage = "手机与电脑握手";
                String check = Protocol.pairingCheck(client, certificate);
                activity.runOnUiThread(() -> confirm(check));
                stage = "等待手机确认";
                if (!decision.await(60, TimeUnit.SECONDS)) throw new SocketTimeoutException();
                if (!approved || cancelled) return false;
                stage = "保存配对";
                String key = activity.getSharedPreferences("sld", Context.MODE_PRIVATE).getString("key", "");
                client.getOutputStream().write(key.getBytes("US-ASCII"));
                client.getOutputStream().flush();
                return true;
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

    private void reset() {
        activity.getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        if (dialog != null) dialog.dismiss();
        button.setText("快速配对");
        button.setEnabled(true);
    }

    void cancel() {
        cancelled = true;
        decision.countDown();
        reset();
        new Thread(() -> {
            try { if (listener != null) listener.close(); } catch (IOException ignored) {}
            try { if (socket != null) socket.close(); } catch (IOException ignored) {}
        }).start();
    }
}
