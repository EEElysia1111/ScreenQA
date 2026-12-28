package com.dsh.screenqa;

import android.content.Context;
import android.graphics.Bitmap;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.util.Log;

import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Full capture pipeline shared by the broadcast trigger, the quick-settings tile
 * and the explicit action in SettingsActivity.
 *
 * <p>Strategy: wait adaptively for the page to settle, prefer the accessibility
 * tree (no screenshot needed, no overlay interference), and only fall back to
 * OCR when the tree has no usable text. Before OCR the overlay pill is hidden so
 * the captured frame only contains the question page.
 */
public final class CapturePipeline {

    private static final String TAG = "ScreenQA";
    private static final Handler MAIN = new Handler(Looper.getMainLooper());

    private static final long POLL_MS = 120L;
    /** Consecutive identical usable reads required to consider the page settled. */
    private static final int STABLE_READS = 2;
    private static final int MAX_NODE_POLLS = 12;      // 12 * 120 ms ≈ 1.44 s
    private static final long PRE_CAPTURE_MS = 180L;
    private static final long RETRY_DELAY_MS = 500L;
    private static final int MAX_CAPTURE_TRIES = 3;

    private static final AtomicInteger GENERATION = new AtomicInteger(0);
    private static final AtomicBoolean OCR_STARTED = new AtomicBoolean(false);
    private static final AtomicBoolean PENDING = new AtomicBoolean(false);

    // Main-thread-only state.
    private static int nodePolls;
    private static int captureTries;
    private static String lastNodeText = "";
    private static int stableCount;
    private static Context appContext;
    private static String activePackage;
    private static int activeWindowId;

    private CapturePipeline() {
    }

    /** True while the pipeline is still waiting for text; ignore duplicate triggers. */
    public static boolean isPending() {
        return PENDING.get();
    }

    public static void cancel() {
        GENERATION.incrementAndGet();
        QuestionProcessor.cancel();
        OCR_STARTED.set(false);
        PENDING.set(false);
        lastNodeText = "";
        activePackage = null;
    }

    public static void start(Context context) {
        cancel();
        final Context app = context.getApplicationContext();
        appContext = app;
        final int generation = GENERATION.get();
        if (!Settings.canDrawOverlays(app)) {
            OverlayManager.showError("请先授予悬浮窗权限。");
            return;
        }
        PENDING.set(true);
        nodePolls = 0;
        captureTries = 0;
        lastNodeText = "";
        stableCount = 0;
        OverlayManager.showLoading();
        if (!ScreenCaptureService.isConnected()) {
            PENDING.set(false);
            OverlayManager.showError(app.getString(R.string.accessibility_disconnected));
            return;
        }
        MAIN.postDelayed(() -> pollNode(generation), POLL_MS);
    }

    private static void pollNode(int generation) {
        if (generation != GENERATION.get()) {
            return;
        }
        nodePolls++;
        ScreenCaptureService.WindowText current = readTarget(false);
        if (current == ScreenCaptureService.WindowText.WAIT && activePackage == null
                && nodePolls < MAX_NODE_POLLS) {
            MAIN.postDelayed(() -> pollNode(generation), POLL_MS);
            return;
        }
        if (current == null || current == ScreenCaptureService.WindowText.WAIT) {
            stopOnWindowChange();
            return;
        }
        if (activePackage == null) {
            activePackage = current.packageName;
            activeWindowId = current.windowId;
        }
        String text = current.text;
        boolean usable = QuestionProcessor.isUsable(text);
        // Option letters in the tree but no option texts (学习通-style pages):
        // polling will not make the texts appear, so go to OCR right away — the
        // screenshot still contains them.
        boolean missingOptionTexts = !usable && QuestionProcessor.lacksOptionTexts(text);
        if (usable || missingOptionTexts) {
            if (text.equals(lastNodeText)) {
                stableCount++;
            } else {
                lastNodeText = text;
                stableCount = 1;
            }
            if (stableCount >= STABLE_READS) {
                if (usable) {
                    PENDING.set(false);
                    lastNodeText = "";
                    QuestionProcessor.processText(appContext, text);
                } else {
                    Log.i(TAG, "node text has option letters without option texts, falling back to OCR");
                    startOcr(generation);
                }
                return;
            }
        } else {
            lastNodeText = "";
            stableCount = 0;
        }
        if (nodePolls < MAX_NODE_POLLS) {
            MAIN.postDelayed(() -> pollNode(generation), POLL_MS);
        } else {
            Log.i(TAG, "accessibility tree has no usable text after " + nodePolls
                    + " polls, falling back to OCR");
            startOcr(generation);
        }
    }

