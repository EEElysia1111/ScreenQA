package com.dsh.screenqa;

import android.accessibilityservice.AccessibilityService;
import android.graphics.Bitmap;
import android.graphics.ColorSpace;
import android.graphics.Insets;
import android.graphics.Rect;
import android.hardware.HardwareBuffer;
import android.os.Build;
import android.os.SystemClock;
import android.util.Log;
import android.view.Display;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.view.WindowMetrics;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;

public class ScreenCaptureService extends AccessibilityService {

    private static final String TAG = "ScreenQA";

    public interface Callback {
        void onBitmap(Bitmap bitmap);

        void onError(String message);
    }

    private static final int MAX_DEPTH = 60;
    private static final int MAX_NODES = 5000;
    private static final int MAX_ENTRIES = 2000;
    private static final int MAX_CHARS = 20000;

    private static volatile ScreenCaptureService instance;

    // Scope the platform quota to a service connection, across retries and triggers.
    // Measured minimums are 1000ms on Android 11 and 333ms on Android 15.
    // Use the longer floor on older versions with a small scheduling margin.
    private static final long MIN_CAPTURE_GAP_MS = Build.VERSION.SDK_INT >= 35 ? 400L : 1100L;
    private long lastCaptureMs = -MIN_CAPTURE_GAP_MS;

    static long remainingCooldownMs() {
        ScreenCaptureService service = instance;
        if (service == null) return 0;
        long elapsed = SystemClock.uptimeMillis() - service.lastCaptureMs;
        return elapsed < 0 ? 0 : Math.max(0, MIN_CAPTURE_GAP_MS - elapsed);
    }

    public static boolean isConnected() {
        return instance != null;
    }

    /**
     * Some systems deliver touches to a taller status window than their inset
     * advertises. Only examine the bounds of narrow, full-width system bars.
     * Do not read any window content or use this to authorize a capture.
     */
    static int statusBarHeight(Rect display) {
        ScreenCaptureService service = instance;
        if (service == null) return 0;
        int height = 0;
        try {
            List<AccessibilityWindowInfo> windows = service.getWindows();
            if (windows == null) return 0;
            Rect bar = new Rect();
            for (AccessibilityWindowInfo window : windows) {
                if (window == null || window.getType() != AccessibilityWindowInfo.TYPE_SYSTEM
                        || window.getDisplayId() != Display.DEFAULT_DISPLAY) continue;
                window.getBoundsInScreen(bar);
                if (bar.left == display.left && bar.right == display.right
                        && bar.top == display.top && bar.height() <= display.height() / 3) {
                    height = Math.max(height, bar.height());
                }
            }
        } catch (RuntimeException ignored) {
            // The service can disconnect while a view is being shown.
        }
        return height;
    }

    /** One read ties all decisions about a page to the same active root. */
    static final class WindowText {
        static final WindowText WAIT = new WindowText(null, -1, null, false);
        final String packageName;
        final int windowId;
        final String text;
        final boolean canCapture;

        WindowText(String packageName, int windowId, String text, boolean canCapture) {
            this.packageName = packageName;
            this.windowId = windowId;
            this.text = text;
            this.canCapture = canCapture;
        }
    }

    /** Null means that the current screen must not be processed. */
    public static String extractText() {
        if (!isConnected()) {
            return "";
        }
        WindowText current = readWindow(false);
        return current == null ? null : current.text;
    }

