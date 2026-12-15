package com.dsh.screenqa;

import android.accessibilityservice.AccessibilityService;
import android.graphics.Bitmap;
import android.graphics.ColorSpace;
import android.graphics.Rect;
import android.hardware.HardwareBuffer;
import android.os.Build;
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
                        callback.onError("系统拒绝截屏，错误码 " + errorCode);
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
