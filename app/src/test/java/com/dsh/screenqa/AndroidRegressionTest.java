package com.dsh.screenqa;

import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;

import android.app.Application;
import android.content.Intent;
import android.os.Looper;
import android.widget.EditText;

import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;
import org.robolectric.shadows.ShadowLog;
import org.robolectric.util.ReflectionHelpers;

import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Locale;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = {30, 35})
public class AndroidRegressionTest {
    private Application app;
    private File directory;

    @Before public void setUp() {
        app = RuntimeEnvironment.getApplication();
        TestKeys.install(app);
        Prefs.get(app).edit().clear().commit();
        directory = new File(app.getExternalFilesDir(null), "kb");
        LocalKnowledge.refresh(app);
        ShadowLog.clear();
    }

    private void write(String name, String text) throws Exception {
        Files.write(new File(directory, name).toPath(), text.getBytes(StandardCharsets.UTF_8));
    }

    @Test public void firstLaunchCanReachSettingsBeforeOverlayPermission() {
        try (var activity = Robolectric.buildActivity(TriggerActivity.class).setup()) {
            Intent intent = shadowOf(app).getNextStartedActivity();
            assertNotNull("A fresh install must offer permission and key setup", intent);
            assertEquals(SettingsActivity.class.getName(), intent.getComponent().getClassName());
            assertFalse(CapturePipeline.isPending());
        }
    }

    @Test public void visualModelIsEditableAndPersisted() {
        try (var activity = Robolectric.buildActivity(SettingsActivity.class).setup()) {
            SettingsActivity settings = activity.get();
            TestTasks.settings();
            EditText vision = ReflectionHelpers.getField(settings, "visionInput");
            assertEquals("deepseek-flash", vision.getText().toString());
            EditText key = ReflectionHelpers.getField(settings, "keyInput");
            key.setText("test-only");
            vision.setText("  example-vision  ");
            ReflectionHelpers.callInstanceMethod(settings, "save");
            TestTasks.settings();
            assertEquals("example-vision", Prefs.visionModel(app));
        }
    }

    @Test public void localAnswerDoesNotRequireAnApiKey() throws Exception {
        String q = "下列哪个选项属于质数？";
        write("bank.txt", q + "|答案：2");
        QuestionProcessor.processText(app, q);
        TestTasks.answers();
        String value = ReflectionHelpers.getField(OverlayManager.current(), "fullText");
        assertEquals("答案：2\n\n（来自本地题库）", value);
    }

    @Test public void readingProgressMustNeverExposePreviousAnswer() {
        OverlayManager.showAnswer("PRIVATE");
        OverlayManager.showLoading();
        shadowOf(Looper.getMainLooper()).idle();
        String value = ReflectionHelpers.getField(OverlayManager.current(), "fullText");
        assertFalse(value.contains("PRIVATE"));
    }

    @Test public void compactAnswerPreservesMathAndCode() {
        String value = ReflectionHelpers.callStaticMethod(OverlayManager.class, "compact",
                ReflectionHelpers.ClassParameter.from(String.class, "思路如下\n**答案：** a_b > 2 * x，C#"));
        assertEquals("答案： a_b > 2 * x，C#", value);
    }

    @Test public void localeDoesNotChangeQuestionMatching() throws Exception {
        Locale previous = Locale.getDefault();
        try {
            Locale.setDefault(Locale.forLanguageTag("tr-TR"));
            write("notes.txt", "IIIIIIII|answer");
            assertEquals("answer", LocalKnowledge.match(app, "iiiiiiii"));
        } finally {
            Locale.setDefault(previous);
        }
    }

    @Test public void fileBomAndMixedColonsPreserveTwoLineQuestions() throws Exception {
        write("notes.txt",
                "\uFEFF问：请解释时间12:30的表示方式\n答：时刻12:30\n");
        assertEquals("时刻12:30", LocalKnowledge.match(app, "请解释时间12:30的表示方式"));
    }

    @Test public void normalizedPunctuationCannotBecomeACatchAllQuestion() throws Exception {
        write("one.txt", "数！！！！！|wrong");
        assertNull(LocalKnowledge.match(app, "这是另一道数学题"));
    }
}
