package com.dsh.screenqa;

import android.content.Context;
import android.graphics.Bitmap;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;

import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Full capture pipeline shared by the broadcast trigger, the quick-settings tile
 * and the transparent trigger activity.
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

    private CapturePipeline() {
    }

    /** True while the pipeline is still waiting for text; ignore duplicate triggers. */
    public static boolean isPending() {
        return PENDING.get();
    }

    public static void start(Context context) {
        final Context app = context.getApplicationContext();
        appContext = app;
        OverlayManager.setContext(app);
        final int generation = GENERATION.incrementAndGet();
        OCR_STARTED.set(false);
        PENDING.set(true);
        nodePolls = 0;
        captureTries = 0;
        lastNodeText = "";
        stableCount = 0;
        OverlayManager.showLoading();
        if (!ScreenCaptureService.isConnected()) {
            PENDING.set(false);
            OverlayManager.showError(
                    "无障碍服务未启用。\n打开 ScreenQA 设置 → 开启「无障碍服务」，然后再按一次。");
            return;
        }
        MAIN.postDelayed(() -> pollNode(generation), POLL_MS);
    }

    private static void pollNode(int generation) {
        if (generation != GENERATION.get()) {
            return;
        }
        nodePolls++;
        String text = ScreenCaptureService.extractText();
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
        OverlayManager.hideForCapture();
        MAIN.postDelayed(() -> {
            if (generation != GENERATION.get()) {
                return;
            }
            ScreenCaptureService.capture(new ScreenCaptureService.Callback() {
                @Override
                public void onBitmap(Bitmap bitmap) {
                    if (generation != GENERATION.get()) {
                        bitmap.recycle();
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
                                    "当前页面禁止截屏：系统截到的画面是黑的，无法用 OCR 识别。\n"
                                            + "如果这个应用只是防截图、题目文字还能被无障碍读取，通常仍可识别；\n"
                                            + "若它同时屏蔽了无障碍文本（或题目是图片），就只能换用允许截屏的页面了。");
                        }
                        return;
                    }
                    Log.i(TAG, "captured bitmap " + bitmap.getWidth() + "x" + bitmap.getHeight()
                            + " try=" + captureTries);
                    // OCR/vision is now running; the pipeline is no longer "waiting for
                    // text", so release PENDING here. Otherwise a successful OCR capture
                    // would leave PENDING stuck true and block later broadcast triggers
                    // (the app icon still worked because TriggerActivity bypasses it).
                    PENDING.set(false);
                    QuestionProcessor.process(appContext, bitmap, () -> {
                        if (generation != GENERATION.get()) {
                            return;
                        }
                        if (captureTries < MAX_CAPTURE_TRIES) {
                            Log.i(TAG, "OCR found no usable text, retrying capture");
                            MAIN.postDelayed(() -> scheduleCapture(generation), RETRY_DELAY_MS);
                        } else {
                            OverlayManager.showError(
                                    "没有识别到题目文字。\n可能页面还在加载、题目在图片里，或当前页面被遮挡。\n"
                                            + "稍等片刻再按一次；若反复失败，请把当前页面截图发给我。");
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
        }, PRE_CAPTURE_MS);
    }
}