    /** A closing settings panel can briefly obscure the requested application. */
    static WindowText readWindow(boolean forImage) {
        ScreenCaptureService service = instance;
        if (service == null) {
            return null;
        }
        try {
            List<TextEntry> entries = new ArrayList<>();
            Set<String> seen = new HashSet<>();
            int[] visited = {0};

            AccessibilityNodeInfo root = service.getRootInActiveWindow();
            if (root == null || root.getPackageName() == null) {
                return WindowText.WAIT;
            }
            String packageName = root.getPackageName().toString();
            if (packageName.isEmpty() || packageName.equals("com.dsh.screenqa")
                    || packageName.equals("com.android.systemui")) {
                return WindowText.WAIT;
            }
            if (isIgnoredPackage(packageName) || root.getWindowId() < 0
                    || !collect(root, entries, seen, 0, visited, packageName, true)) {
                return null;
            }

            boolean canCapture = true;
            boolean activeListed = false;
            boolean includeExtraText = totalLength(entries) < 60;
            if (forImage || includeExtraText) {
                // The window list and screenshot below describe the default display only.
                AccessibilityWindowInfo active = root.getWindow();
                boolean onMainDisplay = active != null
                        && active.getType() == AccessibilityWindowInfo.TYPE_APPLICATION
                        && active.getId() == root.getWindowId()
                        && active.getDisplayId() == Display.DEFAULT_DISPLAY;
                if (!onMainDisplay && forImage) {
                    return null;
                }
                includeExtraText &= onMainDisplay;
            }
            if (forImage || includeExtraText) {
                List<AccessibilityWindowInfo> windows = service.getWindows();
                if (windows != null) {
                    for (AccessibilityWindowInfo window : windows) {
                        if (window == null || window.getType() == AccessibilityWindowInfo.TYPE_INPUT_METHOD
                                || window.getType() == AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY) {
                            canCapture = false;
                            continue;
                        }
                        if (window.getType() != AccessibilityWindowInfo.TYPE_APPLICATION
                                || window.getDisplayId() != Display.DEFAULT_DISPLAY) {
                            continue;
                        }
                        AccessibilityNodeInfo windowRoot = window.getRoot();
                        if (windowRoot == null || windowRoot.getPackageName() == null
                                || !packageName.contentEquals(windowRoot.getPackageName())) {
                            // A full-display image might include another app in split screen.
                            canCapture = false;
                            continue;
                        }
                        // The active root was already traversed. Check same-app popups for
                        // passwords even if the main window already supplied enough text.
                        if (window.getId() == root.getWindowId()) {
                            activeListed = true;
                        } else if (!collect(windowRoot, entries, seen, 0, visited, packageName, includeExtraText)) {
                            return null;
                        }
                    }
                }
            }

            // Group nodes on the same visual line (12px buckets) then order left to right.
            entries.sort(Comparator
                    .comparingInt((TextEntry e) -> e.top / 12)
                    .thenComparingInt(e -> e.left));

            StringBuilder builder = new StringBuilder();
            for (TextEntry entry : entries) {
                if (builder.length() + entry.text.length() > MAX_CHARS) {
                    break;
                }
                builder.append(entry.text).append('\n');
            }
            // A root can outlive a window transition. Require a second observation
            // in the display's window list both before and after taking a frame.
            return new WindowText(packageName, root.getWindowId(), builder.toString().trim(),
                    canCapture && activeListed);
        } catch (RuntimeException e) {
            return null;
        }
    }

    private static boolean collect(AccessibilityNodeInfo node, List<TextEntry> entries,
                                   Set<String> seen, int depth, int[] visited, String packageName,
                                   boolean includeText) {
        if (node == null) {
            return true;
        }
        if (depth > MAX_DEPTH || visited[0] >= MAX_NODES || entries.size() >= MAX_ENTRIES
                || node.isPassword()) {
            return false;
        }
        visited[0]++;
        CharSequence owner = node.getPackageName();
        if (owner != null && !packageName.contentEquals(owner)) {
            return false;
        }
        if (includeText && node.isVisibleToUser()) {
            String value = firstNonEmpty(node.getText(), node.getContentDescription());
            if (value.isEmpty()) {
                CharSequence hint = node.getHintText();
                if (hint != null) {
                    value = hint.toString().trim();
                }
            }
            if (!value.isEmpty() && !isAddressBarNoise(value) && seen.add(value)) {
                Rect bounds = new Rect();
                try {
                    node.getBoundsInScreen(bounds);
                } catch (Exception ignored) {
                }
                entries.add(new TextEntry(bounds.top, bounds.left, value));
            }
        }
        int childCount = node.getChildCount();
        for (int i = 0; i < childCount; i++) {
            if (!collect(node.getChild(i), entries, seen, depth + 1, visited, packageName, includeText)) {
                return false;
            }
        }
        return true;
    }

