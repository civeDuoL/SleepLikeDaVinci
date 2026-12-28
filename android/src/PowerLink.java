package app.sld.local;

import java.util.Arrays;
import java.util.Locale;

/** A volatile, single-use request bound to one authenticated Windows session. */
final class PowerLink {
    static final int READY = 0, COUNTDOWN = 1, CLOSED = 2, FINAL = 3;
    static final byte IDLE = 0, REQUEST = 1, CANCEL = 2;
    private byte[] grant;
    private long seen, confirmed, messageUntil;
    private byte answer = IDLE;
    private String message = "";
    private int seconds;

    static final class View {
        final String id, label, message;
        final boolean pending;
        View(String id, String label, String message, boolean pending) {
            this.id = id;
            this.label = label;
            this.message = message;
            this.pending = pending;
        }
    }

    private static final String[] REASONS = {
        "已提交普通关机请求，Windows 可能仍需确认",
        "关机授权已取消或过期",
        "仍有工作窗口，请在电脑保存并关闭",
        "Codex 仍有任务运行，已拦截关机",
        "无法确认任务状态，已拦截关机",
        "无法确认窗口或其他用户状态，已拦截关机",
        "连接中断或确认超时，已取消关机",
        "任务状态发生变化，已取消关机",
        "Windows 未接受关机请求",
        "可能有未保存的文档，请在电脑保存并退出应用",
        "电脑端未响应，已取消关机"
    };

    private void finish(String text, long now) {
        grant = null;
        answer = IDLE;
        message = text;
        messageUntil = now + 8500;
        seconds = 0;
    }

    synchronized void reset() {
        finish("", 0);
    }

    private void expire(long now) {
        if (grant != null && (now < seen || now-seen > 8500)) {
            finish(answer == REQUEST ? "连接已中断，请核对电脑状态" : "", now);
        }
        if (grant != null && answer == REQUEST && now-confirmed > 75000) {
            answer = CANCEL;
        }
    }

    synchronized byte poll(byte[] body, long now) {
        expire(now);
        int status = body[32] & 255, left = body[33] & 255, why = body[34] & 255;
        byte[] incoming = Arrays.copyOf(body, 16);
        if (grant != null && !Arrays.equals(grant, incoming)) {
            // Never move an approval from one computer to another.
            return CANCEL;
        }
        if (status == CLOSED) {
            if (grant != null)
                finish(why < REASONS.length ? REASONS[why] : "本次授权已结束", now);
            return IDLE;
        }
        if (grant == null) {
            if (status != READY) return CANCEL;
            grant = incoming;
            message = "";
        }
        seen = now;
        if (status == COUNTDOWN || status == FINAL) {
            if (answer != REQUEST || left > 60 || (status == COUNTDOWN && left == 0)
                    || (status == FINAL && left != 0)) return CANCEL;
            seconds = left;
        } else if (status != READY || left != 0) {
            return CANCEL;
        }
        return answer;
    }

    private String identifier() {
        if (grant == null) return "";
        StringBuilder out = new StringBuilder();
        for (byte b : grant) out.append(String.format(Locale.ROOT, "%02X", b & 255));
        return out.toString();
    }

    synchronized boolean request(String id, long now) {
        expire(now);
        if (grant == null || !id.equals(identifier()) || answer != IDLE) return false;
        answer = REQUEST;
        confirmed = now;
        return true;
    }

    synchronized void cancel(String id, long now) {
        expire(now);
        if (grant != null && id.equals(identifier())) answer = CANCEL;
    }

    synchronized View view(long now) {
        expire(now);
        String id = identifier();
        String label = "";
        if (grant != null && answer == REQUEST) {
            label = seconds > 0 ? "取消关机  ·  " + seconds + " 秒" : "取消关机请求";
        } else if (grant != null && answer == IDLE) {
            label = "请求电脑关机  ·  " + id.substring(0, 6);
        }
        String note = answer == CANCEL ? "已取消，正在等待电脑确认" : now < messageUntil ? message : "";
        return new View(id, label, note, answer == REQUEST);
    }
}
