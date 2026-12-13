package com.synappssys.axs;

import android.net.Uri;
import com.google.androidbrowserhelper.trusted.LauncherActivity;

public final class AxsTrustedActivity extends LauncherActivity {
    @Override protected Uri getLaunchingUrl() {
        String incoming = getIntent().getDataString();
        if (incoming != null && RoutePolicy.allowed(incoming)) return Uri.parse(incoming);
        String mode = getSharedPreferences("axs_device", MODE_PRIVATE).getString("mode", "resident");
        return Uri.parse(RoutePolicy.forMode(mode));
    }
}
