package com.dsh.screenqa;

import static org.junit.Assert.*;

import android.app.Application;
import android.content.ContextWrapper;

import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;

import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = {30, 35})
public class LocalKnowledgeTest {
    private Application app;
    private File dir;

    @Before public void setUp() {
        app = RuntimeEnvironment.getApplication();
        dir = new File(app.getExternalFilesDir(null), "kb");
        LocalKnowledge.refresh(app);
        assertEquals("0 题 / 0 段", LocalKnowledge.status(app));
    }

    private void write(String file, String text) throws IOException {
        Files.write(new File(dir, file).toPath(), text.getBytes(StandardCharsets.UTF_8));
    }

    @Test public void acceptsSupportedFormsAndTracksChanges() throws Exception {
        String[] pairs = {"第一道题的内容\t1", "第二道题的内容|2", "第三道题的内容｜3",
                "第四道题的内容=>4", "第五道题的内容->5", "第六道题的内容答案:6",
                "第七道题的内容答案：7", "Q:第八道题的内容\n\nA：8", "问:第九道题的内容\n答:9"};
        write("file.MD", String.join("\n", pairs));
        write("ignored.csv", "忽略这一个问题|bad");
        assertEquals("9 题 / 1 段", LocalKnowledge.status(app));
        for (int i = 0; i < pairs.length; i++) {
            String q = "第" + "一二三四五六七八九".charAt(i) + "道题的内容";
            assertEquals(Integer.toString(i + 1), LocalKnowledge.match(app, q + "？"));
        }
        write("file.MD", "另一个不同问题|new");
        assertEquals("new", LocalKnowledge.match(app, "另一个不同问题"));
        assertNull(LocalKnowledge.match(app, "第一道题的内容"));
        assertNull(LocalKnowledge.match(app, "忽略这一个问题"));
    }

    @Test public void invalidEntriesAndShortQueriesDoNotMatch() throws Exception {
        assertEquals("", LocalKnowledge.retrieve(app, "abcd", 4, 2500));
        write("quiz.txt", "12345|A\n123456|\nQ:一二三四\n答:A\n问：甲乙丙丁戊\n答：\n"
                + "甲乙丙丁戊己|ok\nQ:ABCDE\nA:only");
        assertEquals("2 题 / 1 段", LocalKnowledge.status(app));
        assertNull(LocalKnowledge.match(app, "甲乙丙丁"));
        assertNull(LocalKnowledge.match(app, null));
        assertEquals("ok", LocalKnowledge.match(app, "甲乙丙丁戊"));
        assertEquals("only", LocalKnowledge.match(app, "abcde"));
        assertEquals("", LocalKnowledge.retrieve(app, "......", 1, 2500));
    }

    @Test public void respectsJaccardThresholdAndStableTieOrder() throws Exception {
        write("b.txt", "甲乙丙丁戊己庚辛|second\n一二三四五六七|no");
        write("a.txt", "甲乙丙丁戊己庚辛|first");
        assertEquals("first", LocalKnowledge.match(app, "甲乙丙丁戊己庚壬")); // 6/8
        assertNull(LocalKnowledge.match(app, "一二三四五六八"));            // 5/7
        write("c.txt", "甲乙丙丁戊己庚壬|exact");
        assertEquals("exact", LocalKnowledge.match(app, "甲乙丙丁戊己庚壬"));
    }

    @Test public void directAnswerDistinguishesNumericOperatorsAndParentheses() throws Exception {
        write("math.txt", "计算表达式 12+3 的值是多少？|15\n计算表达式 12-3 的值是多少？|9\n"
                + "请计算下面的算式 (12+3)*4 的结果|60\n请计算下面的算式 12+3*4 的结果|24\n"
                + "请计算下面的算式 1.2+3 的结果|4.2\n");
        assertEquals("9", LocalKnowledge.match(app, "计算表达式 12 - 3 的值是多少？"));
        assertEquals("15", LocalKnowledge.match(app, "计算表达式 12＋3 的值是多少？"));
        assertEquals("24", LocalKnowledge.match(app, "请计算下面的算式 12+3×4 的结果"));
        assertEquals("60", LocalKnowledge.match(app, "请计算下面的算式 (12 + 3) × 4 的结果"));
        assertEquals("4.2", LocalKnowledge.match(app, "请计算下面的算式 1.2+3 的结果"));
        for (String expr : new String[]{"12/3", "123", "12=3", "12%3", "12+30", "1.2+3"}) {
            assertNull(expr, LocalKnowledge.match(app, "计算表达式 " + expr + " 的值是多少？"));
        }
    }

