package com.dsh.screenqa;

import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;

import android.app.Application;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.Rect;
import android.os.Looper;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;
import android.widget.TextView;

import com.google.android.gms.tasks.Tasks;
import com.google.mlkit.vision.text.Text;

import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;
import org.robolectric.shadows.ShadowSettings;
import org.robolectric.util.ReflectionHelpers;

import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.Executor;
import java.util.concurrent.TimeUnit;

/** Only synthetic nodes and bitmaps. No access to a device or real display. */
@RunWith(RobolectricTestRunner.class)
@Config(sdk = {30, 35})
public class CapturePipelineTest {
    private static final String PKG = "example.reader";
    private static final String STEM = "下列哪个选项属于质数？";
    private Application app;
    private TestService service;

    public static class TestService extends ScreenCaptureService {
        AccessibilityNodeInfo root;
        List<AccessibilityWindowInfo> windows = new ArrayList<>();
        TakeScreenshotCallback pending;
        Callback frameCallback;
        boolean synthetic;
        boolean omitActiveWindow;
        boolean failRead, failCapture;
        int reads, captures;

        @Override public AccessibilityNodeInfo getRootInActiveWindow() {
            reads++;
            if (failRead) throw new SecurityException("access revoked");
            return root;
        }
        @Override public List<AccessibilityWindowInfo> getWindows() {
            if (omitActiveWindow || root == null || root.getWindow() == null) return windows;
            List<AccessibilityWindowInfo> all = new ArrayList<>(windows);
            AccessibilityWindowInfo active = window(AccessibilityWindowInfo.TYPE_APPLICATION, root);
            shadowOf(active).setId(root.getWindowId());
            shadowOf(active).setDisplayId(root.getWindow().getDisplayId());
            all.add(active);
            return all;
        }
        @Override void captureFrame(Callback callback) {
            if (synthetic) {
                captures++;
                frameCallback = callback;
            } else {
                super.captureFrame(callback);
            }
        }
        @Override public void takeScreenshot(int display, Executor executor, TakeScreenshotCallback cb) {
            captures++;
            if (failCapture) throw new SecurityException("no screenshot permission");
            pending = cb;
        }
    }

    @Before public void setUp() throws Exception {
        app = RuntimeEnvironment.getApplication();
        Prefs.get(app).edit().clear().commit();
        LocalKnowledge.importText(app, new ByteArrayInputStream(
                (STEM + "|答案：2").getBytes(StandardCharsets.UTF_8)));
        LocalKnowledge.refresh(app);
        ShadowSettings.setCanDrawOverlays(true);
        service = Robolectric.buildService(TestService.class).create().get();
        service.onServiceConnected();
        service.root = node(PKG, STEM);
    }

    @After public void tearDown() {
        if (ScreenCaptureService.isConnected()) service.onDestroy();
        OverlayManager.removeAll();
        idle(50);
    }

    private static void idle(int ms) {
        shadowOf(Looper.getMainLooper()).idleFor(ms, TimeUnit.MILLISECONDS);
        TestTasks.answers();
    }

    private static String output() {
        return ReflectionHelpers.getField(OverlayManager.current(), "fullText");
    }

    private static AccessibilityNodeInfo node(String pkg, String text) {
        AccessibilityNodeInfo node = new AccessibilityNodeInfo();
        node.setPackageName(pkg);
        node.setText(text);
        node.setVisibleToUser(true);
        attachWindow(node, 42, 0);
        return node;
    }

    private static void attachWindow(AccessibilityNodeInfo node, int id, int display) {
        AccessibilityWindowInfo info = new AccessibilityWindowInfo();
        shadowOf(info).setType(AccessibilityWindowInfo.TYPE_APPLICATION);
        shadowOf(info).setId(id);
        shadowOf(info).setDisplayId(display);
        shadowOf(node).setAccessibilityWindowInfo(info);
    }