    private static ScreenCaptureService.WindowText readTarget(boolean forImage) {
        if (!Settings.canDrawOverlays(appContext)) {
            return null;
        }
        ScreenCaptureService.WindowText read = ScreenCaptureService.readWindow(forImage);
        if (read == null || (forImage && !read.canCapture)) {
            return null;
        }
        if (activePackage != null && (!activePackage.equals(read.packageName)
                || activeWindowId != read.windowId)) {
            return null;
        }
        return read;
    }

    private static void stopOnWindowChange() {
        cancel();
        OverlayManager.showError("权限或窗口发生变化，或当前页面不适合识别。已停止读屏。");
    }

    private static void startOcr(int generation) {
        if (generation != GENERATION.get()) {
            return;
        }
        if (!OCR_STARTED.compareAndSet(false, true)) {
            return;
        }
        scheduleCapture(generation);
    }

    private static void scheduleCapture(int generation) {
        if (generation != GENERATION.get()) {
            return;
        }
        captureTries++;
        PENDING.set(true);
        lastNodeText = "";
        if (!OverlayManager.hideForCapture()) {
            cancel();
            OverlayManager.showError("悬浮窗未能隐藏，已停止截屏。请关闭悬浮窗后重试。");
            return;
        }
        long delay = Math.max(PRE_CAPTURE_MS, ScreenCaptureService.remainingCooldownMs());
        MAIN.postDelayed(() -> {
            if (generation != GENERATION.get()) {
                return;
            }
            if (readTarget(true) == null) {
                stopOnWindowChange();
                return;
            }
            ScreenCaptureService.capture(new ScreenCaptureService.Callback() {
                @Override
                public void onBitmap(Bitmap bitmap) {
                    if (generation != GENERATION.get()) {
                        bitmap.recycle();
                        return;
                    }
                    ScreenCaptureService.WindowText current = readTarget(true);
                    if (current == null) {
                        bitmap.recycle();
                        stopOnWindowChange();
                        return;
                    }
                    if (ScreenCaptureService.isBlackFrame(bitmap)) {
                        bitmap.recycle();
                        Log.i(TAG, "captured frame is all black (FLAG_SECURE?), try="
                                + captureTries);
                        if (captureTries < MAX_CAPTURE_TRIES) {
                            Log.i(TAG, "black frame, retrying capture");
                            MAIN.postDelayed(() -> scheduleCapture(generation), RETRY_DELAY_MS);
                        } else {
                            PENDING.set(false);
                            OverlayManager.showError(
                                    "截到的画面为黑屏，已停止识别。\n"
                                            + "页面可能禁止截屏或尚未显示内容，请在允许截屏且内容清晰的页面使用。");
                        }
                        return;
                    }
                    Log.i(TAG, "captured bitmap " + bitmap.getWidth() + "x" + bitmap.getHeight()
                            + " try=" + captureTries);
                    // A new trigger may replace an OCR job. Its callbacks check the request id.
                    PENDING.set(false);
                    QuestionProcessor.processFrame(appContext, bitmap, current.text, () -> {
                        if (generation != GENERATION.get()) {
                            return;
                        }
                        if (captureTries < MAX_CAPTURE_TRIES) {
                            Log.i(TAG, "OCR found no usable text, retrying capture");
                            PENDING.set(true);
                            MAIN.postDelayed(() -> scheduleCapture(generation), RETRY_DELAY_MS);
                        } else {
                            OverlayManager.showError(
                                    "没有识别到题目文字。\n可能页面还在加载、题目在图片里，或当前页面被遮挡。\n"
                                            + "请确认内容清晰后再试。");
                        }
                    });
                }

                @Override
                public void onError(String message) {
                    if (generation != GENERATION.get()) {
                        return;
                    }
                    PENDING.set(false);
                    OverlayManager.showError(message);
                }
            });
        }, delay);
    }
}