    @Test public void longQuestionKeepsFirstExactAnswer() throws Exception {
        String query = "关于自然界中的植物光合作用".repeat(100);
        StringBuilder data = new StringBuilder();
        for (int i = 0; i < 300; i++) data.append("完全无关的问题编号").append(i).append("|other\n");
        write("large.txt", data + query + "|first\n" + query + "|second\n");
        assertEquals("first", LocalKnowledge.match(app, query));
    }

    @Test public void retrievalKeepsFileBoundariesAndCoverageThreshold() throws Exception {
        write("a.txt", "甲乙丙填充");
        write("b.txt", "甲乙机密文字");
        write("c.txt", "甲乙丙丁戊己说明");
        String q = "甲乙丙丁戊己";
        assertEquals("甲乙丙丁戊己说明\n---\n甲乙丙填充", LocalKnowledge.retrieve(app, q, 4, 2500));
        assertEquals("甲乙丙丁戊己说明", LocalKnowledge.retrieve(app, q, 1, 2500));
        assertEquals("", LocalKnowledge.retrieve(app, q, 0, 2500));
        assertEquals("", LocalKnowledge.retrieve(app, "完全无关的问题", 4, 2500));
    }

    @Test public void chunksOverlapAndRetainWholeParagraphBudget() throws Exception {
        String data = "甲".repeat(430) + "关键字" + "乙".repeat(67) + "丙";
        write("a.txt", data);
        String all = LocalKnowledge.retrieve(app, "关键字", 4, 2500);
        String[] chunks = all.split("\n---\n");
        assertEquals(2, chunks.length);
        assertTrue(all.contains(data.substring(0, 500)));
        assertTrue(all.contains(data.substring(420)));
        assertEquals(chunks[0], LocalKnowledge.retrieve(app, "关键字", 4, 1));
    }

    @Test public void importsCannotReplaceExistingFiles() throws Exception {
        write("notes.txt", "原有的重要笔记|keep");
        byte[] bytes = "新加入的题目内容|answer".getBytes(StandardCharsets.UTF_8);
        LocalKnowledge.importText(app, new ByteArrayInputStream(bytes));
        LocalKnowledge.importText(app, new ByteArrayInputStream(bytes));
        File[] files = dir.listFiles();
        assertNotNull(files);
        assertEquals(3, files.length);
        for (File f : files) assertTrue(f.getName().endsWith(".txt"));
        assertEquals("keep", LocalKnowledge.match(app, "原有的重要笔记"));
        assertEquals("answer", LocalKnowledge.match(app, "新加入的题目内容"));
    }

    @Test public void rejectsOversizedAndInterruptedImportsWithoutResidue() throws Exception {
        write("notes.txt", "keep");
        assertThrows(IOException.class, () -> LocalKnowledge.importText(app, null));
        assertThrows(IOException.class, () -> LocalKnowledge.importText(app,
                new ByteArrayInputStream(new byte[LocalKnowledge.MAX_FILE_BYTES + 1])));
        assertThrows(IOException.class, () -> LocalKnowledge.importText(app, new InputStream() {
            int remaining = 9000;
            @Override public int read() throws IOException {
                if (--remaining <= 0) throw new IOException("provider disconnected");
                return 42;
            }
        }));
        assertArrayEquals(new String[]{"notes.txt"}, dir.list());
        LocalKnowledge.importText(app, new ByteArrayInputStream(new byte[LocalKnowledge.MAX_FILE_BYTES]));
        assertEquals(2, dir.list().length);
        assertArrayEquals("keep".getBytes(StandardCharsets.UTF_8),
                Files.readAllBytes(new File(dir, "notes.txt").toPath()));
    }

    @Test public void unavailableStorageAndOversizedFilesAreSkipped() throws Exception {
        write("ignored.txt", "问号".repeat(LocalKnowledge.MAX_FILE_BYTES / 4));
        write("notes.txt", "可以正常加载的题目|ok");
        assertEquals("1 题 / 1 段", LocalKnowledge.status(app));
        ContextWrapper unavailable = new ContextWrapper(app) {
            @Override public File getExternalFilesDir(String type) { return null; }
        };
        assertEquals("存储不可用", LocalKnowledge.status(unavailable));
        assertNull(LocalKnowledge.match(unavailable, "可以正常加载的题目"));
        assertThrows(IOException.class, () -> LocalKnowledge.importText(unavailable,
                new ByteArrayInputStream(new byte[0])));
        assertEquals("ok", LocalKnowledge.match(app, "可以正常加载的题目"));
    }
}
