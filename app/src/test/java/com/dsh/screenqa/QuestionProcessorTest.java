package com.dsh.screenqa;

import static org.junit.Assert.*;

import android.app.Application;
import android.content.Context;
import android.content.ContextWrapper;
import android.graphics.Bitmap;
import android.os.Looper;

import com.google.android.gms.tasks.Task;
import com.google.android.gms.tasks.TaskCompletionSource;
import com.google.android.gms.tasks.Tasks;
import com.google.mlkit.vision.text.Text;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;
import org.robolectric.shadows.ShadowLog;
import org.robolectric.util.ReflectionHelpers;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Function;

/** Real routing, OCR task completion, HTTP JSON and UI callbacks with synthetic inputs. */
@RunWith(RobolectricTestRunner.class)
@Config(sdk = {30, 35})
public class QuestionProcessorTest {
    private static final String STEM = "下列哪个选项属于质数？";
    private static final String FIGURE = "请根据下图判断哪项是正确的？";
    private static final String LONG = "请简述牛顿第一定律的内容。";
    private static final String ANSWER = "答案：模拟响应";
    private final BlockingQueue<Integer> codes = new LinkedBlockingQueue<>();
    private final BlockingQueue<String> replies = new LinkedBlockingQueue<>();
    private final BlockingQueue<String> requests = new LinkedBlockingQueue<>();
    private final List<Integer> widths = new ArrayList<>();
    private final AtomicInteger connects = new AtomicInteger();
    private DeepSeekClient.ConnectionFactory original;
    private QuestionProcessor.OcrEngine originalOcr;
    private Application app;

    private class Stub extends HttpURLConnection {
        private final ByteArrayOutputStream output = new ByteArrayOutputStream();

        Stub(URL url) {
            super(url);
            connects.incrementAndGet();
        }
        @Override public void connect() {}
        @Override public void disconnect() {
            requests.add(new String(output.toByteArray(), StandardCharsets.UTF_8));
        }
        @Override public boolean usingProxy() { return false; }
        @Override public OutputStream getOutputStream() { return output; }
        @Override public int getResponseCode() {
            Integer code = codes.poll();
            return code == null ? 200 : code;
        }
        @Override public InputStream getInputStream() {
            String answer = replies.poll();
            String json = "{\"choices\":[{\"message\":{\"content\":"
                    + JSONObject.quote(answer == null ? ANSWER : answer) + "}}]}";
            return new ByteArrayInputStream(json.getBytes(StandardCharsets.UTF_8));
        }
    }

    @Before public void setUp() {
        app = RuntimeEnvironment.getApplication();
        TestKeys.install(app);
        LocalKnowledge.refresh(app);
        configure(false);
        OverlayManager.removeAll();
        ShadowLog.clear();
        originalOcr = ReflectionHelpers.getStaticField(QuestionProcessor.class, "ocrEngine");
        original = ReflectionHelpers.getStaticField(DeepSeekClient.class, "connectionFactory");
        DeepSeekClient.ConnectionFactory factory = Stub::new;
        ReflectionHelpers.setStaticField(DeepSeekClient.class, "connectionFactory", factory);
    }

    @After public void tearDown() {
        OverlayManager.removeAll();
        ReflectionHelpers.setStaticField(DeepSeekClient.class, "connectionFactory", original);
        ReflectionHelpers.setStaticField(QuestionProcessor.class, "ocrEngine", originalOcr);
    }

    private void configure(boolean vision) {
        Prefs.save(app, "fake", "chat", "https://example.invalid", "reasoner", "vision", vision, false);
    }

    private void knowledge(String text) throws IOException {
        LocalKnowledge.importText(app, new ByteArrayInputStream(text.getBytes(StandardCharsets.UTF_8)));
    }

    private static String output() {
        return ReflectionHelpers.getField(OverlayManager.current(), "fullText");
    }

    private static void idle() { TestTasks.answers(); }

    private JSONObject next() throws Exception {
        String request = requests.poll(5, TimeUnit.SECONDS);
        assertNotNull("missing request, current UI = " + output(), request);
        idle();
        return new JSONObject(request);
    }

    private static Object content(JSONObject request) throws Exception {
        return request.getJSONArray("messages").getJSONObject(1).get("content");
    }

    private void stubOcr(Function<Integer, Task<Text>> response) {
        QuestionProcessor.OcrEngine fake = image -> {
            widths.add(image.getWidth());
            return response.apply(widths.size());
        };
        ReflectionHelpers.setStaticField(QuestionProcessor.class, "ocrEngine", fake);
    }

