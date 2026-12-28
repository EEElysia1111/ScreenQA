package com.dsh.screenqa;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.ColorMatrix;
import android.graphics.ColorMatrixColorFilter;
import android.graphics.Paint;
import android.graphics.Rect;
import android.os.Handler;
import android.os.Looper;
import android.util.Base64;
import android.util.Log;

import com.google.android.gms.tasks.Task;
import com.google.mlkit.vision.common.InputImage;
import com.google.mlkit.vision.text.Text;
import com.google.mlkit.vision.text.TextRecognition;
import com.google.mlkit.vision.text.TextRecognizer;
import com.google.mlkit.vision.text.chinese.ChineseTextRecognizerOptions;

import java.io.ByteArrayOutputStream;
import java.util.concurrent.Executor;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

public final class QuestionProcessor {

    private static final String TAG = "ScreenQA";
    private static final AtomicInteger LATEST_REQUEST = new AtomicInteger(0);
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    static final Executor WORKER = Executors.newSingleThreadExecutor(
            task -> new Thread(task, "screenqa-lookup"));
    // Only the latest frame waits for a lookup. A running worker owns its bitmap.
    private static final AtomicReference<Bitmap> WAITING_FRAME = new AtomicReference<>();
    private static TextRecognizer recognizer;

    interface OcrEngine {
        Task<Text> recognize(Bitmap image);
    }

    private static OcrEngine ocrEngine = image -> {
        if (recognizer == null) {
            recognizer = TextRecognition.getClient(new ChineseTextRecognizerOptions.Builder().build());
        }
        return recognizer.process(InputImage.fromBitmap(image, 0));
    };

    /** Breathing room for reasoning models: reasoning tokens count in max_tokens. */
    private static final int MAX_TOKENS_CHAT = 2048;
    private static final int MAX_TOKENS_REASONER = 4096;
    private static final int VISION_MAX_WIDTH = 1080;

    /** Questions that reference a figure/table usually cannot be answered from OCR text alone. */
    private static final String[] FIGURE_WORDS = {
            "如图", "图中", "下图", "上图", "图示", "见图", "如下表", "下表",
            "图1", "图2", "图3", "图①", "图②", "图③"
    };

    /** Called when neither the accessibility tree nor the OCR pass found usable text. */
    public interface OnUnusable {
        void onUnusable();
    }

    private QuestionProcessor() {
    }

    /** Entry point for the accessibility-tree fast path. */
    public static void processText(Context context, String nodeText) {
        processFrame(context, null, nodeText, null);
    }

    /** Entry point for the OCR fallback (bitmap only). */
    public static void process(Context context, Bitmap bitmap) {
        processFrame(context, bitmap, null, null);
    }

    /**
     * OCR fallback with an error signal so the capture pipeline can take a fresh
     * screenshot and try again when the page was still loading.
     */
    public static void process(Context context, Bitmap bitmap, OnUnusable onUnusable) {
        processFrame(context, bitmap, null, onUnusable);
    }

    static void processFrame(Context context, Bitmap bitmap, String nodeText, OnUnusable onUnusable) {
        final int requestId = LATEST_REQUEST.incrementAndGet();
        recycle(WAITING_FRAME.getAndSet(null));
        Context app = context.getApplicationContext();
        if (nodeText == null) {
            nodeText = ScreenCaptureService.extractText();
        }
        if (nodeText == null) {
            recycle(bitmap);
            OverlayManager.showError("当前窗口不适合识别，已停止读屏。");
            return;
        }
        if (isUsable(nodeText)) {
            OverlayManager.showLoading();
            queueAnswer(app, nodeText, requestId, bitmap, true, onUnusable);
            return;
        }
        if (bitmap == null) {
            if (isLatest(requestId)) {
                if (!ScreenCaptureService.isConnected()) {
                    OverlayManager.showError(app.getString(R.string.accessibility_disconnected));
                } else {
                    OverlayManager.showError(
                            "没有拿到屏幕内容，也没能从页面读取到题目。\n请确认页面已经加载完成，然后再按一次。");
                }
            }
            return;
        }
        Log.i(TAG, "node text unusable (len=" + nodeText.length()
                + "), falling back to OCR, bitmap=" + bitmap.getWidth() + "x" + bitmap.getHeight());
        OverlayManager.showLoading();
        recognizeWithScale(app, bitmap, 1.6f, 0, requestId, onUnusable);
    }

