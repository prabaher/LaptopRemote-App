// =====================================================
// ELEMENTS
// =====================================================

const statusDot =
    document.getElementById("status-dot");

const statusText =
    document.getElementById("status-text");

const hostname =
    document.getElementById("hostname");

const message =
    document.getElementById("message");

const touchpad =
    document.getElementById("touchpad");


const rtcQrPayloadInput =
    document.getElementById("rtc-qr-payload");

const rtcPinInput =
    document.getElementById("rtc-pin");

const rtcDeviceNameInput =
    document.getElementById("rtc-device-name");

const rtcPairedInfo =
    document.getElementById("rtc-paired-info");

const rtcPairStatus =
    document.getElementById("rtc-pair-status");

const rtcPairBtn =
    document.getElementById("rtc-pair-btn");

const rtcScanBtn =
    document.getElementById("rtc-scan-btn");

const settingsDeviceDetail =
    document.getElementById("settings-device-detail");

const settingsSignalingUrl =
    document.getElementById("settings-signaling-url");

const settingsConnectionState =
    document.getElementById("settings-connection-state");

let currentTab = "home";

function switchTab(tabName) {
    const validTabs = ["home", "touchpad", "controls", "settings"];
    if (!validTabs.includes(tabName)) return;
    currentTab = tabName;

    document.querySelectorAll(".tab-panel").forEach((panel) => {
        panel.classList.toggle("active", panel.id === `tab-${tabName}`);
    });
    document.querySelectorAll(".nav-item").forEach((item) => {
        item.classList.toggle("active", item.getAttribute("data-tab") === tabName);
    });
}

const isCapacitorNative = Boolean(
    window.Capacitor &&
    typeof window.Capacitor.isNativePlatform === "function" &&
    window.Capacitor.isNativePlatform()
);


// =====================================================
// WEBRTC PAIRING & CONNECTION CONTROLS
// =====================================================

async function refreshPairedInfo() {
    if (!window.LaptopRemoteRTC) return;
    try {
        const cred = await window.LaptopRemoteRTC.getSavedCredential();
        if (cred && cred.device_id) {
            const label = `${cred.device_name || cred.device_id}`;
            if (rtcPairedInfo) {
                rtcPairedInfo.textContent = `Paired: ${label} · Room ${cred.room_id.slice(0, 8)}…`;
            }
            if (settingsDeviceDetail) {
                settingsDeviceDetail.textContent = `${label} (${cred.device_id})`;
            }
            if (settingsSignalingUrl) {
                settingsSignalingUrl.textContent = cred.signaling_url || "Configured via QR";
            }
        } else {
            if (rtcPairedInfo) rtcPairedInfo.textContent = "Not paired";
            if (settingsDeviceDetail) settingsDeviceDetail.textContent = "Not paired";
            if (settingsSignalingUrl) settingsSignalingUrl.textContent = "Configured via QR";
        }
    } catch (_) {
        if (rtcPairedInfo) rtcPairedInfo.textContent = "Not paired";
        if (settingsDeviceDetail) settingsDeviceDetail.textContent = "Not paired";
    }
}


async function scanQRCode() {
    if (!window.LaptopRemoteRTC) return;
    if (rtcScanBtn && rtcScanBtn.disabled) return;
    if (rtcScanBtn) rtcScanBtn.disabled = true;

    setPairStatus("Opening camera scanner...");
    try {
        const res = await window.LaptopRemoteRTC.scanQRCode();
        if (res.cancelled) {
            setPairStatus("QR scan cancelled");
            showMessage("QR scan cancelled");
            return;
        }
        if (rtcQrPayloadInput && res.payload) {
            rtcQrPayloadInput.value = JSON.stringify(res.payload);
        }
        if (rtcPinInput) {
            rtcPinInput.focus();
        }
        const t = res.timings;
        const timingSummary = t
            ? ` (cam ${t.cameraStartupMs}ms, scan ${t.qrDetectionMs}ms, check ${t.payloadValidationMs}ms)`
            : "";
        setPairStatus(`✓ QR scanned${timingSummary}. Enter PIN and tap Pair Device.`, "success");
        showMessage("✓ QR scanned. Enter PIN and tap Pair Device.");
    } catch (err) {
        const reason = err && err.message ? err.message : "QR scan failed";
        setPairStatus("⚠ " + reason, "error");
        showMessage("⚠ " + reason);
    } finally {
        if (rtcScanBtn) rtcScanBtn.disabled = false;
    }
}


