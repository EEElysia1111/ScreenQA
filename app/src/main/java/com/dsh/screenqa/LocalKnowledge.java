package com.dsh.screenqa;

import android.content.Context;
import android.util.Log;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Local text knowledge base:
 * - lines like "题目|答案" or "题目<TAB>答案" are treated as a question bank
 * - everything is also chunked for lightweight keyword retrieval (RAG)
 * Files live in Android/data/com.dsh.screenqa/files/kb/*.txt
 */
public final class LocalKnowledge {

    private static final Object LOCK = new Object();
    static final int MAX_FILE_BYTES = 2_000_000;
    /** Minimum share of the question's bigrams that must appear in a chunk. */
    private static final double MIN_COVER = 0.40;
    private static final Pattern PUNCTUATION = Pattern.compile(
            "[\\s\\p{Punct}，。！？；：、“”‘’（）《》【】…—·]+");
    private static final String MATH_INPUT = "０１２３４５６７８９＋－−×＊÷／＝＜＞％＾（）．";
    private static final String MATH_ASCII = "0123456789+--**//=<>%^().";
    private static final Pattern SPACES = Pattern.compile("[\\s\\p{Z}]+");
    private static final Pattern NUMERIC_RUN = Pattern.compile("[0-9.()+*/^=<>%-]+");
    private static final Pattern OPERATORS = Pattern.compile("[+*/^=<>%-]");
    private static final Pattern DIGIT = Pattern.compile("[0-9]");
    private static final List<Qa> QAS = new ArrayList<>();
    private static final List<String> CHUNKS = new ArrayList<>();
    private static String signature = "";
    private static String status = "未加载";

    private LocalKnowledge() {
    }

    public static void refresh(Context context) {
        synchronized (LOCK) {
            load(context);
        }
    }

    public static String status(Context context) {
        ensure(context);
        synchronized (LOCK) {
            return status;
        }
    }

    public static String match(Context context, String question) {
        ensure(context);
        String query = canonicalMath(question);
        String target = normalize(query);
        if (target.length() < 5) {
            return null;
        }
        Set<String> targetGrams = gramsFromNormalized(target);
        String expressions = numericExpressions(query);
        Qa best = null;
        double bestScore = 0;
        synchronized (LOCK) {
            for (Qa qa : QAS) {
                if (qa.question.length() < 5 || !qa.expressions.equals(expressions)) {
                    continue;
                }
                double score = similarity(target, targetGrams, qa.question);
                if (score > bestScore) {
                    bestScore = score;
                    best = qa;
                    if (score == 1.0) {
                        break;
                    }
                }
            }
        }
        return best != null && bestScore >= 0.72 ? best.answer : null;
    }

    public static String retrieve(Context context, String question, int maxChunks, int maxChars) {
        ensure(context);
        List<String> chunks;
        synchronized (LOCK) {
            chunks = new ArrayList<>(CHUNKS);
        }
        if (chunks.isEmpty()) {
            return "";
        }
        String normalizedQuestion = normalize(question);
        Set<String> queryGrams = gramsFromNormalized(normalizedQuestion);
        if (queryGrams.isEmpty()) {
            return "";
        }
        List<Scored> scored = new ArrayList<>();
        for (String chunk : chunks) {
            String normalizedChunk = normalize(chunk);
            Set<String> chunkGrams = gramsFromNormalized(normalizedChunk);
            int intersection = intersectionSize(queryGrams, chunkGrams);
            // Relevance gate: the share of the question's bigrams that actually
            // appear in this chunk. Without it, any non-KB question still pulls
            // a few "closest" chunks (e.g. the Python manual) and the model gets
            // polluted by irrelevant reference text. Measured on the eval set:
            // KB questions cover >= 0.8, non-KB questions <= 0.33.
            double cover = intersection / (double) queryGrams.size();
            boolean exact = normalizedQuestion.length() >= 6
                    && normalizedChunk.contains(normalizedQuestion);
            if (exact) {
                cover = Math.max(cover, 0.99);
            }
            if (cover < MIN_COVER) {
                continue;
            }
            double score = intersection / Math.sqrt(chunkGrams.size() + 1.0);
            if (exact) {
                score += 10;
            }
            if (score > 0) {
                scored.add(new Scored(chunk, score));
            }
        }
        scored.sort(Comparator.comparingDouble((Scored s) -> s.score).reversed());
        StringBuilder builder = new StringBuilder();
        int used = 0;
        for (int i = 0; i < scored.size() && i < maxChunks; i++) {
            String chunk = scored.get(i).text;
            if (builder.length() > 0) {
                builder.append("\n---\n");
            }
            builder.append(chunk);
            used += chunk.length();
            if (used >= maxChars) {
                break;
            }
        }
        return builder.toString();
    }