    private static void recycle(Bitmap bitmap) {
        if (bitmap != null && !bitmap.isRecycled()) {
            bitmap.recycle();
        }
    }

    private static void recognizeWithScale(Context app, Bitmap bitmap, float scale, int attempt,
                                           int requestId, OnUnusable onUnusable) {
        if (!isLatest(requestId)) {
            recycle(bitmap);
            return;
        }
        Bitmap prepared = prepare(bitmap, scale);
        try {
            ocrEngine.recognize(prepared).addOnCompleteListener(result -> {
                if (prepared != bitmap) {
                    recycle(prepared);
                }
                if (!isLatest(requestId)) {
                    recycle(bitmap);
                    return;
                }
                Text recognized = result.isSuccessful() ? result.getResult() : null;
                String text = recognized == null ? null : recognized.getText();
                boolean strong = isUsable(text);
                if (attempt == 0 && !strong) {
                    recognizeWithScale(app, bitmap, 2.2f, 1, requestId, onUnusable);
                    return;
                }
                queueAnswer(app, text, requestId, bitmap, strong || hasEnoughText(text), onUnusable);
            });
        } catch (RuntimeException e) {
            if (prepared != bitmap) {
                recycle(prepared);
            }
            recycle(bitmap);
            OverlayManager.showError("无法启动本地文字识别，请稍后再试。");
        }
    }

    private static String buildNoTextError() {
        StringBuilder builder = new StringBuilder("没有识别到题目文字。\n");
        builder.append("可能原因：页面还在加载、题目在图片里、或当前页面被遮挡。\n");
        builder.append("请确认页面内容清晰后再试。");
        return builder.toString();
    }

    static void cancel() {
        LATEST_REQUEST.incrementAndGet();
        recycle(WAITING_FRAME.getAndSet(null));
    }

    private static void postIfCurrent(int id, Runnable action) {
        MAIN.post(() -> {
            if (isLatest(id)) action.run();
        });
    }

    /** File reads, matching, retrieval and JPEG encoding must not block the overlay. */
    private static void queueAnswer(Context app, String text, int id, Bitmap frame,
                                    boolean readable, OnUnusable retry) {
        recycle(WAITING_FRAME.getAndSet(frame));
        WORKER.execute(() -> {
            if (frame != null && !WAITING_FRAME.compareAndSet(frame, null)) {
                return; // Superseded before the worker claimed it.
            }
            try {
                if (!isLatest(id)) return;
                if (readable) {
                    handle(app, text, id, frame);
                } else {
                    visionOnOcrFailure(app, frame, text, id, retry);
                }
            } catch (RuntimeException e) {
                Log.w(TAG, "local processing failed: " + e.getClass().getSimpleName());
                postIfCurrent(id, () -> OverlayManager.showError("处理题目失败，请检查题库或稍后再试。"));
            } finally {
                recycle(frame);
            }
        });
    }

    private abstract static class CurrentRequest implements DeepSeekClient.Callback {
        private final int id;

        CurrentRequest(int id) {
            this.id = id;
        }

        @Override public boolean isActive() {
            return isLatest(id);
        }

        @Override public void onRejected(String message) {
            if (isActive()) {
                OverlayManager.showError(message);
            }
        }
    }

    private static boolean isLatest(int requestId) {
        return requestId == LATEST_REQUEST.get();
    }