    private static AccessibilityWindowInfo window(int type, AccessibilityNodeInfo root) {
        AccessibilityWindowInfo window = new AccessibilityWindowInfo();
        shadowOf(window).setType(type);
        shadowOf(window).setId(71);
        shadowOf(window).setDisplayId(0);
        shadowOf(window).setRoot(root);
        return window;
    }

    @Test public void invisibleContentIsExcludedEvenWhenHiddenContainerHasVisibleChildren() {
        AccessibilityNodeInfo hidden = node(PKG, "private-hidden-text");
        hidden.setVisibleToUser(false);
        shadowOf(hidden).addChild(node(PKG, "visible"));
        shadowOf(service.root).addChild(hidden);
        assertEquals(STEM + "\nvisible", ScreenCaptureService.extractText());
    }

    @Test public void onlyAnIdentifiedPrimaryDisplayWindowCanTriggerAFullDisplayScreenshot() {
        for (int[] pair : new int[][]{{42, 3}, {-1, 0}}) {
            service.root = node(PKG, "toolbar");
            attachWindow(service.root, pair[0], pair[1]);
            CapturePipeline.start(app);
            idle(2100);
            assertEquals(0, service.captures);
            assertFalse(CapturePipeline.isPending());
        }
        service.root = node(PKG, "toolbar");
        shadowOf(service.root).setAccessibilityWindowInfo(null);
        CapturePipeline.start(app);
        idle(2100);
        assertEquals(0, service.captures);
    }

    @Test public void incompleteWindowListNeverAuthorizesAnImage() {
        service.root = node(PKG, "toolbar");
        service.omitActiveWindow = true;
        for (int i = 0; i < 2; i++) {
            if (i == 1) service.windows.add(window(AccessibilityWindowInfo.TYPE_APPLICATION, node(PKG, "other")));
            CapturePipeline.start(app);
            idle(2200);
            assertEquals(0, service.captures);
            assertFalse(CapturePipeline.isPending());
        }
        service.root = node(PKG, STEM);
        CapturePipeline.start(app);
        idle(300);
        assertTrue(output(), output().contains("答案：2"));
    }

    @Test public void lostWindowAfterScreenshotRecyclesTheFrameAndCancelsOcr() {
        service.synthetic = true;
        service.root = node(PKG, "toolbar");
        CapturePipeline.start(app);
        idle(1800);
        assertEquals(1, service.captures);
        service.omitActiveWindow = true;
        Bitmap frame = Bitmap.createBitmap(120, 180, Bitmap.Config.ARGB_8888);
        frame.eraseColor(Color.WHITE);
        service.frameCallback.onBitmap(frame);
        assertTrue(frame.isRecycled());
        assertFalse(CapturePipeline.isPending());
        assertTrue(output().contains("停止读屏"));
    }

    @Test public void anotherAccessibilityOverlayPreventsAnImage() {
        service.root = node(PKG, "toolbar");
        service.windows.add(window(AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY, node("other", "overlay")));
        CapturePipeline.start(app);
        idle(2200);
        assertFalse(CapturePipeline.isPending());
        assertEquals(0, service.captures);
    }

    @Test public void switchingWindowsInTheSamePackageCancelsCapture() {
        service.root = node(PKG, "toolbar");
        CapturePipeline.start(app);
        idle(1440);
        attachWindow(service.root, 85, 0);
        idle(180);
        assertEquals(0, service.captures);
        assertFalse(CapturePipeline.isPending());
    }

    @Test public void supplementalTextStaysOnTheActiveDisplay() {
        attachWindow(service.root, 42, 3);
        service.windows.add(window(AccessibilityWindowInfo.TYPE_APPLICATION, node(PKG, "private-on-main")));
        assertEquals(STEM, ScreenCaptureService.extractText());
    }

    @Test public void keyboardOrPasswordPopupPreventsImageEvenWhenMainTextIsLong() {
        service.root = node(PKG, "题干".repeat(32) + " A B C D");
        service.windows.add(window(AccessibilityWindowInfo.TYPE_INPUT_METHOD, node("keyboard", "private")));
        CapturePipeline.start(app);
        idle(2100);
        assertEquals(0, service.captures);
        service.windows.clear();
        AccessibilityNodeInfo password = node(PKG, "password");
        password.setPassword(true);
        service.windows.add(window(AccessibilityWindowInfo.TYPE_APPLICATION, password));
        CapturePipeline.start(app);
        idle(2100);
        assertEquals(0, service.captures);
        assertFalse(CapturePipeline.isPending());
    }

