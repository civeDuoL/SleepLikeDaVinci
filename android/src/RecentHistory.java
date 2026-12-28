package app.sld.local;

/** Oldest first. Only one title and one display line per task, no conversation text. */
final class RecentHistory {
    static final int LIMIT = 30;
    private static String clean(String text) {
        return text.replace('\n',' ').replace('\r',' ').replace('\t',' ').trim();
    }
    static String migrate(String old) {
        return old.isEmpty() || old.contains("SLD 测试通知") ? "" : clean(old)+"\t旧版提醒";
    }
    static String append(String stored, String title, String detail) {
        String[] lines = stored.split("\n");
        StringBuilder next = new StringBuilder();
        for (int i=Math.max(0,lines.length-LIMIT+1); i<lines.length; i++) {
            if (lines[i].indexOf('\t')>0) next.append(lines[i]).append('\n');
        }
        return next.append(clean(title)).append('\t').append(clean(detail)).toString();
    }
}