    /**
     * Package-private: the capture pipeline uses it to decide whether node text
     * is really a question. Deliberately stricter than a raw CJK character
     * count: browser toolbars / app chrome alone can easily exceed 20 CJK
     * characters, which would otherwise hide image-only questions behind a
     * useless "URL text" request and skip the OCR fallback.
     */
    static boolean isUsable(String text) {
        if (text == null || text.trim().isEmpty()) {
            return false;
        }
        String t = text.trim();
        // A question whose option letters are exposed but whose option texts are
        // not (学习通 homework pages) must NOT win over OCR: the screenshot has
        // the option texts, this text does not.
        if (lacksOptionTexts(t)) {
            return false;
        }
        int cjk = countCjk(t);
        int digits = countDigits(t);
        boolean questionMark = t.contains("？") || t.contains("?");
        if (cjk == 0) {
            // English / numeric-only questions (e.g. math or coding exercises).
            if (questionMark && t.length() >= 8) {
                return true;
            }
            return digits >= 2 && (t.contains("=") || t.contains("＝"));
        }
        // Long text is almost certainly page/body content rather than toolbar
        // labels (~30 CJK chars on a Chinese Chrome toolbar alone).
        if (cjk >= 45) {
            return true;
        }
        boolean blank = hasBlank(t);
        if (cjk >= 8 && (questionMark || blank || countOptionMarkers(t) >= 2)) {
            return true;
        }
        if (cjk >= 6 && containsAny(t, QUESTION_WORDS)) {
            // e.g. "简述牛顿第一定律的内容。" without '?', options or blanks.
            return questionMark || blank || countOptionMarkers(t) >= 1 || t.length() >= 10;
        }
        return false;
    }

    /**
     * Loose "there is readable text here" check. Used only for the second OCR
     * pass and as a safety net, never to prefer node text over OCR.
     */
    static boolean hasEnoughText(String text) {
        if (text == null || text.trim().isEmpty()) {
            return false;
        }
        String t = text.trim();
        int cjk = countCjk(t);
        int digits = countDigits(t);
        boolean questionMark = t.contains("？") || t.contains("?");
        boolean blank = t.contains("____") || t.contains("___");
        if (cjk >= 18 || (cjk >= 8 && questionMark) || (cjk >= 5 && blank)) {
            return true;
        }
        if (cjk == 0 && questionMark && t.length() >= 8) {
            return true;
        }
        return cjk == 0 && digits >= 2 && (t.contains("=") || t.contains("＝"));
    }

    private static final String[] QUESTION_WORDS = {
            "下列", "关于", "正确", "错误", "简述", "说明", "阐述", "比较", "计算", "证明",
            "解释", "为什么", "如何", "怎样", "什么", "判断", "分析", "选择", "填空", "问答",
            "试述", "论述", "名词解释", "是否", "属于", "不能", "哪些", "哪个", "哪项",
            "哪一项", "请", "求", "解方程"
    };

    private static boolean containsAny(String text, String[] words) {
        for (String word : words) {
            if (text.contains(word)) {
                return true;
            }
        }
        return false;
    }

    private static boolean hasBlank(String text) {
        return text.contains("____") || text.contains("___")
                || text.contains("（ ）") || text.contains("（  ）") || text.contains("（　）")
                || text.contains("（）") || text.contains("( )") || text.contains("(  )")
                || text.contains("()");
    }

    private static int countOptionMarkers(String text) {
        int found = 0;
        for (String letter : new String[]{"[AＡ]", "[BＢ]", "[CＣ]", "[DＤ]"}) {
            if (text.matches("(?s).*(?:^|\\n)\\s*" + letter + "\\s*[\\.．、:：)）].*")) {
                found++;
            }
        }
        return found;
    }