function setPairStatus(text, tone = "") {
    if (!rtcPairStatus) return;
    rtcPairStatus.textContent = text;
    rtcPairStatus.classList.remove("error", "success");
    if (tone === "error" || tone === "success") {
        rtcPairStatus.classList.add(tone);
    }
}


async function pairWebRTCDevice() {
    console.info("[LaptopRemoteUI] pairWebRTCDevice clicked");
    if (rtcPairBtn && rtcPairBtn.disabled) {
        return;
    }

    setPairStatus("Pair button clicked");

    const rawQr = rtcQrPayloadInput ? rtcQrPayloadInput.value.trim() : "";
    const pin = rtcPinInput ? rtcPinInput.value.trim() : "";
    const deviceName = rtcDeviceNameInput ? rtcDeviceNameInput.value.trim() : "Android Phone";

    if (!rawQr || !pin) {
        setPairStatus("⚠ Scan/paste QR payload and enter 6-digit PIN", "error");
        return;
    }

    if (rtcPairBtn) {
        rtcPairBtn.disabled = true;
    }

    try {
        setPairStatus("Validating QR payload...");
        const qrPayload = window.LaptopRemoteRTC.parseQRPayload(rawQr);
        await window.LaptopRemoteRTC.pairWithQRPayload(
            qrPayload,
            pin,
            deviceName,
            (stageText) => setPairStatus(stageText)
        );
        if (rtcPinInput) rtcPinInput.value = "";
        if (rtcQrPayloadInput) rtcQrPayloadInput.value = "";
        await refreshPairedInfo();
        setPairStatus("✓ Pairing successful", "success");
        showMessage("✓ Paired successfully");
    } catch (err) {
        const reason = err && err.message ? err.message : "Pairing failed";
        console.error("[LaptopRemoteUI] pairWebRTCDevice failed:", reason);
        setPairStatus("⚠ Pairing failed: " + reason, "error");
        showMessage("⚠ " + reason);
    } finally {
        if (rtcPairBtn) {
            rtcPairBtn.disabled = false;
        }
    }
}


async function forgetWebRTCDevice() {
    if (window.LaptopRemoteRTC) {
        window.LaptopRemoteRTC.disconnect(true);
        await window.LaptopRemoteRTC.clearCredential();
    }
    await refreshPairedInfo();
    checkConnection();
    showMessage("Device credential cleared");
}


async function connectWebRTC() {
    const cred = window.LaptopRemoteRTC
        ? await window.LaptopRemoteRTC.getSavedCredential()
        : null;

    if (!cred || !cred.device_token) {
        showMessage("Pair this device first");
        return;
    }

    await window.LaptopRemoteRTC.connect({
        credential: cred,
        onStatusChange: ({ state, detail, hostname: remoteHost }) => {
            if (state === "connected" && window.LaptopRemoteRTC.isChannelOpen()) {
                setOnline(remoteHost || "Laptop (WebRTC)");
                statusText.textContent = "Connected";
                if (settingsConnectionState) settingsConnectionState.textContent = "Connected (WebRTC)";
            } else if (state === "reconnecting") {
                setConnecting("Reconnecting", "WebRTC");
                if (settingsConnectionState) settingsConnectionState.textContent = detail || "Reconnecting";
            } else if (state === "connecting" || state === "waiting") {
                setConnecting("Connecting", "WebRTC");
                if (settingsConnectionState) settingsConnectionState.textContent = detail || "Connecting";
            } else if (state === "auth_failed") {
                setOffline();
                statusText.textContent = "Authentication failed";
                hostname.textContent = "Check pairing";
                if (settingsConnectionState) settingsConnectionState.textContent = "Authentication failed";
                if (detail) showMessage(detail);
            } else {
                setOffline();
                if (settingsConnectionState) settingsConnectionState.textContent = detail || "Disconnected";
                if (detail) {
                    showMessage(detail);
                }
            }
        }
    });
}


function disconnectWebRTC() {
    if (window.LaptopRemoteRTC) {
        window.LaptopRemoteRTC.disconnect(true);
    }
    checkConnection();
}


