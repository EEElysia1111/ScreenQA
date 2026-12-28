package com.dsh.screenqa;

import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.TextUtils;
import android.util.Log;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.ViewConfiguration;
import android.view.WindowManager;
import android.view.WindowInsets;
import android.view.WindowMetrics;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.lang.ref.WeakReference;

public final class OverlayManager {

    private static final String TAG = "ScreenQA";
    private static final Handler MAIN = new Handler(Looper.getMainLooper());

    // Application owns the only session. Background callbacks never own a view.
    private static volatile WeakReference<OverlayManager> session = new WeakReference<>(null);
    private final Context appContext;
    private WindowManager windowManager;
    private TextView pill;
    private WindowManager.LayoutParams pillParams;
    private View card;
    private TextView cardBody;
    private WindowManager.LayoutParams cardParams;
    private String fullText = "";
    private String compactText = "";
    private static final int SAFE_INSETS = WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout();
    private Rect cardArea;

    OverlayManager(ScreenQaApplication owner) {
        appContext = owner;
        session = new WeakReference<>(this);
    }

    static OverlayManager current() {
        OverlayManager active = session.get();
        if (active == null) throw new IllegalStateException("Application not started");
        return active;
    }

    private static void onUi(Runnable action) {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            action.run();
        } else {
            MAIN.post(action);
        }
    }

    public static void showLoading() {
        show("识别中…", "识别中…");
    }

    public static void showThinking(boolean reasoning) {
        String text = reasoning ? "深度思考中…" : "DeepSeek 解题中…";
        show(text, text);
    }

    public static void showAnswer(String answer) {
        String text = answer == null ? "" : answer.trim();
        show(text, compact(text));
    }

    public static void showError(String message) {
        show("⚠ " + message, "识别失败 · 点开");
    }

    private static void show(String full, String compact) {
        onUi(() -> {
            OverlayManager view = current();
            view.fullText = full;
            view.compactText = compact;
            view.showPill(compact);
        });
    }

    private static boolean attached(View view) {
        return view != null && view.getParent() != null;
    }

    private boolean detach(View view) {
        if (!attached(view)) return true;
        try {
            windowManager.removeView(view);
            return true;
        } catch (RuntimeException ignored) {
            view.setVisibility(View.INVISIBLE);
            Log.w(TAG, "Overlay detach failed");
            return false;
        }
    }

    /** Called on main. Always try both views; if either fails, skip the screenshot. */
    static boolean hideForCapture() {
        OverlayManager view = current();
        boolean pillHidden = view.detach(view.pill);
        boolean cardHidden = view.detach(view.card);
        return pillHidden && cardHidden;
    }

    void refreshLayout() {
        onUi(() -> {
            boolean expanded = attached(card);
            boolean collapsed = attached(pill);
            releaseViews();
            if (expanded) expand();
            else if (collapsed) showPill(compactText);
        });
    }

    private void showPill(String text) {
        Context app = appContext;
        if (!Settings.canDrawOverlays(app)) {
            releaseViews();
            Toast.makeText(app, "请先授予悬浮窗权限", Toast.LENGTH_LONG).show();
            return;
        }
        try {
            if (windowManager == null) {
                windowManager = (WindowManager) app.getSystemService(Context.WINDOW_SERVICE);
            }
            detach(card);
            if (cardBody != null) cardBody.setText("");
            if (pill == null) {
                buildPill(app);
            }
            // The initial loading state may have appeared under the expanded
            // quick settings shade. Recheck when a result replaces it.
            Rect area = usableArea();
            pill.setMaxWidth((int) (area.width() * 0.82f));
            pillParams.y = area.top + dp(app, 6);
            pill.setVisibility(View.VISIBLE);
            pill.setText(text);
            if (pill.getParent() == null) {
                windowManager.addView(pill, pillParams);
            } else {
                windowManager.updateViewLayout(pill, pillParams);
            }
        } catch (RuntimeException ignored) {
            Log.w(TAG, "Pill show failed");
            releaseViews();
        }
    }

    private static WindowManager.LayoutParams overlayParams(int width, int height, int top) {
        WindowManager.LayoutParams params = new WindowManager.LayoutParams(width, height,
                WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                        | WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
                PixelFormat.TRANSLUCENT);
        params.setFitInsetsTypes(SAFE_INSETS);
        params.setFitInsetsIgnoringVisibility(true);
        params.gravity = Gravity.TOP | Gravity.CENTER_HORIZONTAL;
        params.y = top;
        return params;
    }

    // Use the same inset types as the window. Raw display metrics on newer
    // devices can include a side navigation bar and an opposite camera cutout.
    // Positions are relative to the already inset window. Account only for the
    // extra touch height of System UI (observed after Android 11 cold boots).
    private Rect usableArea() {
        try {
            WindowMetrics metrics = windowManager.getCurrentWindowMetrics();
            Rect bounds = metrics.getBounds();
            Insets edges = metrics.getWindowInsets().getInsetsIgnoringVisibility(SAFE_INSETS);
            int width = bounds.width() - edges.left - edges.right;
            int height = bounds.height() - edges.top - edges.bottom;
            if (width > 0 && height > 0) {
                int extra = Math.max(0, ScreenCaptureService.statusBarHeight(bounds) - edges.top);
                return new Rect(0, Math.min(extra, height / 3), width, height);
            }
        } catch (RuntimeException ignored) {
            // A vendor can fail to provide window metrics during configuration changes.
        }
        android.util.DisplayMetrics fallback = appContext.getResources().getDisplayMetrics();
        return new Rect(0, 0, fallback.widthPixels, fallback.heightPixels);
    }

    public static void expand() {
        onUi(() -> current().expandCard());
    }

    private void expandCard() {
        try {
            Context app = appContext;
            if (compactText.isEmpty() || !Settings.canDrawOverlays(app)) {
                return;
            }
            if (windowManager == null) {
                windowManager = (WindowManager) app.getSystemService(Context.WINDOW_SERVICE);
            }
            detach(pill);
            Rect area = usableArea();
            if (card == null || !area.equals(cardArea)) {
                if (card != null) {
                    if (!detach(card)) return;
                    cardBody.setText("");
                }
                cardArea = area;
                buildCard(app);
            }
            card.setVisibility(View.VISIBLE);
            cardBody.setText(TextUtils.isEmpty(fullText) ? "暂无内容" : fullText);
            if (card.getParent() == null) {
                windowManager.addView(card, cardParams);
            } else {
                windowManager.updateViewLayout(card, cardParams);
            }
        } catch (RuntimeException ignored) {
            Log.w(TAG, "Card show failed");
            releaseViews();
        }
    }

    public static void collapse() {
        onUi(() -> {
            OverlayManager view = current();
            if (!view.compactText.isEmpty()) view.showPill(view.compactText);
        });
    }

    private void releaseViews() {
        detach(pill);
        detach(card);
        if (pill != null) pill.setText("");
        if (cardBody != null) cardBody.setText("");
        pill = null;
        card = null;
        cardBody = null;
        cardParams = null;
        cardArea = null;
        pillParams = null;
        windowManager = null;
    }

    public static void removeAll() {
        CapturePipeline.cancel();
        onUi(() -> {
            OverlayManager view = current();
            view.releaseViews();
            view.fullText = "";
            view.compactText = "";
        });
    }

    private void buildPill(Context app) {
        pill = new TextView(app);
        pill.setTextColor(Color.WHITE);
        pill.setTextSize(14);
        pill.setSingleLine(true);
        pill.setEllipsize(TextUtils.TruncateAt.END);
        pill.setGravity(Gravity.CENTER);
        pill.setPadding(dp(app, 18), dp(app, 12), dp(app, 18), dp(app, 12));
        GradientDrawable background = new GradientDrawable();
        background.setColor(0xFF141418);
        background.setCornerRadius(dp(app, 30));
        background.setStroke(dp(app, 1), 0x33FFFFFF);
        pill.setBackground(background);
        pill.setElevation(dp(app, 10));
        pill.setOnClickListener(v -> { if (v == pill) expand(); });

        pillParams = overlayParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT, 0);
    }

    private void buildCard(Context app) {
        LinearLayout root = new LinearLayout(app);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(app, 14), dp(app, 14), dp(app, 14), dp(app, 14));
        GradientDrawable background = new GradientDrawable();
        background.setColor(0xFF141418);
        background.setCornerRadius(dp(app, 16));
        background.setStroke(dp(app, 1), 0x33FFFFFF);
        root.setBackground(background);
        root.setElevation(dp(app, 12));

        LinearLayout header = new DragHeader(app);
        header.setOnClickListener(v -> collapse());
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);

        TextView title = new TextView(app);
        title.setText(R.string.answer_title);
        title.setTextColor(Color.WHITE);
        title.setTextSize(16);
        title.setTypeface(null, Typeface.BOLD);
        // The title spans all remaining width. Let the header handle both taps
        // and drags so a child click listener cannot consume ACTION_DOWN.
        title.setSingleLine(true);
        title.setEllipsize(TextUtils.TruncateAt.END);
        header.addView(title, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        TextView copy = actionButton(app, "复制");
        copy.setOnClickListener(v -> {
            if (card != root || cardBody == null) return;
            try {
                ClipboardManager manager = (ClipboardManager) app.getSystemService(Context.CLIPBOARD_SERVICE);
                manager.setPrimaryClip(ClipData.newPlainText("ScreenQA", cardBody.getText()));
                Toast.makeText(app, "已复制", Toast.LENGTH_SHORT).show();
            } catch (RuntimeException ex) {
                Toast.makeText(app, "剪贴板不可用", Toast.LENGTH_SHORT).show();
            }
        });
        header.addView(copy);

        TextView settings = actionButton(app, "设置");
        settings.setOnClickListener(v -> openSettings(app));
        header.addView(settings);

        TextView collapse = actionButton(app, "收起");
        collapse.setOnClickListener(v -> collapse());
        header.addView(collapse);

        TextView close = actionButton(app, "×");
        close.setTextSize(20);
        close.setContentDescription("关闭悬浮窗并停止识别");
        close.setOnClickListener(v -> removeAll());
        header.addView(close);

        root.addView(header, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        ScrollView scroll = new ScrollView(app);
        scroll.setFillViewport(true);
        cardBody = new TextView(app);
        cardBody.setTextColor(0xFFEDEDED);
        cardBody.setTextSize(15);
        cardBody.setLineSpacing(dp(app, 3), 1f);
        cardBody.setTextIsSelectable(true);
        cardBody.setPadding(0, dp(app, 10), 0, dp(app, 6));
        scroll.addView(cardBody, new ScrollView.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(scroll, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        TextView hint = new TextView(app);
        hint.setText("点“收起”回到小胶囊 · 结果仅供学习参考");
        hint.setTextColor(0xFF9A9AA0);
        hint.setTextSize(11);
        root.addView(hint, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        cardParams = overlayParams(Math.max(1, cardArea.width() - dp(app, 24)),
                Math.max(1, (int) (cardArea.height() * 0.55f)), cardArea.top + dp(app, 8));
        card = root;
    }

    /** Keep the header and all its actions reachable, including after a long drag. */
    private final class DragHeader extends LinearLayout {
        private final int touchSlop;
        private int startX, startY;
        private float touchX, touchY;
        private boolean dragged;

        DragHeader(Context app) {
            super(app);
            touchSlop = ViewConfiguration.get(app).getScaledTouchSlop();
        }

        @Override public boolean onTouchEvent(MotionEvent event) {
            if (card == null || getParent() != card || cardParams == null || windowManager == null) {
                return false;
            }
            switch (event.getActionMasked()) {
                case MotionEvent.ACTION_DOWN:
                    touchX = event.getRawX();
                    touchY = event.getRawY();
                    startX = cardParams.x;
                    startY = cardParams.y;
                    dragged = false;
                    return true;
                case MotionEvent.ACTION_MOVE:
                    int dx = (int) (event.getRawX() - touchX);
                    int dy = (int) (event.getRawY() - touchY);
                    if (!dragged && Math.abs(dx) <= touchSlop && Math.abs(dy) <= touchSlop) {
                        return true;
                    }
                    dragged = true;
                    int limit = Math.max(0, (cardArea.width() - cardParams.width) / 2);
                    int bottom = Math.max(cardArea.top, cardArea.bottom - cardParams.height);
                    cardParams.x = Math.max(-limit, Math.min(limit, startX + dx));
                    cardParams.y = Math.max(cardArea.top, Math.min(bottom, startY + dy));
                    try {
                        windowManager.updateViewLayout(card, cardParams);
                    } catch (RuntimeException ignored) {
                        // The view was detached during the gesture.
                    }
                    return true;
                case MotionEvent.ACTION_UP:
                    if (!dragged) {
                        performClick();
                    }
                    return true;
                case MotionEvent.ACTION_CANCEL:
                    return true;
                default:
                    return super.onTouchEvent(event);
            }
        }

        @Override public boolean performClick() {
            return super.performClick();
        }
    }

    private static TextView actionButton(Context app, String text) {
        TextView view = new TextView(app);
        view.setText(text);
        view.setTextColor(Color.WHITE);
        view.setTextSize(13);
        view.setMinWidth(dp(app, 40));
        view.setMinHeight(dp(app, 40));
        view.setGravity(Gravity.CENTER);
        view.setPadding(dp(app, 10), dp(app, 6), dp(app, 10), dp(app, 6));
        GradientDrawable background = new GradientDrawable();
        background.setColor(0x33FFFFFF);
        background.setCornerRadius(dp(app, 10));
        view.setBackground(background);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.setMargins(dp(app, 6), 0, 0, 0);
        view.setLayoutParams(lp);
        return view;
    }

    private static void openSettings(Context app) {
        Intent intent = new Intent(app, SettingsActivity.class);
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        app.startActivity(intent);
    }

    private static String compact(String answer) {
        String text = answer == null ? "" : answer.trim();
        String answerLine = null;
        String firstLine = null;
        for (String rawLine : text.split("\n")) {
            String value = stripMarkdown(rawLine);
            if (value.isEmpty()) {
                continue;
            }
            if (firstLine == null) {
                firstLine = value;
            }
            if (value.startsWith("答案")) {
                answerLine = value;
                break;
            }
            int index = value.indexOf("答案：");
            if (index < 0) {
                index = value.indexOf("答案:");
            }
            if (index >= 0) {
                answerLine = value.substring(index);
                break;
            }
        }
        String picked = answerLine != null ? answerLine : firstLine;
        if (picked == null || picked.isEmpty()) {
            picked = "已出结果 · 点开";
        }
        if (picked.length() > 40) {
            picked = picked.substring(0, 40) + "…";
        }
        return picked;
    }

    private static String stripMarkdown(String line) {
        if (line == null) {
            return "";
        }
        return line.trim().replaceFirst("^(?:(?:>+|#{1,6})\\s+)+", "")
                .replaceAll("(\\*\\*|__|`)(.+?)\\1", "$2")
                .replaceAll("\\s+", " ").trim();
    }

    private static int dp(Context context, int value) {
        return Math.round(value * context.getResources().getDisplayMetrics().density);
    }
}
