package app.sld.local;

import android.app.AlertDialog;
import android.content.Context;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.*;
import android.widget.*;

/** Fixed viewport, with enough space above and below to center both end items. */
final class HistoryView extends ScrollView {
    private final LinearLayout rows;
    private String rendered = "";
    private int stride;
    private boolean touching, follow;
    private final Runnable settle = () -> {
        if (!touching && stride > 0) smoothScrollTo(0, Math.round(getScrollY()/(float)stride)*stride);
    };
    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    HistoryView(Context context) {
        super(context);
        rows = new LinearLayout(context);
        rows.setOrientation(LinearLayout.VERTICAL);
        addView(rows, -1, -2);
        setOverScrollMode(OVER_SCROLL_NEVER);
        setVerticalScrollBarEnabled(false);
    }

    void latest() {
        removeCallbacks(settle);
        scrollTo(0, Math.max(0,rows.getChildCount()-1)*stride);
    }

    void render(String encoded) {
        if (rendered.equals(encoded)) return;
        rendered = encoded;
        removeCallbacks(settle);
        rows.removeAllViews();
        if (encoded.isEmpty()) return;
        for (String line : encoded.split("\n")) {
            String[] pair = line.split("\t",2);
            if (pair.length != 2) continue;
            LinearLayout row = new LinearLayout(getContext());
            row.setOrientation(LinearLayout.VERTICAL);
            row.setGravity(Gravity.CENTER);
            GradientDrawable bg = new GradientDrawable();
            bg.setColor(0xffedf3ff);
            bg.setCornerRadius(dp(14));
            row.setBackground(bg);
            addLine(row,pair[0],16,0xff192849,true);
            addLine(row,pair[1],12,0xff48608b,false);
            row.setOnClickListener(v -> new AlertDialog.Builder(getContext())
                    .setTitle("本轮任务已完成").setMessage(pair[0]+"\n"+pair[1])
                    .setPositiveButton("关闭",null).show());
            rows.addView(row,-1,stride);
        }
        follow = true;
        requestLayout();
    }
    private void addLine(LinearLayout row, String value, int size, int color, boolean bold) {
        TextView text = new TextView(getContext());
        text.setSingleLine();
        text.setGravity(Gravity.CENTER);
        text.setPadding(dp(8),0,dp(8),0);
        text.setEllipsize(TextUtils.TruncateAt.END);
        text.setText(value);
        text.setTextColor(color);
        text.setIncludeFontPadding(false);
        text.setTextSize(TypedValue.COMPLEX_UNIT_DIP,size*Math.min(1.18f,getResources().getConfiguration().fontScale));
        if (bold) text.setTypeface(Typeface.DEFAULT_BOLD);
        row.addView(text,-1,-2);
    }
    @Override protected void onMeasure(int widthSpec, int heightSpec) {
        int h = MeasureSpec.getSize(heightSpec);
        stride = Math.max(dp(44),Math.min(dp(62),h/3));
        int spare = Math.max(0,h-stride);
        rows.setPadding(0,spare/2,0,spare-spare/2);
        for (int i=0; i<rows.getChildCount(); i++) {
            View child = rows.getChildAt(i);
            if (child.getLayoutParams().height!=stride) {
                child.getLayoutParams().height=stride;
                child.forceLayout();
            }
        }
        super.onMeasure(widthSpec,heightSpec);
    }
    @Override protected void onLayout(boolean changed, int l, int t, int r, int b) {
        super.onLayout(changed,l,t,r,b);
        if (follow) { follow=false; latest(); }
        fade();
    }
    private void fade() {
        if (stride==0) return;
        for (int i=0; i<rows.getChildCount(); i++) {
            View row = rows.getChildAt(i);
            float distance = Math.abs(i-getScrollY()/(float)stride);
            row.setAlpha(Math.max(.12f,1f-.49f*distance));
            row.getBackground().setAlpha(Math.round(255*Math.max(0f,1f-distance)));
            float scale = Math.max(.87f,1f-.07f*distance);
            row.setScaleX(scale);
            row.setScaleY(scale);
        }
    }
    private void snapWhenIdle() {
        removeCallbacks(settle);
        if (!touching) postDelayed(settle,120);
    }
    @Override protected void onScrollChanged(int x,int y,int oldX,int oldY) {
        super.onScrollChanged(x,y,oldX,oldY);
        fade();
        snapWhenIdle();
    }
    @Override public boolean dispatchTouchEvent(MotionEvent event) {
        int action = event.getActionMasked();
        if (action==MotionEvent.ACTION_DOWN) touching=true;
        if (action==MotionEvent.ACTION_UP || action==MotionEvent.ACTION_CANCEL) touching=false;
        snapWhenIdle();
        return super.dispatchTouchEvent(event);
    }
    @Override protected void onDetachedFromWindow() {
        removeCallbacks(settle);
        super.onDetachedFromWindow();
    }
}