if (
    isCapacitorNative &&
    window.Capacitor &&
    window.Capacitor.Plugins &&
    window.Capacitor.Plugins.App
) {
    window.Capacitor.Plugins.App.addListener("appStateChange", ({ isActive }) => {
        if (!window.LaptopRemoteRTC) return;
        if (isActive) {
            window.LaptopRemoteRTC.handleAppForeground();
        } else {
            window.LaptopRemoteRTC.handleAppBackground();
        }
    });

    window.Capacitor.Plugins.App.addListener("backButton", () => {
        const powerModal = document.getElementById("power-confirm-modal");
        if (powerModal && !powerModal.hidden) {
            cancelPowerAction();
            return;
        }
        if (currentTab !== "home") {
            switchTab("home");
        } else if (typeof window.Capacitor.Plugins.App.exitApp === "function") {
            window.Capacitor.Plugins.App.exitApp();
        }
    });
}

window.addEventListener("pagehide", () => {
    if (window.LaptopRemoteRTC && window.LaptopRemoteRTC.isActive()) {
        window.LaptopRemoteRTC.disconnect(true);
    }
});

refreshPairedInfo();


// =====================================================
// SEND COMMAND
// =====================================================

async function sendCommand(
    command,
    extraData = {}
) {

    try {
        let data;

        if (
            window.LaptopRemoteRTC &&
            window.LaptopRemoteRTC.isActive()
        ) {
            data =
                await window.LaptopRemoteRTC.sendCommand(
                    command,
                    extraData
                );
        } else if (isCapacitorNative) {
            showMessage("Connect via WebRTC first");
            return;
        } else {
            const response = await fetch(
                "/control",
                {
                    method: "POST",

                    headers: {
                        "Content-Type":
                            "application/json"
                    },

                    body: JSON.stringify({
                        cmd: command,
                        ...extraData
                    })
                }
            );

            data =
                await response.json();
        }


        if (data.success) {

            showMessage(
                "✓ " + command
            );

        } else {

            showMessage(
                "⚠ " + data.message
            );

        }

    }

    catch (error) {

        console.error(error);

        showMessage(
            "Connection failed"
        );

        if (
            !window.LaptopRemoteRTC ||
            !window.LaptopRemoteRTC.isActive()
        ) {
            setOffline();
        }
    }
}


// =====================================================
// POWER MANAGEMENT CONFIRMATION
// =====================================================

const POWER_ACTIONS = {
    SLEEP: {
        title: "Sleep Laptop",
        message: "Put your laptop to sleep? Your current remote session will disconnect.",
        confirmLabel: "Sleep",
        successMessage: "Sleep command sent — laptop will disconnect"
    },
    SHUTDOWN: {
        title: "Shut Down Laptop",
        message: "Are you sure you want to shut down your laptop? The remote connection will be lost.",
        confirmLabel: "Shut Down",
        successMessage: "Shut Down command sent — connection will close"
    },
    RESTART: {
        title: "Restart Laptop",
        message: "Restart your laptop? The current remote connection will disconnect.",
        confirmLabel: "Restart",
        successMessage: "Restart command sent — laptop will disconnect"
    }
};

let pendingPowerAction = null;
let powerRequestInFlight = false;

function _setPowerButtonsDisabled(disabled) {
    ["power-sleep-btn", "power-restart-btn", "power-shutdown-btn"].forEach((id) => {
        const btn = document.getElementById(id);
        if (btn) btn.disabled = disabled;
    });
}

function requestPowerAction(action) {
    if (powerRequestInFlight) return;
    const spec = POWER_ACTIONS[action];
    if (!spec) return;

    const modal = document.getElementById("power-confirm-modal");
    const titleEl = document.getElementById("power-modal-title");
    const messageEl = document.getElementById("power-modal-message");
    const confirmBtn = document.getElementById("power-modal-confirm");
    const cancelBtn = document.getElementById("power-modal-cancel");

    pendingPowerAction = action;
    if (titleEl) titleEl.textContent = spec.title;
    if (messageEl) messageEl.textContent = spec.message;
    if (confirmBtn) {
        confirmBtn.textContent = spec.confirmLabel;
        confirmBtn.disabled = false;
    }
    if (cancelBtn) cancelBtn.disabled = false;
    if (modal) modal.hidden = false;
}

function cancelPowerAction() {
    if (powerRequestInFlight) return;
    pendingPowerAction = null;
    const modal = document.getElementById("power-confirm-modal");
    if (modal) modal.hidden = true;
}