    /**
     * True when the text looks like a question whose option letters are exposed
     * (e.g. "A B C D") while the option texts themselves are missing. Some apps
     * (学习通 homework pages, for example) render the letter badges as native
     * TextViews but draw the option text in a custom view that never reaches the
     * accessibility tree. Sending that partial text to the model only produces
     * "信息不足"; the screenshot still has the option texts, so the capture
     * pipeline should fall back to OCR instead.
     */
    static boolean lacksOptionTexts(String text) {
        if (text == null) {
            return false;
        }
        String t = text.trim();
        if (t.isEmpty()) {
            return false;
        }
        if (countOptionMarkers(t) >= 2) {
            return false;
        }
        // Only scrutinise text that is already question-like; plain prose that
        // happens to mention standalone letters should not be flagged.
        if (!t.contains("？") && !t.contains("?") && !hasBlank(t) && countCjk(t) < 8) {
            return false;
        }
        boolean[] seen = new boolean[4];
        int found = 0;
        int len = t.length();
        for (int i = 0; i < len; i++) {
            int idx = optionIndex(t.charAt(i));
            if (idx < 0) {
                continue;
            }
            char prev = i > 0 ? t.charAt(i - 1) : ' ';
            char next = i + 1 < len ? t.charAt(i + 1) : ' ';
            if (isLatinLetter(prev) || isLatinLetter(next) || isOptionPunct(next)) {
                continue;
            }
            // The letter is part of a bare run only when the next non-space
            // character is another standalone option letter: "A B C D" or
            // "A\nB\nC\nD". A letter followed by option text ("A 有氧呼吸…",
            // "A、入社自愿…") is a real option and is not counted.
            int j = i + 1;
            while (j < len && Character.isWhitespace(t.charAt(j))) {
                j++;
            }
            if (j >= len) {
                continue;
            }
            int nextIdx = optionIndex(t.charAt(j));
            if (nextIdx < 0 || nextIdx == idx) {
                continue;
            }
            char after = j + 1 < len ? t.charAt(j + 1) : ' ';
            if (isLatinLetter(after) || isOptionPunct(after)) {
                continue;
            }
            if (!seen[idx]) {
                seen[idx] = true;
                found++;
            }
        }
        return found >= 3;
    }

    private static int optionIndex(char c) {
        switch (c) {
            case 'A': case 'Ａ': return 0;
            case 'B': case 'Ｂ': return 1;
            case 'C': case 'Ｃ': return 2;
            case 'D': case 'Ｄ': return 3;
            default: return -1;
        }
    }

    private static boolean isLatinLetter(char c) {
        return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z')
                || (c >= 'Ａ' && c <= 'Ｚ') || (c >= 'ａ' && c <= 'ｚ');
    }

    private static boolean isOptionPunct(char c) {
        return c == '.' || c == '．' || c == '、' || c == ':' || c == '：'
                || c == ')' || c == '）';
    }