    private static Text recognized(String text) {
        return new Text(text, Collections.emptyList());
    }

    private static Bitmap frame() {
        return Bitmap.createBitmap(100, 200, Bitmap.Config.ARGB_8888);
    }

    @Test public void separatesQuestionsFromChromeAndMissingOptions() {
        for (String t : new String[]{null, "", " \t", "主页 更多选项", "A B C D", "ABC", "1+"}) {
            assertFalse(t, QuestionProcessor.isUsable(t));
            assertFalse(t, QuestionProcessor.hasEnoughText(t));
        }
        for (String t : new String[]{"123 = 321", "What is gravity?", "下面这个空格需要填写（ ）",
                LONG, STEM, "光合作用的原料有___", "文".repeat(45),
                "有两项可以供大家参考\nＡ．大\nＢ、 小"}) {
            assertTrue(t, QuestionProcessor.isUsable(t));
        }
        for (String t : new String[]{STEM + "\nA\nB\nC\nD", STEM + "\nＡ Ｂ Ｃ Ｄ"}) {
            assertTrue(QuestionProcessor.lacksOptionTexts(t));
            assertFalse(QuestionProcessor.isUsable(t));
        }
        for (String t : new String[]{null, "", "A B C D", STEM + " A A A A",
                STEM + " A B Charles D", STEM + "\nA. 二\nB. 四\nC. 六\nD. 八",
                STEM + "\nA 二\nB 四\nC 六\nD 八", "ABCD是四个字母吗？",
                STEM + "\nＡ：甲\nＢ）乙", STEM + "\nA B C D."}) {
            assertFalse(t, QuestionProcessor.lacksOptionTexts(t));
        }
        for (String t : new String[]{"120＝123", "What is water?", STEM, "文".repeat(18), "题目一二三___"}) {
            assertTrue(t, QuestionProcessor.hasEnoughText(t));
        }
    }

    @Test public void shortEquationsAcceptedByClassifierReachTheModel() throws Exception {
        assertTrue(QuestionProcessor.isUsable("1+2="));
        QuestionProcessor.processText(app, "1+2=");
        assertFalse(output(), output().contains("没有识别到足够"));
        assertTrue(content(next()).toString().contains("1+2="));
    }

    @Test public void localMatchWinsBeforeAnyUploadAndLogsExcludeQuestion() throws Exception {
        knowledge(STEM + "|local-secret");
        QuestionProcessor.processText(app, "打开主页 打开新的标签页 查看 3 个标签页 有更新。更多选项\n" + STEM);
        idle();
        assertTrue(output().startsWith("答案：local-secret"));
        assertEquals(0, connects.get());
        for (ShadowLog.LogItem item : ShadowLog.getLogsForTag("ScreenQA")) {
            assertFalse(item.msg.contains(STEM) || item.msg.contains("local-secret"));
        }
    }

    @Test public void localLookupDoesNotReadFilesOnTheUiThread() throws Exception {
        knowledge(STEM + "|local");
        AtomicReference<Thread> lastReader = new AtomicReference<>();
        ContextWrapper tracked = new ContextWrapper(app) {
            @Override public Context getApplicationContext() { return this; }
            @Override public File getExternalFilesDir(String type) {
                lastReader.set(Thread.currentThread());
                return super.getExternalFilesDir(type);
            }
        };
        QuestionProcessor.processText(tracked, STEM);
        idle();
        assertTrue(output(), output().contains("local"));
        assertNotNull(lastReader.get());
        assertNotSame(Looper.getMainLooper().getThread(), lastReader.get());
        assertEquals(0, connects.get());
    }

    @Test public void referenceDisablesRemoteSearchAndExcludesNeighbor() throws Exception {
        knowledge("相关资料：" + STEM + " 素数的概念");
        knowledge("无关文件 PRIVATE");
        QuestionProcessor.processText(app, STEM);
        JSONObject body = next();
        assertFalse(body.has("tools"));
        assertTrue(content(body).toString().contains("素数的概念"));
        assertFalse(content(body).toString().contains("PRIVATE"));
        assertEquals(ANSWER, output());
    }