async function confirmPowerAction() {
    if (powerRequestInFlight || !pendingPowerAction) return;
    const action = pendingPowerAction;
    const spec = POWER_ACTIONS[action];
    if (!spec) return;

    const modal = document.getElementById("power-confirm-modal");
    const confirmBtn = document.getElementById("power-modal-confirm");
    const cancelBtn = document.getElementById("power-modal-cancel");

    powerRequestInFlight = true;
    _setPowerButtonsDisabled(true);
    if (confirmBtn) {
        confirmBtn.disabled = true;
        confirmBtn.textContent = "Submitting...";
    }
    if (cancelBtn) cancelBtn.disabled = true;

    try {
        let data;
        if (window.LaptopRemoteRTC && window.LaptopRemoteRTC.isActive()) {
            data = await window.LaptopRemoteRTC.sendCommand(action);
        } else if (isCapacitorNative) {
            throw new Error("Connect via WebRTC first");
        } else {
            const response = await fetch("/control", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ cmd: action })
            });
            data = await response.json();
        }

        if (data && data.success) {
            if (window.LaptopRemoteRTC && typeof window.LaptopRemoteRTC.markExpectedPowerDisconnect === "function") {
                window.LaptopRemoteRTC.markExpectedPowerDisconnect(action);
            }
            pendingPowerAction = null;
            if (modal) modal.hidden = true;
            showMessage("✓ " + spec.successMessage);
        } else {
            pendingPowerAction = null;
            if (modal) modal.hidden = true;
            showMessage("⚠ " + ((data && data.message) || "Power action failed"));
        }
    } catch (error) {
        pendingPowerAction = null;
        if (modal) modal.hidden = true;
        showMessage("⚠ " + (error && error.message ? error.message : "Power action failed"));
    } finally {
        powerRequestInFlight = false;
        _setPowerButtonsDisabled(false);
        if (confirmBtn) {
            confirmBtn.disabled = false;
            confirmBtn.textContent = spec.confirmLabel;
        }
        if (cancelBtn) cancelBtn.disabled = false;
    }
}


// =====================================================
// MESSAGE
// =====================================================

function showMessage(text) {

    message.textContent = text;

    clearTimeout(
        window.messageTimer
    );


    window.messageTimer =
        setTimeout(() => {

            message.textContent = "";

        }, 1000);
}


// =====================================================
// CONNECTION
// =====================================================

function setOnline(deviceName) {

    statusDot.classList.remove(
        "offline",
        "connecting"
    );

    statusDot.classList.add(
        "online"
    );

    statusText.textContent =
        "Connected";

    hostname.textContent =
        deviceName || "Laptop";

    if (settingsConnectionState) {
        settingsConnectionState.textContent = "Connected";
    }
}


function setConnecting(label, hostLabel) {

    statusDot.classList.remove(
        "online",
        "offline"
    );

    statusDot.classList.add(
        "connecting"
    );

    statusText.textContent =
        label || "Connecting";

    hostname.textContent =
        hostLabel || "Connecting...";
}


function setOffline() {

    statusDot.classList.remove(
        "online",
        "connecting"
    );

    statusDot.classList.add(
        "offline"
    );

    statusText.textContent =
        "Disconnected";

    hostname.textContent =
        "Laptop unavailable";

    if (settingsConnectionState) {
        settingsConnectionState.textContent = "Disconnected";
    }
}


// =====================================================
// CONNECTION CHECK
// =====================================================

async function checkConnection() {

    if (
        window.LaptopRemoteRTC &&
        window.LaptopRemoteRTC.isActive()
    ) {
        return;
    }

    if (isCapacitorNative) {
        setOffline();
        statusText.textContent = "WebRTC Offline";
        hostname.textContent = "Pair or Connect WebRTC";
        return;
    }

    try {

        const response =
            await fetch(
                "/status",
                {
                    method: "GET",
                    cache: "no-store"
                }
            );


        if (!response.ok) {

            throw new Error(
                "Server unavailable"
            );

        }


        const data =
            await response.json();


        if (
            data.status ===
            "connected"
        ) {

            setOnline(
                data.hostname
            );

        } else {

            setOffline();

        }

    }

    catch (error) {

        console.error(
            "Status check failed:",
            error
        );

        setOffline();
    }
}


// =====================================================
// TOUCHPAD VARIABLES
// =====================================================

let lastX = 0;

let lastY = 0;

let touchStartX = 0;

let touchStartY = 0;

let touchMoved = false;

let touchStartTime = 0;

let lastTapTime = 0;

let pendingDx = 0;

