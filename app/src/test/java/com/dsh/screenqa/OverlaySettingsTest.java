package com.dsh.screenqa;

import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;

import android.app.Activity;
import android.app.Application;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.graphics.Insets;
import android.graphics.Rect;
import android.net.Uri;
import android.os.Build;
import android.os.Looper;
import android.provider.Settings;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.view.WindowMetrics;
import android.view.accessibility.AccessibilityWindowInfo;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;
import org.robolectric.shadows.ShadowSettings;
import org.robolectric.shadows.ShadowToast;
import org.robolectric.util.ReflectionHelpers;

import java.io.ByteArrayInputStream;
import java.lang.reflect.Proxy;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.concurrent.atomic.AtomicReference;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = {30, 35})
public class OverlaySettingsTest {
    private Application app;

    @Before public void setUp() {
        app = RuntimeEnvironment.getApplication();
        TestKeys.install(app);
        Prefs.get(app).edit().clear().commit();
        ShadowSettings.setCanDrawOverlays(true);
        OverlayManager.removeAll();
        LocalKnowledge.refresh(app);
    }

    @After public void tearDown() {
        OverlayManager.removeAll();
        idle();
    }

    private static void idle() {
        TestTasks.settings();
    }

    private static <T> T overlay(String name) {
        return ReflectionHelpers.getField(OverlayManager.current(), name);
    }

    private static TextView find(View v, String prefix) {
        if (v instanceof TextView && ((TextView) v).getText().toString().startsWith(prefix)) {
            return (TextView) v;
        }
        if (v instanceof ViewGroup) {
            ViewGroup group = (ViewGroup) v;
            for (int i = 0; i < group.getChildCount(); i++) {
                TextView result = find(group.getChildAt(i), prefix);
                if (result != null) return result;
            }
        }
        return null;
    }

    private static void click(View root, String prefix) {
        TextView button = find(root, prefix);
        assertNotNull(prefix, button);
        assertTrue(prefix, button.performClick());
        idle();
    }

    @Test public void answerCanBeExpandedCopiedClosedAndReopenedWithoutStaleState() {
        String value = "开头\n> **答案：** 3 * 2 = 6\n解析：示例";
        OverlayManager.showAnswer(value);
        idle();
        TextView pill = overlay("pill");
        assertEquals("答案： 3 * 2 = 6", pill.getText().toString());
        pill.performClick();
        idle();
        TextView body = overlay("cardBody");
        assertEquals(value, body.getText().toString());
        View card = overlay("card");
        assertNotNull(card.getParent());
        click(card, "复制");
        ClipboardManager clipboard = (ClipboardManager) app.getSystemService(Context.CLIPBOARD_SERVICE);
        assertEquals(value, clipboard.getPrimaryClip().getItemAt(0).getText().toString());
        click(card, "设置");
        Intent opening = shadowOf(app).getNextStartedActivity();
        assertEquals(SettingsActivity.class.getName(), opening.getComponent().getClassName());
        click(card, "收起");
        assertNull(card.getParent());
        assertNotNull(pill.getParent());
        OverlayManager.showThinking(true);
        OverlayManager.expand();
        idle();
        assertTrue(body.getText().toString().contains("思考"));
        assertFalse(body.getText().toString().contains("示例"));
        click(card, "×");
        assertNull(overlay("cardBody"));
        assertNull(overlay("card"));
        assertNull(overlay("pill"));
        OverlayManager.showAnswer("新结果");
        OverlayManager.expand();
        idle();
        TextView newBody = overlay("cardBody");
        assertNotSame(body, newBody);
        assertEquals("新结果", newBody.getText().toString());
    }

    @Test public void cardDragCannotLoseCloseButtonBeyondDisplayBounds() {
        OverlayManager.showAnswer("text");
        OverlayManager.expand();
        idle();
        LinearLayout card = overlay("card");
        View header = card.getChildAt(0);
        for (int delta : new int[]{9999, -9999}) {
            sendTouch(header, MotionEvent.ACTION_DOWN, 1);
            sendTouch(header, MotionEvent.ACTION_MOVE, delta);
            sendTouch(header, MotionEvent.ACTION_UP, delta);
            WindowManager.LayoutParams params = overlay("cardParams");
            int width = app.getResources().getDisplayMetrics().widthPixels;
            int height = app.getResources().getDisplayMetrics().heightPixels;
            assertTrue(Math.abs(params.x) <= (width - params.width) / 2);
            assertTrue(params.y >= 0 && params.y + params.height <= height);
        }
    }