    @Test public void choiceQuestionsUseChatEvenWithBlanksOrFullWidthLetters() throws Exception {
        for (String question : new String[]{"选择题 " + STEM + "___", "判断题 " + LONG,
                "多选题 " + LONG, "单选题 " + LONG, LONG + "\nＡ．正确\nＢ、错误"}) {
            QuestionProcessor.processText(app, question);
            JSONObject body = next();
            assertEquals("chat", body.getString("model"));
            assertEquals(2048, body.getInt("max_tokens"));
            assertTrue(body.has("tools"));
            assertEquals(ANSWER, output());
        }
    }

    @Test public void reasonerFallsBackOnceWithSameContent() throws Exception {
        codes.add(404);
        QuestionProcessor.processText(app, LONG);
        JSONObject first = next();
        assertEquals("reasoner", first.getString("model"));
        assertEquals(4096, first.getInt("max_tokens"));
        JSONObject retry = next();
        assertEquals("chat", retry.getString("model"));
        assertEquals(content(first), content(retry));
        assertEquals(ANSWER, output());
        assertEquals(2, connects.get());
    }

    @Test public void neverReplaysAuthErrorsOrSameModel() throws Exception {
        codes.add(401);
        QuestionProcessor.processText(app, LONG);
        next();
        assertTrue(output().contains("401"));
        Prefs.save(app, "fake", "chat", "https://example.invalid", "chat");
        codes.add(404);
        QuestionProcessor.processText(app, LONG);
        next();
        assertTrue(output().contains("404"));
        assertEquals(2, connects.get());
    }

    @Test public void staleQueuedErrorDoesNotStartFallbackOrReopenOverlay() throws Exception {
        codes.add(404);
        QuestionProcessor.processText(app, LONG);
        assertNotNull(requests.poll(5, TimeUnit.SECONDS));
        OverlayManager.removeAll();
        idle();
        assertEquals("", output());
        assertEquals(1, connects.get());
    }

    @Test public void visionIsOptInAndInsufficientImageAnswerRetriesWithText() throws Exception {
        Bitmap first = frame();
        QuestionProcessor.processFrame(app, first, FIGURE, null);
        idle();
        assertTrue(first.isRecycled());
        assertTrue(content(next()) instanceof String);
        configure(true);
        knowledge("这是相关参考资料 " + FIGURE);
        replies.add("信息不足");
        Bitmap image = Bitmap.createBitmap(1180, 200, Bitmap.Config.ARGB_8888);
        QuestionProcessor.processFrame(app, image, FIGURE, null);
        idle();
        assertTrue(image.isRecycled());
        JSONObject vision = next();
        assertEquals("vision", vision.getString("model"));
        assertFalse(vision.has("tools"));
        JSONArray parts = (JSONArray) content(vision);
        assertTrue(parts.getJSONObject(0).getString("text").contains("相关参考资料"));
        assertTrue(parts.getJSONObject(1).getJSONObject("image_url").getString("url")
                .startsWith("data:image/jpeg;base64,"));
        JSONObject text = next();
        assertTrue(content(text).toString().contains(FIGURE));
        assertFalse(text.has("tools"));
        assertEquals(ANSWER, output());
    }

    @Test public void successfulFigureAnswerDoesNotTriggerASecondUpload() throws Exception {
        configure(true);
        QuestionProcessor.processFrame(app, frame(), FIGURE, null);
        assertEquals("vision", next().getString("model"));
        assertEquals(1, connects.get());
        assertEquals(ANSWER, output());
    }

    @Test public void retriesLocalOcrAtHigherScaleAndRecyclesFrame() throws Exception {
        knowledge(STEM + "|offline");
        Prefs.save(app, null, null, null);
        stubOcr(i -> Tasks.forResult(recognized(i == 1 ? "?" : STEM)));
        Bitmap b = frame();
        QuestionProcessor.process(app, b);
        idle();
        assertEquals(List.of(160, 220), widths);
        assertTrue(output(), output().contains("offline"));
        assertTrue(b.isRecycled());
        assertEquals(0, connects.get());
    }

    @Test public void ocrErrorWithoutConsentNeverSendsImage() {
        stubOcr(i -> Tasks.forException(new IOException("synthetic failure")));
        AtomicInteger retries = new AtomicInteger();
        Bitmap b = frame();
        QuestionProcessor.process(app, b, retries::incrementAndGet);
        idle();
        assertTrue(b.isRecycled());
        assertEquals(1, retries.get());
        assertEquals(2, widths.size());
        QuestionProcessor.process(app, frame());
        idle();
        assertTrue(output(), output().contains("没有识别到题目文字"));
        assertEquals(0, connects.get());
    }

