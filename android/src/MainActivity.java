package app.sld.local;

import android.app.*;
import android.content.*;
import android.content.pm.PackageManager;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.*;
import android.provider.Settings;
import android.view.*;
import android.widget.*;
import java.util.Locale;

public final class MainActivity extends Activity {
    private static final int BG = 0xffeff3fa, INK = 0xff192849, SOFT = 0xff60728c,
            WHITE = 0xffffffff, BLUE = 0xff3457c8;
    private final Handler main = new Handler(Looper.getMainLooper());
    private SharedPreferences prefs;
    private TextView status, address, last, badge, latest, heading, subnet;
    private HistoryView history;
    private LinearLayout top;
    private Reception displayed;
    private Button toggle, quick, stop, power;
    private UpdateUi updates;
    private ImageButton install;
    private QuickPair pendingPair;
    private AlertDialog popup;
    private String version;
    private boolean compact;
    private long shownSeq, nextWifiCheck;
    private String idleIp = "";

    private int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }
    private GradientDrawable box(int color, int radius) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(color);
        shape.setCornerRadius(dp(radius));
        return shape;
    }
    private TextView text(LinearLayout parent, String value, int size, int color) {
        TextView v = new TextView(this);
        v.setText(value);
        v.setTextSize(android.util.TypedValue.COMPLEX_UNIT_DIP, size *
                Math.min(1.18f, getResources().getConfiguration().fontScale));
        v.setTextColor(color);
        v.setSingleLine(true);
        v.setEllipsize(android.text.TextUtils.TruncateAt.END);
        v.setGravity(Gravity.CENTER_VERTICAL);
        if (size >= 17) v.setTypeface(Typeface.DEFAULT_BOLD);
        parent.addView(v, new LinearLayout.LayoutParams(-1,-2));
        return v;
    }
    private Button button(LinearLayout parent, String title, int bg, int fg, View.OnClickListener click) {
        Button b = new Button(this);
        b.setText(title);
        b.setTextColor(fg);
        b.setTextSize(15);
        b.setAutoSizeTextTypeUniformWithConfiguration(11, 16, 1, android.util.TypedValue.COMPLEX_UNIT_DIP);
        b.setAllCaps(false);
        b.setSingleLine();
        b.setBackground(box(bg, 14));
        b.setOnClickListener(click);
        parent.addView(b, new LinearLayout.LayoutParams(-1,dp(compact ? 42 : 52)));
        return b;
    }
    private LinearLayout panel(LinearLayout parent, int color, boolean second, boolean wide) {
        LinearLayout v = new LinearLayout(this);
        v.setOrientation(LinearLayout.VERTICAL);
        v.setBackground(box(color, 24));
        int pad = dp(compact ? 12 : 22);
        v.setPadding(pad,pad,pad,pad);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(wide ? 0 : -1,wide ? -1 : 0,1);
        if (second) {
            if (wide) lp.leftMargin=dp(12);
            else lp.topMargin=dp(14);
        }
        parent.addView(v,lp);
        return v;
    }
    private void space(LinearLayout parent) {
        parent.addView(new Space(this),new LinearLayout.LayoutParams(0,0,1));
    }
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("sld", MODE_PRIVATE);
        if (!prefs.contains("key")) prefs.edit().putString("key", Protocol.newKey()).apply();
        version = Upgrade.current(this);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        int height = getResources().getConfiguration().screenHeightDp;
        int width = getResources().getConfiguration().screenWidthDp;
        boolean wide = width > height;
        compact = height < 640 || width < 350;
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setBackgroundColor(BG);
        page.setOnApplyWindowInsetsListener((view, insets) -> {
            int edge = dp(compact ? 10 : 18);
            view.setPadding(insets.getSystemWindowInsetLeft()+edge, insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight()+edge, insets.getSystemWindowInsetBottom()+edge);
            return insets;
        });
        LinearLayout head = new LinearLayout(this);
        head.setGravity(Gravity.CENTER_VERTICAL);
        page.addView(head,-1,dp(compact ? 54 : 76));
        TextView brand = text(head,"Sleep Like DaVinci",19,INK);
        brand.setLayoutParams(new LinearLayout.LayoutParams(0,-1,1));
        brand.setAutoSizeTextTypeUniformWithConfiguration(12,21,1,android.util.TypedValue.COMPLEX_UNIT_DIP);
        android.graphics.drawable.Drawable logo = getDrawable(R.drawable.moon);
        logo.setBounds(0,0,dp(32),dp(32));
        brand.setCompoundDrawablePadding(dp(8));
        brand.setCompoundDrawables(logo,null,null,null);
        install = new ImageButton(this);
        install.setImageResource(R.drawable.update);
        install.setContentDescription("有新版本，点击更新");
        install.setBackgroundColor(BG);
        install.setVisibility(View.GONE);
        updates = new UpdateUi(this, prefs, install);
        head.addView(install,dp(44),dp(48));
        TextView more = text(head,"⋮",24,INK);
        more.setGravity(Gravity.CENTER);
        more.setContentDescription("更多设置");
        more.setLayoutParams(new LinearLayout.LayoutParams(dp(42),dp(48)));
        more.setOnClickListener(this::menu);

        LinearLayout body = new LinearLayout(this);
        body.setOrientation(wide ? LinearLayout.HORIZONTAL : LinearLayout.VERTICAL);
        page.addView(body,new LinearLayout.LayoutParams(-1,0,1));
        top = panel(body,INK,false,wide);
        badge = text(top,"",compact ? 14 : 16,WHITE);
        badge.setTypeface(Typeface.DEFAULT_BOLD);
        badge.setAutoSizeTextTypeUniformWithConfiguration(11,16,1,android.util.TypedValue.COMPLEX_UNIT_DIP);
        badge.setLayoutParams(new LinearLayout.LayoutParams(-1,dp(23)));
        space(top);
        LinearLayout stateRow = new LinearLayout(this);
        stateRow.setGravity(Gravity.CENTER_VERTICAL);
        top.addView(stateRow,-1,dp(compact ? 34 : 42));
        status = text(stateRow,"",compact ? 22 : 27,WHITE);
        status.setAutoSizeTextTypeUniformWithConfiguration(14,compact ? 22 : 27,1,android.util.TypedValue.COMPLEX_UNIT_DIP);
        status.setLayoutParams(new LinearLayout.LayoutParams(0,-1,1));
        subnet = text(stateRow,"",13,WHITE);
        subnet.setTypeface(Typeface.DEFAULT_BOLD);
        subnet.setPadding(dp(8),dp(4),dp(8),dp(4));
        subnet.setLayoutParams(new LinearLayout.LayoutParams(-2,-2));
        subnet.setOnClickListener(v -> checkSubnet());
        address = text(top,"",20,0xffc1ddff);
        address.setTypeface(Typeface.create("sans-serif-medium",Typeface.BOLD));
        address.setAutoSizeTextTypeUniformWithConfiguration(13,compact ? 19 : 23,1,android.util.TypedValue.COMPLEX_UNIT_DIP);
        address.setLayoutParams(new LinearLayout.LayoutParams(-1,dp(compact ? 27 : 34)));
        space(top);
        toggle = button(top,"开启接收",0xffc1ddff,INK,v -> {
            if (ReceiverService.enabled) {
                prefs.edit().putBoolean("receive", false).apply();
                ReceiverService.PEER.clear();
                ReceiverService.POWER.reset();
                stopService(new Intent(this, ReceiverService.class));
            }
            else startListening();
        });
        LinearLayout lower = panel(body,WHITE,true,wide);
        LinearLayout title = new LinearLayout(this);
        lower.addView(title,-1,dp(32));
        heading = text(title,"最近提醒",14,SOFT);
        heading.setLayoutParams(new LinearLayout.LayoutParams(0,-1,1));
        heading.setOnClickListener(v -> {
            if (!heading.getText().toString().startsWith("最近提醒"))
                new AlertDialog.Builder(this).setMessage(heading.getText()).setPositiveButton("关闭",null).show();
        });
        latest = text(title,"回到最新",13,BLUE);
        latest.setLayoutParams(new LinearLayout.LayoutParams(-2,-1));
        latest.setOnClickListener(v -> history.latest());
        history = new HistoryView(this);
        lower.addView(history,new LinearLayout.LayoutParams(-1,0,1));
        last = text(lower,"",17,INK);
        last.setSingleLine(false);
        last.setMaxLines(3);
        last.setLayoutParams(new LinearLayout.LayoutParams(-1,0,1));
        last.setOnClickListener(v -> new AlertDialog.Builder(this).setTitle("最近提醒")
                .setMessage(last.getText()).setPositiveButton("关闭",null).show());
        LinearLayout actions = new LinearLayout(this);
        lower.addView(actions,new LinearLayout.LayoutParams(-1,dp(compact ? 42 : 52)));
        quick = button(actions,"快速配对",BLUE,WHITE,v -> {
            if (pendingPair != null && pendingPair.isActive()) {
                cancelPair();
                ReceiverService.pairingNote("已取消，未修改配对信息");
                return;
            }
            if (ReceiverService.listening.isEmpty()) {
                Toast.makeText(this,"请先开启接收",Toast.LENGTH_SHORT).show();
                return;
            }
            pendingPair = new QuickPair(this,quick);
            pendingPair.begin();
        });
        quick.setLayoutParams(new LinearLayout.LayoutParams(0,-1,1));
        stop = button(actions,"停止响铃",0xffffc187,INK,v -> mute());
        stop.setVisibility(View.GONE);
        stop.setLayoutParams(new LinearLayout.LayoutParams(0,-1,1));
        power = button(actions,"电脑关机",0xffedf2fc,INK,v -> powerAction());
        LinearLayout.LayoutParams control = new LinearLayout.LayoutParams(0,-1,1);
        control.leftMargin = dp(8);
        power.setLayoutParams(control);
        setContentView(page);
    }
    private void checkSubnet() {
        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(22),dp(10),dp(22),0);
        TextView explanation = new TextView(this);
        explanation.setText("输入电脑端显示的电脑 IP。仅在本机比较网段，不会更改配对。");
        content.addView(explanation);
        EditText ip = new EditText(this);
        ip.setHint("电脑 IPv4 地址");
        ip.setSingleLine();
        ip.setKeyListener(android.text.method.DigitsKeyListener.getInstance("0123456789."));
        ip.setText(ReceiverService.PEER.current(ReceiverService.listening,SystemClock.elapsedRealtime()));
        content.addView(ip);
        TextView result = new TextView(this);
        result.setTextSize(15);
        content.addView(result);
        AlertDialog box = new AlertDialog.Builder(this).setTitle("网段检查").setView(content)
                .setNegativeButton("关闭",null).setPositiveButton("检查",null).show();
        box.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            java.net.InetAddress computer = Reception.parseIPv4(ip.getText().toString());
            if (computer == null) {
                result.setText("请填写完整的电脑 IPv4 地址。");
                return;
            }
            ReceiverService.Link link;
            try { link = ReceiverService.wifiLink(this); }
            catch (RuntimeException unavailable) { link = null; }
            if (link == null || link.prefix < 1 || link.prefix > 32) {
                result.setText("无法取得网段，请检查手机 Wi-Fi。");
                return;
            }
            boolean same = Discovery.sameSubnet(link.address,computer,link.prefix);
            result.setText("手机 IP   "+link.address.getHostAddress()+"/"+link.prefix+"\n"
                    +(same ? "同网段。请在电脑上点「测试连接」确认能否直连。"
                           : "跨网段。自动查找可能失败，可在电脑手填手机 IP 后测试连接。"));
        });
    }

    private void powerAction() {
        PowerLink link = ReceiverService.POWER;
        long now = SystemClock.elapsedRealtime();
        PowerLink.View offer = link.view(now);
        if (offer.label.isEmpty() || !ReceiverService.enabled) {
            new AlertDialog.Builder(this).setTitle("如何从手机关机")
                    .setMessage("在电脑的「设置 → 手机请求关机」中授权一次，并保持手机接收开启。\n\n"
                            + "收到新的任务提醒、本机 Codex 任务结束且窗口检查通过后，按钮会显示授权码。"
                            + "请自行确认其他 AI 已结束、文件已保存。倒计时内可在这里取消。")
                    .setPositiveButton("知道了",null).show();
            return;
        }
        if (!offer.id.equals(power.getTag())) return;
        if (offer.pending) {
            link.cancel(offer.id, now);
            Toast.makeText(this,"已请求取消，等待电脑确认",Toast.LENGTH_SHORT).show();
            return;
        }
        new AlertDialog.Builder(this)
                .setTitle("确认请求电脑关机？")
                .setMessage("电脑授权码  " + offer.id.substring(0, 6)
                        + "\n\n请确认其他 AI 和后台任务也已结束。SLD 只检查本机 Codex，无法替你保存文件。请自行保存并关闭文档。"
                        + "检查通过后电脑将倒计时 60 秒，两端均可取消。")
                .setPositiveButton("确认请求", (d,w) -> {
                    if (!ReceiverService.enabled || getSystemService(KeyguardManager.class).isDeviceLocked()
                            || !link.request(offer.id, SystemClock.elapsedRealtime()))
                        Toast.makeText(this, "授权已失效，请核对电脑状态", Toast.LENGTH_LONG).show();
                })
                .setNeutralButton("撤销授权",(d,w) -> link.cancel(offer.id,SystemClock.elapsedRealtime()))
                .setNegativeButton("返回", null).show();
    }
    private void menu(View anchor) {
        PopupMenu m = new PopupMenu(this,anchor);
        updates.menu(m);
        m.getMenu().add("后台运行设置").setOnMenuItemClickListener(v -> {
            new AlertDialog.Builder(this).setTitle("锁屏后继续接收")
                    .setMessage("开启接收后可以切到后台。若锁屏后收不到提醒，请在系统应用设置里允许 SLD 后台运行，并检查电池限制。")
                    .setPositiveButton("打开系统设置", (d,w) -> {
                        try {
                            startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                                    android.net.Uri.parse("package:"+getPackageName())));
                        } catch (ActivityNotFoundException e) {
                            Toast.makeText(this, "请从系统设置中打开 SLD 应用信息", Toast.LENGTH_LONG).show();
                        }
                    }).setNegativeButton("关闭", null).show();
            return true;
        });
        m.getMenu().add("系统通知设置").setOnMenuItemClickListener(v -> { notificationSettings(); return true; });
        m.getMenu().add("查看或复制备用长码").setOnMenuItemClickListener(v -> {
            String key = prefs.getString("key","").toUpperCase(Locale.ROOT);
            StringBuilder groups = new StringBuilder();
            for (int i = 0; i < key.length(); i += 4) {
                if (i > 0) groups.append(i % 16 == 0 ? "\n" : " ");
                groups.append(key, i, i + 4);
            }
            new AlertDialog.Builder(this).setTitle("备用配对码").setMessage(groups.toString())
                    .setNegativeButton("关闭",null)
                    .setPositiveButton("复制",(d,w)-> {
                        ClipData clip = ClipData.newPlainText("SLD",key);
                        PersistableBundle extras = new PersistableBundle();
                        extras.putBoolean("android.content.extra.IS_SENSITIVE", true);
                        clip.getDescription().setExtras(extras);
                        getSystemService(ClipboardManager.class).setPrimaryClip(clip);
                        Toast.makeText(this,"已复制，请勿公开分享",Toast.LENGTH_SHORT).show();
                    }).show();
            return true;
        });
        m.getMenu().add("清空最近提醒").setOnMenuItemClickListener(v -> {
            new AlertDialog.Builder(this).setTitle("清空本机提醒记录？")
                    .setMessage("清空后无法恢复，不影响配对和接收。")
                    .setPositiveButton("清空",(d,w) -> prefs.edit().remove("last").remove("history")
                            .remove("popupTitle").remove("popupBody").apply())
                    .setNegativeButton("取消",null).show();
            return true;
        });
        m.getMenu().add("重置配对码").setOnMenuItemClickListener(v -> {
            new AlertDialog.Builder(this).setTitle("断开原有配对？")
                    .setMessage("仅在更换电脑或配对码泄露时使用。所有电脑都需要重新配对。")
                    .setPositiveButton("重置",(d,w) -> {
                        cancelPair();
                        ReceiverService.PEER.clear();
                        ReceiverService.POWER.reset();
                        prefs.edit().putString("key",Protocol.newKey()).remove("last").remove("history")
                                .remove("popupTitle").remove("popupBody").apply();
                    }).setNegativeButton("取消",null).show();
            return true;
        });
        m.getMenu().add("SLD  "+version).setEnabled(false);
        m.show();
    }
    private void mute() {
        if (ReceiverService.ringing)
            startService(new Intent(this,ReceiverService.class).setAction(ReceiverService.MUTE));
    }
    private void showAlert() {
        long seq = prefs.getLong("popupSeq",0);
        if (seq == shownSeq) return;
        shownSeq = seq;
        if (popup != null) popup.dismiss();
        popup = new AlertDialog.Builder(this).setTitle(prefs.getString("popupTitle","Codex"))
                .setMessage(prefs.getString("popupBody",""))
                .setPositiveButton(ReceiverService.ringing ? "停止响铃" : "知道了",(d,w) -> mute())
                .create();
        popup.setOnCancelListener(d -> mute());
        popup.show();
    }
    private void notificationSettings() {
        startActivity(new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName()));
    }
    private void startListening() {
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS}, 1);
        } else if (!getSystemService(NotificationManager.class).areNotificationsEnabled()) {
            notificationSettings();
        } else {
            try {
                startForegroundService(new Intent(this, ReceiverService.class));
            } catch (IllegalStateException | SecurityException e) {
                Toast.makeText(this, "接收服务未启动，请检查后台权限后重试", Toast.LENGTH_LONG).show();
            }
        }
    }
    @Override public void onRequestPermissionsResult(int req, String[] p, int[] grant) {
        super.onRequestPermissionsResult(req,p,grant);
        if (grant.length > 0 && grant[0] == PackageManager.PERMISSION_GRANTED) startListening();
        else Toast.makeText(this,"请在系统设置中允许 SLD 发送通知",Toast.LENGTH_LONG).show();
    }
    private final Runnable update = new Runnable() {
        @Override public void run() {
            String ip = ReceiverService.listening;
            boolean running = !ip.isEmpty();
            boolean enabled = ReceiverService.enabled;
            if (pendingPair != null && pendingPair.isActive()) {
                if (!running || !pendingPair.matches(ip)) {
                    cancelPair();
                    if (enabled) ReceiverService.pairingNote("网络已变更，请按新地址重新发起快速配对");
                } else pendingPair.refresh();
            }
            updates.refresh();
            Reception state = Reception.state(enabled, running,
                    getSystemService(NotificationManager.class).areNotificationsEnabled());
            if (state != displayed) {
                displayed = state;
                top.setBackground(box(state.background, 24));
                status.setText(state.title);
                address.setTextColor(state.accent);
                toggle.setText(state.action);
                toggle.setBackground(box(state == Reception.OFF ? WHITE : state.accent, 14));
                toggle.setTextColor(state.background);
                toggle.setTypeface(Typeface.DEFAULT_BOLD);
            }
            long now = SystemClock.elapsedRealtime();
            if (!running && now >= nextWifiCheck) {
                nextWifiCheck = now + 3000;
                try {
                    java.net.InetAddress wifi = ReceiverService.wifi(MainActivity.this);
                    idleIp = wifi == null ? "" : wifi.getHostAddress();
                } catch (RuntimeException unavailable) { idleIp = ""; }
            }
            if (running) nextWifiCheck = 0;
            String phoneIp = running ? ip : idleIp;
            String computer = enabled ? ReceiverService.PEER.current(ip,now) : "";
            String segment = enabled ? ReceiverService.PEER.subnet(ip,now) : "网段待验证";
            if (!segment.contentEquals(subnet.getText())) {
                subnet.setText(segment);
                boolean routed = segment.equals("跨网段");
                subnet.setTextColor(routed ? 0xff663508 : WHITE);
                subnet.setBackground(box(routed ? 0xffffdf9e : 0x29000000,10));
            }
            String connection = !computer.isEmpty() ? "●  电脑已连接    "+computer :
                    state == Reception.READY ? "○  等待电脑连接" : state.detail;
            badge.setTextColor(computer.isEmpty() && state == Reception.READY ? 0xffffdf9e : state.accent);
            if (!connection.contentEquals(badge.getText())) badge.setText(connection);
            String local = "手机 IP    "+(phoneIp.isEmpty() ? "—" : phoneIp);
            if (!local.contentEquals(address.getText())) address.setText(local);
            PowerLink.View offer = ReceiverService.POWER.view(now);
            boolean showPower = enabled && !offer.label.isEmpty();
            power.setTag(offer.id);
            String captionPower = showPower ? offer.label : "电脑关机";
            if (!captionPower.contentEquals(power.getText())) {
                power.setText(captionPower);
                power.setTextColor(offer.pending ? WHITE : INK);
                power.setBackground(box(offer.pending ? 0xffab3340 : showPower ? 0xffffe5c7 : 0xffedf2fc,14));
            }
            stop.setVisibility(ReceiverService.ringing ? View.VISIBLE : View.GONE);
            quick.setVisibility(ReceiverService.ringing || showPower ? View.GONE : View.VISIBLE);
            LinearLayout.LayoutParams control = (LinearLayout.LayoutParams)power.getLayoutParams();
            int gap = showPower && !ReceiverService.ringing ? 0 : dp(8);
            if (control.leftMargin != gap) {
                control.leftMargin = gap;
                power.setLayoutParams(control);
            }
            String info = ReceiverService.error;
            if (info.isEmpty()) info = offer.message;
            if (info.isEmpty()) info = ReceiverService.pairingNote();
            String records = prefs.getString("history",RecentHistory.migrate(prefs.getString("last","")));
            boolean empty = records.isEmpty();
            history.setVisibility(empty ? View.GONE : View.VISIBLE);
            history.render(records);
            last.setVisibility(empty ? View.VISIBLE : View.GONE);
            latest.setVisibility(records.contains("\n") ? View.VISIBLE : View.GONE);
            String caption = empty || info.isEmpty() ? "最近提醒" : info;
            if (!heading.getText().toString().equals(caption)) heading.setText(caption);
            if (empty) last.setText(info.isEmpty() ?
                    (running ? "等待电脑发来第一条提醒" : "连接同一 Wi-Fi 后开启接收") : info);
            showAlert();
            main.postDelayed(this, 400);
        }
    };
    @Override protected void onResume() {
        super.onResume();
        nextWifiCheck = 0;
        updates.automatic();
        // Pre-0.7 versions saved successful pairing/alert history but no receive switch.
        if (!ReceiverService.enabled && Reception.resume(prefs.contains("receive"),
                prefs.getBoolean("receive", false), prefs.contains("last"),
                getSystemService(NotificationManager.class).areNotificationsEnabled())) startListening();
        shownSeq = prefs.getLong("popupSeq",0);
        update.run();
    }
    private void cancelPair() {
        if (pendingPair != null) pendingPair.cancel();
        pendingPair = null;
    }
    @Override protected void onPause() {
        cancelPair();
        main.removeCallbacks(update);
        if (popup != null) popup.dismiss();
        super.onPause();
    }
}
