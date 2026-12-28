package com.dsh.screenqa;

import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;

import android.app.Application;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.os.Process;

import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;

import org.robolectric.util.ReflectionHelpers;

import java.util.concurrent.atomic.AtomicBoolean;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = {30, 35})
public class CaptureReceiverTest {
    private Application app;
    private SharedPreferences prefs;

    @Before public void setUp() {
        app = RuntimeEnvironment.getApplication();
        TestKeys.install(app);
        prefs = Prefs.rateLimits(app);
        Prefs.get(app).edit().clear().commit();
        prefs.edit().clear().commit();
        CapturePipeline.cancel();
    }

    @Test public void acceptsOnlyIdentityOfInstalledCompanion() {
        int uid = 31001;
        assertFalse(CaptureReceiver.isAllowedSender(app, CaptureReceiver.TAPTAP, uid));
        PackageInfo info = new PackageInfo();
        info.packageName = CaptureReceiver.TAPTAP;
        info.applicationInfo = new ApplicationInfo();
        info.applicationInfo.packageName = info.packageName;
        info.applicationInfo.uid = uid;
        shadowOf(app.getPackageManager()).installPackage(info);
        assertTrue(CaptureReceiver.isAllowedSender(app, CaptureReceiver.TAPTAP, uid));
        assertTrue(CaptureReceiver.isAllowedSender(app, null, uid));
        assertFalse(CaptureReceiver.isAllowedSender(app, CaptureReceiver.TAPTAP, -1));
        assertFalse(CaptureReceiver.isAllowedSender(app, CaptureReceiver.TAPTAP, uid + 1));
        assertFalse(CaptureReceiver.isAllowedSender(app, "other", uid));
        assertFalse(CaptureReceiver.isAllowedSender(app, null, 0));
    }

    @Test public void legacyModeOnlyAcceptsMissingIdentityAndRequiresConsent() {
        assertFalse(CaptureReceiver.isAllowedSender(app, null, -1));
        assertFalse(Prefs.allowVision(app));
        Prefs.save(app, null, "", null, " ", " ", true, true);
        assertTrue(CaptureReceiver.isAllowedSender(app, null, -1));
        assertFalse(CaptureReceiver.isAllowedSender(app, "other", -1));
        assertFalse(CaptureReceiver.isAllowedSender(app, null, 12345));
        Prefs.save(app, " test ", " chat ", " https://example.invalid/ ");
        assertEquals("test", Prefs.apiKey(app));
        assertEquals("chat", Prefs.model(app));
        assertEquals("https://example.invalid/", Prefs.baseUrl(app));
        assertEquals("deepseek-reasoner", Prefs.reasonerModel(app));
        assertEquals("deepseek-flash", Prefs.visionModel(app));
        assertTrue(Prefs.allowLegacyTrigger(app));
        assertTrue(Prefs.allowVision(app));
    }

    @Test public void shellIsNeverAnAuthorizedCompanion() {
        ApplicationInfo info = app.getApplicationInfo();
        int flags = info.flags;
        try {
            info.flags &= ~ApplicationInfo.FLAG_DEBUGGABLE;
            assertFalse(CaptureReceiver.isAllowedSender(app, "com.android.shell", Process.SHELL_UID));
            assertFalse(CaptureReceiver.isAllowedSender(app, null, Process.SHELL_UID));
            info.flags |= ApplicationInfo.FLAG_DEBUGGABLE;
            assertFalse(CaptureReceiver.isAllowedSender(app, "com.android.shell", Process.SHELL_UID));
            assertFalse(CaptureReceiver.isAllowedSender(app, null, Process.SHELL_UID));
            assertFalse(CaptureReceiver.isAllowedSender(app, "com.android.shell", 12345));
            assertFalse(CaptureReceiver.isAllowedSender(app, "other", Process.SHELL_UID));
        } finally {
            info.flags = flags;
        }
    }

    @Test public void exportedEntryRequiresSignaturePermission() throws Exception {
        var pm = app.getPackageManager();
        var receiver = pm.getReceiverInfo(new android.content.ComponentName(app, CaptureReceiver.class), 0);
        assertTrue(receiver.exported);
        assertEquals("com.dsh.screenqa.permission.CAPTURE", receiver.permission);
        var permission = pm.getPermissionInfo(receiver.permission, 0);
        assertEquals(android.content.pm.PermissionInfo.PROTECTION_SIGNATURE, permission.getProtection());
    }

    @Test public void intervalAndWindowBoundariesAreInclusive() {
        long start = 1_000_000L;
        assertTrue(CaptureReceiver.allowByRateLimit(prefs, start));
        assertFalse(CaptureReceiver.allowByRateLimit(prefs, start + 1199));
        for (int i = 1; i < 8; i++) {
            assertTrue(CaptureReceiver.allowByRateLimit(prefs, start + i * 1200L));
        }
        assertFalse(CaptureReceiver.allowByRateLimit(prefs, start + 59999));
        assertTrue(CaptureReceiver.allowByRateLimit(prefs, start + 60000));
        assertFalse(CaptureReceiver.allowByRateLimit(prefs, start + 60000));
    }

    @Test public void malformedCountersRejectTheCurrentRequestThenAllowNormalUse() {
        prefs.edit().putString("trigger_window_count", "bad").putBoolean("other", true).commit();
        assertFalse(CaptureReceiver.allowByRateLimit(prefs, 120000));
        assertFalse(CaptureReceiver.allowByRateLimit(prefs, 120001));
        assertTrue(prefs.getBoolean("other", false));
        assertTrue(CaptureReceiver.allowByRateLimit(prefs, 180000));
    }

    @Test public void wallClockRollbackDoesNotCausePermanentLockout() {
        assertTrue(CaptureReceiver.allowByRateLimit(prefs, 120000));
        assertTrue(CaptureReceiver.allowByRateLimit(prefs, 130000));
        assertTrue(CaptureReceiver.allowByRateLimit(prefs, 125000));
        assertFalse(CaptureReceiver.allowByRateLimit(prefs, 125001));
        assertTrue(CaptureReceiver.allowByRateLimit(prefs, 10000));
    }

    @Test
    public void invalidActionsAndDuplicateTriggersDoNotConsumeQuota() {
        CaptureReceiver receiver = new CaptureReceiver();
        Intent intent = new Intent(CaptureReceiver.ACTION);
        receiver.onReceive(app, null);
        receiver.onReceive(app, new Intent("com.example.invalid"));
        receiver.onReceive(app, intent);
        assertTrue(prefs.getAll().isEmpty());
        Prefs.get(app).edit().putBoolean("allow_legacy_trigger", true).commit();
        AtomicBoolean pending = ReflectionHelpers.getStaticField(CapturePipeline.class, "PENDING");
        pending.set(true);
        try {
            receiver.onReceive(app, intent);
            assertFalse(prefs.contains("trigger_window_count"));
        } finally {
            CapturePipeline.cancel();
        }
        receiver.onReceive(app, intent);
        receiver.onReceive(app, intent);
        assertEquals(1, prefs.getInt("trigger_window_count", 0));
    }
}