    private static File directory(Context context) {
        File root = context.getExternalFilesDir(null);
        return root == null ? null : new File(root, "kb");
    }

    /** Caller owns the input. Never use a provider-supplied name as a filesystem path. */
    static void importText(Context context, InputStream input) throws IOException {
        File dir = directory(context);
        if (input == null || dir == null || (!dir.isDirectory() && !dir.mkdirs())) {
            throw new IOException("知识库目录或输入文件不可用");
        }
        File temp = File.createTempFile("kb-", ".part", dir);
        try {
            try (FileOutputStream out = new FileOutputStream(temp)) {
                byte[] buffer = new byte[8192];
                int total = 0;
                int read;
                while ((read = input.read(buffer)) != -1) {
                    total += read;
                    if (total > MAX_FILE_BYTES) {
                        throw new IOException("单个文件不能超过 2 MB");
                    }
                    out.write(buffer, 0, read);
                }
            }
            File target = new File(dir, temp.getName().replace(".part", ".txt"));
            Files.move(temp.toPath(), target.toPath());
        } finally {
            Files.deleteIfExists(temp.toPath());
        }
    }

    private static void ensure(Context context) {
        File dir = directory(context);
        String current = signature(dir);
        synchronized (LOCK) {
            if (current.equals(signature)) {
                return;
            }
            load(context);
        }
    }

    private static void load(Context context) {
        QAS.clear();
        CHUNKS.clear();
        File dir = directory(context);
        if (dir == null) {
            signature = "unavailable";
            status = "存储不可用";
            return;
        }
        if (!dir.exists()) {
            dir.mkdirs();
        }
        // A file arriving during the read must invalidate the next lookup.
        String beforeRead = signature(dir);
        File[] files = dir.listFiles();
        long total = 0;
        if (files != null) {
            Arrays.sort(files, Comparator.comparing(File::getName));
            for (File file : files) {
                if (total > 5_000_000L) {
                    break;
                }
                if (!isText(file) || file.length() > MAX_FILE_BYTES) {
                    continue;
                }
                try (BufferedReader reader = new BufferedReader(new InputStreamReader(
                        new FileInputStream(file), StandardCharsets.UTF_8))) {
                    String line;
                    String pendingQuestion = null;
                    StringBuilder content = new StringBuilder();
                    while ((line = reader.readLine()) != null) {
                        if (total > 5_000_000L) {
                            break;
                        }
                        if (content.length() == 0 && line.startsWith("\uFEFF")) {
                            line = line.substring(1);
                        }
                        content.append(line).append('\n');
                        total += line.length() + 1;
                        String value = line.trim();
                        if (value.isEmpty()) {
                            continue;
                        }
                        String[] pair = splitQa(value);
                        if (pair != null) {
                            QAS.add(new Qa(pair[0], pair[1]));
                            pendingQuestion = null;
                            continue;
                        }
                        if (value.startsWith("Q:") || value.startsWith("Q：")
                                || value.startsWith("问:") || value.startsWith("问：")) {
                            pendingQuestion = afterColon(value);
                        } else if (pendingQuestion != null
                                && (value.startsWith("A:") || value.startsWith("A：")
                                || value.startsWith("答:") || value.startsWith("答："))) {
                            String answer = afterColon(value);
                            if (pendingQuestion.length() >= 5 && !answer.isEmpty()) {
                                QAS.add(new Qa(pendingQuestion, answer));
                            }
                            pendingQuestion = null;
                        }
                    }
                    // Do not send a neighbouring file as part of a matched excerpt.
                    chunk(content.toString());
                } catch (IOException e) {
                    Log.w("ScreenQA", "read kb file failed");
                }
            }
        }
        signature = beforeRead;
        status = QAS.size() + " 题 / " + CHUNKS.size() + " 段";
    }

    private static String afterColon(String value) {
        int index = value.indexOf(':');
        int full = value.indexOf('：');
        if (index < 0 || (full >= 0 && full < index)) {
            index = full;
        }
        return index >= 0 ? value.substring(index + 1).trim() : value;
    }

