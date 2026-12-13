import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, "..");

function createRtcSandbox() {
    const infoLogs = [];
    const peerConfigs = [];

    class FakePeerConnection {
        constructor(cfg) {
            this.cfg = cfg;
            this.iceGatheringState = "new";
            this.iceConnectionState = "new";
            this.connectionState = "new";
            this.localDescription = { type: "offer", sdp: "v=0" };
            peerConfigs.push(cfg);
        }
        createDataChannel() { return { send() {}, close() {} }; }
        async createOffer() { return { type: "offer", sdp: "v=0" }; }
        async setLocalDescription() {}
        close() {}
    }

    const sandbox = {
        console: {
            info: (msg) => infoLogs.push(String(msg)),
            warn: (msg) => infoLogs.push(String(msg)),
            error: (msg) => infoLogs.push(String(msg)),
        },
        TextEncoder,
        TextDecoder,
        Date,
        setTimeout,
        clearTimeout,
        setInterval: () => 1,
        clearInterval() {},
        WebSocket: class {
            static OPEN = 1;
            constructor() { this.readyState = 1; }
            send() {}
            close() {}
        },
        RTCPeerConnection: FakePeerConnection,
        RTCSessionDescription: class {},
        RTCIceCandidate: class {},
        crypto: { subtle: {}, getRandomValues: (a) => a },
        localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
        window: { location: { protocol: "https:" } },
    };
    sandbox.window.window = sandbox.window;
    sandbox.globalThis = sandbox;

    const src = fs.readFileSync(path.join(rootDir, "static", "webrtc_client.js"), "utf8");
    vm.runInNewContext(src, sandbox, { filename: "static/webrtc_client.js" });

    return { client: sandbox.window.LaptopRemoteRTC, infoLogs, peerConfigs };
}

test("joined signaling applies valid TURN ice_servers without logging credentials", async () => {
    const { client, infoLogs, peerConfigs } = createRtcSandbox();
    client.config = {
        signalingUrl: "wss://example.onrender.com",
        roomId: "abcd1234",
        deviceId: "dev-1",
        deviceToken: "tok-1234567890123456",
        iceServers: [{ urls: ["stun:stun.l.google.com:19302"] }],
    };
    client.ws = { readyState: 1, send() {} };

    await client._handleSignalingMessage({
        type: "joined",
        peer_present: true,
        ice_servers: [
            { urls: ["stun:stun.l.google.com:19302"] },
            {
                urls: ["turn:turn.example.com:3478?transport=udp", "turns:turn.example.com:5349?transport=tcp"],
                username: "1700003600:client-abcd",
                credential: "super-secret-turn-hmac",
            },
        ],
    });

    assert.equal(peerConfigs.length, 1);
    assert.equal(peerConfigs[0].iceServers.length, 2);
    assert.equal(peerConfigs[0].iceServers[1].username, "1700003600:client-abcd");
    const joinedLogs = infoLogs.join("\n");
    assert.doesNotMatch(joinedLogs, /super-secret-turn-hmac/);
    assert.doesNotMatch(joinedLogs, /1700003600:client-abcd/);
    assert.match(joinedLogs, /turn=true/);
});

test("malformed ice_servers in joined falls back to existing DEFAULT_ICE_SERVERS", async () => {
    const { client, peerConfigs } = createRtcSandbox();
    const defaultIce = [{ urls: ["stun:stun.l.google.com:19302"] }];
    client.config = {
        signalingUrl: "wss://example.onrender.com",
        roomId: "abcd1234",
        deviceId: "dev-1",
        deviceToken: "tok-1234567890123456",
        iceServers: defaultIce,
    };
    client.ws = { readyState: 1, send() {} };

    await client._handleSignalingMessage({
        type: "joined",
        peer_present: true,
        ice_servers: [{ urls: ["http://bad-scheme"] }, "bad"],
    });

    assert.equal(peerConfigs.length, 1);
    assert.deepEqual(peerConfigs[0].iceServers, defaultIce);
});
