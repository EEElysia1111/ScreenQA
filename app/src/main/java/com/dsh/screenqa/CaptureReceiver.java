package com.dsh.screenqa;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Process;
import android.util.Log;

public class CaptureReceiver extends BroadcastReceiver {

    private static final String TAG = "ScreenQA";
    public static final String ACTION = "com.dsh.screenqa.CAPTURE";

    /**
     * 允许触发截屏的发送方：
     * - com.kieronquinn.app.taptap：TapTap 补丁版（正常使用）
     * - com.android.shell：adb shell am broadcast，用于开发和自测
     * 只在 Android 14+ 能校验（BroadcastReceiver#getSentFromPackage）。
     *
     * <p>注意：Android 17 起发送方必须显式通过
     * {@code BroadcastOptions.setShareIdentityEnabled(true)} 才会共享身份，
     * 默认 getSentFromPackage() 返回 null、getSentFromUid() 返回 -1。
     * TapTap 补丁版没有开启共享，所以拿不到身份时放行（见 isAllowedSender）。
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
        Context app = context.getApplicationContext();
        String sender = null;
        int senderUid = -1;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            sender = getSentFromPackage();
            senderUid = getSentFromUid();
        }
        boolean allowed = isAllowedSender(app, sender, senderUid);
        Log.i(TAG, "capture broadcast sender=" + sender + " uid=" + senderUid
                + " allowed=" + allowed + " pending=" + CapturePipeline.isPending());
        if (!allowed) {
            Log.i(TAG, "capture broadcast ignored: sender not allowed");
            return;
        }
        if (!allowByRateLimit(app)) {
            Log.i(TAG, "capture broadcast ignored: rate limited");
            return;
        }
        if (CapturePipeline.isPending()) {
            // A capture is already waiting for text; bail out instead of restarting.
            Log.i(TAG, "capture broadcast ignored: pipeline busy");
            return;
        }
        Log.i(TAG, "capture broadcast accepted");
        CapturePipeline.start(app);
    }

    /**
     * Android 14 起广播可以拿到发送方包名，只放行 TapTap 补丁与 adb shell。
     * 更低版本没有可靠 API，只能依赖限流，见 SECURITY.md 的已知限制。
     *
     * <p>Android 17 起身份默认不共享（发送方未调用
     * BroadcastOptions#setShareIdentityEnabled(true) 时包名为 null、UID 为 -1），
     * 真实 TapTap 广播就属于这种情况；此时无法区分发送方，只能放行，
     * 由频率限制与管线去重兜底。拿得到身份时仍按白名单校验。
     */
    private boolean isAllowedSender(Context app, String sender, int senderUid) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            return true;
        }
        if (sender == null && senderUid <= 0) {
            return true;
        }
        if (sender != null) {
            for (String allowed : ALLOWED_SENDERS) {
                if (allowed.equals(sender)) {
                    return true;
                }
            }
        }
        return isAllowedUid(app, senderUid);
    }

    private boolean isAllowedUid(Context app, int uid) {
        if (uid <= 0) {
            return false;
        }
        if (uid == Process.SHELL_UID) {
            return true;
        }
        try {
            int taptapUid = app.getPackageManager()
                    .getPackageUid("com.kieronquinn.app.taptap", 0);
            return uid == taptapUid;
        } catch (PackageManager.NameNotFoundException e) {
            return false;
        }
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
