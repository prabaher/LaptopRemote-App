import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, "..");

function createClientSandbox({ isNative = true, securePlugin = null, qrPlugin = null } = {}) {
    const localMap = new Map();
    const wsInstances = [];

    class FakeWebSocket {
        static OPEN = 1;
        static CONNECTING = 0;
        static CLOSED = 3;

        constructor(url) {
            this.url = url;
            this.readyState = FakeWebSocket.CONNECTING;
            this.sent = [];
            wsInstances.push(this);
        }

        send(data) {
            this.sent.push(JSON.parse(data));
        }

        close() {
            this.readyState = FakeWebSocket.CLOSED;
        }
    }

    const sandbox = {
        console,
        TextEncoder,
        TextDecoder,
        Date,
        setTimeout,
        clearTimeout,
        setInterval: () => 1,
        clearInterval() {},
        WebSocket: FakeWebSocket,
        localStorage: {
            getItem: (k) => (localMap.has(k) ? localMap.get(k) : null),
            setItem: (k, v) => localMap.set(k, String(v)),
            removeItem: (k) => localMap.delete(k)
        },
        Capacitor: {
            isNativePlatform: () => isNative,
            Plugins: {
                ...(securePlugin ? { SecureCredential: securePlugin } : {}),
                ...(qrPlugin ? { QrScanner: qrPlugin } : {})
            }
        }
    };
    sandbox.window = sandbox;

    const code = fs.readFileSync(path.join(rootDir, "www", "webrtc_client.js"), "utf8");
    vm.runInNewContext(code, sandbox, { filename: "webrtc_client.js" });
    return { client: sandbox.LaptopRemoteRTC, localMap, wsInstances, FakeWebSocket };
}

test("native secure storage saves, reads, clears without touching localStorage", async () => {
    let encryptedBlob = null;
    const securePlugin = {
        saveCredential: async ({ value }) => {
            encryptedBlob = value;
            return { saved: true };
        },
        getCredential: async () => ({ value: encryptedBlob }),
        clearCredential: async () => {
            encryptedBlob = null;
            return { cleared: true };
        }
    };

    const { client, localMap } = createClientSandbox({ isNative: true, securePlugin });
    localMap.set("lr_paired_credential_v1", "stale-plaintext");

    const cred = {
        signaling_url: "wss://example.onrender.com",
        room_id: "a".repeat(32),
        device_id: "dev_android_1",
        device_token: "secret-device-token-123456",
        expires_at: new Date(Date.now() + 86400000).toISOString()
    };

    await client.saveCredential(cred);
    assert.equal(localMap.has("lr_paired_credential_v1"), false);
    assert.ok(encryptedBlob !== null);

    const loaded = await client.getSavedCredential();
    assert.deepEqual(JSON.parse(JSON.stringify(loaded)), cred);

    await client.clearCredential();
    assert.equal(await client.getSavedCredential(), null);
});

test("invalid, missing, and expired credentials are rejected and cleared", async () => {
    let stored = JSON.stringify({
        signaling_url: "wss://example.onrender.com",
        room_id: "a".repeat(32),
        device_id: "dev_exp",
        device_token: "secret-device-token-123456",
        expires_at: new Date(Date.now() - 5000).toISOString()
    });
    const securePlugin = {
        saveCredential: async ({ value }) => { stored = value; },
        getCredential: async () => ({ value: stored }),
        clearCredential: async () => { stored = null; }
    };

    const { client } = createClientSandbox({ isNative: true, securePlugin });
    assert.equal(await client.getSavedCredential(), null);
    assert.equal(stored, null);

    await assert.rejects(() => client.saveCredential({ device_id: "only-id" }), /Invalid device credential/);
});

test("browser mode preserves localStorage compatibility", async () => {
    const { client, localMap } = createClientSandbox({ isNative: false });
    const cred = {
        signaling_url: "wss://example.onrender.com",
        room_id: "b".repeat(32),
        device_id: "dev_browser_1",
        device_token: "browser-token-123456",
        expires_at: new Date(Date.now() + 86400000).toISOString()
    };

    await client.saveCredential(cred);
    assert.ok(localMap.has("lr_paired_credential_v1"));
    assert.deepEqual(JSON.parse(JSON.stringify(await client.getSavedCredential())), cred);

    await client.clearCredential();
    assert.equal(localMap.has("lr_paired_credential_v1"), false);
});

