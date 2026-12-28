package com.dsh.screenqa;

import static org.junit.Assert.assertTrue;
import static org.robolectric.Shadows.shadowOf;

import android.os.Looper;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executor;
import java.util.concurrent.TimeUnit;

/** Finish queued jobs in order without sleeping or advancing delayed capture timers. */
final class TestTasks {
    private TestTasks() {}

    static void drain(Executor queue) {
        CountDownLatch done = new CountDownLatch(1);
        queue.execute(done::countDown);
        try {
            assertTrue("worker did not drain", done.await(5, TimeUnit.SECONDS));
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new AssertionError(e);
        }
    }

    static void settings() {
        for (int i = 0; i < 2; i++) {
            drain(SettingsActivity.FILES);
            shadowOf(Looper.getMainLooper()).idle();
        }
    }

    static void answers() {
        shadowOf(Looper.getMainLooper()).idle();
        drain(QuestionProcessor.WORKER);
        shadowOf(Looper.getMainLooper()).idle();
    }
}