let pendingDy = 0;

let moveInFlight = false;


async function flushMouseMove() {

    if (
        moveInFlight ||
        (pendingDx === 0 && pendingDy === 0)
    ) {
        return;
    }

    moveInFlight = true;

    const dx = pendingDx;
    const dy = pendingDy;

    pendingDx = 0;
    pendingDy = 0;

    try {

        await sendCommand(
            "MOUSE_MOVE",
            {
                dx: dx,
                dy: dy
            }
        );

    } finally {

        moveInFlight = false;

        if (pendingDx !== 0 || pendingDy !== 0) {
            flushMouseMove();
        }
    }
}


function queueMouseMove(dx, dy) {

    pendingDx += dx;
    pendingDy += dy;

    flushMouseMove();
}


// =====================================================
// TOUCHPAD START
// =====================================================

touchpad.addEventListener(
    "touchstart",
    function(event) {

        if (event.target.closest("button")) {
            return;
        }

        event.preventDefault();


        if (event.touches.length === 2) {

            lastY =
                (
                    event.touches[0].clientY +
                    event.touches[1].clientY
                ) / 2;

            touchMoved = true;

            return;
        }


        const touch =
            event.touches[0];


        lastX =
            touch.clientX;

        lastY =
            touch.clientY;


        touchStartX =
            touch.clientX;

        touchStartY =
            touch.clientY;


        touchStartTime =
            Date.now();


        touchMoved = false;
    },
    {
        passive: false
    }
);


// =====================================================
// TOUCHPAD MOVE
// =====================================================

touchpad.addEventListener(
    "touchmove",
    function(event) {

        if (event.target.closest("button")) {
            return;
        }

        event.preventDefault();


        // =============================================
        // TWO FINGER SCROLL
        // =============================================

        if (
            event.touches.length === 2
        ) {

            touchMoved = true;

            const touch1 =
                event.touches[0];

            const touch2 =
                event.touches[1];


            const currentY =
                (
                    touch1.clientY +
                    touch2.clientY
                ) / 2;


            const previousY =
                lastY;


            const movement =
                currentY -
                previousY;


            if (
                Math.abs(movement) > 2
            ) {

                sendCommand(
                    "SCROLL",
                    {
                        amount:
                            -movement / 8
                    }
                );

                lastY =
                    currentY;

            }


            return;
        }


        // =============================================
        // ONE FINGER MOUSE MOVEMENT
        // =============================================

        const touch =
            event.touches[0];


        const currentX =
            touch.clientX;

        const currentY =
            touch.clientY;


        const dx =
            currentX - lastX;

        const dy =
            currentY - lastY;


        if (
            Math.abs(dx) > 1 ||
            Math.abs(dy) > 1
        ) {

            touchMoved = true;


            queueMouseMove(dx, dy);


            lastX =
                currentX;

            lastY =
                currentY;

        }

    },
    {
        passive: false
    }
);


// =====================================================
// TOUCHPAD END
// =====================================================

touchpad.addEventListener(
    "touchend",
    function(event) {

        if (event.target.closest("button")) {
            return;
        }

        event.preventDefault();


        if (event.touches.length === 1) {

            lastX =
                event.touches[0].clientX;

            lastY =
                event.touches[0].clientY;

            return;
        }


        if (event.touches.length > 0) {
            return;
        }


        const touchDuration =
            Date.now() -
            touchStartTime;


        const distanceX =
            Math.abs(
                lastX -
                touchStartX
            );


        const distanceY =
            Math.abs(
                lastY -
                touchStartY
            );


        const distance =
            Math.max(
                distanceX,
                distanceY
            );


        // =============================================
        // TAP
        // =============================================

        if (
            !touchMoved &&
            distance < 10 &&
            touchDuration < 300
        ) {

            const now =
                Date.now();


            // Double tap

            if (
                now - lastTapTime <
                350
            ) {

                sendCommand(
                    "DOUBLE_CLICK"
                );

                lastTapTime = 0;

            } else {

                sendCommand(
                    "CLICK"
                );

                lastTapTime =
                    now;
            }
        }

    },
    {
        passive: false
    }
);


// =====================================================
// DISABLE CONTEXT MENU
// =====================================================

touchpad.addEventListener(
    "contextmenu",
    function(event) {

        event.preventDefault();

    }
);


// =====================================================
// START
// =====================================================

checkConnection();


setInterval(
    checkConnection,
    3000
);