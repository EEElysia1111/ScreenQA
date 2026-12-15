package com.dsh.screenqa;

import android.service.quicksettings.TileService;

public class ScreenQaTileService extends TileService {

    @Override
    public void onClick() {
        super.onClick();
        CapturePipeline.start(getApplicationContext());
    }
}
