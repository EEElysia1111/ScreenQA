package com.dsh.screenqa;

import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;

import android.os.Looper;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;
import org.robolectric.shadows.ShadowLog;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

/** Exercises the real request writer and response parser without opening a socket. */
@RunWith(RobolectricTestRunner.class)
@Config(sdk = {30, 35})
public class DeepSeekClientTest {
    private static final String KEY = "synthetic-secret";
    private static final String STEM = "请计算 2 × 3";
    private static final String OK = "{\"choices\":[{\"message\":{\"content\":\" 答案：6\\n\"}}]}";

    private static class Connection extends HttpURLConnection {
        final ByteArrayOutputStream output = new ByteArrayOutputStream();
        final String response;
        boolean closed;

        Connection(URL url, int status, String response) {
            super(url);
            responseCode = status;
            this.response = response;
        }

        @Override public void connect() {}
        @Override public void disconnect() { closed = true; }
        @Override public boolean usingProxy() { return false; }
        @Override public int getResponseCode() { return responseCode; }
        @Override public OutputStream getOutputStream() { return output; }
        @Override public InputStream getInputStream() {
            assertTrue("Do not echo server error pages", responseCode >= 200 && responseCode < 300);
            return new ByteArrayInputStream(response.getBytes(StandardCharsets.UTF_8));
        }
        JSONObject body() throws Exception { return new JSONObject(output.toString("UTF-8")); }
    }

    private static class Result implements DeepSeekClient.Callback {
        boolean active = true;
        int calls;
        String answer, error, rejection;
        @Override public boolean isActive() { return active; }
        @Override public void onSuccess(String value) { calls++; answer = value; }
        @Override public void onError(String message) { calls++; error = message; }
        @Override public void onRejected(String message) { calls++; rejection = message; }
    }

    private final List<Connection> opened = new ArrayList<>();

    private Result send(String model, String picture, boolean web, String response, int... status) {
        opened.clear();
        Result result = new Result();
        DeepSeekClient.request(" " + KEY + " ", " https://example.invalid/v1/ ", model, STEM,
                picture, web, 0, result, url -> {
                    assertTrue("unexpected retry", opened.size() < status.length);
                    Connection c = new Connection(url, status[opened.size()], response);
                    opened.add(c);
                    return c;
                });
        assertEquals(status.length, opened.size());
        for (Connection c : opened) assertTrue(c.closed);
        assertEquals("exactly one terminal callback", 1, result.calls);
        return result;
    }

    @Test public void normalizesEndpointAndRejectsAmbiguousUrls() throws Exception {
        assertEquals("https://api.deepseek.com/chat/completions",
                DeepSeekClient.completionUrl(null).toString());
        assertEquals("https://example.invalid/v1/chat/completions",
                DeepSeekClient.completionUrl(" https://example.invalid/v1/chat/completions/// ").toString());
        assertTrue(DeepSeekClient.validEndpoint("https://example.invalid:8443/api/v1/"));
        for (String bad : new String[]{"http://example.invalid", "https://a:b@example.invalid",
                "https://host:0", "https://host:65536", "https://host/?token", "https://host/#x",
                "file:///example", "https:///missing", "https://bad host", "host/v1"}) {
            assertFalse(bad, DeepSeekClient.validEndpoint(bad));
        }
    }

    @Test public void invalidKeyOrEndpointNeverConnects() {
        for (String key : new String[]{null, " \t ", KEY}) {
            Result result = new Result();
            DeepSeekClient.request(key, key == KEY ? "http://host" : "", "m", STEM, null, false,
                    50, result, url -> { throw new AssertionError("opened network"); });
            assertNotNull(result.rejection);
            assertEquals(1, result.calls);
        }
    }

    @Test public void searchToolRetriesOnlyOnceAndReusesText() throws Exception {
        for (int status : new int[]{400, 422}) {
            assertEquals("答案：6", send("chat", null, true, OK, status, 200).answer);
            Connection c = opened.get(0);
            assertEquals("https://example.invalid/v1/chat/completions", c.getURL().toString());
            assertEquals("POST", c.getRequestMethod());
            assertEquals("Bearer " + KEY, c.getRequestProperty("Authorization"));
            assertFalse(c.getInstanceFollowRedirects());
            assertTrue(c.getConnectTimeout() > 0 && c.getReadTimeout() > 0);
            JSONObject first = c.body();
            assertEquals("deepseek_web_search",
                    first.getJSONArray("tools").getJSONObject(0).getString("type"));
            assertEquals(2048, first.getInt("max_tokens"));
            assertEquals(0, first.getInt("temperature"));
            assertFalse(first.getBoolean("stream"));
            JSONArray messages = first.getJSONArray("messages");
            assertEquals("system", messages.getJSONObject(0).getString("role"));
            assertEquals(STEM, messages.getJSONObject(1).getString("content"));
            JSONObject retry = opened.get(1).body();
            assertFalse(retry.has("tools"));
            assertEquals(messages.toString(), retry.getJSONArray("messages").toString());
            assertNotNull(send("chat", null, true, OK, status, status).error);
        }
    }

