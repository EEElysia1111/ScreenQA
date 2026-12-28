package com.dsh.screenqa;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Log;

import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.util.Arrays;
import java.util.UUID;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

import static java.nio.charset.StandardCharsets.UTF_8;

/** Per-record Android Keystore keys. Only a verified record ID goes into settings. */
final class CredentialStore {
    private static final String PROVIDER = "AndroidKeyStore";
    private static final String ALIAS = "com.dsh.screenqa.api.v1.";
    private static final String CIPHER = "AES/GCM/NoPadding";
    private static final int VERSION = 1;
    private static final int IV_BYTES = 12;
    private static final int TAG_BITS = 128;
    private static final int OVERHEAD = 1 + IV_BYTES + TAG_BITS / 8;
    private static final int MAX_KEY_BYTES = 16 * 1024;

    interface Keys {
        SecretKey load(String alias) throws GeneralSecurityException, IOException;
        SecretKey generate(String alias) throws GeneralSecurityException, IOException;
        void remove(String alias) throws GeneralSecurityException, IOException;
    }

    static final class AndroidKeys implements Keys {
        private KeyStore open() throws GeneralSecurityException, IOException {
            KeyStore store = KeyStore.getInstance(PROVIDER);
            store.load(null);
            return store;
        }

        @Override public SecretKey load(String alias) throws GeneralSecurityException, IOException {
            SecretKey key = (SecretKey) open().getKey(alias, null);
            if (key == null) throw new GeneralSecurityException();
            return key;
        }

        @Override public SecretKey generate(String alias) throws GeneralSecurityException, IOException {
            if (open().containsAlias(alias)) throw new GeneralSecurityException();
            KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, PROVIDER);
            generator.init(new KeyGenParameterSpec.Builder(alias,
                    KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                    .setKeySize(256)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .setRandomizedEncryptionRequired(true)
                    .build());
            return generator.generateKey();
        }

        @Override public void remove(String alias) throws GeneralSecurityException, IOException {
            open().deleteEntry(alias);
        }
    }

    interface Commit {
        boolean save(SharedPreferences.Editor editor);
    }

    private final Keys keys;
    private final Commit commit;
    private volatile boolean uncertain;

    CredentialStore(Keys keys, Commit commit) {
        this.keys = keys;
        this.commit = commit;
    }

    boolean needsRestart() {
        return uncertain;
    }

    boolean publish(SharedPreferences.Editor settings) {
        // A failed commit can already have changed the process's in-memory
        // preferences. Never rewrite plaintext to undo that. Keep both records
        // recoverable and block online use and further writes until a restart.
        uncertain = true;
        if (!commit.save(settings)) return false;
        uncertain = false;
        return true;
    }

    private static Path path(Context context, String id) throws IOException {
        if (id == null || !id.matches("[0-9a-f]{32}")) throw new IOException();
        Path folder = context.getNoBackupFilesDir().toPath().resolve("credentials");
        if (Files.isSymbolicLink(folder)) throw new IOException();
        return folder.resolve(id + ".gcm");
    }

    private static byte[] binding(String id, String endpoint) {
        return (ALIAS + id + "\n" + endpoint).getBytes(UTF_8);
    }

    String read(Context context, String id, String endpoint) throws IOException, GeneralSecurityException {
        Path file = path(context, id);
        if (!Files.isRegularFile(file, LinkOption.NOFOLLOW_LINKS)) throw new IOException();
        long size = Files.size(file);
        if (size <= OVERHEAD || size > MAX_KEY_BYTES + OVERHEAD) throw new IOException();
        byte[] record = Files.readAllBytes(file);
        if (record.length != size || record[0] != VERSION) throw new IOException();
        Cipher cipher = Cipher.getInstance(CIPHER);
        cipher.init(Cipher.DECRYPT_MODE, keys.load(ALIAS + id),
                new GCMParameterSpec(TAG_BITS, record, 1, IV_BYTES));
        cipher.updateAAD(binding(id, endpoint));
        byte[] plain = cipher.doFinal(record, 1 + IV_BYTES, record.length - 1 - IV_BYTES);
        try {
            return new String(plain, UTF_8);
        } finally {
            Arrays.fill(plain, (byte) 0);
        }
    }

    String create(Context context, String key, String endpoint) throws IOException, GeneralSecurityException {
        String id = UUID.randomUUID().toString().replace("-", "");
        Path file = path(context, id);
        byte[] plain = key.getBytes(UTF_8);
        boolean created = false;
        boolean generated = false;
        boolean verified = false;
        try {
            if (plain.length == 0 || plain.length > MAX_KEY_BYTES) throw new IOException();
            Files.createDirectories(file.getParent());
            Files.createFile(file);
            created = true;
            Cipher cipher = Cipher.getInstance(CIPHER);
            SecretKey wrapping = keys.generate(ALIAS + id);
            generated = true;
            cipher.init(Cipher.ENCRYPT_MODE, wrapping);
            byte[] iv = cipher.getIV();
            if (iv.length != IV_BYTES) throw new GeneralSecurityException();
            cipher.updateAAD(binding(id, endpoint));
            byte[] sealed = cipher.doFinal(plain);
            try (FileOutputStream out = new FileOutputStream(file.toFile())) {
                out.write(VERSION);
                out.write(iv);
                out.write(sealed);
                out.getFD().sync();
            }
            if (!key.equals(read(context, id, endpoint))) throw new GeneralSecurityException();
            verified = true;
            return id;
        } finally {
            Arrays.fill(plain, (byte) 0);
            if (created && !verified) discard(context, id, generated);
        }
    }

    void discard(Context context, String id, boolean generated) {
        try {
            Path file = path(context, id);
            if (generated) keys.remove(ALIAS + id);
            Files.deleteIfExists(file);
        } catch (GeneralSecurityException | IOException | RuntimeException ignored) {
            Log.w("ScreenQA", "Retired credential cleanup failed");
        }
    }
}
