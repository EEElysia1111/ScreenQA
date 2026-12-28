package com.dsh.screenqa;

import android.app.Application;
import android.content.SharedPreferences;
import android.content.res.Configuration;

/** Process-owned components use the application context only. */
public final class ScreenQaApplication extends Application {
    private OverlayManager overlays;

    @Override public void onCreate() {
        super.onCreate();
        overlays = new OverlayManager(this);
    }

    @Override public void onConfigurationChanged(Configuration config) {
        super.onConfigurationChanged(config);
        if (overlays != null) overlays.refreshLayout();
    }

    CredentialStore credentials = new CredentialStore(
            new CredentialStore.AndroidKeys(), SharedPreferences.Editor::commit);
}
