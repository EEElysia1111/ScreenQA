package com.dsh.screenqa;

import android.os.Handler;
import android.os.Looper;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URI;
import java.net.URL;
import java.util.Locale;
import java.nio.charset.StandardCharsets;

public final class DeepSeekClient {

    private static final String TAG = "ScreenQA";
    private static final int DEFAULT_MAX_TOKENS = 2048;
    static final int MAX_RESPONSE_BYTES = 2 * 1024 * 1024;
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static ConnectionFactory connectionFactory = url -> (HttpURLConnection) url.openConnection();

    /**
     * System prompt v4 (tuned on the accuracy eval set):
     * - prompt v2 shape (question types, "信息不足" only when the stem is truly
     *   invisible, OCR-noise tolerance, multi-question support);
     * - local KB excerpts take precedence: when 【本地资料摘录】 is present the
     *   model must answer from it and must NOT run a web search;
     * - without local material, the model may search the web only for
     *   time-sensitive / niche facts and only when unsure.
     */
    static final String SYSTEM_PROMPT =
            "你是一个严谨的做题助手。用户会给你一段从手机屏幕上识别出来的题目文本（可能来自 OCR，也可能来自无障碍树），"
                    + "其中可能混有状态栏、按钮、页码、地址栏、输入框等界面文字，也可能有错字、漏字、断行、符号丢失等识别噪声。\n"
                    + "请先判断题型，再按题型作答：\n"
                    + "1. 选择题（单选）：找到题干和全部选项，逐项分析，只选一个正确答案。格式：\n"
                    + "答案：<选项字母> <该选项完整原文>\n"
                    + "解析：<2 到 4 句理由>\n"
                    + "2. 多选题：逐项分析，列出所有正确选项。格式：\n"
                    + "答案：<按字母顺序写出全部正确选项字母及原文>\n"
                    + "解析：<2 到 4 句理由>\n"
                    + "3. 填空题：直接给出每个空应填的内容，多个空按 ①②③ 列出。格式：\n"
                    + "答案：①... ②...\n"
                    + "解析：<简要说明>\n"
                    + "4. 简答题：分点给出核心答案，2 到 5 点。格式：\n"
                    + "答案：1. ... 2. ...\n"
                    + "解析：<必要时补充>\n"
                    + "5. 判断题：答案：正确 或 错误。\n"
                    + "6. 计算题：答案：<最终结果>；解析：<关键步骤>。\n"
                    + "规则：\n"
                    + "- 直接输出正文，不要使用 Markdown 标题、加粗、代码块；第一行以“答案：”开头。\n"
                    + "- 如果选项文字缺失（只给出 A/B/C/D 字母、没有选项原文），不要回答“信息不足”：结合题干与常识推断最可能的答案并简要说明推断依据；只有连题干都看不到时才说“信息不足”。\n"
                    + "- 选择题的字母必须与选项原文严格对应，发现不一致要重新核对；多选题把正确选项列全。\n"
                    + "- 题目文本可能包含多道题（如 1. 2. 3.），要按顺序逐题作答，每题都以“答案：”开头并给出简要解析。\n"
                    + "- 若题干或选项因 OCR 缺字、断行、符号丢失而不通顺，结合上下文和选项推断原题，不要因个别错字放弃作答；"
                    + "x2、x^2、x² 视为同一含义。\n"
                    + "- 用户消息里的【本地资料摘录】与题目相关时优先依据资料；与题目无关时忽略，不要被它带偏。\n"
                    + "- 如果用户消息里带有【本地资料摘录】，直接依据摘录作答，不要联网搜索。\n"
                    + "- 没有本地资料时，若题目涉及时政、地方政策、最新数据、法规、赛事、人物等时效性或冷门信息，"
                    + "且你没有把握，可以使用联网搜索核实后再作答；有把握的普通学科题不必搜索；仍不能确定时明确说明不确定，不要编造。";

    public interface Callback {
        void onSuccess(String answer);

        void onError(String message);

        /** Terminal failures (e.g. authorization) must not trigger another upload. */
        default void onRejected(String message) {
            onError(message);
        }