    @Test public void readsActiveApplicationInVisualOrderWithoutDuplicates() {
        service.root = node(PKG, "  ");
        AccessibilityNodeInfo first = node(PKG, "title");
        AccessibilityNodeInfo second = node(PKG, "");
        second.setContentDescription("right");
        second.setBoundsInScreen(new Rect(80, 2, 100, 72));
        AccessibilityNodeInfo third = node(PKG, null);
        third.setHintText("last");
        third.setBoundsInScreen(new Rect(10, 50, 100, 75));
        for (AccessibilityNodeInfo item : new AccessibilityNodeInfo[]{third, second, first,
                node(PKG, "title"), node(PKG, "https://example.invalid"),
                node(PKG, "www.example.invalid"), node(PKG, "data:text/html,html"),
                node(PKG, "data:image/png;base64,a")}) {
            shadowOf(service.root).addChild(item);
        }
        service.windows.add(window(AccessibilityWindowInfo.TYPE_INPUT_METHOD, node(PKG, "keyboard")));
        service.windows.add(window(AccessibilityWindowInfo.TYPE_APPLICATION, node("other", "private")));
        service.windows.add(window(AccessibilityWindowInfo.TYPE_APPLICATION, node(PKG, "another")));
        assertEquals("title\nanother\nright\nlast", ScreenCaptureService.extractText());
    }

    @Test public void ignoredPackagesAndPasswordNodesCannotFallBackToScreenshot() {
        for (String pkg : new String[]{"com.dsh.screenqa", "com.android.systemui", "com.miui.home",
                "com.android.settings", "com.google.android.googlequicksearchbox", "vendor.Launcher"}) {
            service.root = node(pkg, STEM);
            assertNull(ScreenCaptureService.extractText());
        }
        service.root = node(PKG, STEM);
        AccessibilityNodeInfo password = node(PKG, "private");
        password.setPassword(true);
        shadowOf(service.root).addChild(password);
        assertNull(ScreenCaptureService.extractText());
        CapturePipeline.start(app);
        idle(2000);
        assertFalse(CapturePipeline.isPending());
        assertEquals(0, service.captures);
        assertFalse(output().contains("private"));
        assertFalse(output().contains("答案：2"));
        service.failRead = true;
        assertNull(ScreenCaptureService.extractText());
    }

    @Test public void stableTextUsesOfflineBankAndSkipsScreenshot() {
        CapturePipeline.start(app);
        idle(120);
        assertTrue(CapturePipeline.isPending());
        assertFalse(output().contains("答案：2"));
        idle(120);
        assertFalse(CapturePipeline.isPending());
        assertEquals(0, service.captures);
        assertTrue(output(), output().contains("答案：2"));
    }

    @Test public void changedTextMustSettleAgainAndNewCaptureCancelsOldPolls() {
        service.root.setText("请简述动植物区别的主要特征？");
        CapturePipeline.start(app);
        idle(120);
        service.root.setText(STEM);
        idle(120);
        assertTrue(CapturePipeline.isPending());
        CapturePipeline.start(app);
        idle(120);
        assertTrue(CapturePipeline.isPending());
        idle(120);
        assertEquals(4, service.reads);
        assertTrue(output().contains("答案：2"));
    }

    @Test public void waitsForSettingsAndQuickSettingsPanelToDisappear() {
        for (String pkg : new String[]{"com.dsh.screenqa", "com.android.systemui"}) {
            service.root = node(pkg, "ignored");
            CapturePipeline.start(app);
            idle(120);
            service.root = node(PKG, STEM);
            idle(240);
            assertTrue(pkg + " " + output(), output().contains("答案：2"));
        }
    }

