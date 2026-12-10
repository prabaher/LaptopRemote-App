package com.laptopremote.app;

import android.Manifest;
import android.content.Intent;

import androidx.activity.result.ActivityResult;

import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.ActivityCallback;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;
import com.google.zxing.integration.android.IntentIntegrator;
import com.google.zxing.integration.android.IntentResult;
import com.journeyapps.barcodescanner.ScanOptions;

@CapacitorPlugin(
        name = "QrScanner",
        permissions = {
                @Permission(
                        alias = "camera",
                        strings = { Manifest.permission.CAMERA }
                )
        }
)
public class QrScannerPlugin extends Plugin {

    @PluginMethod
    public void scan(PluginCall call) {
        if (getPermissionState("camera") != PermissionState.GRANTED) {
            requestPermissionForAlias("camera", call, "cameraPermissionCallback");
            return;
        }
        launchScanner(call);
    }

    @PermissionCallback
    private void cameraPermissionCallback(PluginCall call) {
        if (getPermissionState("camera") == PermissionState.GRANTED) {
            launchScanner(call);
        } else {
            call.reject("Camera permission is required to scan QR codes");
        }
    }

    private void launchScanner(PluginCall call) {
        ScanOptions options = new ScanOptions();
        options.setDesiredBarcodeFormats(ScanOptions.QR_CODE);
        options.setPrompt("Scan Laptop Remote QR Code");
        options.setBeepEnabled(false);
        options.setOrientationLocked(true);
        Intent intent = options.createScanIntent(getContext());
        startActivityForResult(call, intent, "handleScanResult");
    }

    @ActivityCallback
    private void handleScanResult(PluginCall call, ActivityResult result) {
        if (call == null) {
            return;
        }
        IntentResult scanResult = IntentIntegrator.parseActivityResult(result.getResultCode(), result.getData());
        JSObject ret = new JSObject();
        if (scanResult == null || scanResult.getContents() == null) {
            ret.put("cancelled", true);
            ret.put("content", JSObject.NULL);
        } else {
            ret.put("cancelled", false);
            ret.put("content", scanResult.getContents());
        }
        call.resolve(ret);
    }
}
