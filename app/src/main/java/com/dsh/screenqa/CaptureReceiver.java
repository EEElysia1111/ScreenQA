package com.dsh.screenqa;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.os.Build;
import android.util.Log;

public class CaptureReceiver extends BroadcastReceiver {

    private static final String TAG = "ScreenQA";
    public static final String ACTION = "com.dsh.screenqa.CAPTURE";

    static final String TAPTAP = "com.kieronquinn.app.taptap";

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
        if (intent == null || !ACTION.equals(intent.getAction())) {
            return;
        }
        Context app = context.getApplicationContext();
        String sender = null;
        int senderUid = -1;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            sender = getSentFromPackage();
            senderUid = getSentFromUid();
        }
        if (!isAllowedSender(app, sender, senderUid) || CapturePipeline.isPending()) {
            return;
        }
        if (!allowByRateLimit(Prefs.rateLimits(app), System.currentTimeMillis())) {
            Log.i(TAG, "capture broadcast ignored: rate limited");
            return;
        }
        CapturePipeline.start(app);
    }

    // The manifest enforces same-signature permission on every API level.
    // Anonymous senders also require explicit consent. Known senders must match
    // the installed companion, including in debuggable builds.
    static boolean isAllowedSender(Context app, String sender, int uid) {
        if (sender == null && uid < 0) {
            return Prefs.allowLegacyTrigger(app);
        }
        if (uid <= 0 || (sender != null && !TAPTAP.equals(sender))) {
            return false;
        }
        try {
            return app.getPackageManager().getPackageUid(TAPTAP, 0) == uid;
        } catch (PackageManager.NameNotFoundException | SecurityException e) {
            return false;
        }
    }

    static boolean allowByRateLimit(SharedPreferences prefs, long now) {
        long last;
        long windowStart;
        int count;
        try {
            last = prefs.getLong(KEY_LAST, 0L);
            windowStart = prefs.getLong(KEY_WINDOW_START, 0L);
            count = prefs.getInt(KEY_WINDOW_COUNT, 0);
        } catch (ClassCastException damagedCounters) {
            // Reject this trigger and start a full, limited window. The next
            // window recovers without resetting unrelated user settings.
            prefs.edit().putLong(KEY_LAST, now).putLong(KEY_WINDOW_START, now)
                    .putInt(KEY_WINDOW_COUNT, MAX_PER_WINDOW).apply();
            return false;
        }
        if (last > 0 && now >= last && now - last < MIN_INTERVAL_MS) {
            return false;
        }

        if (windowStart <= 0 || now < last || now < windowStart || now - windowStart >= WINDOW_MS) {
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