    @Test public void missingPermissionsOrDisconnectedServiceNeverRead() {
        ShadowSettings.setCanDrawOverlays(false);
        CapturePipeline.start(app);
        idle(2000);
        assertFalse(CapturePipeline.isPending());
        assertEquals(0, service.reads);
        ShadowSettings.setCanDrawOverlays(true);
        service.onDestroy();
        CapturePipeline.start(app);
        assertTrue(output().contains("无障碍服务未启用"));
        assertFalse(CapturePipeline.isPending());
        assertFalse(ScreenCaptureService.isConnected());
        assertEquals("", ScreenCaptureService.extractText());
        List<String> errors = new ArrayList<>();
        ScreenCaptureService.capture(new ScreenCaptureService.Callback() {
            @Override public void onBitmap(Bitmap b) { fail(); }
            @Override public void onError(String message) { errors.add(message); }
        });
        assertEquals(1, errors.size());
    }

    @Test public void permissionRevocationWhilePollingStopsBeforeAnswer() {
        CapturePipeline.start(app);
        idle(120);
        ShadowSettings.setCanDrawOverlays(false);
        idle(120);
        assertFalse(CapturePipeline.isPending());
        assertFalse(output().contains("答案：2"));
        assertEquals(1, service.reads);
    }

    @Test public void changingForegroundAppDuringPollingStopsRequest() {
        CapturePipeline.start(app);
        idle(120);
        service.root = node("other.reader", STEM);
        idle(2000);
        assertFalse(CapturePipeline.isPending());
        assertEquals(0, service.captures);
        assertFalse(output().contains("答案：2"));
    }

    @Test public void noIdentifiableWindowNeverCausesAnUnscopedScreenshot() {
        for (AccessibilityNodeInfo root : new AccessibilityNodeInfo[]{null, node(null, "")}) {
            service.root = root;
            CapturePipeline.start(app);
            idle(2000);
            assertEquals(0, service.captures);
            assertFalse(CapturePipeline.isPending());
        }
    }

    @Test public void emptyTreeWaitsBeforeCaptureAndRejectsSecureWindows() {
        service.root = node(PKG, "toolbar");
        CapturePipeline.start(app);
        idle(1619);
        assertEquals(0, service.captures);
        assertTrue(CapturePipeline.isPending());
        idle(1);
        assertEquals(1, service.captures);
        service.pending.onFailure(ScreenCaptureService.ERROR_TAKE_SCREENSHOT_SECURE_WINDOW);
        assertFalse(CapturePipeline.isPending());
        assertTrue(output(), output().contains("禁止截屏"));
    }

    @Test public void missingOptionsStartsOcrEarlyAndCloseCancelsCallback() {
        service.root.setText(STEM + "\nA\nB\nC\nD");
        CapturePipeline.start(app);
        idle(240);
        TextView pill = ReflectionHelpers.getField(OverlayManager.current(), "pill");
        idle(100);
        assertNull(pill.getParent());
        idle(80);
        assertEquals(1, service.captures);
        OverlayManager.removeAll();
        service.pending.onFailure(1);
        assertFalse(CapturePipeline.isPending());
        assertEquals("", output());
    }

    @Test public void changingAppsBetweenLastReadAndCaptureCancelsScreenshot() {
        service.root = node(PKG, "toolbar");
        CapturePipeline.start(app);
        idle(1440);
        service.root = node("other.reader", "private");
        idle(180);
        assertEquals(0, service.captures);
        assertFalse(CapturePipeline.isPending());
    }

    @Test public void passwordAppearingDuringCaptureDelayStopsIt() {
        service.root = node(PKG, "toolbar");
        CapturePipeline.start(app);
        idle(1440);
        service.root.setPassword(true);
        idle(180);
        assertEquals(0, service.captures);
        assertFalse(CapturePipeline.isPending());
    }

    @Test public void closingBeforeCaptureOrLosingServiceCancelsDelayedWork() {
        service.root = node(PKG, "toolbar");
        CapturePipeline.start(app);
        idle(1440);
        OverlayManager.removeAll();
        idle(300);
        assertEquals(0, service.captures);
        CapturePipeline.start(app);
        service.onDestroy();
        idle(2000);
        assertEquals(0, service.captures);
        assertFalse(CapturePipeline.isPending());
    }

