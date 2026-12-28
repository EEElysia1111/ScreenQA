package com.dsh.screenqa;

import android.content.Context;
import android.content.SharedPreferences;

import java.io.IOException;
import java.security.GeneralSecurityException;

public final class Prefs {

    private static final String NAME = "screenqa";
    private static final String LEGACY = "api_key";
    private static final String RECORD = "credential_id";
    private static final String DEFAULT_ENDPOINT = "https://api.deepseek.com";

    static final class Access {
        final String key;
        final String endpoint;
        final boolean failed;

        Access(String key, String endpoint, boolean failed) {
            this.key = key;
            this.endpoint = endpoint;
            this.failed = failed;
        }
    }

    static CredentialStore vault(Context context) {
        return ((ScreenQaApplication) context.getApplicationContext()).credentials;
    }

    static SharedPreferences rateLimits(Context context) {
        return context.getSharedPreferences("screenqa_rate", Context.MODE_PRIVATE);
    }

    private Prefs() {
    }

    public static SharedPreferences get(Context context) {
        return context.getSharedPreferences(NAME, Context.MODE_PRIVATE);
    }

    private static String readText(Context context, String name, String fallback) {
        try {
            return get(context).getString(name, fallback);
        } catch (ClassCastException invalidType) {
            return fallback;
        }
    }

    private static boolean consent(Context context, String name) {
        try {
            return !vault(context).needsRestart() && get(context).getBoolean(name, false);
        } catch (ClassCastException invalidType) {
            return false;
        }
    }

    /** Read the key and bound endpoint together, once per request on a worker. */
    static synchronized Access access(Context context) {
        CredentialStore store = vault(context);
        String endpoint = baseUrl(context);
        Access blocked = new Access("", endpoint, true);
        if (store.needsRestart()) return blocked;
        try {
            SharedPreferences settings = get(context);
            if ((settings.contains(RECORD) || settings.contains(LEGACY))
                    && (endpoint == null || endpoint.trim().isEmpty()
                    || !DeepSeekClient.validEndpoint(endpoint))) return blocked;
            if (settings.contains(RECORD)) {
                if (settings.contains(LEGACY)) return blocked;
                String id = settings.getString(RECORD, null);
                return new Access(store.read(context, id, endpoint), endpoint, false);
            }
            String key = settings.getString(LEGACY, "").trim();
            if (settings.contains(LEGACY)) {
                SharedPreferences.Editor editor = settings.edit().remove(LEGACY);
                if (!key.isEmpty()) editor.putString(RECORD, store.create(context, key, endpoint));
                if (!store.publish(editor)) return blocked;
            }
            return new Access(key, endpoint, false);
        } catch (IOException | GeneralSecurityException | RuntimeException ignored) {
            return blocked;
        }
    }

    public static String apiKey(Context context) {
        return access(context).key;
    }

    public static String model(Context context) {
        return readText(context, "model", "deepseek-chat");
    }

    public static String reasonerModel(Context context) {
        return readText(context, "reasoner_model", "deepseek-reasoner");
    }

    /** Vision-capable model used for figure questions / OCR-unusable screenshots. */
    public static String visionModel(Context context) {
        return readText(context, "vision_model", "deepseek-flash");
    }

    public static boolean allowVision(Context context) {
        return consent(context, "allow_vision");
    }

    public static boolean allowLegacyTrigger(Context context) {
        return consent(context, "allow_legacy_trigger");
    }

    public static String baseUrl(Context context) {
        // A damaged destination must not redirect an existing key to a default host.
        if (!get(context).contains("base_url")) return DEFAULT_ENDPOINT;
        return readText(context, "base_url", "");
    }

    public static boolean hasKey(Context context) {
        return !apiKey(context).trim().isEmpty();
    }

    public static boolean save(Context context, String key, String model, String baseUrl) {
        return save(context, key, model, baseUrl, "deepseek-reasoner");
    }

    public static boolean save(Context context, String key, String model, String baseUrl, String reasonerModel) {
        return save(context, key, model, baseUrl, reasonerModel, visionModel(context),
                allowVision(context), allowLegacyTrigger(context));
    }

    private static String value(String text, String fallback) {
        return text == null || text.trim().isEmpty() ? fallback : text.trim();
    }

    public static synchronized boolean save(Context context, String key, String model, String baseUrl,
                                            String reasonerModel, String visionModel,
                                            boolean allowVision, boolean allowLegacyTrigger) {
        CredentialStore store = vault(context);
        if (store.needsRestart()) return false;
        SharedPreferences settings = get(context);
        String endpoint = value(baseUrl, DEFAULT_ENDPOINT);
        String secret = value(key, "");
        if (!secret.isEmpty() && !DeepSeekClient.validEndpoint(endpoint)) return false;
        String prior = null;
        String old = null;
        try {
            if (settings.contains(RECORD)) {
                String id = settings.getString(RECORD, null);
                old = store.read(context, id, baseUrl(context));
                prior = id;
            }
            if (secret.isEmpty() && !settings.getString(LEGACY, "").trim().isEmpty()) return false;
        } catch (IOException | GeneralSecurityException | RuntimeException ignored) {
            // An unreadable key must never be erased by an empty form.
            if (secret.isEmpty()) return false;
        }
        try {
            SharedPreferences.Editor editor = settings.edit()
                    .remove(LEGACY)
                    .putString("model", value(model, "deepseek-chat"))
                    .putString("base_url", endpoint)
                    .putString("reasoner_model", value(reasonerModel, "deepseek-reasoner"))
                    .putString("vision_model", value(visionModel, "deepseek-flash"))
                    .putBoolean("allow_vision", allowVision)
                    .putBoolean("allow_legacy_trigger", allowLegacyTrigger);
            String id = null;
            if (secret.isEmpty()) {
                editor.remove(RECORD);
            } else {
                id = secret.equals(old) && endpoint.equals(baseUrl(context))
                        ? prior : store.create(context, secret, endpoint);
                editor.putString(RECORD, id);
            }
            if (!store.publish(editor)) return false;
            if (prior != null && !prior.equals(id)) store.discard(context, prior, true);
            return true;
        } catch (IOException | GeneralSecurityException | RuntimeException ignored) {
            return false;
        }
    }
}