    @Test public void weakOcrUsesVisionOnlyWithConsentAndHandlesInsufficientAnswer() throws Exception {
        configure(true);
        stubOcr(i -> Tasks.forResult(recognized("")));
        Bitmap b = frame();
        AtomicInteger retries = new AtomicInteger();
        replies.add("信息不足");
        QuestionProcessor.process(app, b, retries::incrementAndGet);
        idle();
        assertTrue(b.isRecycled());
        assertEquals("vision", next().getString("model"));
        assertEquals(1, retries.get());
        knowledge("参考资料片段，提供内容");
        stubOcr(i -> Tasks.forResult(recognized("参考资料片段")));
        QuestionProcessor.process(app, frame(), retries::incrementAndGet);
        idle();
        JSONArray parts = (JSONArray) content(next());
        assertTrue(parts.getJSONObject(0).getString("text").contains("提供内容"));
        assertEquals(ANSWER, output());
        assertEquals(1, retries.get());
    }

    @Test public void cancellingPendingOcrDiscardsItsResultAndReleasesBitmap() {
        TaskCompletionSource<Text> pending = new TaskCompletionSource<>();
        stubOcr(i -> pending.getTask());
        Bitmap b = frame();
        QuestionProcessor.process(app, b, () -> fail("cancelled OCR retried"));
        assertFalse(b.isRecycled());
        OverlayManager.removeAll();
        pending.setResult(recognized(STEM));
        idle();
        assertTrue(b.isRecycled());
        assertEquals("", output());
        assertEquals(0, connects.get());
    }

    @Test public void supersedingAndCancellingQueuedLookupsReleaseFramesBeforeTheWorkerRuns() {
        CountDownLatch release = new CountDownLatch(1);
        QuestionProcessor.WORKER.execute(() -> {
            try {
                release.await(5, TimeUnit.SECONDS);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        });
        Bitmap first = frame();
        Bitmap second = frame();
        try {
            configure(true);
            QuestionProcessor.processFrame(app, first, FIGURE, null);
            assertFalse(first.isRecycled());
            QuestionProcessor.processFrame(app, second, FIGURE, null);
            assertTrue(first.isRecycled());
            assertFalse(second.isRecycled());
            OverlayManager.removeAll();
            assertTrue(second.isRecycled());
        } finally {
            release.countDown();
        }
        idle();
        assertEquals("", output());
        assertEquals(0, connects.get());
    }

    @Test public void closeBetweenLookupAndUiDispatchDiscardsTheLocalAnswer() throws Exception {
        knowledge(STEM + "|ignored");
        QuestionProcessor.processText(app, STEM);
        TestTasks.drain(QuestionProcessor.WORKER);
        OverlayManager.removeAll();
        idle();
        assertEquals("", output());
        assertEquals(0, connects.get());
    }

    @Test public void unreadableStorageReleasesFrameAndDoesNotFallThroughToNetwork() {
        ContextWrapper unavailable = new ContextWrapper(app) {
            @Override public Context getApplicationContext() { return this; }
            @Override public File getExternalFilesDir(String type) {
                throw new SecurityException("private details");
            }
        };
        Bitmap b = frame();
        QuestionProcessor.processFrame(unavailable, b, STEM, null);
        idle();
        assertTrue(b.isRecycled());
        assertTrue(output(), output().contains("处理题目失败"));
        assertFalse(output().contains("private details"));
        assertEquals(0, connects.get());
    }

    @Test public void missingOcrResultIsTreatedAsUnreadable() {
        stubOcr(i -> Tasks.forResult(null));
        Bitmap b = frame();
        QuestionProcessor.process(app, b);
        idle();
        assertTrue(b.isRecycled());
        assertEquals(2, widths.size());
        assertTrue(output(), output().contains("没有识别到题目文字"));
        assertEquals(0, connects.get());
    }

    @Test public void synchronousOcrFailureReleasesBitmapAndShowsError() {
        stubOcr(i -> { throw new IllegalStateException("unavailable"); });
        Bitmap b = frame();
        QuestionProcessor.process(app, b);
        assertTrue(b.isRecycled());
        assertTrue(output().contains("无法启动本地文字识别"));
    }

    @Test public void missingKeyAndInsufficientTextDoNotCallNetwork() {
        Prefs.save(app, "", "", "");
        QuestionProcessor.processText(app, STEM);
        idle();
        assertTrue(output().contains("本地题库未命中"));
        QuestionProcessor.processText(app, "    ");
        assertTrue(output().contains("无障碍服务未启用"));
        assertEquals(0, connects.get());
    }
}
