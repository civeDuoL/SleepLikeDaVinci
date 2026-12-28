package app.sld.local;

/** View state shared by startup, permission changes and Wi-Fi transitions. */
enum Reception {
    OFF("接收已关闭", "开启后才能收到电脑提醒", "开启接收", 0xff752f37, 0xffffe1db),
    WAITING("等待 Wi-Fi", "连上局域网后自动接收", "关闭接收", 0xff805015, 0xffffefd0),
    BLOCKED("通知权限关闭", "在右上角菜单打开系统通知设置", "关闭接收", 0xff752f37, 0xffffe1db),
    READY("正在接收提醒", "", "关闭接收", 0xff095949, 0xffccf6e3);

    final String title, detail, action;
    final int background, accent;

    Reception(String title, String detail, String action, int background, int accent) {
        this.title = title;
        this.detail = detail;
        this.action = action;
        this.background = background;
        this.accent = accent;
    }

    static Reception state(boolean enabled, boolean connected, boolean permission) {
        if (!enabled) return OFF;
        if (!permission) return BLOCKED;
        return connected ? READY : WAITING;
    }

    /** Only authenticated desktop heartbeat probes refresh this volatile indicator. */
    static final class Peer {
        private String local = "", remote = "";
        private long seen;
        synchronized void record(String local, String remote, long now) {
            this.local = local;
            this.remote = remote;
            seen = now;
        }
        synchronized String current(String ip, long now) {
            return !ip.isEmpty() && local.equals(ip) && now >= seen && now-seen <= 15000 ? remote : "";
        }
        synchronized void clear() {
            local = remote = "";
        }
    }

    static boolean resume(boolean hasSetting, boolean saved, boolean previousUse, boolean permission) {
        return permission && (hasSetting ? saved : previousUse);
    }
}
