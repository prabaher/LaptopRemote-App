// =====================================================
// WEBRTC DATACHANNEL, SECURE STORAGE & LIFECYCLE (PHASE 5.2)
// =====================================================

(function (global) {
    const DEFAULT_ICE_SERVERS = [
        {
            urls: [
                "stun:stun.l.google.com:19302",
                "stun:stun.cloudflare.com:3478"
            ]
        }
    ];

    function sanitizeIceServers(rawServers) {
        if (!Array.isArray(rawServers)) return [];
        const valid = [];
        for (const entry of rawServers) {
            if (!entry || typeof entry !== "object") continue;
            const rawUrls = Array.isArray(entry.urls)
                ? entry.urls
                : typeof entry.urls === "string"
                  ? [entry.urls]
                  : [];
            const urls = rawUrls
                .filter((u) => typeof u === "string" && /^(?:stuns?|turns?):[^\s]+$/i.test(u.trim()))
                .map((u) => u.trim());
            if (urls.length === 0) continue;
            const out = { urls };
            if (typeof entry.username === "string" && entry.username.trim()) {
                out.username = entry.username.trim();
            }
            if (typeof entry.credential === "string" && entry.credential.trim()) {
                out.credential = entry.credential.trim();
            }
            valid.push(out);
        }
        return valid;
    }

    function hasTurnServer(iceServers) {
        return Array.isArray(iceServers) && iceServers.some((s) =>
            Array.isArray(s.urls)
                ? s.urls.some((u) => /^turns?:/i.test(u))
                : typeof s.urls === "string" && /^turns?:/i.test(s.urls)
        );
    }

    const STORAGE_KEY = "lr_paired_credential_v1";
    const enc = new TextEncoder();
    const dec = new TextDecoder();

    function toBase64(bytes) {
        let bin = "";
        for (let i = 0; i < bytes.length; i++) {
            bin += String.fromCharCode(bytes[i]);
        }
        return btoa(bin);
    }

    function fromBase64(b64) {
        const bin = atob(b64);
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) {
            bytes[i] = bin.charCodeAt(i);
        }
        return bytes;
    }

    function concatBytes(a, b) {
        const out = new Uint8Array(a.length + b.length);
        out.set(a, 0);
        out.set(b, a.length);
        return out;
    }

    function generateDeviceId() {
        const rand = new Uint8Array(12);
        crypto.getRandomValues(rand);
        return "dev_" + Array.from(rand, (b) => b.toString(16).padStart(2, "0")).join("");
    }

    function isNativeAndroid() {
        return Boolean(
            global.Capacitor &&
            typeof global.Capacitor.isNativePlatform === "function" &&
            global.Capacitor.isNativePlatform()
        );
    }

    function getSecureStoragePlugin() {
        return global.Capacitor && global.Capacitor.Plugins
            ? global.Capacitor.Plugins.SecureCredential || null
            : null;
    }

    function getQrScannerPlugin() {
        return global.Capacitor && global.Capacitor.Plugins
            ? global.Capacitor.Plugins.QrScanner || null
            : null;
    }

    function isValidCredential(cred) {
        if (!cred || typeof cred !== "object") return false;
        if (
            typeof cred.device_id !== "string" || !cred.device_id ||
            typeof cred.device_token !== "string" || !cred.device_token ||
            typeof cred.signaling_url !== "string" || !cred.signaling_url ||
            typeof cred.room_id !== "string" || !cred.room_id
        ) {
            return false;
        }
        if (cred.expires_at) {
            const exp = Date.parse(cred.expires_at);
            if (!Number.isFinite(exp) || exp <= Date.now()) {
                return false;
            }
        }
        return true;
    }

    function parseAndValidateQRPayload(rawOrObj) {
        let parsed = rawOrObj;
        if (typeof rawOrObj === "string") {
            try {
                parsed = JSON.parse(rawOrObj.trim());
            } catch (_) {
                throw new Error("Scanned QR is not valid JSON");
            }
        }
        if (!parsed || typeof parsed !== "object") {
            throw new Error("Invalid QR pairing payload");
        }
        if (
            typeof parsed.signaling_url !== "string" ||
            (!parsed.signaling_url.startsWith("wss://") && !parsed.signaling_url.startsWith("ws://")) ||
            typeof parsed.room_id !== "string" || parsed.room_id.length < 4 ||
            typeof parsed.pairing_id !== "string" || !parsed.pairing_id ||
            typeof parsed.host_pubkey !== "string" || !parsed.host_pubkey
        ) {
            throw new Error("QR payload is missing required pairing fields");
        }
        if (typeof parsed.expires_at === "number" && parsed.expires_at * 1000 <= Date.now()) {
            throw new Error("Pairing QR code has expired");
        }
        return parsed;
    }

    class LaptopRemoteRTCClient {
        constructor() {
            this.ws = null;
            this.pc = null;
            this.channel = null;
            this.config = null;
            this.active = false;
            this.authenticated = false;
            this.manualDisconnect = false;
            this.isBackgrounded = false;
            this.reconnectOnForeground = false;
            this.isScanning = false;
            this.isPairing = false;
            this.expectedPowerDisconnect = null;
            this.reconnectTimer = null;
            this.keepaliveTimer = null;
            this.backoffMs = 1000;
            this.reqSeq = 0;
            this.pendingRequests = new Map();
            this.onStatusChange = null;
        }

        parseQRPayload(rawOrObj) {
            return parseAndValidateQRPayload(rawOrObj);
        }

        async getSavedCredential() {
            if (isNativeAndroid()) {
                try {
                    global.localStorage && global.localStorage.removeItem(STORAGE_KEY);
                } catch (_) {}
                const plugin = getSecureStoragePlugin();
                if (!plugin) {
                    throw new Error("Native secure storage plugin unavailable");
                }
                try {
                    const res = await plugin.getCredential();
                    if (!res || !res.value) return null;
                    const cred = JSON.parse(res.value);
                    if (!isValidCredential(cred)) {
                        await this.clearCredential();
                        return null;
                    }
                    return cred;
                } catch (_) {
                    await this.clearCredential();
                    return null;
                }
            }

            try {
                const raw = global.localStorage.getItem(STORAGE_KEY);
                if (!raw) return null;
                const cred = JSON.parse(raw);
                if (!isValidCredential(cred)) {
                    await this.clearCredential();
                    return null;
                }
                return cred;
            } catch (_) {
                return null;
            }
        }

        async saveCredential(cred) {
            if (!isValidCredential(cred)) {
                throw new Error("Invalid device credential");
            }
            const serialized = JSON.stringify(cred);
            if (isNativeAndroid()) {
                try {
                    global.localStorage && global.localStorage.removeItem(STORAGE_KEY);
                } catch (_) {}
                const plugin = getSecureStoragePlugin();
                if (!plugin) {
                    throw new Error("Native secure storage plugin unavailable");
                }
                await plugin.saveCredential({ value: serialized });
                return;
            }
            global.localStorage.setItem(STORAGE_KEY, serialized);
        }

        async clearCredential() {
            try {
                global.localStorage && global.localStorage.removeItem(STORAGE_KEY);
            } catch (_) {}
            if (isNativeAndroid()) {
                const plugin = getSecureStoragePlugin();
                if (plugin) {
                    await plugin.clearCredential();
                }
            }
        }

        async scanQRCode() {
            if (this.isScanning) {
                throw new Error("QR scan already in progress");
            }
            const scanner = getQrScannerPlugin();
            if (!scanner) {
                throw new Error("Native QR scanner is only available on Android");
            }
            this.isScanning = true;
            try {
                const result = await scanner.scan();
                if (!result || result.cancelled || !result.content) {
                    return { cancelled: true, payload: null, timings: null };
                }

                const valStart = (global.performance && typeof global.performance.now === "function")
                    ? global.performance.now()
                    : Date.now();
                const payload = parseAndValidateQRPayload(result.content);
                const valEnd = (global.performance && typeof global.performance.now === "function")
                    ? global.performance.now()
                    : Date.now();

                const timings = {
                    cameraStartupMs: Number(result.cameraStartupMs || 0),
                    qrDetectionMs: Number(result.qrDetectionMs || 0),
                    payloadValidationMs: Math.max(0, Math.round((valEnd - valStart) * 100) / 100)
                };
                console.info(
                    `[LaptopRemoteRTC] QR timings: cameraStartupMs=${timings.cameraStartupMs} qrDetectionMs=${timings.qrDetectionMs} payloadValidationMs=${timings.payloadValidationMs}`
                );
                return { cancelled: false, payload, timings };
            } finally {
                this.isScanning = false;
            }
        }

        isActive() {
            return this.active;
        }

        isChannelOpen() {
            return (
                this.channel !== null &&
                this.channel.readyState === "open" &&
                this.authenticated
            );
        }

        async pairWithQRPayload(qrInput, pin, deviceName, onStage) {
            if (this.isPairing) {
                throw new Error("Pairing is already in progress");
            }
            this.isPairing = true;
            const emitStage = (stageText) => {
                console.info("[LaptopRemoteRTC]", stageText);
                if (typeof onStage === "function") {
                    onStage(stageText);
                }
            };

            try {
                console.info("[LaptopRemoteRTC] pairWithQRPayload started");
                if (!global.crypto || !global.crypto.subtle) {
                    throw new Error("WebCrypto is unavailable (HTTPS/WSS or localhost required)");
                }
                emitStage("Validating QR payload...");
                const qrPayload = parseAndValidateQRPayload(qrInput);
                if (!/^\d{6}$/.test(pin)) {
                    throw new Error("PIN must be 6 digits");
                }

                if (
                    global.location &&
                    global.location.protocol === "https:" &&
                    qrPayload.signaling_url.startsWith("ws://")
                ) {
                    throw new Error(
                        "Android HTTPS WebView blocks ws:// cleartext WebSockets. Configure a wss:// signaling URL."
                    );
                }

                const keyPair = await crypto.subtle.generateKey(
                    { name: "ECDH", namedCurve: "P-256" },
                    true,
                    ["deriveBits"]
                );
                const clientPubRaw = new Uint8Array(
                    await crypto.subtle.exportKey("raw", keyPair.publicKey)
                );
                const clientPubB64 = toBase64(clientPubRaw);

                const hostPubRaw = fromBase64(qrPayload.host_pubkey);
                const hostPubKey = await crypto.subtle.importKey(
                    "raw",
                    hostPubRaw,
                    { name: "ECDH", namedCurve: "P-256" },
                    false,
                    []
                );

                const sharedBits = await crypto.subtle.deriveBits(
                    { name: "ECDH", public: hostPubKey },
                    keyPair.privateKey,
                    256
                );

                const hkdfBase = await crypto.subtle.importKey(
                    "raw",
                    sharedBits,
                    "HKDF",
                    false,
                    ["deriveBits"]
                );
                const derivedBits = new Uint8Array(
                    await crypto.subtle.deriveBits(
                        {
                            name: "HKDF",
                            hash: "SHA-256",
                            salt: enc.encode(qrPayload.pairing_id),
                            info: enc.encode("laptop-remote-pair-v1:" + pin)
                        },
                        hkdfBase,
                        512
                    )
                );

                const kAuth = derivedBits.slice(0, 32);
                const kWrap = derivedBits.slice(32, 64);

                const hmacKey = await crypto.subtle.importKey(
                    "raw",
                    kAuth,
                    { name: "HMAC", hash: "SHA-256" },
                    false,
                    ["sign", "verify"]
                );
                const aesKey = await crypto.subtle.importKey(
                    "raw",
                    kWrap,
                    { name: "AES-GCM" },
                    false,
                    ["decrypt"]
                );

                const deviceId = generateDeviceId();
                const cleanName = (deviceName || "Android Phone").trim().slice(0, 64);
                const transcript = enc.encode(
                    JSON.stringify([
                        qrPayload.pairing_id,
                        qrPayload.room_id,
                        qrPayload.host_pubkey,
                        clientPubB64,
                        deviceId,
                        cleanName
                    ])
                );

                const clientProof = new Uint8Array(
                    await crypto.subtle.sign("HMAC", hmacKey, concatBytes(enc.encode("client:"), transcript))
                );

                emitStage("Opening signaling WebSocket...");
                return await new Promise((resolve, reject) => {
                    let ws = null;
                    let settled = false;

                    const finish = (isSuccess, value) => {
                        if (settled) return;
                        settled = true;
                        clearTimeout(timeout);
                        if (ws) {
                            try {
                                ws.onopen = null;
                                ws.onmessage = null;
                                ws.onerror = null;
                                ws.onclose = null;
                                ws.close();
                            } catch (_) {}
                        }
                        if (isSuccess) {
                            resolve(value);
                        } else {
                            reject(value);
                        }
                    };

                    const timeout = setTimeout(() => {
                        console.error("[LaptopRemoteRTC] Pairing timed out waiting for signaling/laptop response");
                        finish(false, new Error("Pairing timed out (no response from signaling/laptop)"));
                    }, 15000);

                    try {
                        ws = new WebSocket(qrPayload.signaling_url);
                    } catch (err) {
                        console.error("[LaptopRemoteRTC] WebSocket constructor threw:", err && err.message);
                        finish(false, new Error("Failed to open signaling WebSocket: " + (err && err.message ? err.message : "blocked")));
                        return;
                    }

                    ws.onopen = () => {
                        console.info("[LaptopRemoteRTC] Pairing WebSocket onopen");
                        emitStage("WebSocket connected");
                        ws.send(
                            JSON.stringify({
                                type: "join",
                                room_id: qrPayload.room_id,
                                role: "client",
                                mode: "pair"
                            })
                        );
                    };

                    ws.onmessage = async (event) => {
                        let msg;
                        try {
                            msg = JSON.parse(event.data);
                        } catch (_) {
                            console.warn("[LaptopRemoteRTC] Pairing onmessage non-JSON frame");
                            return;
                        }

                        console.info("[LaptopRemoteRTC] Pairing onmessage type=" + msg.type);

                        if (msg.type === "joined") {
                            emitStage("Sending pairing request...");
                            ws.send(
                                JSON.stringify({
                                    type: "pair_request",
                                    room_id: qrPayload.room_id,
                                    pairing_id: qrPayload.pairing_id,
                                    client_pubkey: clientPubB64,
                                    device_id: deviceId,
                                    device_name: cleanName,
                                    proof: toBase64(clientProof)
                                })
                            );
                            emitStage("Waiting for laptop response...");
                        } else if (msg.type === "pair_result") {
                            try {
                                const hostProofBytes = fromBase64(msg.host_proof);
                                const hostValid = await crypto.subtle.verify(
                                    "HMAC",
                                    hmacKey,
                                    hostProofBytes,
                                    concatBytes(enc.encode("host:"), transcript)
                                );
                                if (!hostValid) {
                                    throw new Error("Host proof verification failed");
                                }

                                const plaintext = await crypto.subtle.decrypt(
                                    {
                                        name: "AES-GCM",
                                        iv: fromBase64(msg.nonce),
                                        additionalData: enc.encode(qrPayload.pairing_id)
                                    },
                                    aesKey,
                                    fromBase64(msg.encrypted_credential)
                                );

                                const bundle = JSON.parse(dec.decode(plaintext));
                                const saved = {
                                    signaling_url: qrPayload.signaling_url,
                                    room_id: qrPayload.room_id,
                                    device_id: bundle.device_id,
                                    device_token: bundle.device_token,
                                    expires_at: bundle.expires_at,
                                    device_name: cleanName
                                };
                                await this.saveCredential(saved);
                                finish(true, saved);
                            } catch (err) {
                                console.error("[LaptopRemoteRTC] Pairing credential verification failed:", err && err.message);
                                finish(false, err);
                            }
                        } else if (msg.type === "pair_error" || msg.type === "error") {
                            console.error("[LaptopRemoteRTC] Pairing server/host error:", msg.message);
                            finish(false, new Error(msg.message || "Pairing failed"));
                        }
                    };

                    ws.onerror = () => {
                        console.error("[LaptopRemoteRTC] Pairing WebSocket onerror");
                        finish(false, new Error("Signaling WebSocket connection failed"));
                    };

                    ws.onclose = (event) => {
                        console.info("[LaptopRemoteRTC] Pairing WebSocket onclose code=" + event.code + " clean=" + event.wasClean);
                        const detail = event && event.reason ? `: ${event.reason}` : "";
                        finish(false, new Error(`Signaling WebSocket closed (code ${event ? event.code : "unknown"}${detail})`));
                    };
                });
            } finally {
                this.isPairing = false;
            }
        }

        async connect(options = {}) {
            this.disconnect(false);
            const cred = options.credential || (await this.getSavedCredential());
            if (!isValidCredential(cred)) {
                this.onStatusChange = options.onStatusChange || this.onStatusChange;
                this._emitStatus("error", "Device not paired or credential expired.");
                return false;
            }

            this.config = {
                signalingUrl: options.signalingUrl || cred.signaling_url,
                roomId: options.roomId || cred.room_id,
                deviceId: cred.device_id,
                deviceToken: cred.device_token,
                iceServers:
                    options.iceServers && options.iceServers.length > 0
                        ? options.iceServers
                        : DEFAULT_ICE_SERVERS
            };
            this.onStatusChange = options.onStatusChange || null;
            this.active = true;
            this.authenticated = false;
            this.manualDisconnect = false;
            this.isBackgrounded = false;
            this.reconnectOnForeground = false;
            this.backoffMs = 1000;
            this._openSignaling();
            return true;
        }

        handleAppBackground() {
            if (!this.active || this.manualDisconnect) {
                return;
            }
            this.isBackgrounded = true;
            this.reconnectOnForeground = true;
            this._cleanupTransportOnly();
            this._emitStatus("waiting", "Paused in background");
        }

        handleAppForeground() {
            this.isBackgrounded = false;
            if (this.reconnectOnForeground && this.active && !this.manualDisconnect && this.config) {
                this.reconnectOnForeground = false;
                this.backoffMs = 1000;
                this._openSignaling();
            }
        }

        _cleanupTransportOnly() {
            this.authenticated = false;
            clearTimeout(this.reconnectTimer);
            clearInterval(this.keepaliveTimer);
            this.reconnectTimer = null;
            this.keepaliveTimer = null;

            for (const pending of this.pendingRequests.values()) {
                clearTimeout(pending.timer);
                pending.reject(new Error("Connection paused"));
            }
            this.pendingRequests.clear();

            this._closePeer();
            if (this.ws) {
                const ws = this.ws;
                this.ws = null;
                try {
                    ws.close();
                } catch (_) {}
            }
        }

        disconnect(deactivate = true) {
            if (deactivate) {
                this.active = false;
                this.manualDisconnect = true;
                this.reconnectOnForeground = false;
            }
            this._cleanupTransportOnly();
            if (deactivate) {
                this._emitStatus("disconnected", "Disconnected");
            }
        }

        markExpectedPowerDisconnect(action) {
            this.expectedPowerDisconnect = action || "POWER";
        }

        _consumeExpectedPowerDisconnect() {
            const action = this.expectedPowerDisconnect;
            if (!action) return false;
            this.expectedPowerDisconnect = null;
            this.manualDisconnect = true;
            this.active = false;
            this._cleanupTransportOnly();
            const labels = {
                SLEEP: "Laptop entered sleep mode (disconnected)",
                SHUTDOWN: "Laptop is shutting down (disconnected)",
                RESTART: "Laptop is restarting (disconnected)"
            };
            this._emitStatus("disconnected", labels[action] || "Laptop disconnected");
            return true;
        }

        sendCommand(command, extraData = {}) {
            return new Promise((resolve, reject) => {
                if (!this.isChannelOpen()) {
                    reject(new Error("Authenticated DataChannel is not open"));
                    return;
                }

                const reqId = ++this.reqSeq;
                const payload = {
                    cmd: command,
                    req_id: reqId,
                    ...extraData
                };

                const timer = setTimeout(() => {
                    this.pendingRequests.delete(reqId);
                    reject(new Error("Command timed out"));
                }, 5000);

                this.pendingRequests.set(reqId, { resolve, reject, timer });

                try {
                    this.channel.send(JSON.stringify(payload));
                } catch (err) {
                    clearTimeout(timer);
                    this.pendingRequests.delete(reqId);
                    reject(err);
                }
            });
        }

        _emitStatus(state, detail, hostname) {
            if (typeof this.onStatusChange === "function") {
                this.onStatusChange({ state, detail, hostname });
            }
        }

        _openSignaling() {
            if (!this.active || !this.config || this.isBackgrounded) {
                return;
            }
            if (
                this.ws &&
                (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)
            ) {
                return;
            }

            this._emitStatus("connecting", "Authenticating with signaling...");

            let ws;
            try {
                ws = new WebSocket(this.config.signalingUrl);
            } catch (_) {
                this._scheduleReconnect("Invalid signaling URL");
                return;
            }

            this.ws = ws;

            ws.onopen = () => {
                if (this.ws !== ws) return;
                this.backoffMs = 1000;
                ws.send(
                    JSON.stringify({
                        type: "join",
                        room_id: this.config.roomId,
                        role: "client",
                        mode: "control",
                        device_id: this.config.deviceId,
                        auth_token: this.config.deviceToken
                    })
                );

                clearInterval(this.keepaliveTimer);
                this.keepaliveTimer = setInterval(() => {
                    if (ws.readyState === WebSocket.OPEN) {
                        ws.send(JSON.stringify({ type: "ping" }));
                    }
                    if (this.isChannelOpen()) {
                        this.channel.send(JSON.stringify({ type: "ping" }));
                    }
                }, 25000);
            };

            ws.onmessage = async (event) => {
                if (this.ws !== ws) return;
                let msg;
                try {
                    msg = JSON.parse(event.data);
                } catch (_) {
                    return;
                }
                await this._handleSignalingMessage(msg);
            };

            ws.onerror = () => {};

            ws.onclose = () => {
                if (this.ws !== ws) return;
                clearInterval(this.keepaliveTimer);
                this.keepaliveTimer = null;
                this.ws = null;
                if (this._consumeExpectedPowerDisconnect()) return;
                if (!this.manualDisconnect && this.active && !this.isBackgrounded) {
                    this._scheduleReconnect("Signaling disconnected");
                }
            };
        }

        async _handleSignalingMessage(msg) {
            if (!msg || typeof msg !== "object") return;

            if (msg.type === "joined") {
                const signalingIce = sanitizeIceServers(msg.ice_servers);
                if (signalingIce.length > 0 && this.config) {
                    this.config.iceServers = signalingIce;
                }
                console.info(
                    "[LaptopRemoteRTC] Joined room; iceServers=" +
                        (this.config && this.config.iceServers ? this.config.iceServers.length : 0) +
                        " turn=" +
                        hasTurnServer(this.config ? this.config.iceServers : [])
                );
                if (msg.peer_present) {
                    await this._startPeerOffer();
                } else {
                    this._emitStatus("waiting", "Waiting for laptop...");
                }
            } else if (msg.type === "peer_joined") {
                await this._startPeerOffer();
            } else if (msg.type === "answer" && msg.sdp && this.pc) {
                await this.pc.setRemoteDescription(new RTCSessionDescription(msg.sdp));
            } else if (msg.type === "ice_candidate" && msg.candidate && this.pc) {
                try {
                    await this.pc.addIceCandidate(new RTCIceCandidate(msg.candidate));
                } catch (_) {}
            } else if (msg.type === "peer_left") {
                this._closePeer();
                if (this._consumeExpectedPowerDisconnect()) return;
                this._emitStatus("waiting", "Laptop disconnected; waiting...");
            } else if (msg.type === "error") {
                if (msg.message === "Unauthorized device" || msg.message === "Device access revoked") {
                    this.disconnect(true);
                    this._emitStatus("auth_failed", msg.message);
                    return;
                }
                this._emitStatus("error", msg.message || "Signaling error");
            }
        }

        _closePeer() {
            this.authenticated = false;
            if (this.channel) {
                try {
                    this.channel.close();
                } catch (_) {}
                this.channel = null;
            }
            if (this.pc) {
                try {
                    this.pc.close();
                } catch (_) {}
                this.pc = null;
            }
        }

        async _startPeerOffer() {
            this._closePeer();
            this._emitStatus("connecting", "Negotiating P2P...");

            const pc = new RTCPeerConnection({
                iceServers: this.config.iceServers
            });
            this.pc = pc;

            const channel = pc.createDataChannel("remote-control", { ordered: true });
            this.channel = channel;

            channel.onopen = () => {
                if (this.channel !== channel) return;
                channel.send(
                    JSON.stringify({
                        type: "auth",
                        device_id: this.config.deviceId,
                        device_token: this.config.deviceToken
                    })
                );
            };

            channel.onclose = () => {
                if (this.channel !== channel) return;
                this.authenticated = false;
                if (this._consumeExpectedPowerDisconnect()) return;
                if (this.active && !this.manualDisconnect && !this.isBackgrounded) {
                    this._emitStatus("reconnecting", "DataChannel closed; reconnecting...");
                }
            };

            channel.onmessage = (event) => {
                let data;
                try {
                    data = JSON.parse(event.data);
                } catch (_) {
                    return;
                }

                if (data.type === "status" && data.status === "connected") {
                    this.authenticated = true;
                    this._emitStatus("connected", "Connected (WebRTC)", data.hostname);
                    return;
                }

                if (data.type === "auth_error") {
                    this.disconnect(true);
                    this._emitStatus("auth_failed", data.message || "Authentication failed");
                    return;
                }

                if (data.type === "pong") {
                    return;
                }

                if (data.req_id && this.pendingRequests.has(data.req_id)) {
                    const pending = this.pendingRequests.get(data.req_id);
                    this.pendingRequests.delete(data.req_id);
                    clearTimeout(pending.timer);
                    pending.resolve(data);
                }
            };

            pc.onicegatheringstatechange = () => {
                if (this.pc !== pc) return;
                console.info("[LaptopRemoteRTC] ICE gathering state=" + pc.iceGatheringState);
            };

            pc.oniceconnectionstatechange = () => {
                if (this.pc !== pc) return;
                console.info("[LaptopRemoteRTC] ICE connection state=" + pc.iceConnectionState);
            };

            pc.onicecandidateerror = (event) => {
                if (this.pc !== pc) return;
                const code = event && event.errorCode !== undefined ? event.errorCode : "unknown";
                const url = event && event.url ? event.url : "unknown";
                console.warn("[LaptopRemoteRTC] ICE candidate error code=" + code + " url=" + url);
            };

            pc.onicecandidate = (event) => {
                if (event.candidate) {
                    const candStr = String(event.candidate.candidate || "");
                    const match = /\btyp\s+(\w+)/.exec(candStr);
                    console.info("[LaptopRemoteRTC] Local ICE candidate type=" + (match ? match[1] : "unknown"));
                }
                if (event.candidate && this.ws && this.ws.readyState === WebSocket.OPEN) {
                    this.ws.send(
                        JSON.stringify({
                            type: "ice_candidate",
                            room_id: this.config.roomId,
                            candidate: event.candidate.toJSON()
                        })
                    );
                }
            };

            pc.onconnectionstatechange = () => {
                if (this.pc !== pc) return;
                console.info("[LaptopRemoteRTC] PeerConnection state=" + pc.connectionState);
                if (pc.connectionState === "connected" && typeof pc.getStats === "function") {
                    pc.getStats().then((stats) => {
                        let selected = null;
                        stats.forEach((report) => {
                            if (report.type === "candidate-pair" && report.state === "succeeded" && (report.nominated || !selected)) {
                                selected = report;
                            }
                        });
                        if (selected) {
                            const local = stats.get(selected.localCandidateId);
                            const remote = stats.get(selected.remoteCandidateId);
                            console.info(
                                "[LaptopRemoteRTC] Selected ICE pair local=" +
                                    (local ? local.candidateType : "unknown") +
                                    " remote=" +
                                    (remote ? remote.candidateType : "unknown")
                            );
                        }
                    }).catch(() => {});
                }
                if (pc.connectionState === "failed" || pc.connectionState === "disconnected") {
                    if (this.expectedPowerDisconnect) {
                        this._consumeExpectedPowerDisconnect();
                        return;
                    }
                }
                if (pc.connectionState === "failed") {
                    this._closePeer();
                    if (this.active && !this.manualDisconnect && !this.isBackgrounded) {
                        this._emitStatus("connecting", "ICE failed; retrying...");
                        if (this.ws && this.ws.readyState === WebSocket.OPEN) {
                            this._startPeerOffer().catch(() => {});
                        }
                    }
                }
            };

            const offer = await pc.createOffer();
            await pc.setLocalDescription(offer);

            if (this.ws && this.ws.readyState === WebSocket.OPEN) {
                this.ws.send(
                    JSON.stringify({
                        type: "offer",
                        room_id: this.config.roomId,
                        device_id: this.config.deviceId,
                        sdp: {
                            type: pc.localDescription.type,
                            sdp: pc.localDescription.sdp
                        }
                    })
                );
            }
        }

        _scheduleReconnect(reason) {
            if (this.isBackgrounded || !this.active || this.manualDisconnect) {
                return;
            }
            clearTimeout(this.reconnectTimer);
            const delay = this.backoffMs;
            this.backoffMs = Math.min(this.backoffMs * 2, 30000);
            this._emitStatus("reconnecting", `${reason}. Retrying in ${Math.round(delay / 1000)}s...`);
            this.reconnectTimer = setTimeout(() => {
                this._openSignaling();
            }, delay);
        }
    }

    global.LaptopRemoteRTC = new LaptopRemoteRTCClient();
})(window);
