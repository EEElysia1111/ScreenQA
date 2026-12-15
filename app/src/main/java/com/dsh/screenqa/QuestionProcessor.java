package com.dsh.screenqa;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.ColorMatrix;
import android.graphics.ColorMatrixColorFilter;
import android.graphics.Paint;
import android.graphics.Rect;
import android.util.Log;

import com.google.mlkit.vision.common.InputImage;
import com.google.mlkit.vision.text.TextRecognition;
import com.google.mlkit.vision.text.TextRecognizer;
import com.google.mlkit.vision.text.chinese.ChineseTextRecognizerOptions;

import java.util.concurrent.atomic.AtomicInteger;

public final class QuestionProcessor {

    private static final String TAG = "ScreenQA";
    private static final AtomicInteger LATEST_REQUEST = new AtomicInteger(0);
    private static TextRecognizer recognizer;

    /** Called when neither the accessibility tree nor the OCR pass found usable text. */
    public interface OnUnusable {
        void onUnusable();
    }

    private QuestionProcessor() {
    }

    /** Entry point for the accessibility-tree fast path. */
    public static void processText(Context context, String nodeText) {
        start(context, null, nodeText, null);
    }

    /** Entry point for the OCR fallback (bitmap only). */
    public static void process(Context context, Bitmap bitmap) {
        start(context, bitmap, null, null);
    }

    /**
     * OCR fallback with an error signal so the capture pipeline can take a fresh
     * screenshot and try again when the page was still loading.
     */
    public static void process(Context context, Bitmap bitmap, OnUnusable onUnusable) {
        start(context, bitmap, null, onUnusable);
    }

    private static void start(Context context, Bitmap bitmap, String nodeText, OnUnusable onUnusable) {
        final int requestId = LATEST_REQUEST.incrementAndGet();
        Context app = context.getApplicationContext();
        OverlayManager.setContext(app);
        if (nodeText == null) {
            nodeText = ScreenCaptureService.extractText();
        }
        if (isUsable(nodeText)) {
            OverlayManager.showLoading();
            handle(app, nodeText, requestId);
            return;
        }
        if (bitmap == null) {
            if (isLatest(requestId)) {
                if (!ScreenCaptureService.isConnected()) {
                    OverlayManager.showError(
                            "无障碍服务未启用。\n打开 ScreenQA 设置 → 开启「无障碍服务」，然后再按一次。");
                } else {
                    OverlayManager.showError(
                            "没有拿到屏幕内容，也没能从页面读取到题目。\n请确认页面已经加载完成，然后再按一次。");
                }
            }
            return;
        }
        Log.i(TAG, "node text unusable (len=" + (nodeText == null ? 0 : nodeText.length())
                + "), falling back to OCR, bitmap=" + bitmap.getWidth() + "x" + bitmap.getHeight());
        OverlayManager.showLoading();
        recognizeWithScale(app, bitmap, 1.6f, 0, requestId, onUnusable);
    }

    private static void recognizeWithScale(Context app, Bitmap bitmap, float scale, int attempt,
                                           int requestId, OnUnusable onUnusable) {
        if (!isLatest(requestId)) {
            return;
        }
        Bitmap prepared = prepare(bitmap, scale);
        if (recognizer == null) {
            recognizer = TextRecognition.getClient(new ChineseTextRecognizerOptions.Builder().build());
        }
        recognizer.process(InputImage.fromBitmap(prepared, 0))
                .addOnSuccessListener(result -> {
                    if (!isLatest(requestId)) {
                        return;
                    }
                    String text = result.getText();
                    boolean strong = isUsable(text);
                    // On the second pass also accept "loose" text (e.g. plain
                    // prose without '?'/options) so a retry still yields an answer.
                    boolean usable = strong || (attempt > 0 && hasEnoughText(text));
                    if (attempt == 0 && !strong) {
                        // Thin / low-contrast text is often missed on the first
                        // pass; retry with a stronger upscale.
                        recognizeWithScale(app, bitmap, 2.2f, 1, requestId, onUnusable);
                        return;
                    }
                    Log.i(TAG, "OCR result len=" + (text == null ? 0 : text.length())
                            + " attempt=" + attempt + " strong=" + strong + " usable=" + usable);
                    if (usable) {
                        handle(app, text, requestId);
                    } else if (onUnusable != null) {
                        onUnusable.onUnusable();
                    } else {
                        OverlayManager.showError(buildNoTextError(text));
                    }
                })
                .addOnFailureListener(e -> {
                    if (!isLatest(requestId)) {
                        return;
                    }
                    if (attempt == 0) {
                        recognizeWithScale(app, bitmap, 2.2f, 1, requestId, onUnusable);
                        return;
                    }
                    if (onUnusable != null) {
                        onUnusable.onUnusable();
                    } else {
                        OverlayManager.showError("OCR 失败：" + e.getMessage());
                    }
                });
    }

