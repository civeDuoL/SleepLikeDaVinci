package app.sld.local;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.SharedPreferences;
import android.view.View;
import android.widget.ImageButton;
import android.widget.PopupMenu;
import android.widget.Toast;

final class UpdateUi {
    private final Activity activity;
    private final SharedPreferences prefs;
    private final ImageButton button;
    private final long current;
    private Release online;
    private boolean loading;

    UpdateUi(Activity context, SharedPreferences state, ImageButton icon) {
        activity = context;
        prefs = state;
        button = icon;
        current = Upgrade.installedCode(context);
        try {
            Release cached = Release.parse(prefs.getString("release", ""));
            if (cached.code > current) online = cached;
        } catch (Exception ignored) {}
        button.setOnClickListener(v -> offer());
        refresh();
    }

    private boolean remote() {
        return online != null && online.code > Math.max(current, prefs.getLong("upgradeCode", 0));
    }

    void refresh() {
        boolean available = remote() || prefs.getLong("upgradeCode", 0) > current;
        button.setVisibility(available ? View.VISIBLE : View.GONE);
        button.setEnabled(!loading);
    }

    void automatic() {
        long elapsed = System.currentTimeMillis() - prefs.getLong("releaseChecked", 0);
        if (prefs.getBoolean("autoCheck", true) && (elapsed >= 86400000L || elapsed < 0)) check(false);
    }

    void menu(PopupMenu menu) {
        menu.getMenu().add("检查更新").setOnMenuItemClickListener(item -> {
            check(true);
            return true;
        });
        menu.getMenu().add("每天检查新版").setCheckable(true)
                .setChecked(prefs.getBoolean("autoCheck", true))
                .setOnMenuItemClickListener(item -> {
                    boolean enabled = !item.isChecked();
                    prefs.edit().putBoolean("autoCheck", enabled).apply();
                    notice(enabled ? "打开应用时每天检查一次公开版本号" : "已关闭自动检查，可手动检查或由电脑发送");
                    if (enabled) automatic();
                    return true;
                });
    }

    private void notice(String text) {
        Toast.makeText(activity, text, Toast.LENGTH_LONG).show();
    }

    private void check(boolean manual) {
        if (loading) {
            if (manual) notice("正在检查或下载更新");
            return;
        }
        loading = true;
        if (manual) notice("正在检查更新…");
        long now = System.currentTimeMillis();
        // Avoid retrying on every resume if a download site is unreachable.
        prefs.edit().putLong("releaseChecked", now).apply();
        new Thread(() -> {
            Release latest = null;
            try { latest = Release.latest(); }
            catch (Exception ignored) {}
            final Release result = latest;
            activity.runOnUiThread(() -> {
                loading = false;
                if (activity.isFinishing() || activity.isDestroyed()) return;
                if (result != null) {
                    online = result.code > current ? result : null;
                    prefs.edit().putString("release", result.metadata()).apply();
                }
                refresh();
                if (manual && activity.hasWindowFocus()) {
                    if (button.getVisibility() == View.VISIBLE) offer();
                    else notice(result == null ? "无法连接下载站，可重试或由电脑发送更新" : "已是最新版本");
                }
            });
        }, "sld-check").start();
    }

    private void offer() {
        if (loading) return;
        if (!remote()) {
            String name = prefs.getString("upgradeName", "");
            if (!name.isEmpty()) confirm(name);
            return;
        }
        Release release = online;
        new AlertDialog.Builder(activity).setTitle("更新到 "+release.version)
                .setMessage("从 SLD 官网下载 "+((release.size+1023)/1024)+" KB，验证签名后由系统确认安装。")
                .setPositiveButton("下载更新", (d,w) -> download(release))
                .setNegativeButton("稍后", null).show();
    }

    private void confirm(String name) {
        new AlertDialog.Builder(activity).setTitle("安装 "+name)
                .setMessage("已通过应用签名验证。更新完成后请重新打开 SLD。")
                .setPositiveButton("安装更新", (d,w) -> {
                    if (name.equals(prefs.getString("upgradeName", ""))) Upgrade.start(activity);
                    else notice("更新包已更换，请重新确认版本");
                }).setNegativeButton("稍后", null).show();
    }

    private void download(Release release) {
        loading = true;
        notice("正在下载并验证更新…");
        new Thread(() -> {
            boolean accepted = false;
            try {
                accepted = Upgrade.stage(activity.getApplicationContext(), release.download(), release);
            } catch (Exception ignored) {}
            final boolean ok = accepted;
            activity.runOnUiThread(() -> {
                loading = false;
                if (activity.isDestroyed() || activity.isFinishing()) return;
                refresh();
                if (!ok) notice("下载或验证失败，请重试或由电脑发送更新");
                else if (activity.hasWindowFocus()) confirm(release.version);
            });
        }, "sld-download").start();
    }
}
