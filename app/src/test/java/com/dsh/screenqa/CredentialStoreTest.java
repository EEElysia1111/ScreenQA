package com.dsh.screenqa;

import static org.junit.Assert.*;

import android.app.Application;
import android.content.SharedPreferences;
import android.os.Looper;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.TextView;

import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;
import org.robolectric.shadows.ShadowLog;
import org.robolectric.shadows.ShadowToast;
import org.robolectric.util.ReflectionHelpers;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

import static java.nio.charset.StandardCharsets.UTF_8;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = {30, 35})
public class CredentialStoreTest {
    private static final String SECRET = "only-synthetic-密钥";
    private static final String ENDPOINT = "https://first.invalid";
    private static final String ID = "credential_id";
    private Application app;
    private SharedPreferences prefs;
    private TestKeys provider;

    @Before public void setup() {
        app = RuntimeEnvironment.getApplication();
        prefs = Prefs.get(app);
        prefs.edit().clear().commit();
        provider = TestKeys.install(app);
        ShadowLog.clear();
    }

    private Path folder() {
        return app.getNoBackupFilesDir().toPath().resolve("credentials");
    }

    private Path record() {
        return folder().resolve(prefs.getString(ID, "missing") + ".gcm");
    }

    private void legacy() {
        prefs.edit().putString("api_key", " " + SECRET + " ").putString("base_url", ENDPOINT)
                .putBoolean("allow_vision", true).putString("future", "untouched").commit();
    }

    private void noLogs() {
        for (var line : ShadowLog.getLogsForTag("ScreenQA")) {
            assertFalse(line.msg.contains(SECRET));
            assertFalse(line.msg.contains("test-private"));
            assertNull(line.throwable);
        }
    }

    @Test public void migratesLegacyOnceAndCanReopenWithoutPlaintext() throws Exception {
        legacy();
        Prefs.Access first = Prefs.access(app);
        assertEquals(SECRET, first.key);
        assertEquals(ENDPOINT, first.endpoint);
        assertFalse(first.failed);
        assertFalse(prefs.contains("api_key"));
        assertFalse(prefs.getAll().toString().contains(SECRET));
        assertEquals("untouched", prefs.getString("future", null));
        assertTrue(Prefs.allowVision(app));
        assertTrue(record().toFile().isFile());
        byte[] file = Files.readAllBytes(record());
        assertFalse(new String(file, UTF_8).contains(SECRET));
        Path initial = record();
        provider.use(app, SharedPreferences.Editor::commit);
        assertEquals(SECRET, Prefs.apiKey(app));
        assertTrue(Prefs.save(app, SECRET, "different", ENDPOINT));
        assertArrayEquals(file, Files.readAllBytes(initial));
        assertEquals(initial, record());
        assertEquals(1, provider.keys.size());
        noLogs();
    }

    @Test public void malformedSettingsDoNotSendTheSavedKeyToADefaultAddressOrBreakRecovery() {
        legacy();
        prefs.edit().putInt("base_url", 12).putInt("model", 3)
                .putString("allow_vision", "true").putString("allow_legacy_trigger", "yes").commit();
        assertTrue(Prefs.access(app).failed);
        assertTrue(prefs.contains("api_key"));
        assertFalse(Prefs.allowVision(app));
        assertFalse(Prefs.allowLegacyTrigger(app));
        assertEquals("deepseek-chat", Prefs.model(app));
        try (var activity = Robolectric.buildActivity(SettingsActivity.class).setup()) {
            TestTasks.settings();
            EditText key = ReflectionHelpers.getField(activity.get(), "keyInput");
            assertTrue(key.isEnabled());
            assertEquals(0, key.length());
        }
        assertFalse(Prefs.save(app, SECRET, "model", "http://example.invalid"));
        assertTrue(Prefs.save(app, "replacement", "model", ENDPOINT));
        assertEquals("replacement", Prefs.apiKey(app));
    }

