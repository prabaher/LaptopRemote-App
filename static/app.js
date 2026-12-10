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

const isCapacitorNative = Boolean(
    window.Capacitor &&
    typeof window.Capacitor.isNativePlatform === "function" &&
    window.Capacitor.isNativePlatform()
);


// =====================================================
// WEBRTC PAIRING & CONNECTION CONTROLS
// =====================================================

async function refreshPairedInfo() {
    if (!rtcPairedInfo || !window.LaptopRemoteRTC) return;
    try {
        const cred = await window.LaptopRemoteRTC.getSavedCredential();
        if (cred && cred.device_id) {
            rtcPairedInfo.textContent =
                `Paired: ${cred.device_name || cred.device_id} (Room: ${cred.room_id})`;
        } else {
            rtcPairedInfo.textContent = "Not paired";
        }
    } catch (_) {
        rtcPairedInfo.textContent = "Not paired";
    }
}


async function scanQRCode() {
    if (!window.LaptopRemoteRTC) return;
    try {
        const res = await window.LaptopRemoteRTC.scanQRCode();
        if (res.cancelled) {
            showMessage("QR scan cancelled");
            return;
        }
        if (rtcQrPayloadInput && res.payload) {
            rtcQrPayloadInput.value = JSON.stringify(res.payload);
        }
        if (rtcPinInput) {
            rtcPinInput.focus();
        }
        showMessage("✓ QR scanned. Enter PIN and tap Pair Device.");
    } catch (err) {
        showMessage("⚠ " + (err.message || "QR scan failed"));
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
            if (state === "connected") {
                setOnline(remoteHost || "Laptop (WebRTC)");
                statusText.textContent = "Connected (P2P)";
            } else if (state === "connecting" || state === "waiting") {
                setOffline();
                statusText.textContent = detail || "Connecting";
                hostname.textContent = "WebRTC";
            } else {
                setOffline();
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
        "offline"
    );

    statusDot.classList.add(
        "online"
    );

    statusText.textContent =
        "Connected";

    hostname.textContent =
        deviceName || "Laptop";
}


function setOffline() {

    statusDot.classList.remove(
        "online"
    );

    statusDot.classList.add(
        "offline"
    );

    statusText.textContent =
        "Disconnected";

    hostname.textContent =
        "Laptop unavailable";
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