    private static String[] splitQa(String line) {
        String[] delimiters = {"\t", "|", "｜", "=>", "->"};
        for (String delimiter : delimiters) {
            int index = line.indexOf(delimiter);
            if (index > 5) {
                String question = line.substring(0, index).trim();
                String answer = line.substring(index + delimiter.length()).trim();
                if (question.length() >= 5 && !answer.isEmpty()) {
                    return new String[]{question, answer};
                }
            }
        }
        int answerIndex = line.indexOf("答案：");
        if (answerIndex < 0) {
            answerIndex = line.indexOf("答案:");
        }
        if (answerIndex > 5) {
            String question = line.substring(0, answerIndex).trim();
            String answer = line.substring(answerIndex + 3).trim();
            if (question.length() >= 5 && !answer.isEmpty()) {
                return new String[]{question, answer};
            }
        }
        return null;
    }

    private static void chunk(String text) {
        String normalized = text
                .replaceAll("[\\t ]+", " ")
                .replaceAll("\\n{3,}", "\n\n")
                .trim();
        int size = 500;
        int overlap = 80;
        for (int start = 0; start < normalized.length(); start += (size - overlap)) {
            int end = Math.min(normalized.length(), start + size);
            CHUNKS.add(normalized.substring(start, end));
            if (end == normalized.length()) {
                break;
            }
        }
    }

    private static boolean isText(File file) {
        String name = file.getName().toLowerCase(Locale.ROOT);
        return file.isFile() && !Files.isSymbolicLink(file.toPath())
                && (name.endsWith(".txt") || name.endsWith(".md"));
    }

    private static String signature(File dir) {
        if (dir == null) {
            return "unavailable";
        }
        if (!dir.exists()) {
            return "none";
        }
        File[] files = dir.listFiles();
        if (files == null) {
            return "none";
        }
        Arrays.sort(files, Comparator.comparing(File::getName));
        StringBuilder builder = new StringBuilder();
        for (File file : files) {
            if (isText(file)) {
                builder.append(file.getName()).append(':')
                        .append(file.length()).append(':')
                        .append(file.lastModified()).append(';');
            }
        }
        return builder.toString();
    }

    private static int intersectionSize(Set<String> a, Set<String> b) {
        Set<String> smaller = a.size() <= b.size() ? a : b;
        Set<String> larger = smaller == a ? b : a;
        int intersection = 0;
        for (String gram : smaller) {
            if (larger.contains(gram)) {
                intersection++;
            }
        }
        return intersection;
    }

    private static double similarity(String a, Set<String> gramsA, String b) {
        Set<String> gramsB = gramsFromNormalized(b);
        int intersection = intersectionSize(gramsA, gramsB);
        double score = intersection / (double) (gramsA.size() + gramsB.size() - intersection);
        if (a.contains(b) || b.contains(a)) {
            score = Math.max(score, 0.8);
        }
        return score;
    }

    private static Set<String> gramsFromNormalized(String value) {
        Set<String> set = new HashSet<>();
        for (int i = 0; i + 1 < value.length(); i++) {
            set.add(value.substring(i, i + 2));
        }
        if (set.isEmpty() && !value.isEmpty()) {
            set.add(value);
        }
        return set;
    }

    private static String normalize(String text) {
        if (text == null) {
            return "";
        }
        return PUNCTUATION.matcher(text.toLowerCase(Locale.ROOT)).replaceAll("");
    }

    private static String canonicalMath(String text) {
        if (text == null) return "";
        StringBuilder result = new StringBuilder(text);
        for (int i = 0; i < text.length(); i++) {
            int index = MATH_INPUT.indexOf(text.charAt(i));
            if (index >= 0) result.setCharAt(i, MATH_ASCII.charAt(index));
        }
        return result.toString();
    }

    /** Preserve numeric operators and grouping discarded by the fuzzy text score. */
    private static String numericExpressions(String text) {
        Matcher matcher = NUMERIC_RUN.matcher(SPACES.matcher(text).replaceAll(""));
        StringBuilder result = new StringBuilder();
        while (matcher.find()) {
            String part = matcher.group();
            if (DIGIT.matcher(part).find() && OPERATORS.matcher(part).find()) {
                result.append(part).append(' ');
            }
        }
        return result.toString();
    }

    private static final class Qa {
        final String question;
        final String expressions;
        final String answer;

        Qa(String question, String answer) {
            String canonical = canonicalMath(question);
            this.question = normalize(canonical);
            this.expressions = numericExpressions(canonical);
            this.answer = answer;
        }
    }

    private static final class Scored {
        final String text;
        final double score;

        Scored(String text, double score) {
            this.text = text;
            this.score = score;
        }
    }
}