        default boolean isActive() {
            return true;
        }
    }

    private DeepSeekClient() {
    }

    /**
     * Text answer request.
     *
     * @param webSearch whether the server-side web search tool is offered. If the
     *                  selected model rejects it (e.g. deepseek-v4-pro answers
     *                  HTTP 400) the request is retried once without tools.
     * @param maxTokens completion budget; reasoning models count reasoning tokens
     *                  in it, so pass a larger value for them.
     */
    public static void ask(final String apiKey,
                           final String baseUrl,
                           final String model,
                           final String questionText,
                           final boolean webSearch,
                           final int maxTokens,
                           final Callback callback) {
        new Thread(() -> request(apiKey, baseUrl, model, questionText, null, webSearch,
                maxTokens, onMainThread(callback), connectionFactory),
                "deepseek-request").start();
    }

    /**
     * Vision request: one screenshot (base64 JPEG, no data: prefix) plus optional
     * OCR text. Used for figure questions and for pages where OCR found nothing.
     * No web-search tool here; vision is already the fallback path.
     */
    public static void askVision(final String apiKey,
                                 final String baseUrl,
                                 final String model,
                                 final String questionText,
                                 final String imageBase64Jpeg,
                                 final Callback callback) {
        new Thread(() -> request(apiKey, baseUrl, model, questionText, imageBase64Jpeg, false,
                DEFAULT_MAX_TOKENS, onMainThread(callback), connectionFactory),
                "deepseek-vision").start();
    }

    interface ConnectionFactory {
        HttpURLConnection open(URL url) throws IOException;
    }

    static URL completionUrl(String baseUrl) throws Exception {
        String base = baseUrl == null ? "" : baseUrl.trim();
        if (base.isEmpty()) {
            base = "https://api.deepseek.com";
        }
        URI uri = new URI(base);
        if (!"https".equalsIgnoreCase(uri.getScheme()) || uri.getHost() == null
                || uri.getRawUserInfo() != null || uri.getRawQuery() != null
                || uri.getRawFragment() != null || uri.getPort() == 0 || uri.getPort() > 65535) {
            throw new IllegalArgumentException("Invalid API endpoint");
        }
        base = base.replaceAll("/+$", "");
        String suffix = "/chat/completions";
        return new URL(base.endsWith(suffix) ? base : base + suffix);
    }

    static boolean validEndpoint(String baseUrl) {
        try {
            completionUrl(baseUrl);
            return true;
        } catch (Exception e) {
            return false;
        }
    }

    // Re-check at UI dispatch time. A new capture or a close can run after the
    // network thread has queued a callback but before the main thread sees it.
    static Callback onMainThread(Callback callback) {
        return new Callback() {
            @Override public boolean isActive() { return callback.isActive(); }
            @Override public void onSuccess(String value) {
                MAIN.post(() -> { if (isActive()) callback.onSuccess(value); });
            }
            @Override public void onError(String message) {
                MAIN.post(() -> { if (isActive()) callback.onError(message); });
            }
            @Override public void onRejected(String message) {
                MAIN.post(() -> { if (isActive()) callback.onRejected(message); });
            }
        };
    }