    private void installMetrics(Rect bounds, Insets edges) throws Exception {
        WindowManager real = app.getSystemService(WindowManager.class);
        WindowInsets insets = new WindowInsets.Builder()
                .setInsetsIgnoringVisibility(WindowInsets.Type.statusBars(),
                        Insets.of(0, edges.top, 0, 0))
                .setInsetsIgnoringVisibility(WindowInsets.Type.navigationBars(),
                        Insets.of(edges.left, 0, edges.right, edges.bottom)).build();
        // The legacy Robolectric SDK only has the two-argument constructor.
        WindowMetrics metrics = Build.VERSION.SDK_INT >= 34
                ? new WindowMetrics(bounds, insets, 1f)
                : WindowMetrics.class.getConstructor(Rect.class, WindowInsets.class)
                        .newInstance(bounds, insets);
        WindowManager fake = (WindowManager) Proxy.newProxyInstance(WindowManager.class.getClassLoader(),
                new Class<?>[]{WindowManager.class}, (p, method, args) ->
                        method.getName().equals("getCurrentWindowMetrics") ? metrics : method.invoke(real, args));
        ReflectionHelpers.setField(OverlayManager.current(), "windowManager", fake);
    }

    private static AccessibilityWindowInfo topWindow(int type, int display, int width, int bottom) {
        AccessibilityWindowInfo window = new AccessibilityWindowInfo();
        shadowOf(window).setDisplayId(display);
        shadowOf(window).setType(type);
        shadowOf(window).setBoundsInScreen(new Rect(0, 0, width, bottom));
        return window;
    }

    @Test public void statusBarTouchAreaCanExceedTopInsetAfterColdStart() throws Exception {
        ScreenCaptureService service = Robolectric.buildService(ScreenCaptureService.class).create().get();
        service.onServiceConnected();
        try {
            // Measured on Android 11 after a cold reboot. Even the tappable inset
            // reported 57 px while System UI intercepted the top 145 px.
            int system = AccessibilityWindowInfo.TYPE_SYSTEM;
            shadowOf(service).setWindows(Arrays.asList(
                    topWindow(system, 0, 1080, 145),
                    topWindow(system, 1, 1080, 250),
                    topWindow(system, 0, 720, 310),
                    topWindow(system, 0, 1080, 1920),
                    topWindow(AccessibilityWindowInfo.TYPE_APPLICATION, 0, 1080, 400)));
            installMetrics(new Rect(0, 0, 1080, 1920), Insets.of(0, 57, 0, 114));
            OverlayManager.showError("no image");
            idle();
            WindowManager.LayoutParams pill = overlay("pillParams");
            assertTrue("pill under status bar", 57 + pill.y >= 145);
            assertTrue("unrelated windows or double insets", 57 + pill.y < 190);
            OverlayManager.expand();
            idle();
            WindowManager.LayoutParams card = overlay("cardParams");
            assertTrue(57 + card.y >= 145);
            LinearLayout view = overlay("card");
            View header = view.getChildAt(0);
            for (int pos : new int[]{9999, -9999}) {
                sendTouch(header, MotionEvent.ACTION_DOWN, 1);
                sendTouch(header, MotionEvent.ACTION_MOVE, pos);
                sendTouch(header, MotionEvent.ACTION_UP, pos);
                assertTrue(57 + card.y + card.height <= 1920 - 114);
                assertTrue(57 + card.y >= 145);
            }
            assertEquals(145, 57 + card.y);
            click(view, "收起");
            assertTrue(57 + ((WindowManager.LayoutParams) overlay("pillParams")).y >= 145);
        } finally {
            service.onDestroy();
        }
    }