    @Test public void restoredLegacyWithAnInvalidUrlStaysOfflineUntilExplicitRepair() {
        legacy();
        prefs.edit().putString("base_url", "http://example.invalid").commit();
        assertTrue(Prefs.access(app).failed);
        assertEquals("", Prefs.apiKey(app));
        assertTrue(prefs.contains("api_key"));
        assertFalse(Files.exists(folder()));
    }

    @Test public void noKeyNeedsNoProviderAndBlankLegacyIsRemoved() {
        provider.failCreate = provider.failLoad = true;
        prefs.edit().putString("api_key", "  ").commit();
        assertFalse(Prefs.access(app).failed);
        assertFalse(prefs.contains("api_key"));
        assertTrue(Prefs.save(app, null, "local", null));
        assertFalse(Prefs.hasKey(app));
        assertNull(provider.lastAccess);
        assertFalse(Files.exists(folder()));
    }

    @Test public void protectedRecordIsRotatedAndOnlyVerifiedPriorRecordIsRetired() throws Exception {
        assertTrue(Prefs.save(app, SECRET, "old", ENDPOINT));
        Path old = record();
        Path unrelated = Files.write(folder().resolve("unrelated.gcm"), new byte[]{4});
        assertTrue(Prefs.save(app, "next", "new", ENDPOINT));
        assertFalse(Files.exists(old));
        assertEquals("next", Prefs.apiKey(app));
        Path second = record();
        assertTrue(Prefs.save(app, "next", "new", "https://other.invalid"));
        assertFalse(Files.exists(second));
        Path third = record();
        assertEquals(1, provider.keys.size());
        assertTrue(Prefs.save(app, "", "", ""));
        assertFalse(Files.exists(third));
        assertTrue(provider.keys.isEmpty());
        assertTrue(Files.exists(unrelated));
        assertFalse(prefs.contains(ID));
        assertFalse(prefs.contains("api_key"));
    }

    @Test public void providerUnavailableKeepsLegacyUntouchedAndRetriesLater() {
        legacy();
        Map<String, ?> before = prefs.getAll();
        provider.failCreate = true;
        assertTrue(Prefs.access(app).failed);
        assertEquals("", Prefs.apiKey(app));
        assertFalse(Prefs.save(app, "", "new", ENDPOINT));
        assertEquals(before, prefs.getAll());
        assertFalse(Prefs.vault(app).needsRestart());
        assertFalse(Prefs.save(app, "new", "new", ENDPOINT));
        assertEquals(before, prefs.getAll());
        provider.failCreate = false;
        assertEquals(SECRET, Prefs.apiKey(app));
        assertFalse(prefs.contains("api_key"));
        noLogs();
    }

    @Test public void failedReadbackDoesNotPublishOrKeepNewKey() throws Exception {
        legacy();
        provider.failLoad = true;
        assertTrue(Prefs.access(app).failed);
        assertTrue(prefs.contains("api_key"));
        assertTrue(provider.keys.isEmpty());
        try (var stream = Files.list(folder())) {
            assertEquals(0, stream.count());
        }
        noLogs();
    }

    @Test public void failedSettingsCommitPreservesOldKeyAndBlocksWritesUntilReopen() {
        assertTrue(Prefs.save(app, SECRET, "old", ENDPOINT, "r", "v", true, true));
        Path old = record();
        provider.use(app, editor -> false);
        assertFalse(Prefs.save(app, "next", "new", ENDPOINT));
        assertTrue(Prefs.vault(app).needsRestart());
        assertTrue(Files.exists(old));
        assertFalse(Prefs.hasKey(app));
        assertFalse(Prefs.allowVision(app));
        assertFalse(Prefs.allowLegacyTrigger(app));
        assertFalse(Prefs.save(app, "again", "", ""));
        provider.use(app, SharedPreferences.Editor::commit);
        assertEquals(SECRET, Prefs.apiKey(app));
        assertEquals("old", Prefs.model(app));
    }