    static void request(String apiKey, String baseUrl, String model, String questionText,
                        String imageBase64Jpeg, boolean webSearch, int maxTokens,
                        Callback callback, ConnectionFactory connections) {
        if (!callback.isActive()) {
            return;
        }
        if (apiKey == null || apiKey.trim().isEmpty()) {
            callback.onRejected("请先填写 API Key。");
            return;
        }
        URL url;
        try {
            url = completionUrl(baseUrl);
        } catch (Exception e) {
            callback.onRejected("API 地址无效。请使用不含账户、查询参数或片段的 HTTPS 地址。");
            return;
        }

        for (int attempt = 0; attempt < 2 && callback.isActive(); attempt++) {
            boolean withTools = attempt == 0 && webSearch && imageBase64Jpeg == null;
            HttpURLConnection connection = null;
            try {
                connection = connections.open(url);
                connection.setInstanceFollowRedirects(false);
                connection.setRequestMethod("POST");
                connection.setConnectTimeout(20000);
                connection.setReadTimeout(90000);
                connection.setDoOutput(true);
                connection.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                connection.setRequestProperty("Authorization", "Bearer " + apiKey.trim());
                byte[] body = buildBody(model, questionText, imageBase64Jpeg, withTools, maxTokens)
                        .toString().getBytes(StandardCharsets.UTF_8);
                if (!callback.isActive()) {
                    return;
                }
                try (OutputStream os = connection.getOutputStream()) {
                    // Connecting may have blocked while the user closed the result.
                    if (!callback.isActive()) {
                        return;
                    }
                    os.write(body);
                }

                int code = connection.getResponseCode();
                Log.i(TAG, "deepseek status=" + code + " tools=" + withTools
                        + " vision=" + (imageBase64Jpeg != null));
                if (!callback.isActive()) {
                    return;
                }
                if (code < 200 || code >= 300) {
                    if (withTools && (code == 400 || code == 422)) {
                        continue;
                    }
                    if (code == 400 || code == 404 || code == 422) {
                        callback.onError("HTTP " + code + "，请检查模型和接口地址。");
                    } else {
                        callback.onRejected("HTTP " + code + "，请检查接口地址、账户和网络后重试。");
                    }
                    return;
                }

                String response;
                try (InputStream stream = connection.getInputStream()) {
                    response = readAll(stream);
                }
                JSONObject json = new JSONObject(response);
                JSONArray choices = json.optJSONArray("choices");
                JSONObject choice = choices == null ? null : choices.optJSONObject(0);
                JSONObject message = choice == null ? null : choice.optJSONObject("message");
                Object content = message == null ? null : message.opt("content");
                if (!json.isNull("error") || choice == null) {
                    callback.onRejected("API 响应缺少有效答案，请检查接口设置。");
                } else if ("length".equals(choice.optString("finish_reason"))) {
                    callback.onError("回答被长度限制截断了，请再试一次。");
                } else if (!(content instanceof String) || ((String) content).trim().isEmpty()) {
                    callback.onError("接口返回了空内容或不支持的内容格式。");
                } else {
                    callback.onSuccess(((String) content).trim());
                }
                return;
            } catch (Exception e) {
                Log.w(TAG, "deepseek request failed: " + e.getClass().getSimpleName());
                callback.onRejected("请求失败，请检查网络、接口地址和响应格式。");
                return;
            } finally {
                if (connection != null) {
                    connection.disconnect();
                }
            }
        }
    }

    private static JSONObject buildBody(String model, String text, String image, boolean withTools,
                                        int maxTokens) throws org.json.JSONException {
        JSONObject body = new JSONObject();
        body.put("model", model);
        if (!model.toLowerCase(Locale.ROOT).contains("reasoner")) {
            body.put("temperature", 0.0);
        }
        body.put("max_tokens", maxTokens > 0 ? maxTokens : DEFAULT_MAX_TOKENS);
        body.put("stream", false);
        if (withTools) {
            body.put("tools", new JSONArray().put(new JSONObject().put("type", "deepseek_web_search")));
        }

        JSONArray messages = new JSONArray();
        messages.put(new JSONObject().put("role", "system").put("content", SYSTEM_PROMPT));
        JSONObject user = new JSONObject().put("role", "user");
        if (image == null) {
            user.put("content", text);
        } else {
            JSONArray content = new JSONArray();
            content.put(new JSONObject().put("type", "text").put("text", text));
            content.put(new JSONObject().put("type", "image_url").put("image_url",
                    new JSONObject().put("url", "data:image/jpeg;base64," + image).put("detail", "high")));
            user.put("content", content);
        }
        return body.put("messages", messages.put(user));
    }

    private static String readAll(InputStream stream) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buffer = new byte[8192];
        int read;
        while ((read = stream.read(buffer)) != -1) {
            if (out.size() + read > MAX_RESPONSE_BYTES) {
                throw new IOException("Response too large");
            }
            out.write(buffer, 0, read);
        }
        return out.toString("UTF-8");
    }
}