    @Test public void recheckSystemTouchAreaWhenShadeClosesOnExistingViews() throws Exception {
        ScreenCaptureService service = Robolectric.buildService(ScreenCaptureService.class).create().get();
        service.onServiceConnected();
        try {
            int system = AccessibilityWindowInfo.TYPE_SYSTEM;
            shadowOf(service).setWindows(Arrays.asList(topWindow(system, 0, 1080, 1920)));
            installMetrics(new Rect(0, 0, 1080, 1920), Insets.of(0, 57, 0, 114));
            OverlayManager.showLoading();
            OverlayManager.expand();
            idle();
            View prior = overlay("card");
            TextView body = overlay("cardBody");
            WindowManager.LayoutParams pill = overlay("pillParams");
            assertTrue(pill.y < 40);
            shadowOf(service).setWindows(Arrays.asList(topWindow(system, 0, 1080, 145)));
            OverlayManager.showAnswer("fresh");
            idle();
            assertTrue(pill.y + 57 >= 145);
            OverlayManager.expand();
            idle();
            assertNotSame(prior, overlay("card"));
            assertNull(prior.getParent());
            assertEquals("", body.getText().toString());
            assertEquals("fresh", ((TextView) overlay("cardBody")).getText().toString());
            assertTrue(((WindowManager.LayoutParams) overlay("cardParams")).y + 57 >= 145);
        } finally {
            service.onDestroy();
        }
    }

    @Test public void normalStatusBarIsNotCountedTwice() throws Exception {
        ScreenCaptureService service = Robolectric.buildService(ScreenCaptureService.class).create().get();
        service.onServiceConnected();
        try {
            shadowOf(service).setWindows(Arrays.asList(
                    topWindow(AccessibilityWindowInfo.TYPE_SYSTEM, 0, 1080, 145)));
            installMetrics(new Rect(0, 0, 1080, 1920), Insets.of(0, 145, 0, 114));
            OverlayManager.showAnswer("ok");
            idle();
            WindowManager.LayoutParams pill = overlay("pillParams");
            assertTrue(pill.y >= 0 && pill.y < 40);
            OverlayManager.expand();
            idle();
            WindowManager.LayoutParams card = overlay("cardParams");
            assertTrue(card.y >= 0 && card.y < 40);
        } finally {
            service.onDestroy();
        }
    }

    @Test @Config(qualifiers = "w800dp-h450dp-land-mdpi")
    public void landscapeBarsAndCutoutCannotClipTheCloseButtonEvenAfterDragging() throws Exception {
        int avoid = WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout();
        for (int side : new int[]{0, 1}) {
            OverlayManager.removeAll();
            final Insets edges = side == 0 ? Insets.of(57, 28, 48, 0) : Insets.of(48, 28, 57, 0);
            installMetrics(new Rect(0, 0, 800, 450), edges);
            OverlayManager.showAnswer("answer");
            OverlayManager.expand();
            idle();
            WindowManager.LayoutParams params = overlay("cardParams");
            int available = 800 - edges.left - edges.right;
            assertEquals(available - 24, params.width);
            assertEquals(avoid, params.getFitInsetsTypes() & avoid);
            assertTrue(params.isFitInsetsIgnoringVisibility());
            LinearLayout card = overlay("card");
            View header = card.getChildAt(0);
            for (int delta : new int[]{9999, -9999}) {
                sendTouch(header, MotionEvent.ACTION_DOWN, 1);
                sendTouch(header, MotionEvent.ACTION_MOVE, delta);
                sendTouch(header, MotionEvent.ACTION_UP, delta);
                assertTrue(Math.abs(params.x) * 2 + params.width <= available);
                assertTrue(params.y >= 0 && params.y + params.height <= 450 - edges.top);
            }
            click(card, "×");
            assertNull(overlay("card"));
        }
    }