    @Test public void ambiguousCommitKeepsBothRecordsAndStopsAllOnlineUse() {
        assertTrue(Prefs.save(app, SECRET, "old", ENDPOINT));
        Path old = record();
        provider.use(app, editor -> {
            editor.commit(); // Simulate a commit that changed the in-memory state before failing.
            throw new IllegalStateException("test-private");
        });
        assertFalse(Prefs.save(app, "changed", "next", ENDPOINT));
        assertNotEquals(old, record());
        assertTrue(Files.exists(old) && Files.exists(record()));
        assertEquals(2, provider.keys.size());
        assertTrue(Prefs.access(app).failed);
        assertEquals("", Prefs.apiKey(app));
        assertFalse(Prefs.save(app, "", "again", ENDPOINT));
        noLogs();
    }

    @Test public void failedMigrationCommitDoesNotRewriteLegacyOrRetryOnRateLimit() {
        legacy();
        Map<String, ?> before = prefs.getAll();
        provider.use(app, editor -> false);
        assertTrue(Prefs.access(app).failed);
        assertTrue(CaptureReceiver.allowByRateLimit(Prefs.rateLimits(app), 120000));
        assertTrue(Prefs.access(app).failed);
        assertEquals(1, provider.keys.size());
        assertEquals(before, prefs.getAll());
    }

    @Test public void damagedOrMissingRecordDoesNotTurnBlankInputIntoDeletion() throws Exception {
        assertTrue(Prefs.save(app, SECRET, "old", ENDPOINT));
        Path old = record();
        byte[] data = Files.readAllBytes(old);
        data[data.length - 1] ^= 1;
        Files.write(old, data);
        assertTrue(Prefs.access(app).failed);
        assertFalse(Prefs.save(app, "", "new", ENDPOINT));
        assertArrayEquals(data, Files.readAllBytes(old));
        data[0] = 2;
        Files.write(old, data);
        assertTrue(Prefs.access(app).failed);
        Files.write(old, new byte[0]);
        assertTrue(Prefs.access(app).failed);
        Files.write(old, new byte[20000]);
        assertTrue(Prefs.access(app).failed);
        Files.delete(old);
        assertTrue(Prefs.access(app).failed);
        assertFalse(Prefs.save(app, "", "new", ENDPOINT));
        assertTrue(Prefs.save(app, "replacement", "new", ENDPOINT));
        assertEquals("replacement", Prefs.apiKey(app));
        assertNotEquals(old, record());
        noLogs();
    }

    @Test public void lostWrappingKeyNeverAutoRegeneratesAndReplacementLeavesOriginal() {
        assertTrue(Prefs.save(app, SECRET, "old", ENDPOINT));
        Path old = record();
        provider.keys.clear();
        assertTrue(Prefs.access(app).failed);
        assertTrue(provider.keys.isEmpty());
        assertTrue(Prefs.save(app, "replacement", "new", ENDPOINT));
        assertTrue(Files.exists(old));
        assertEquals("replacement", Prefs.apiKey(app));
    }

    @Test public void invalidRecordAndConflictingLegacyDoNotReachProvider() {
        for (String id : new String[]{"", "../x", "0".repeat(31), "A".repeat(32)}) {
            prefs.edit().putString(ID, id).commit();
            assertTrue(Prefs.access(app).failed);
        }
        legacy();
        assertTrue(Prefs.access(app).failed);
        assertNull(provider.lastAccess);
        assertTrue(prefs.contains("api_key"));
    }

    @Test public void endpointEditDisablesStoredKeyUntilRestored() {
        assertTrue(Prefs.save(app, SECRET, "old", ENDPOINT));
        prefs.edit().putString("base_url", "https://second.invalid").commit();
        assertTrue(Prefs.access(app).failed);
        assertEquals("", Prefs.apiKey(app));
        prefs.edit().putString("base_url", ENDPOINT).commit();
        assertEquals(SECRET, Prefs.apiKey(app));
    }

