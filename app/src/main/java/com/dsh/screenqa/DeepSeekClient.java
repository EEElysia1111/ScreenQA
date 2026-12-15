package com.dsh.screenqa;

import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

public final class DeepSeekClient {

    private static final String TAG = "ScreenQA";
    private static final int DEFAULT_MAX_TOKENS = 2048;
    private static final String VISION_PROMPT_PREFIX =
            "题目文本（OCR 识别结果，可能有错字或遗漏，仅供参照；请以图片为准）：\n";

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
                maxTokens, callback), "deepseek-request").start();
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
                DEFAULT_MAX_TOKENS, callback), "deepseek-vision").start();
    }

    private static void request(final String apiKey,
                                final String baseUrl,
                                final String model,
                                final String questionText,
                                final String imageBase64Jpeg,
                                final boolean webSearch,
                                final int maxTokens,
                                final Callback callback) {
        HttpURLConnection connection = null;
        long startMs = System.currentTimeMillis();
        try {
            String base = baseUrl == null ? "https://api.deepseek.com" : baseUrl.trim();
            while (base.endsWith("/")) {
                base = base.substring(0, base.length() - 1);
            }
            URL url = new URL(base + "/chat/completions");
            boolean withTools = webSearch;
            for (int attempt = 0; attempt < 2; attempt++) {
                if (attempt > 0) {
                    withTools = false;
                }
                Log.i(TAG, "deepseek request start model=" + model + " url=" + url
                        + (imageBase64Jpeg != null ? " vision=1 imageChars=" + imageBase64Jpeg.length() : "")
                        + " tools=" + withTools + " max_tokens=" + maxTokens
                        + " questionChars=" + questionText.length());
                connection = (HttpURLConnection) url.openConnection();
                connection.setRequestMethod("POST");
                connection.setConnectTimeout(20000);
                connection.setReadTimeout(90000);
                connection.setDoOutput(true);
                connection.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                connection.setRequestProperty("Authorization", "Bearer " + apiKey.trim());

                JSONObject body = new JSONObject();
                body.put("model", model);
                if (!model.contains("reasoner")) {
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
                if (imageBase64Jpeg == null) {
                    user.put("content", questionText);
                } else {
                    JSONArray content = new JSONArray();
                    content.put(new JSONObject().put("type", "text").put("text", questionText));
                    content.put(new JSONObject().put("type", "image_url").put("image_url",
                            new JSONObject()
                                    .put("url", "data:image/jpeg;base64," + imageBase64Jpeg)
                                    .put("detail", "high")));
                    user.put("content", content);
                }
                messages.put(user);
                body.put("messages", messages);

                try (OutputStream os = connection.getOutputStream()) {
                    os.write(body.toString().getBytes(StandardCharsets.UTF_8));
                }

                int code = connection.getResponseCode();
                Log.i(TAG, "deepseek response code=" + code + " after "
                        + (System.currentTimeMillis() - startMs) + "ms");
                InputStream stream = (code >= 200 && code < 300)
                        ? connection.getInputStream()
                        : connection.getErrorStream();
                String response = readAll(stream);

                if (code < 200 || code >= 300) {
                    Log.w(TAG, "deepseek HTTP error " + code + ": " + trim(response));
                    if (withTools && (code == 400 || code == 422)) {
                        // e.g. deepseek-v4-pro rejects the web search tool; retry once without it.
                        Log.w(TAG, "deepseek rejected web search tools (HTTP " + code + "), retrying without tools");
                        connection.disconnect();
                        connection = null;
                        continue;
                    }
                    callback.onError("HTTP " + code + "\n" + trim(response));
                    return;
                }

                JSONObject json = new JSONObject(response);
                JSONArray choices = json.optJSONArray("choices");
                if (choices == null || choices.length() == 0) {
                    callback.onError("API 返回中没有 choices：\n" + trim(response));
                    return;
                }
                JSONObject choice = choices.getJSONObject(0);
                String finishReason = choice.optString("finish_reason", "");
                JSONObject usage = json.optJSONObject("usage");
                if (usage != null) {
                    JSONObject serverTools = usage.optJSONObject("server_tool_use");
                    JSONObject completionDetails = usage.optJSONObject("completion_tokens_details");
                    Log.i(TAG, "deepseek usage prompt=" + usage.optInt("prompt_tokens", 0)
                            + " completion=" + usage.optInt("completion_tokens", 0)
                            + " reasoning=" + (completionDetails == null ? 0 : completionDetails.optInt("reasoning_tokens", 0))
                            + " search=" + (serverTools == null ? 0 : serverTools.optInt("tool_search", 0))
                            + " finish=" + finishReason);
                }
                JSONObject message = choice.optJSONObject("message");
                String content = message == null ? "" : message.optString("content", "");
                if (content.trim().isEmpty()) {
                    if ("length".equals(finishReason)) {
                        callback.onError("回答被长度限制截断了，请再试一次。");
                    } else {
                        callback.onError("DeepSeek 返回了空内容");
                    }
                } else {
                    Log.i(TAG, "deepseek answer chars=" + content.length() + " after "
                            + (System.currentTimeMillis() - startMs) + "ms");
                    callback.onSuccess(content.trim());
                }
                return;
            }
        } catch (Exception e) {
            Log.e(TAG, "deepseek failed after " + (System.currentTimeMillis() - startMs)
                    + "ms: " + e.getClass().getSimpleName() + ": " + e.getMessage(), e);
            callback.onError(e.getClass().getSimpleName() + ": " + e.getMessage());
        } finally {
            if (connection != null) {
                connection.disconnect();
            }
        }
    }

    private static String readAll(InputStream stream) throws IOException {
        if (stream == null) {
            return "";
        }
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buffer = new byte[8192];
        int read;
        while ((read = stream.read(buffer)) != -1) {
            out.write(buffer, 0, read);
        }
        return out.toString("UTF-8");
    }

    private static String trim(String text) {
        if (text == null) {
            return "";
        }
        return text.length() > 1200 ? text.substring(0, 1200) + "…" : text;
    }
}
