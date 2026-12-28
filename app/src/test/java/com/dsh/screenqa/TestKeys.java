package com.dsh.screenqa;

import android.content.Context;
import android.content.SharedPreferences;

import java.security.GeneralSecurityException;
import java.util.HashMap;
import java.util.Map;

import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;

/** Robolectric lacks AndroidKeyStore. Only the provider is replaced; AES-GCM is real. */
final class TestKeys implements CredentialStore.Keys {
    final Map<String, SecretKey> keys = new HashMap<>();
    boolean failLoad;
    boolean failCreate;
    boolean failRemoval;
    volatile Thread lastAccess;

    static TestKeys install(Context app) {
        TestKeys provider = new TestKeys();
        provider.use(app, SharedPreferences.Editor::commit);
        return provider;
    }

    void use(Context app, CredentialStore.Commit commit) {
        ((ScreenQaApplication) app.getApplicationContext()).credentials = new CredentialStore(this, commit);
    }

    @Override public SecretKey load(String alias) throws GeneralSecurityException {
        lastAccess = Thread.currentThread();
        if (failLoad || !keys.containsKey(alias)) throw new GeneralSecurityException("test-private");
        return keys.get(alias);
    }

    @Override public SecretKey generate(String alias) throws GeneralSecurityException {
        lastAccess = Thread.currentThread();
        if (failCreate || keys.containsKey(alias)) throw new GeneralSecurityException("test-private");
        KeyGenerator generator = KeyGenerator.getInstance("AES");
        generator.init(256);
        SecretKey key = generator.generateKey();
        keys.put(alias, key);
        return key;
    }

    @Override public void remove(String alias) throws GeneralSecurityException {
        if (failRemoval) throw new GeneralSecurityException("test-private");
        keys.remove(alias);
    }
}