    @Test public void invalidStorageAndOversizedSecretsCannotMutateAnySettings() throws Exception {
        assertFalse(Prefs.save(app, "x".repeat(17000), "new", ENDPOINT));
        assertFalse(Prefs.save(app, "\ud800", "new", ENDPOINT));
        assertTrue(provider.keys.isEmpty());
        Files.deleteIfExists(folder());
        Files.write(folder(), "keep".getBytes(UTF_8));
        assertFalse(Prefs.save(app, SECRET, "new", ENDPOINT));
        assertEquals("keep", new String(Files.readAllBytes(folder()), UTF_8));
        assertTrue(prefs.getAll().isEmpty());
    }

    @Test public void cleanupFailureDoesNotReportFailedSaveOrCorruptNewRecord() {
        assertTrue(Prefs.save(app, SECRET, "old", ENDPOINT));
        provider.failRemoval = true;
        assertTrue(Prefs.save(app, "new", "new", ENDPOINT));
        assertEquals("new", Prefs.apiKey(app));
        noLogs();
    }

    @Test public void formLocksDuringReadAndKeyWorkRunsOffMainThread() throws Exception {
        legacy();
        CountDownLatch release = new CountDownLatch(1);
        SettingsActivity.FILES.execute(() -> {
            try { release.await(5, TimeUnit.SECONDS); }
            catch (InterruptedException ex) { Thread.currentThread().interrupt(); }
        });
        try (var activity = Robolectric.buildActivity(SettingsActivity.class).setup()) {
            SettingsActivity s = activity.get();
            EditText key = ReflectionHelpers.getField(s, "keyInput");
            Button save = ReflectionHelpers.getField(s, "saveButton");
            assertFalse(key.isEnabled());
            assertFalse(key.isSaveEnabled());
            assertEquals(View.IMPORTANT_FOR_AUTOFILL_NO, key.getImportantForAutofill());
            assertTrue((s.getWindow().getAttributes().flags & WindowManager.LayoutParams.FLAG_SECURE) != 0);
            assertFalse(save.isEnabled());
            release.countDown();
            TestTasks.settings();
            assertTrue(save.isEnabled());
            assertEquals(SECRET, key.getText().toString());
            assertNotNull(provider.lastAccess);
            assertNotSame(Looper.getMainLooper().getThread(), provider.lastAccess);
            key.setText("next");
            save.performClick();
            assertFalse(save.isEnabled());
            TestTasks.settings();
            assertNotSame(Looper.getMainLooper().getThread(), provider.lastAccess);
            assertEquals("next", Prefs.apiKey(app));
        } finally {
            release.countDown();
            TestTasks.settings();
        }
    }

    @Test public void formShowsFailureAndAllowsExplicitReplacementOnly() {
        assertTrue(Prefs.save(app, SECRET, "old", ENDPOINT));
        Path old = record();
        provider.keys.clear();
        try (var activity = Robolectric.buildActivity(SettingsActivity.class).setup()) {
            SettingsActivity s = activity.get();
            TestTasks.settings();
            TextView hint = ReflectionHelpers.getField(s, "keyHint");
            assertTrue(hint.getText().toString().contains("失败"));
            EditText key = ReflectionHelpers.getField(s, "keyInput");
            Button save = ReflectionHelpers.getField(s, "saveButton");
            save.performClick();
            assertEquals(old, record());
            assertTrue(ShadowToast.getTextOfLatestToast().contains("已保留"));
            provider.failCreate = true;
            key.setText("next");
            save.performClick();
            TestTasks.settings();
            assertEquals(old, record());
            assertTrue(ShadowToast.getTextOfLatestToast().contains("失败"));
            provider.failCreate = false;
            save.performClick();
            TestTasks.settings();
            assertEquals("next", Prefs.apiKey(app));
            assertFalse(hint.getText().toString().contains("失败"));
        }
    }
}
