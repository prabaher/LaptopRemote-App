package com.laptopremote.app;

import android.graphics.Color;
import android.os.Bundle;
import android.view.Window;
import android.webkit.WebView;

import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsControllerCompat;

import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {
    private static final int BRAND_BLACK = Color.parseColor("#010505");

    @Override
    public void onCreate(Bundle savedInstanceState) {
        registerPlugin(SecureCredentialPlugin.class);
        registerPlugin(QrScannerPlugin.class);
        super.onCreate(savedInstanceState);

        Window window = getWindow();
        window.setStatusBarColor(BRAND_BLACK);
        window.setNavigationBarColor(BRAND_BLACK);

        WindowInsetsControllerCompat insetsController =
                WindowCompat.getInsetsController(window, window.getDecorView());
        if (insetsController != null) {
            insetsController.setAppearanceLightStatusBars(false);
            insetsController.setAppearanceLightNavigationBars(false);
        }

        if (getBridge() != null) {
            WebView webView = getBridge().getWebView();
            if (webView != null) {
                webView.setBackgroundColor(BRAND_BLACK);
            }
        }
    }
}