    @Test public void platformRejectionAlwaysReleasesPendingAndExplainsErrors() {
        service.root.setText(STEM + "\nＡ Ｂ Ｃ Ｄ");
        service.failCapture = true;
        CapturePipeline.start(app);
        idle(420);
        assertFalse(CapturePipeline.isPending());
        assertTrue(output(), output().contains("拒绝截屏"));
        service.failCapture = false;
        String[] parts = {"内部错误", "截屏权限", "太频繁", "显示设备", "窗口无效", "禁止截屏", "7"};
        for (int i = 0; i < parts.length; i++) {
            CapturePipeline.start(app);
            idle(1200);
            service.pending.onFailure(i + 1);
            assertFalse(CapturePipeline.isPending());
            assertTrue(output(), output().contains(parts[i]));
        }
    }

    @Test public void blackFramesIgnoreSystemBarsButNotContent() {
        assertFalse(ScreenCaptureService.isBlackFrame(null));
        Bitmap small = Bitmap.createBitmap(4, 4, Bitmap.Config.ARGB_8888);
        assertFalse(ScreenCaptureService.isBlackFrame(small));
        small.recycle();
        Bitmap image = Bitmap.createBitmap(200, 300, Bitmap.Config.ARGB_8888);
        image.eraseColor(Color.BLACK);
        for (int x = 0; x < image.getWidth(); x++) image.setPixel(x, 0, Color.WHITE);
        assertTrue(ScreenCaptureService.isBlackFrame(image));
        for (int y = 140; y < 156; y++) {
            for (int x = 80; x < 120; x++) image.setPixel(x, y, Color.WHITE);
        }
        assertFalse(ScreenCaptureService.isBlackFrame(image));
        image.eraseColor(Color.GRAY);
        assertFalse(ScreenCaptureService.isBlackFrame(image));
        image.recycle();
    }

    @Test public void blackPageWithThreeButtonNavigationIsNotOfferedToOcr() {
        // One third of the observed 1080 x 1920 display with a 114 px navigation bar.
        Bitmap image = Bitmap.createBitmap(360, 640, Bitmap.Config.ARGB_8888);
        image.eraseColor(Color.BLACK);
        int[] strip = new int[360 * 38];
        java.util.Arrays.fill(strip, Color.WHITE);
        image.setPixels(strip, 0, 360, 0, 602, 360, 38);
        assertTrue(ScreenCaptureService.isBlackFrame(image));
        image.setPixels(strip, 0, 360, 0, 300, 360, 5);
        assertFalse(ScreenCaptureService.isBlackFrame(image));
        image.recycle();
    }

    @Test public void landscapeSystemBarIsExcludedOnlyWhenReportedByTheSystem() {
        Bitmap image = Bitmap.createBitmap(640, 360, Bitmap.Config.ARGB_8888);
        image.eraseColor(Color.BLACK);
        int[] strip = new int[84 * 360];
        java.util.Arrays.fill(strip, Color.WHITE);
        image.setPixels(strip, 0, 84, 556, 0, 84, 360);
        assertFalse(ScreenCaptureService.isBlackFrame(image, android.graphics.Insets.NONE));
        assertTrue(ScreenCaptureService.isBlackFrame(image, android.graphics.Insets.of(0, 0, 84, 0)));
        assertTrue(ScreenCaptureService.isBlackFrame(image, android.graphics.Insets.of(0, 360, 0, 0)));
        image.recycle();
        assertFalse(ScreenCaptureService.isBlackFrame(image));
    }

    private void requestFrame() {
        service.synthetic = true;
        service.root = node(PKG, STEM + " A B C D");
        CapturePipeline.start(app);
        int before = service.captures;
        idle(420);
        if (service.captures == before) idle(750);
        assertEquals(before + 1, service.captures);
        assertNotNull(service.frameCallback);
    }