test("QR scanner handles success, cancellation, and invalid QR payloads", async () => {
    const validQr = JSON.stringify({
        v: 1,
        signaling_url: "wss://example.onrender.com",
        room_id: "c".repeat(32),
        pairing_id: "pair_1234",
        host_pubkey: "AAAA",
        expires_at: Math.floor(Date.now() / 1000) + 120
    });

    let nextScan = { cancelled: false, content: validQr, cameraStartupMs: 120, qrDetectionMs: 85 };
    const qrPlugin = {
        scan: async () => nextScan
    };

    const { client } = createClientSandbox({ isNative: true, qrPlugin });

    const ok = await client.scanQRCode();
    assert.equal(ok.cancelled, false);
    assert.equal(ok.payload.pairing_id, "pair_1234");
    assert.equal(ok.timings.cameraStartupMs, 120);
    assert.equal(ok.timings.qrDetectionMs, 85);
    assert.equal(typeof ok.timings.payloadValidationMs, "number");

    nextScan = { cancelled: true, content: null };
    const cancelled = await client.scanQRCode();
    assert.equal(cancelled.cancelled, true);

    nextScan = { cancelled: false, content: "{not-json" };
    await assert.rejects(() => client.scanQRCode(), /not valid JSON/);

    nextScan = { cancelled: false, content: JSON.stringify({ signaling_url: "http://bad", room_id: "1234" }) };
    await assert.rejects(() => client.scanQRCode(), /missing required pairing fields/);
});

test("lifecycle transitions prevent duplicate WebSockets and reconnect on foreground", async () => {
    const cred = {
        signaling_url: "wss://example.onrender.com",
        room_id: "d".repeat(32),
        device_id: "dev_life_1",
        device_token: "life-token-123456",
        expires_at: new Date(Date.now() + 86400000).toISOString()
    };
    let stored = JSON.stringify(cred);
    const securePlugin = {
        saveCredential: async ({ value }) => { stored = value; },
        getCredential: async () => ({ value: stored }),
        clearCredential: async () => { stored = null; }
    };

    const { client, wsInstances, FakeWebSocket } = createClientSandbox({ isNative: true, securePlugin });
    const started = await client.connect();
    assert.equal(started, true);
    assert.equal(wsInstances.length, 1);

    // Calling _openSignaling while already CONNECTING must not create a duplicate WebSocket
    client._openSignaling();
    assert.equal(wsInstances.length, 1);

    // Verify auth join message format on open
    wsInstances[0].readyState = FakeWebSocket.OPEN;
    wsInstances[0].onopen();
    assert.equal(wsInstances[0].sent[0].type, "join");
    assert.equal(wsInstances[0].sent[0].mode, "control");
    assert.equal(wsInstances[0].sent[0].device_id, "dev_life_1");
    assert.equal(wsInstances[0].sent[0].auth_token, "life-token-123456");

    // Backgrounding closes transport cleanly
    client.handleAppBackground();
    assert.equal(wsInstances[0].readyState, FakeWebSocket.CLOSED);
    assert.equal(client.reconnectOnForeground, true);

    // While backgrounded, _openSignaling must not open a socket
    client._openSignaling();
    assert.equal(wsInstances.length, 1);

    // Foregrounding reconnects once
    client.handleAppForeground();
    assert.equal(wsInstances.length, 2);

    client.disconnect(true);
});

test("pairWithQRPayload blocks ws:// on https:// WebView and resets isPairing", async () => {
    const { client } = createClientSandbox({ isNative: true });
    // Inject https location and WebCrypto subtle mock
    const stages = [];
    client.parseQRPayload;
    const qrPayload = {
        v: 1,
        signaling_url: "ws://192.168.1.50:8765",
        room_id: "e".repeat(32),
        pairing_id: "pair_ws_check",
        host_pubkey: "AAAA"
    };

    // Create sandbox with https location and crypto.subtle
    const sandbox = {
        console,
        TextEncoder,
        TextDecoder,
        Date,
        setTimeout,
        clearTimeout,
        setInterval: () => 1,
        clearInterval() {},
        location: { protocol: "https:" },
        crypto: { subtle: {}, getRandomValues: (a) => a },
        localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
        Capacitor: { isNativePlatform: () => true, Plugins: {} }
    };
    sandbox.window = sandbox;
    vm.runInNewContext(
        fs.readFileSync(path.join(rootDir, "www", "webrtc_client.js"), "utf8"),
        sandbox
    );

    await assert.rejects(
        () => sandbox.LaptopRemoteRTC.pairWithQRPayload(qrPayload, "123456", "Phone", (s) => stages.push(s)),
        /Android HTTPS WebView blocks ws:\/\/ cleartext WebSockets/
    );
    assert.equal(sandbox.LaptopRemoteRTC.isPairing, false);
    assert.ok(stages.includes("Validating QR payload..."));
});