    @Test public void visionBodyContainsOneJpegAndNoTool() throws Exception {
        assertEquals("答案：6", send("vision", "ZmFrZQ==", true, OK, 200).answer);
        JSONObject body = opened.get(0).body();
        assertFalse(body.has("tools"));
        JSONArray parts = body.getJSONArray("messages").getJSONObject(1).getJSONArray("content");
        assertEquals(2, parts.length());
        assertEquals(STEM, parts.getJSONObject(0).getString("text"));
        assertEquals("data:image/jpeg;base64,ZmFrZQ==",
                parts.getJSONObject(1).getJSONObject("image_url").getString("url"));
        assertNotNull(send("vision", "fake", true, OK, 400).error);
    }

    @Test public void reasoningModelDoesNotSetTemperature() throws Exception {
        send("DeepSeek-Reasoner", null, false, OK, 200);
        assertFalse(opened.get(0).body().has("temperature"));
        assertFalse(opened.get(0).body().has("tools"));
    }

    @Test public void redirectsAuthTimeoutAndServerErrorsAreTerminal() {
        for (int status : new int[]{301, 302, 307, 308, 401, 403, 408, 429, 500, 503}) {
            Result failure = send("chat", null, true, KEY, status);
            assertTrue(failure.rejection.contains(Integer.toString(status)));
            assertFalse(failure.rejection.contains(KEY));
        }
        assertNotNull(send("chat", null, false, KEY, 400).error);
        assertNotNull(send("chat", null, true, KEY, 404).error);
    }

    @Test public void oversizedOrMalformedResponsesCannotExposePayloads() {
        ShadowLog.clear();
        for (String s : new String[]{KEY, "{\"error\":\"" + KEY + "\",\"choices\":[{}]}",
                "{}", "{\"choices\":[]}", "{\"choices\":[null]}",
                OK + " ".repeat(DeepSeekClient.MAX_RESPONSE_BYTES)}) {
            Result r = send("chat", null, false, s, 200);
            assertNotNull(r.rejection);
            assertFalse(r.rejection.contains(KEY));
        }
        Result r = new Result();
        DeepSeekClient.request(KEY, "", "m", STEM, null, true, 50, r, url -> {
            throw new IOException(STEM + " " + KEY);
        });
        assertFalse(r.rejection.contains(KEY));
        for (ShadowLog.LogItem item : ShadowLog.getLogsForTag("ScreenQA")) {
            assertFalse(item.msg.contains(KEY) || item.msg.contains(STEM));
            assertNull(item.throwable);
        }
    }

    @Test public void emptyUnsupportedAndTruncatedContentIsRecoverable() {
        for (String choice : new String[]{"{}", "{\"message\":{\"content\":null}}",
                "{\"message\":{\"content\":\" \"}}", "{\"message\":{\"content\":[123]}}",
                "{\"message\":{\"content\":\"x\"},\"finish_reason\":\"length\"}"}) {
            Result r = send("m", null, false, "{\"choices\":[" + choice + "]}", 200);
            assertNotNull(r.error);
            assertNull(r.answer);
        }
    }

    @Test public void cancellationPreventsUploadAndRetry() {
        Result r = new Result();
        r.active = false;
        DeepSeekClient.request(KEY, "", "m", STEM, null, true, 50, r,
                url -> { throw new AssertionError("cancelled"); });
        r.active = true;
        DeepSeekClient.request(KEY, "", "m", STEM, null, true, 50, r, url -> {
            r.active = false;
            Connection c = new Connection(url, 400, OK);
            opened.add(c);
            return c;
        });
        assertEquals(0, opened.get(0).output.size());
        assertTrue(opened.get(0).closed);
        r.active = true;
        DeepSeekClient.request(KEY, "", "m", STEM, null, true, 50, r, url -> {
            Connection c = new Connection(url, 400, OK) {
                @Override public int getResponseCode() { r.active = false; return 400; }
            };
            opened.add(c);
            return c;
        });
        assertEquals(2, opened.size());
        assertTrue(opened.get(1).closed);
        assertEquals(0, r.calls);
    }

    @Test public void cancellationWhileOpeningTheOutputStreamNeverWritesTheQuestion() {
        Result r = new Result();
        DeepSeekClient.request(KEY, "", "m", STEM, "secret-image", false, 50, r, url -> {
            Connection c = new Connection(url, 200, OK) {
                @Override public OutputStream getOutputStream() {
                    r.active = false;
                    return super.getOutputStream();
                }
            };
            opened.add(c);
            return c;
        });
        assertEquals(0, opened.get(0).output.size());
        assertTrue(opened.get(0).closed);
        assertEquals(0, r.calls);
    }

    @Test public void staleQueuedCallbacksAreIgnoredOnMainThread() {
        Result r = new Result();
        DeepSeekClient.Callback main = DeepSeekClient.onMainThread(r);
        main.onSuccess("old");
        main.onError("old");
        main.onRejected("old");
        r.active = false;
        shadowOf(Looper.getMainLooper()).idle();
        assertEquals(0, r.calls);
        r.active = true;
        main.onSuccess("new");
        main.onError("error");
        main.onRejected("terminal");
        shadowOf(Looper.getMainLooper()).idle();
        assertEquals("new", r.answer);
        assertEquals("error", r.error);
        assertEquals("terminal", r.rejection);
    }
}
