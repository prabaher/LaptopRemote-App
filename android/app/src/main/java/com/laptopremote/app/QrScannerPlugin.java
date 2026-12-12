package com.laptopremote.app;

import android.Manifest;
import android.app.Activity;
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
import com.google.zxing.client.android.Intents;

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
        Intent intent = new Intent(getContext(), QrCaptureActivity.class);
        startActivityForResult(call, intent, "handleScanResult");
    }

    @ActivityCallback
    private void handleScanResult(PluginCall call, ActivityResult result) {
        if (call == null) {
            return;
        }
        JSObject ret = new JSObject();
        Intent data = result.getData();
        String content = data != null ? data.getStringExtra(Intents.Scan.RESULT) : null;
        if (result.getResultCode() != Activity.RESULT_OK || content == null) {
            ret.put("cancelled", true);
            ret.put("content", JSObject.NULL);
            ret.put("cameraStartupMs", 0);
            ret.put("qrDetectionMs", 0);
        } else {
            ret.put("cancelled", false);
            ret.put("content", content);
            ret.put("cameraStartupMs", data.getLongExtra(QrCaptureActivity.EXTRA_CAMERA_STARTUP_MS, 0L));
            ret.put("qrDetectionMs", data.getLongExtra(QrCaptureActivity.EXTRA_QR_DETECTION_MS, 0L));
        }
        call.resolve(ret);
    }
}