    private static String buildNoTextError(String text) {
        String trimmed = text == null ? "" : text.trim();
        StringBuilder builder = new StringBuilder("没有识别到题目文字。\n");
        builder.append("可能原因：页面还在加载、题目在图片里、或当前页面被遮挡。\n");
        builder.append("稍等一下再按一次；如果一直失败，请把下面的文字发给我。");
        if (!trimmed.isEmpty()) {
            builder.append("\n\n识别到的文字：\n").append(truncate(trimmed, 200));
        }
        return builder.toString();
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

    /** Removes the status bar / nav bar, applies grayscale + contrast, then scales up. */
    private static Bitmap prepare(Bitmap bitmap, float scale) {
        try {
            int top = (int) (bitmap.getHeight() * 0.035f);
            int bottom = (int) (bitmap.getHeight() * 0.965f);
            Bitmap base = bitmap;
            boolean cropped = false;
            if (bottom > top) {
                base = Bitmap.createBitmap(bitmap, 0, top, bitmap.getWidth(), bottom - top);
                cropped = true;
            }
            int width = Math.max(1, Math.round(base.getWidth() * scale));
            int height = Math.max(1, Math.round(base.getHeight() * scale));
            Bitmap out = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888);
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
            canvas.drawBitmap(base, null, new Rect(0, 0, width, height), paint);
            if (cropped && !base.isRecycled()) {
                base.recycle();
            }
            return out;
        } catch (Exception e) {
            Log.w(TAG, "prepare bitmap failed", e);
            return bitmap;
        }
    }

    private static void handle(Context context, String text, int requestId) {
        if (!isLatest(requestId)) {
            return;
        }
        String cleaned = text == null ? "" : text
                .replaceAll("[\\t ]+", " ")
                .replaceAll("\\n{3,}", "\n\n")
                .trim();
        if (cleaned.length() < 5) {
            OverlayManager.showError("没有识别到足够的文字，请确认题目在屏幕内。");
            return;
        }
        if (!Prefs.hasKey(context)) {
            OverlayManager.showError(
                    "还没有填 DeepSeek API Key。\n打开 ScreenQA 设置填入后重试。\n\n识别到的文字：\n"
                            + truncate(cleaned, 300));
            return;
        }
        String qa = LocalKnowledge.match(context, cleaned);
        if (qa != null) {
            Log.i(TAG, "local KB hit, answerChars=" + qa.length());
            String answer = qa.startsWith("答案") ? qa : "答案：" + qa;
            OverlayManager.showAnswer(answer + "\n\n（来自本地题库）");
            return;
        }
        String reference = LocalKnowledge.retrieve(context, cleaned, 4, 2500);
        final String chatModel = Prefs.model(context);
        final String reasonerModel = Prefs.reasonerModel(context);
        final boolean useReasoner = shouldUseReasoner(cleaned);
        final String model = useReasoner ? reasonerModel : chatModel;
        Log.i(TAG, "handle text=" + cleaned.length() + " chars, reasoner=" + useReasoner
                + ", model=" + model + ", refChars=" + (reference == null ? 0 : reference.length())
                + ", textHead=" + cleaned.substring(0, Math.min(80, cleaned.length())).replace('\n', ' '));
        OverlayManager.showThinking(useReasoner);
        ask(context, cleaned, reference, model, useReasoner, chatModel, requestId);
    }

    private static void ask(Context context, String text, String reference, String model,
                            boolean useReasoner, String chatModel, int requestId) {
        if (!isLatest(requestId)) {
            return;
        }
        String userText = "题目文本：\n" + text;
        if (reference != null && !reference.isEmpty()) {
            userText += "\n\n【本地资料摘录（可能相关，若无关请忽略）】\n" + reference;
        }
        DeepSeekClient.ask(Prefs.apiKey(context), Prefs.baseUrl(context), model, userText,
                new DeepSeekClient.Callback() {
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
                        Log.w(TAG, "deepseek callback onError, latest=" + isLatest(requestId)
                                + ", reasoner=" + useReasoner + ", msg=" + message);
                        if (!isLatest(requestId)) {
                            return;
                        }
                        if (useReasoner && !model.equals(chatModel)) {
                            OverlayManager.showThinking(false);
                            ask(context, text, reference, chatModel, false, chatModel, requestId);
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
        int options = 0;
        for (String letter : new String[]{"A", "B", "C", "D"}) {
            if (text.matches("(?s).*(?:^|\\n)\\s*" + letter + "\\s*[\\.、．:：].*")) {
                options++;
            }
        }
        if (choice || options >= 2) {
            return false;
        }
        return text.contains("填空")
                || text.contains("简答")
                || text.contains("论述")
                || text.contains("名词解释")
                || text.contains("____")
                || text.contains("___");
    }

    private static String truncate(String text, int max) {
        return text.length() <= max ? text : text.substring(0, max) + "…";
    }
}