    @Test public void draggingTheTitleReachesHeaderAndDoesNotCollapseOnRelease() {
        OverlayManager.showAnswer("answer");
        OverlayManager.expand();
        idle();
        LinearLayout card = overlay("card");
        LinearLayout header = (LinearLayout) card.getChildAt(0);
        int width = app.getResources().getDisplayMetrics().widthPixels;
        header.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
                View.MeasureSpec.makeMeasureSpec(500, View.MeasureSpec.AT_MOST));
        header.layout(0, 0, width, header.getMeasuredHeight());
        TextView title = (TextView) header.getChildAt(0);
        assertTrue(title.getWidth() > 0);
        int x = title.getLeft() + title.getWidth() / 2;
        int y = title.getTop() + title.getHeight() / 2;
        WindowManager.LayoutParams params = overlay("cardParams");
        int original = params.y;
        for (int action : new int[]{MotionEvent.ACTION_DOWN, MotionEvent.ACTION_MOVE, MotionEvent.ACTION_UP}) {
            MotionEvent event = MotionEvent.obtain(0, 150, action, x,
                    y + (action == MotionEvent.ACTION_DOWN ? 0 : 200), 0);
            try {
                header.dispatchTouchEvent(event);
            } finally {
                event.recycle();
            }
        }
        idle();
        assertTrue("title intercepted the drag", params.y > original);
        assertNotNull(card.getParent());
    }

    @Test public void layoutRefreshKeepsOnlyTheVisibleStateAndReleasesStaleContent() {
        OverlayManager.showAnswer("answer");
        OverlayManager.expand();
        idle();
        TextView previous = overlay("cardBody");
        app.onConfigurationChanged(app.getResources().getConfiguration());
        idle();
        assertEquals("", previous.getText().toString());
        TextView body = overlay("cardBody");
        assertNotSame(previous, body);
        assertEquals("answer", body.getText().toString());
        OverlayManager.collapse();
        app.onConfigurationChanged(app.getResources().getConfiguration());
        idle();
        assertNotNull(((TextView)overlay("pill")).getParent());
        assertNull(overlay("card"));
        assertTrue(OverlayManager.hideForCapture());
        app.onConfigurationChanged(app.getResources().getConfiguration());
        idle();
        assertNull(overlay("pill"));
        assertNull(overlay("card"));
        OverlayManager.removeAll();
        OverlayManager.expand();
        OverlayManager.collapse();
        idle();
        assertNull(overlay("pill"));
        assertNull(overlay("card"));
    }

    private static void sendTouch(View v, int action, int pos) {
        MotionEvent event = MotionEvent.obtain(0, 1, action, pos, pos, 0);
        try {
            v.dispatchTouchEvent(event);
        } finally {
            event.recycle();
        }
    }

    @Test public void compactHandlesEmptyFirstLineEmbeddedAnswerAndLongText() {
        String[][] samples = {{null, "已出结果 · 点开"}, {"\n\n初步思路\n第二行", "初步思路"},
                {"引言 最终答案: B", "答案: B"}, {"题".repeat(55), "题".repeat(40) + "…"}};
        for (String[] sample : samples) {
            OverlayManager.showAnswer(sample[0]);
            assertEquals(sample[1], (String) overlay("compactText"));
        }
    }

    @Test public void settingFormRejectsInvalidOnlineAddressAndAllowsSwitchToOffline() {
        Prefs.save(app, "saved", "m", "https://example.invalid");
        try (var c = Robolectric.buildActivity(SettingsActivity.class).setup()) {
            SettingsActivity s = c.get();
            idle();
            assertTrue((s.getWindow().getAttributes().flags & WindowManager.LayoutParams.FLAG_SECURE) != 0);
            View root = s.getWindow().getDecorView();
            EditText url = ReflectionHelpers.getField(s, "baseInput");
            url.setText("http://example.invalid");
            CheckBox vision = ReflectionHelpers.getField(s, "allowVision");
            CheckBox compat = ReflectionHelpers.getField(s, "allowLegacyTrigger");
            vision.setChecked(true);
            compat.setChecked(true);
            click(root, "保存");
            idle();
            assertEquals("https://example.invalid", Prefs.baseUrl(app));
            assertFalse(Prefs.allowVision(app));
            url.setText("https://second.invalid");
            click(root, "保存");
            idle();
            assertTrue(Prefs.allowVision(app));
            assertTrue(Prefs.allowLegacyTrigger(app));
            EditText key = ReflectionHelpers.getField(s, "keyInput");
            key.setText(" ");
            click(root, "保存");
            idle();
            assertFalse(Prefs.hasKey(app));
            click(root, "测试 DeepSeek");
            assertTrue(ShadowToast.getTextOfLatestToast().contains("API Key"));
        }
    }

    @Test public void settingsActionsOpenExpectedSystemScreensAndRequirePermissions() {
        try (var c = Robolectric.buildActivity(SettingsActivity.class).setup()) {
            SettingsActivity s = c.get();
            idle();
            View root = s.getWindow().getDecorView();
            click(root, "返回上一页");
            assertFalse(CapturePipeline.isPending());
            assertFalse(s.isFinishing());
            TextView status = ReflectionHelpers.getField(s, "statusView");
            assertTrue(status.getText().toString().contains("若已开启"));
            assertTrue(ShadowToast.getTextOfLatestToast().contains("未连接"));
            ShadowSettings.setCanDrawOverlays(false);
            click(root, "返回上一页");
            assertTrue(ShadowToast.getTextOfLatestToast().contains("悬浮窗权限"));
            ShadowSettings.setCanDrawOverlays(true);
            click(root, "授予悬浮窗");
            assertEquals(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                    shadowOf(app).getNextStartedActivity().getAction());
            click(root, "打开无障碍");
            assertEquals(Settings.ACTION_ACCESSIBILITY_SETTINGS, shadowOf(app).getNextStartedActivity().getAction());
            click(root, "打开 TapTap");
            assertEquals(CaptureReceiver.TAPTAP, shadowOf(app).getNextStartedActivity().getComponent().getPackageName());
            OverlayManager.showLoading();
            click(root, "关闭当前悬浮窗");
            assertNull(overlay("pill"));
        }
    }

    @Test public void documentPickerImportsContentUrisAndReportsSkippedInput() {
        try (var c = Robolectric.buildActivity(SettingsActivity.class).setup()) {
            SettingsActivity s = c.get();
            idle();
            click(s.getWindow().getDecorView(), "导入知识库");
            var request = shadowOf(s).getNextStartedActivityForResult();
            assertEquals(Intent.ACTION_OPEN_DOCUMENT, request.intent.getAction());
            assertTrue(request.intent.getBooleanExtra(Intent.EXTRA_ALLOW_MULTIPLE, false));
            Uri good = Uri.parse("content://example.invalid/document/123");
            String q = "下面哪个选项正确";
            shadowOf(app.getContentResolver()).registerInputStream(good,
                    new ByteArrayInputStream((q + "|选项乙").getBytes(StandardCharsets.UTF_8)));
            ClipData clip = ClipData.newRawUri("item", good);
            clip.addItem(new ClipData.Item(Uri.parse("file:///ignored.txt")));
            Intent data = new Intent();
            data.setClipData(clip);
            s.onActivityResult(request.requestCode, Activity.RESULT_CANCELED, data);
            assertNull(LocalKnowledge.match(app, q));
            s.onActivityResult(request.requestCode, Activity.RESULT_OK, data);
            idle();
            assertEquals("选项乙", LocalKnowledge.match(app, q));
            assertTrue(ShadowToast.getTextOfLatestToast().contains("跳过 1"));
        }
    }

    @Test public void importStreamIsReadOffTheUiThread() {
        try (var c = Robolectric.buildActivity(SettingsActivity.class).setup()) {
            SettingsActivity settings = c.get();
            Uri file = Uri.parse("content://example.invalid/document/slow");
            AtomicReference<Thread> reader = new AtomicReference<>();
            ByteArrayInputStream tracked = new ByteArrayInputStream(
                    "题库中的一个问题|ok".getBytes(StandardCharsets.UTF_8)) {
                @Override public synchronized int read(byte[] dest, int off, int length) {
                    reader.set(Thread.currentThread());
                    return super.read(dest, off, length);
                }
            };
            shadowOf(app.getContentResolver()).registerInputStream(file, tracked);
            settings.onActivityResult(200, Activity.RESULT_OK, new Intent().setData(file));
            idle();
            assertEquals("ok", LocalKnowledge.match(app, "题库中的一个问题"));
            assertNotNull(reader.get());
            assertNotSame(Looper.getMainLooper().getThread(), reader.get());
        }
    }

    @Test public void finishedActivityDoesNotDisplayAStaleImportResult() {
        String before = ShadowToast.getTextOfLatestToast();
        try (var c = Robolectric.buildActivity(SettingsActivity.class).setup()) {
            Uri file = Uri.parse("content://example.invalid/document/late");
            shadowOf(app.getContentResolver()).registerInputStream(file,
                    new ByteArrayInputStream("后台导入的题目|ok".getBytes(StandardCharsets.UTF_8)));
            c.get().onActivityResult(200, Activity.RESULT_OK, new Intent().setData(file));
            c.get().finish();
            idle();
            assertEquals("ok", LocalKnowledge.match(app, "后台导入的题目"));
            assertEquals(before, ShadowToast.getTextOfLatestToast());
        }
    }

    @Test public void quickSettingsTileChecksServiceBeforeReading() {
        // Only exercise the click. Robolectric's ShadowTileService is not a
        // ShadowService, so a framework-owned destroy is not simulated here.
        ScreenQaTileService tile = new ScreenQaTileService() {
            @Override public Context getApplicationContext() { return app; }
        };
        tile.onClick();
        idle();
        assertFalse(CapturePipeline.isPending());
        assertTrue(((String) overlay("fullText")).contains("无障碍服务未启用"));
    }
}
