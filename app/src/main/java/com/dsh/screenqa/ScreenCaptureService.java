package com.dsh.screenqa;

import android.accessibilityservice.AccessibilityService;
import android.graphics.Bitmap;
import android.graphics.ColorSpace;
import android.graphics.Rect;
import android.hardware.HardwareBuffer;
import android.os.Build;
import android.util.Log;
import android.view.Display;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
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

    public static boolean isConnected() {
        return instance != null;
    }

    /**
     * Reads the text of the current window from the accessibility tree. This is
     * much more accurate than OCR for WebView based question pages.
     *
     * <p>Besides the active window, other application windows are scanned as a
     * fallback (some WebViews/dialogs are not the active window). Text nodes are
     * sorted by on-screen position so the question text keeps its natural reading
     * order instead of raw traversal order.
     */
    public static String extractText() {
        ScreenCaptureService service = instance;
        if (service == null) {
            return "";
        }
        try {
            List<TextEntry> entries = new ArrayList<>();
            Set<String> seen = new HashSet<>();
            int[] visited = {0};

            AccessibilityNodeInfo root = service.getRootInActiveWindow();
            if (root != null && !isIgnoredPackage(root.getPackageName())) {
                collect(root, entries, seen, 0, visited);
            }

            if (entries.isEmpty() || totalLength(entries) < 60) {
                List<AccessibilityWindowInfo> windows = service.getWindows();
                if (windows != null) {
                    for (AccessibilityWindowInfo window : windows) {
                        if (window == null
                                || window.getType() != AccessibilityWindowInfo.TYPE_APPLICATION) {
                            continue;
                        }
                        AccessibilityNodeInfo windowRoot = window.getRoot();
                        if (windowRoot == null || isIgnoredPackage(windowRoot.getPackageName())) {
                            continue;
                        }
                        collect(windowRoot, entries, seen, 0, visited);
                    }
                }
            }

            if (entries.isEmpty()) {
                return "";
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
            return builder.toString().trim();
        } catch (Exception e) {
            return "";
        }
    }

    private static void collect(AccessibilityNodeInfo node, List<TextEntry> entries,
                                Set<String> seen, int depth, int[] visited) {
        if (node == null || depth > MAX_DEPTH || visited[0] >= MAX_NODES
                || entries.size() >= MAX_ENTRIES) {
            return;
        }
        visited[0]++;
        String value = firstNonEmpty(node.getText(), node.getContentDescription());
        if (value.isEmpty() && Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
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
        int childCount = node.getChildCount();
        for (int i = 0; i < childCount; i++) {
            try {
                collect(node.getChild(i), entries, seen, depth + 1, visited);
            } catch (Exception ignored) {
            }
        }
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

    private static boolean isIgnoredPackage(CharSequence packageName) {
        if (packageName == null) {
            return false;
        }
        String name = packageName.toString();
        return name.equals("com.dsh.screenqa")
                || name.equals("com.android.systemui")
                || name.equals("com.miui.home")
                || name.equals("com.android.settings")
                || name.equals("com.google.android.googlequicksearchbox")
                || name.toLowerCase().contains("launcher");
    }

    /**
     * Sampled analysis of a captured frame. Accessibility takeScreenshot() does
     * not fail on FLAG_SECURE windows: it returns an all-black frame instead
     * (verified on HyperOS / Android 17). Detecting that lets the pipeline skip
     * pointless OCR attempts and show an accurate message instead of a generic
     * "no text found" error.
     *
     * @return true when the content area is uniformly black, i.e. no visible
     * content at all (system bars and screen-edge overlays such as the MIUI
     * sidebar handle are excluded from the sample)
     */
    public static boolean isBlackFrame(Bitmap bitmap) {
        if (bitmap == null) {
            return false;
        }
        final int w = bitmap.getWidth();
        final int h = bitmap.getHeight();
        if (w < 8 || h < 8) {
            return false;
        }
        final int xStart = Math.round(w * 0.08f);            // skip side handles
        final int xEnd = w - Math.round(w * 0.08f);
        final int yStart = Math.round(h * 0.11f);            // skip status bar
        final int yEnd = h - Math.round(h * 0.05f);          // skip gesture bar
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
        if (samples == 0) {
            return false;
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
                return "当前页面禁止截屏（系统拒绝，错误码 6）。\n"
                        + "OCR 无法识别这类页面；如果该应用只是防截图、题目文字仍可被无障碍读取，通常还能识别。";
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
        if (Build.VERSION.SDK_INT < 30) {
            callback.onError("系统版本低于 Android 11，无法静默截屏");
            return;
        }
        service.takeScreenshot(Display.DEFAULT_DISPLAY, service.getMainExecutor(),
                new TakeScreenshotCallback() {
                    @Override
                    public void onSuccess(ScreenshotResult result) {
                        HardwareBuffer buffer = null;
                        try {
                            buffer = result.getHardwareBuffer();
                            Bitmap wrapped = Bitmap.wrapHardwareBuffer(
                                    buffer, ColorSpace.get(ColorSpace.Named.SRGB));
                            if (wrapped == null) {
                                callback.onError("截图解码失败");
                                return;
                            }
                            Bitmap copy = wrapped.copy(Bitmap.Config.ARGB_8888, false);
                            if (copy == null) {
                                callback.onError("截图转换失败");
                            } else {
                                callback.onBitmap(copy);
                            }
                        } catch (Exception e) {
                            callback.onError("截图失败：" + e.getMessage());
                        } finally {
                            if (buffer != null) {
                                buffer.close();
                            }
                        }
                    }

                    @Override
                    public void onFailure(int errorCode) {
                        callback.onError(captureErrorMessage(errorCode));
                    }
                });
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
    }

    @Override
    public void onDestroy() {
        instance = null;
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
