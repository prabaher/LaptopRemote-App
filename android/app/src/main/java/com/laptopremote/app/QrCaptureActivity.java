package com.laptopremote.app;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.os.SystemClock;
import android.widget.TextView;

import com.google.zxing.BarcodeFormat;
import com.google.zxing.DecodeHintType;
import com.google.zxing.ResultPoint;
import com.google.zxing.client.android.Intents;
import com.journeyapps.barcodescanner.BarcodeCallback;
import com.journeyapps.barcodescanner.BarcodeResult;
import com.journeyapps.barcodescanner.CameraPreview;
import com.journeyapps.barcodescanner.DecoratedBarcodeView;
import com.journeyapps.barcodescanner.DefaultDecoderFactory;
import com.journeyapps.barcodescanner.camera.CameraSettings;

import java.util.Collections;
import java.util.EnumMap;
import java.util.List;
import java.util.Map;

public class QrCaptureActivity extends Activity {

    public static final String EXTRA_CAMERA_STARTUP_MS = "camera_startup_ms";
    public static final String EXTRA_QR_DETECTION_MS = "qr_detection_ms";

    private DecoratedBarcodeView barcodeView;
    private TextView statusText;
    private long activityStartMs = 0L;
    private long previewStartedMs = 0L;
    private long cameraStartupMs = 0L;
    private boolean handled = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        activityStartMs = SystemClock.elapsedRealtime();

        setContentView(R.layout.activity_qr_capture);
        barcodeView = findViewById(R.id.zxing_barcode_scanner);
        statusText = findViewById(R.id.qr_scan_status);
        barcodeView.setStatusText("Align Laptop Remote QR code inside frame");

        CameraSettings settings = barcodeView.getBarcodeView().getCameraSettings();
        settings.setAutoFocusEnabled(true);
        settings.setFocusMode(CameraSettings.FocusMode.CONTINUOUS);
        settings.setExposureEnabled(true);
        barcodeView.getBarcodeView().setCameraSettings(settings);

        Map<DecodeHintType, Object> hints = new EnumMap<>(DecodeHintType.class);
        hints.put(DecodeHintType.TRY_HARDER, Boolean.TRUE);
        barcodeView.getBarcodeView().setDecoderFactory(
                new DefaultDecoderFactory(
                        Collections.singletonList(BarcodeFormat.QR_CODE),
                        hints,
                        null,
                        0
                )
        );

        barcodeView.getBarcodeView().addStateListener(new CameraPreview.StateListener() {
            @Override
            public void previewSized() {}

            @Override
            public void previewStarted() {
                if (previewStartedMs == 0L) {
                    previewStartedMs = SystemClock.elapsedRealtime();
                    cameraStartupMs = Math.max(0L, previewStartedMs - activityStartMs);
                }
                if (statusText != null) {
                    statusText.setText("Scanning for QR code...");
                }
            }

            @Override
            public void previewStopped() {}

            @Override
            public void cameraError(Exception error) {
                if (!handled) {
                    handled = true;
                    setResult(RESULT_CANCELED);
                    finish();
                }
            }

            @Override
            public void cameraClosed() {}
        });

        barcodeView.decodeSingle(new BarcodeCallback() {
            @Override
            public void barcodeResult(BarcodeResult result) {
                if (handled || result == null || result.getText() == null) {
                    return;
                }
                handled = true;
                long detectBase = previewStartedMs > 0L ? previewStartedMs : activityStartMs;
                long qrDetectionMs = Math.max(0L, SystemClock.elapsedRealtime() - detectBase);

                Intent data = new Intent();
                data.putExtra(Intents.Scan.RESULT, result.getText());
                data.putExtra(EXTRA_CAMERA_STARTUP_MS, cameraStartupMs);
                data.putExtra(EXTRA_QR_DETECTION_MS, qrDetectionMs);
                setResult(RESULT_OK, data);
                finish();
            }

            @Override
            public void possibleResultPoints(List<ResultPoint> resultPoints) {}
        });
    }

    @Override
    protected void onResume() {
        super.onResume();
        barcodeView.resume();
    }

    @Override
    protected void onPause() {
        barcodeView.pauseAndWait();
        super.onPause();
    }
}