    private static Bitmap deliverFrame(TestService service, int color) {
        Bitmap b = Bitmap.createBitmap(80, 96, Bitmap.Config.ARGB_8888);
        b.eraseColor(color);
        service.frameCallback.onBitmap(b);
        idle(1);
        return b;
    }

    @Test public void splitScreenAndForeignNodesCannotBeIncludedInScreenshot() {
        service.root = node(PKG, "button");
        service.windows.add(window(AccessibilityWindowInfo.TYPE_APPLICATION, node("foreign", "other")));
        CapturePipeline.start(app);
        idle(2000);
        assertEquals(0, service.captures);
        assertFalse(CapturePipeline.isPending());
        shadowOf(service.root).addChild(node("foreign", "private"));
        assertNull(ScreenCaptureService.extractText());
    }

    @Test public void cancelledOrChangedWindowReleasesIncomingFrame() {
        requestFrame();
        OverlayManager.removeAll();
        assertTrue(deliverFrame(service, Color.WHITE).isRecycled());
        assertEquals("", output());
        requestFrame();
        service.root = node("other", STEM);
        assertTrue(deliverFrame(service, Color.WHITE).isRecycled());
        assertFalse(CapturePipeline.isPending());
        assertFalse(output().contains("答案：2"));
    }

    @Test public void consecutiveCapturesRespectThePlatformIntervalEvenAcrossTriggers() {
        requestFrame();
        int limit = android.os.Build.VERSION.SDK_INT == 30 ? 1000 : 333;
        assertEquals(1, service.captures);
        assertTrue(deliverFrame(service, Color.BLACK).isRecycled());
        idle(limit - 1);
        assertEquals("screenshot retry was too early", 1, service.captures);
        idle(750);
        assertEquals(2, service.captures);
        CapturePipeline.start(app);
        idle(300);
        assertEquals(2, service.captures);
        OverlayManager.removeAll();
        idle(1300);
        assertEquals(2, service.captures);
    }

    @Test public void blackFrameRetriesAreBoundedAndNeverStartOcr() {
        requestFrame();
        for (int i = 1; i <= 3; i++) {
            assertEquals(i, service.captures);
            assertTrue(deliverFrame(service, Color.BLACK).isRecycled());
            idle(1200);
        }
        assertEquals(3, service.captures);
        assertTrue(output(), output().contains("黑"));
        assertFalse(CapturePipeline.isPending());
    }

    @Test public void usableFrameReleasesPendingAndNewTextMaySatisfyRequestLocally() {
        requestFrame();
        service.root = node(PKG, STEM);
        assertTrue(deliverFrame(service, Color.WHITE).isRecycled());
        assertFalse(CapturePipeline.isPending());
        assertTrue(output(), output().contains("答案：2"));
        assertEquals(1, service.captures);
    }

    @Test public void unusableOcrRetriesAtMostThreeTimesAndCanBeInterrupted() {
        QuestionProcessor.OcrEngine original =
                ReflectionHelpers.getStaticField(QuestionProcessor.class, "ocrEngine");
        QuestionProcessor.OcrEngine empty = image ->
                Tasks.forResult(new Text("", Collections.emptyList()));
        ReflectionHelpers.setStaticField(QuestionProcessor.class, "ocrEngine", empty);
        try {
            requestFrame();
            for (int i = 1; i <= 3; i++) {
                assertEquals(i, service.captures);
                assertTrue(deliverFrame(service, Color.WHITE).isRecycled());
                idle(1200);
            }
            assertTrue(output(), output().contains("没有识别到题目文字"));
            assertEquals(3, service.captures);
            assertFalse(CapturePipeline.isPending());
            requestFrame();
            deliverFrame(service, Color.WHITE);
            service.onInterrupt();
            idle(1500);
            assertEquals(4, service.captures);
            assertEquals("", output());
            assertFalse(CapturePipeline.isPending());
        } finally {
            ReflectionHelpers.setStaticField(QuestionProcessor.class, "ocrEngine", original);
        }
    }
}