    private static String firstNonEmpty(CharSequence first, CharSequence second) {
        if (first != null) {
            String value = first.toString().trim();
            if (!value.isEmpty()) {
                return value;
            }
        }
        if (second != null) {
            String value = second.toString().trim();
            if (!value.isEmpty()) {
                return value;
            }
        }
        return "";
    }

    /**
     * Browser address-bar text (URLs, data: URIs) is never question content and
     * can be hundreds of characters long; drop it so the question prompt stays
     * clean and "toolbar-only" pages are correctly treated as image questions.
     */
    private static boolean isAddressBarNoise(String value) {
        if (value.contains("base64,") || value.startsWith("data:text/")) {
            return true;
        }
        return value.startsWith("http://") || value.startsWith("https://")
                || value.startsWith("www.");
    }

    private static int totalLength(List<TextEntry> entries) {
        int total = 0;
        for (TextEntry entry : entries) {
            total += entry.text.length();
        }
        return total;
    }

    private static boolean isIgnoredPackage(String name) {
        return name.equals("com.miui.home")
                || name.equals("com.android.settings")
                || name.equals("com.google.android.googlequicksearchbox")
                || name.toLowerCase(Locale.ROOT).contains("launcher");
    }

    private static Insets systemBars(int width, int height) {
        ScreenCaptureService service = instance;
        if (service != null) {
            try {
                WindowMetrics metrics = service.getSystemService(WindowManager.class).getCurrentWindowMetrics();
                Rect bounds = metrics.getBounds();
                if (bounds.width() == width && bounds.height() == height) {
                    return metrics.getWindowInsets().getInsetsIgnoringVisibility(
                            WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                }
            } catch (RuntimeException ignored) {
                // Insets are unavailable on some builds and during rotation.
            }
        }
        return Insets.NONE;
    }

    /** Reject uniformly black content, including a secure window surrounded by bright system UI. */
    public static boolean isBlackFrame(Bitmap bitmap) {
        if (bitmap == null || bitmap.isRecycled()) return false;
        return isBlackFrame(bitmap, systemBars(bitmap.getWidth(), bitmap.getHeight()));
    }

    static boolean isBlackFrame(Bitmap bitmap, Insets bars) {
        final int w = bitmap.getWidth();
        final int h = bitmap.getHeight();
        if (w < 8 || h < 8) {
            return false;
        }
        // Three-button navigation can exceed 5% of a portrait display and move
        // to the side in landscape. Keep a conservative fallback for missing insets.
        int horizontal = Math.round(w * 0.08f);
        final int xStart = Math.max(horizontal, bars.left);
        final int xEnd = w - Math.max(horizontal, bars.right);
        final int yStart = Math.max(Math.round(h * 0.11f), bars.top);
        final int yEnd = h - Math.max(Math.round(h * 0.08f), bars.bottom);
        if (xEnd <= xStart || yEnd <= yStart) return true;
        final int[] row = new int[w];
        int samples = 0;
        int bright = 0;
        int dark = 0;
        for (int y = yStart; y < yEnd; y += 2) {
            bitmap.getPixels(row, 0, w, 0, y, w, 1);
            for (int x = xStart; x < xEnd; x += 2) {
                int c = row[x];
                int r = (c >> 16) & 0xFF;
                int g = (c >> 8) & 0xFF;
                int b = c & 0xFF;
                int lum = (r * 30 + g * 59 + b * 11) / 100;
                if (lum >= 70) {
                    bright++;
                } else if (lum <= 35) {
                    dark++;
                }
                samples++;
            }
        }
        // No bright pixel at all (< 0.02 % of samples) and >= 99 % near-black.
        // A dark-themed page with even one short line of text has far more
        // bright pixels than this, so real content is not misclassified.
        boolean black = bright * 5000L < samples && dark * 100L >= samples * 99L;
        if (black) {
            Log.i(TAG, "frame sample: bright=" + bright + "/" + samples
                    + " dark=" + dark + " black=" + black);
        }
        return black;
    }

    private static String captureErrorMessage(int errorCode) {
        switch (errorCode) {
            case ERROR_TAKE_SCREENSHOT_SECURE_WINDOW:
                return "当前页面禁止截屏（系统拒绝，错误码 6）。";
            case ERROR_TAKE_SCREENSHOT_INTERVAL_TIME_SHORT:
                return "截屏太频繁了，请稍等一秒再试。";
            case ERROR_TAKE_SCREENSHOT_NO_ACCESSIBILITY_ACCESS:
                return "无障碍服务未获得截屏权限，请到系统设置里关闭再重新开启 ScreenQA 无障碍服务。";
            case ERROR_TAKE_SCREENSHOT_INVALID_DISPLAY:
                return "系统返回的显示设备无效，无法截屏。";
            case ERROR_TAKE_SCREENSHOT_INVALID_WINDOW:
                return "系统返回的窗口无效，无法截屏。";
            case ERROR_TAKE_SCREENSHOT_INTERNAL_ERROR:
                return "截屏失败：系统内部错误（错误码 1）。";
            default:
                return "系统拒绝截屏，错误码 " + errorCode;
        }
    }

    public static void capture(Callback callback) {
        ScreenCaptureService service = instance;
        if (service == null) {
            callback.onError("无障碍截屏服务未启用");
            return;
        }
        service.lastCaptureMs = SystemClock.uptimeMillis();
        service.captureFrame(callback);
    }

    void captureFrame(Callback callback) {
        TakeScreenshotCallback screenshotCallback = new TakeScreenshotCallback() {
            @Override
            public void onSuccess(ScreenshotResult result) {
                Bitmap copy;
                try (HardwareBuffer buffer = result.getHardwareBuffer()) {
                    Bitmap wrapped = Bitmap.wrapHardwareBuffer(
                            buffer, ColorSpace.get(ColorSpace.Named.SRGB));
                    if (wrapped == null) {
                        callback.onError("截图解码失败");
                        return;
                    }
                    try {
                        copy = wrapped.copy(Bitmap.Config.ARGB_8888, false);
                    } finally {
                        wrapped.recycle();
                    }
                } catch (RuntimeException | OutOfMemoryError e) {
                    callback.onError("截图解码失败");
                    return;
                }
                if (copy == null) {
                    callback.onError("截图转换失败");
                } else {
                    callback.onBitmap(copy);
                }
            }

            @Override
            public void onFailure(int errorCode) {
                callback.onError(captureErrorMessage(errorCode));
            }
        };
        try {
            takeScreenshot(Display.DEFAULT_DISPLAY, getMainExecutor(), screenshotCallback);
        } catch (RuntimeException e) {
            callback.onError("系统拒绝截屏，请检查无障碍权限。");
        }
    }

    @Override
    protected void onServiceConnected() {
        super.onServiceConnected();
        instance = this;
    }

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) {
    }

    @Override
    public void onInterrupt() {
        if (instance == this) {
            OverlayManager.removeAll();
        }
    }

    @Override
    public void onDestroy() {
        if (instance == this) {
            instance = null;
            OverlayManager.removeAll();
        }
        super.onDestroy();
    }

    private static final class TextEntry {
        final int top;
        final int left;
        final String text;

        TextEntry(int top, int left, String text) {
            this.top = top;
            this.left = left;
            this.text = text;
        }
    }
}