    private static int countCjk(String text) {
        int cjk = 0;
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            if (c >= 0x4E00 && c <= 0x9FFF) {
                cjk++;
            }
        }
        return cjk;
    }

    private static int countDigits(String text) {
        int digits = 0;
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            if (c >= '0' && c <= '9') {
                digits++;
            }
        }
        return digits;
    }

    /** Draw directly from the cropped area so the second OCR pass does not keep a third bitmap. */
    private static Bitmap prepare(Bitmap bitmap, float scale) {
        Bitmap out = null;
        try {
            int top = (int) (bitmap.getHeight() * 0.035f);
            int bottom = Math.max(top + 1, (int) (bitmap.getHeight() * 0.965f));
            Rect crop = new Rect(0, top, bitmap.getWidth(), bottom);
            // Cap the temporary ARGB buffer at about 24 MB / 40 MB on large displays.
            double maxPixels = scale < 2 ? 6_000_000 : 10_000_000;
            double limit = Math.sqrt(maxPixels / ((double) crop.width() * crop.height()));
            double ratio = Math.min(scale, limit);
            int width = Math.max(1, (int) Math.round(crop.width() * ratio));
            int height = Math.max(1, (int) Math.round(crop.height() * ratio));
            out = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888);
            Canvas canvas = new Canvas(out);
            Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG);
            ColorMatrix matrix = new ColorMatrix();
            matrix.setSaturation(0f);
            float contrast = 1.35f;
            float translate = (1f - contrast) * 128f;
            float[] contrastMatrix = {
                    contrast, 0, 0, 0, translate,
                    0, contrast, 0, 0, translate,
                    0, 0, contrast, 0, translate,
                    0, 0, 0, 1, 0
            };
            matrix.postConcat(new ColorMatrix(contrastMatrix));
            paint.setColorFilter(new ColorMatrixColorFilter(matrix));
            canvas.drawBitmap(bitmap, crop, new Rect(0, 0, width, height), paint);
            return out;
        } catch (RuntimeException | OutOfMemoryError e) {
            recycle(out);
            Log.w(TAG, "prepare bitmap failed: " + e.getClass().getSimpleName());
            return bitmap;
        }
    }

    /**
     * Removes browser chrome that the accessibility tree prepends to the page
     * text ("打开主页 打开新的标签页 查看 10 个标签页 有更新。更多选项 ..."). Left
     * in place it can double the text length and push a real KB question below
     * the retrieval coverage gate (measured: 河北 kb_page 0.32 -> 0.62 after strip).
     */
    private static String stripUiNoise(String text) {
        if (text == null) {
            return "";
        }
        String t = text;
        t = t.replace("打开新的标签页", " ");
        t = t.replace("打开主页", " ");
        t = t.replaceAll("查看\\s*\\d+\\s*个标签页", " ");
        t = t.replaceAll("有更新\\s*[。.]?\\s*更多选项", " ");
        t = t.replace("更多选项", " ");
        return t.replaceAll("\\s+", " ").trim();
    }

    private static void handle(Context context, String text, int requestId, Bitmap bitmap) {
        if (!isLatest(requestId)) {
            return;
        }
        String cleaned = text == null ? "" : text
                .replaceAll("[\\t ]+", " ")
                .replaceAll("\\n{3,}", "\n\n")
                .trim();
        if (cleaned.length() < 5 && !isUsable(cleaned)) {
            postIfCurrent(requestId, () -> OverlayManager.showError("没有识别到足够的文字，请确认题目在屏幕内。"));
            return;
        }
        String stripped = stripUiNoise(cleaned);
        String queryText = stripped.length() >= 5 ? stripped : cleaned;
        String qa = LocalKnowledge.match(context, queryText);
        if (!isLatest(requestId)) return;
        if (qa != null) {
            Log.i(TAG, "local KB hit, answerChars=" + qa.length());
            String answer = qa.startsWith("答案") ? qa : "答案：" + qa;
            postIfCurrent(requestId, () -> OverlayManager.showAnswer(answer + "\n\n（来自本地题库）"));
            return;
        }
        Prefs.Access access = Prefs.access(context);
        if (access.key.isEmpty()) {
            postIfCurrent(requestId, () -> OverlayManager.showError(access.failed
                    ? "密钥读取或迁移失败，已停止联网。请在设置中检查密钥。"
                    : "本地题库未命中。需要在线解答时请在设置中填写 API Key。"));
            return;
        }
        String reference = LocalKnowledge.retrieve(context, queryText, 4, 2500);
        if (!isLatest(requestId)) return;
        final String chatModel = Prefs.model(context);
        final String reasonerModel = Prefs.reasonerModel(context);
        final boolean figure = bitmap != null && Prefs.allowVision(context)
                && containsAny(cleaned, FIGURE_WORDS);
        final boolean useReasoner = !figure && shouldUseReasoner(cleaned);
        final String model = useReasoner ? reasonerModel : chatModel;
        Log.i(TAG, "handle chars=" + cleaned.length() + " reasoner=" + useReasoner
                + " refChars=" + reference.length() + " figure=" + figure);
        if (figure) {
            askVision(access, Prefs.visionModel(context), cleaned, reference, bitmap, requestId, chatModel, reasonerModel);
            return;
        }
        postIfCurrent(requestId, () -> OverlayManager.showThinking(useReasoner));
        ask(access, cleaned, reference, model, useReasoner, chatModel, requestId);
    }

    /** Figure question: let the vision model read the screenshot; fall back to text on failure. */
    private static void askVision(Prefs.Access access, String visionModel, String text, String reference,
                                  final Bitmap bitmap, final int requestId,
                                  final String chatModel, final String reasonerModel) {
        if (!isLatest(requestId)) {
            return;
        }
        String image = encodeImage(bitmap);
        if (image == null) {
            boolean useReasoner = shouldUseReasoner(text);
            postIfCurrent(requestId, () -> OverlayManager.showThinking(useReasoner));
            ask(access, text, reference, useReasoner ? reasonerModel : chatModel,
                    useReasoner, chatModel, requestId);
            return;
        }
        String userText = "题目文本（OCR 识别结果，可能有错字或遗漏，仅供参照；请以图片为准）：\n" + text;
        if (reference != null && !reference.isEmpty()) {
            userText += "\n\n【本地资料摘录（可能相关，若无关请忽略）】\n" + reference;
        }
        postIfCurrent(requestId, () -> OverlayManager.showThinking(false));
        DeepSeekClient.askVision(access.key, access.endpoint, visionModel,
                userText, image, new CurrentRequest(requestId) {
                    @Override
                    public void onSuccess(String answer) {
                        Log.i(TAG, "vision callback onSuccess, latest=" + isLatest(requestId)
                                + ", chars=" + answer.length());
                        if (isLatest(requestId)) {
                            if (answer.contains("信息不足")) {
                                onError("信息不足");
                            } else {
                                OverlayManager.showAnswer(answer);
                            }
                        }
                    }

                    @Override
                    public void onError(String message) {
                        if (!isLatest(requestId)) {
                            return;
                        }
                        boolean useReasoner = shouldUseReasoner(text);
                        OverlayManager.showThinking(useReasoner);
                        ask(access, text, reference, useReasoner ? reasonerModel : chatModel,
                                useReasoner, chatModel, requestId);
                    }
                });
    }

    /**
     * OCR produced no usable text (canvas-only page, very noisy page, ...). Try the
     * vision model on the screenshot first; only if that also fails hand control
     * back to the capture pipeline, which retakes the screenshot or shows the
     * final "no text" error.
     */
    private static void visionOnOcrFailure(final Context context, final Bitmap bitmap, final String ocrText,
                                           final int requestId, final OnUnusable onUnusable) {
        if (!isLatest(requestId)) {
            return;
        }
        Prefs.Access access = Prefs.allowVision(context) ? Prefs.access(context) : null;
        if (access == null || access.key.isEmpty()) {
            postIfCurrent(requestId, () -> finishUnusable(onUnusable));
            return;
        }
        String trimmed = ocrText == null ? "" : ocrText.trim();
        String strippedOcr = stripUiNoise(trimmed);
        String reference = trimmed.length() >= 4
                ? LocalKnowledge.retrieve(context, strippedOcr.length() >= 4 ? strippedOcr : trimmed, 2, 1200)
                : "";
        if (!isLatest(requestId)) return;
        String userText;
        if (trimmed.length() >= 4) {
            userText = "题目文本（OCR 识别结果，可能有错字或遗漏，仅供参照；请以图片为准）：\n" + trimmed;
        } else {
            userText = "请识别图片中的题目并作答。";
        }
        if (reference != null && !reference.isEmpty()) {
            userText += "\n\n【本地资料摘录（可能相关，若无关请忽略）】\n" + reference;
        }
        String image = encodeImage(bitmap);
        if (image == null) {
            postIfCurrent(requestId, () -> finishUnusable(onUnusable));
            return;
        }
        postIfCurrent(requestId, () -> OverlayManager.showThinking(false));
        DeepSeekClient.askVision(access.key, access.endpoint, Prefs.visionModel(context),
                userText, image, new CurrentRequest(requestId) {
                    @Override
                    public void onSuccess(String answer) {
                        Log.i(TAG, "vision fallback onSuccess, latest=" + isLatest(requestId)
                                + ", chars=" + answer.length());
                        if (!isLatest(requestId)) {
                            return;
                        }
                        if (answer.contains("信息不足") || answer.trim().isEmpty()) {
                            finishUnusable(onUnusable);
                        } else {
                            OverlayManager.showAnswer(answer);
                        }
                    }

                    @Override
                    public void onError(String message) {
                        if (!isLatest(requestId)) {
                            return;
                        }
                        finishUnusable(onUnusable);
                    }
                });
    }

    private static void finishUnusable(OnUnusable onUnusable) {
        if (onUnusable != null) {
            onUnusable.onUnusable();
        } else {
            OverlayManager.showError(buildNoTextError());
        }
    }

    /** Screenshot -> cropped, width-limited JPEG base64 (no data: prefix) for the vision API. */
    private static String encodeImage(Bitmap bitmap) {
        if (bitmap == null || bitmap.isRecycled()) {
            return null;
        }
        Bitmap cropped = null;
        Bitmap scaled = null;
        try {
            int top = (int) (bitmap.getHeight() * 0.035f);
            int bottom = (int) (bitmap.getHeight() * 0.965f);
            Bitmap base = bitmap;
            if (bottom > top + 10) {
                cropped = Bitmap.createBitmap(bitmap, 0, top, bitmap.getWidth(), bottom - top);
                base = cropped;
            }
            if (base.getWidth() > VISION_MAX_WIDTH) {
                int height = Math.max(1, Math.round(base.getHeight()
                        * (VISION_MAX_WIDTH / (float) base.getWidth())));
                scaled = Bitmap.createScaledBitmap(base, VISION_MAX_WIDTH, height, true);
                base = scaled;
            }
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            if (!base.compress(Bitmap.CompressFormat.JPEG, 82, out)) {
                return null;
            }
            Log.i(TAG, "vision image " + base.getWidth() + "x" + base.getHeight()
                    + " jpeg=" + out.size() + " bytes");
            return Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP);
        } catch (RuntimeException | OutOfMemoryError e) {
            Log.w(TAG, "encodeImage failed: " + e.getClass().getSimpleName());
            return null;
        } finally {
            if (scaled != null && !scaled.isRecycled()) {
                scaled.recycle();
            }
            if (cropped != null && cropped != bitmap && !cropped.isRecycled()) {
                cropped.recycle();
            }
        }
    }

    private static void ask(Prefs.Access access, String text, String reference, String model,
                            boolean useReasoner, String chatModel, int requestId) {
        if (!isLatest(requestId)) {
            return;
        }
        String userText = "题目文本：\n" + text;
        boolean hasReference = reference != null && !reference.isEmpty();
        if (hasReference) {
            userText += "\n\n【本地资料摘录（可能相关，若无关请忽略）】\n" + reference;
        }
        int maxTokens = useReasoner ? MAX_TOKENS_REASONER : MAX_TOKENS_CHAT;
        // Web search is only offered when nothing relevant was found locally: a KB hit
        // must be answered from the KB deterministically (prompt alone was not reliable).
        boolean withTools = !hasReference;
        Log.i(TAG, "ask refChars=" + (hasReference ? reference.length() : 0)
                + " webSearch=" + withTools + " maxTokens=" + maxTokens);
        DeepSeekClient.ask(access.key, access.endpoint, model, userText,
                withTools, maxTokens,
                new CurrentRequest(requestId) {
                    @Override
                    public void onSuccess(String answer) {
                        Log.i(TAG, "deepseek callback onSuccess, latest=" + isLatest(requestId)
                                + ", chars=" + answer.length());
                        if (isLatest(requestId)) {
                            OverlayManager.showAnswer(answer);
                        }
                    }

                    @Override
                    public void onError(String message) {
                        if (!isLatest(requestId)) {
                            return;
                        }
                        if (useReasoner && !model.equals(chatModel)) {
                            OverlayManager.showThinking(false);
                            ask(access, text, reference, chatModel, false, chatModel, requestId);
                        } else {
                            OverlayManager.showError(message);
                        }
                    }
                });
    }

    private static boolean shouldUseReasoner(String text) {
        if (text == null) {
            return false;
        }
        boolean choice = text.contains("选择题")
                || text.contains("单选题")
                || text.contains("多选题")
                || text.contains("判断题");
        if (choice || countOptionMarkers(text) >= 2) {
            return false;
        }
        return text.contains("填空")
                || text.contains("简答")
                || text.contains("简述")
                || text.contains("试述")
                || text.contains("问答")
                || text.contains("论述")
                || text.contains("名词解释")
                || text.contains("计算题")
                || text.contains("解答题")
                || text.contains("证明题")
                || text.contains("____")
                || text.contains("___");
    }
}
