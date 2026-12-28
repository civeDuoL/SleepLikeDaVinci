package app.sld.local;

import android.app.*;
import android.content.*;
import android.content.pm.*;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;
import android.widget.Toast;
import java.io.*;
import java.nio.file.*;
import java.util.Arrays;

public final class Upgrade extends BroadcastReceiver {
    private static SharedPreferences state(Context c) {
        return c.getSharedPreferences("sld", Context.MODE_PRIVATE);
    }

    private static File pending(Context c) {
        return new File(c.getFilesDir(), "upgrade.apk");
    }

    private static long version(PackageInfo info) {
        return Build.VERSION.SDK_INT >= 28 ? info.getLongVersionCode() : info.versionCode;
    }

    private static Signature[] signatures(PackageInfo info) {
        return Build.VERSION.SDK_INT >= 28 ? info.signingInfo.getApkContentsSigners() : info.signatures;
    }

    private static PackageInfo verify(Context c, File apk) throws Exception {
        PackageManager pm = c.getPackageManager();
        int flags = Build.VERSION.SDK_INT >= 28 ? PackageManager.GET_SIGNING_CERTIFICATES : PackageManager.GET_SIGNATURES;
        PackageInfo current = pm.getPackageInfo(c.getPackageName(), flags);
        PackageInfo next = pm.getPackageArchiveInfo(apk.getAbsolutePath(), flags);
        if (next == null || !current.packageName.equals(next.packageName)
                || signatures(current) == null || signatures(current).length == 0
                || !Arrays.equals(signatures(current), signatures(next)))
            throw new SecurityException("包名或签名不匹配");
        return version(next) > version(current) ? next : null;
    }

    static boolean stage(Context c, byte[] bytes) {
        return stage(c, bytes, null);
    }

    static synchronized boolean stage(Context c, byte[] bytes, Release expected) {
        File tmp = new File(c.getFilesDir(), "incoming.apk");
        try {
            Files.write(tmp.toPath(), bytes);
            PackageInfo next = verify(c, tmp);
            if (expected != null && (next == null || version(next) != expected.code
                    || !expected.version.equals(next.versionName))) return false;
            if (next == null) {
                state(c).edit().putString("upgradeNote", "电脑端没有更新的版本").apply();
                return true;
            }
            if (version(next) < state(c).getLong("upgradeCode", 0)) return false;
            Files.move(tmp.toPath(), pending(c).toPath(), StandardCopyOption.REPLACE_EXISTING);
            state(c).edit().putLong("upgradeCode", version(next))
                    .putString("upgradeName", next.versionName).putString("upgradeNote", "已验证更新包").apply();
            return true;
        } catch (Exception e) {
            state(c).edit().putString("upgradeNote", "更新验证失败，已拒绝安装").apply();
            return false;
        } finally {
            tmp.delete();
        }
    }

    static long installedCode(Context c) {
        try {
            return version(c.getPackageManager().getPackageInfo(c.getPackageName(), 0));
        } catch (Exception e) { return Long.MAX_VALUE; }
    }

    static synchronized String current(Context c) {
        try {
            PackageInfo self = c.getPackageManager().getPackageInfo(c.getPackageName(), 0);
            if (state(c).getLong("upgradeCode", 0) <= version(self) || !pending(c).isFile()) {
                pending(c).delete();
                state(c).edit().remove("upgradeCode").remove("upgradeName").remove("upgradeNote").apply();
            }
            return self.versionName;
        } catch (Exception e) { return ""; }
    }

    static void start(Activity a) {
        if (!a.getPackageManager().canRequestPackageInstalls()) {
            Toast.makeText(a, "请允许 SLD 安装更新，返回后再次点击安装", Toast.LENGTH_LONG).show();
            try {
                a.startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:" + a.getPackageName())));
            } catch (ActivityNotFoundException e) {
                Toast.makeText(a, "请在系统设置中允许 SLD 安装更新", Toast.LENGTH_LONG).show();
            }
            return;
        }
        String shown = state(a).getString("upgradeName", "");
        new Thread(() -> install(a.getApplicationContext(), shown), "sld-update").start();
    }

    private static synchronized void install(Context c, String shown) {
        PackageInstaller pi = c.getPackageManager().getPackageInstaller();
        int id = -1;
        try {
            File apk = pending(c);
            PackageInfo info = verify(c, apk);
            if (info == null || !shown.equals(info.versionName)) throw new SecurityException();
            PackageInstaller.SessionParams params =
                    new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
            params.setAppPackageName(c.getPackageName());
            params.setSize(apk.length());
            if (Build.VERSION.SDK_INT >= 31)
                params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_REQUIRED);
            id = pi.createSession(params);
            try (PackageInstaller.Session session = pi.openSession(id)) {
                try (OutputStream stream = session.openWrite("base.apk", 0, apk.length())) {
                    Files.copy(apk.toPath(), stream);
                    session.fsync(stream);
                }
                PendingIntent result = PendingIntent.getBroadcast(c, id, new Intent(c, Upgrade.class),
                        PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : 0));
                session.commit(result.getIntentSender());
            }
        } catch (Exception ex) {
            if (id >= 0) try { pi.abandonSession(id); } catch (RuntimeException ignored) {}
            state(c).edit().putString("upgradeNote", "安装失败，请重试").apply();
            new android.os.Handler(android.os.Looper.getMainLooper()).post(() ->
                    Toast.makeText(c, "安装失败，请重试", Toast.LENGTH_LONG).show());
        }
    }

    @Override public void onReceive(Context context, Intent intent) {
        int status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
        if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
            Intent confirm = intent.getParcelableExtra(Intent.EXTRA_INTENT);
            if (confirm != null) context.startActivity(confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        } else if (status != PackageInstaller.STATUS_SUCCESS) {
            state(context).edit().putString("upgradeNote", "更新已取消或安装失败，可重试").apply();
            Toast.makeText(context, "更新已取消或安装失败，可重试", Toast.LENGTH_LONG).show();
        }
    }
}
