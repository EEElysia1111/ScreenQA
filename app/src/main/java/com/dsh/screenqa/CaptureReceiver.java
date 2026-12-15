package com.dsh.screenqa;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Build;

public class CaptureReceiver extends BroadcastReceiver {

    public static final String ACTION = "com.dsh.screenqa.CAPTURE";

    /**
     * 允许触发截屏的发送方：
     * - com.kieronquinn.app.taptap：TapTap 补丁版（正常使用）
     * - com.android.shell：adb shell am broadcast，用于开发和自测
     * 只在 Android 14+ 能校验（BroadcastReceiver#getSentFromPackage）。
     */
    private static final String[] ALLOWED_SENDERS = {
            "com.kieronquinn.app.taptap",
            "com.android.shell"
    };

    /** 两次触发的最小间隔。 */
    private static final long MIN_INTERVAL_MS = 1200L;
    /** 限流窗口长度。 */
    private static final long WINDOW_MS = 60_000L;
    /** 每个窗口内最多触发次数。 */
    private static final int MAX_PER_WINDOW = 8;

    private static final String KEY_LAST = "trigger_last_ms";
    private static final String KEY_WINDOW_START = "trigger_window_start_ms";
    private static final String KEY_WINDOW_COUNT = "trigger_window_count";

    @Override
    public void onReceive(Context context, Intent intent) {
        if (!ACTION.equals(intent.getAction())) {
            return;
        }
        if (!isAllowedSender()) {
            return;
        }
        Context app = context.getApplicationContext();
        if (!allowByRateLimit(app)) {
            return;
        }
        if (CapturePipeline.isPending()) {
            // A capture is already waiting for text; bail out instead of restarting.
            return;
        }
        CapturePipeline.start(app);
    }

    /**
     * Android 14 起广播可以拿到发送方包名，只放行 TapTap 补丁与 adb shell。
     * 更低版本没有可靠 API，只能依赖限流，见 SECURITY.md 的已知限制。
     */
    private boolean isAllowedSender() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            return true;
        }
        String sender = getSentFromPackage();
        if (sender == null) {
            return false;
        }
        for (String allowed : ALLOWED_SENDERS) {
            if (allowed.equals(sender)) {
                return true;
            }
        }
        return false;
    }

    /** 1.2 秒冷却 + 每分钟上限，限制被其他应用滥用时的消耗。 */
    private boolean allowByRateLimit(Context app) {
        SharedPreferences prefs = Prefs.get(app);
        long now = System.currentTimeMillis();

        long last = prefs.getLong(KEY_LAST, 0L);
        if (now - last < MIN_INTERVAL_MS) {
            return false;
        }

        long windowStart = prefs.getLong(KEY_WINDOW_START, 0L);
        int count = prefs.getInt(KEY_WINDOW_COUNT, 0);
        if (now - windowStart > WINDOW_MS) {
            windowStart = now;
            count = 0;
        }
        if (count >= MAX_PER_WINDOW) {
            return false;
        }

        prefs.edit()
                .putLong(KEY_LAST, now)
                .putLong(KEY_WINDOW_START, windowStart)
                .putInt(KEY_WINDOW_COUNT, count + 1)
                .apply();
        return true;
    }
}
