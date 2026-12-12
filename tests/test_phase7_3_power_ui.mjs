import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, "..");

function createAppSandbox({ rtcActive = true, sendImpl = null } = {}) {
    const elements = new Map();

    function makeEl(id, extra = {}) {
        const el = {
            id,
            textContent: "",
            value: "",
            hidden: false,
            disabled: false,
            classList: {
                _set: new Set(),
                add(...c) { c.forEach((x) => this._set.add(x)); },
                remove(...c) { c.forEach((x) => this._set.delete(x)); },
                toggle(c, f) { f ? this._set.add(c) : this._set.delete(c); },
                contains(c) { return this._set.has(c); },
            },
            addEventListener() {},
            ...extra,
        };
        elements.set(id, el);
        return el;
    }

    makeEl("status-dot");
    makeEl("status-text");
    makeEl("hostname");
    makeEl("message");
    makeEl("touchpad");
    makeEl("rtc-paired-info");
    makeEl("settings-device-detail");
    makeEl("settings-signaling-url");
    makeEl("settings-connection-state");
    makeEl("power-sleep-btn");
    makeEl("power-restart-btn");
    makeEl("power-shutdown-btn");
    makeEl("power-confirm-modal", { hidden: true });
    makeEl("power-modal-title");
    makeEl("power-modal-message");
    makeEl("power-modal-cancel");
    makeEl("power-modal-confirm");

    const expectedDisconnects = [];
    const sentCommands = [];

    const rtcMock = {
        isActive: () => rtcActive,
        isChannelOpen: () => rtcActive,
        getSavedCredential: async () => null,
        markExpectedPowerDisconnect: (action) => expectedDisconnects.push(action),
        sendCommand: async (cmd) => {
            sentCommands.push(cmd);
            if (sendImpl) return await sendImpl(cmd);
            return { success: true, command: cmd, status: "acknowledged" };
        },
        disconnect() {},
    };

    const sandbox = {
        console,
        setTimeout,
        clearTimeout,
        setInterval: () => 1,
        clearInterval() {},
        fetch: async () => ({ json: async () => ({ status: "disconnected" }) }),
        window: {
            LaptopRemoteRTC: rtcMock,
            addEventListener() {},
        },
        document: {
            getElementById: (id) => elements.get(id) || null,
            querySelectorAll: () => [],
            addEventListener() {},
        },
        localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
        navigator: {},
    };
    sandbox.window.document = sandbox.document;
    sandbox.globalThis = sandbox;

    const appSource = fs.readFileSync(path.join(rootDir, "static", "app.js"), "utf8");
    vm.runInNewContext(appSource, sandbox, { filename: "static/app.js" });

    return { sandbox, elements, expectedDisconnects, sentCommands };
}

test("remote.html includes Power Management controls and confirmation modal", () => {
    const html = fs.readFileSync(path.join(rootDir, "templates", "remote.html"), "utf8");
    for (const id of [
        "power-sleep-btn",
        "power-restart-btn",
        "power-shutdown-btn",
        "power-confirm-modal",
        "power-modal-title",
        "power-modal-message",
        "power-modal-cancel",
        "power-modal-confirm",
    ]) {
        assert.ok(html.includes(id), `Missing ${id} in remote.html`);
    }
});

test("Power confirmation dialogs display correct prompts and cancel performs no action", () => {
    const { sandbox, elements, sentCommands } = createAppSandbox();

    const cases = [
        ["SLEEP", "Put your laptop to sleep? Your current remote session will disconnect."],
        ["SHUTDOWN", "Are you sure you want to shut down your laptop? The remote connection will be lost."],
        ["RESTART", "Restart your laptop? The current remote connection will disconnect."],
    ];

    for (const [action, expectedMsg] of cases) {
        sandbox.requestPowerAction(action);
        assert.equal(elements.get("power-confirm-modal").hidden, false);
        assert.equal(elements.get("power-modal-message").textContent, expectedMsg);
        sandbox.cancelPowerAction();
        assert.equal(elements.get("power-confirm-modal").hidden, true);
    }

    assert.equal(sentCommands.length, 0);
});

test("Confirm submits once, disables buttons during execution, and marks expected disconnect", async () => {
    let resolveSend;
    const { sandbox, elements, sentCommands, expectedDisconnects } = createAppSandbox({
        sendImpl: () => new Promise((r) => { resolveSend = r; }),
    });

    sandbox.requestPowerAction("SLEEP");
    const first = sandbox.confirmPowerAction();
    // Duplicate click while in flight must be ignored
    const second = sandbox.confirmPowerAction();

    assert.equal(elements.get("power-modal-confirm").disabled, true);
    assert.equal(elements.get("power-modal-confirm").textContent, "Submitting...");
    assert.equal(elements.get("power-sleep-btn").disabled, true);
    assert.equal(elements.get("power-shutdown-btn").disabled, true);

    resolveSend({ success: true, command: "SLEEP", status: "acknowledged" });
    await Promise.all([first, second]);

    assert.deepEqual(sentCommands, ["SLEEP"]);
    assert.deepEqual(expectedDisconnects, ["SLEEP"]);
    assert.equal(elements.get("power-confirm-modal").hidden, true);
    assert.equal(elements.get("power-sleep-btn").disabled, false);
    assert.match(elements.get("message").textContent, /Sleep command sent/i);
});

test("Failed power request shows error and keeps UI usable", async () => {
    const { sandbox, elements, expectedDisconnects } = createAppSandbox({
        sendImpl: async () => ({ success: false, message: "Power command rate limit exceeded; please wait" }),
    });

    sandbox.requestPowerAction("RESTART");
    await sandbox.confirmPowerAction();

    assert.equal(expectedDisconnects.length, 0);
    assert.equal(elements.get("power-confirm-modal").hidden, true);
    assert.equal(elements.get("power-restart-btn").disabled, false);
    assert.match(elements.get("message").textContent, /rate limit exceeded/i);
});

test("WebRTC client treats expected power disconnect as clean disconnect, not auth failure", () => {
    const statuses = [];
    const sandbox = {
        console,
        TextEncoder,
        TextDecoder,
        Date,
        setTimeout,
        clearTimeout,
        setInterval: () => 1,
        clearInterval() {},
        WebSocket: class {},
        RTCPeerConnection: class {},
        RTCSessionDescription: class {},
        RTCIceCandidate: class {},
        crypto: { subtle: {}, getRandomValues: (a) => a },
        localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
        window: { location: { protocol: "https:" } },
    };
    sandbox.window.window = sandbox.window;
    sandbox.globalThis = sandbox;

    const rtcSource = fs.readFileSync(path.join(rootDir, "static", "webrtc_client.js"), "utf8");
    vm.runInNewContext(rtcSource, sandbox, { filename: "static/webrtc_client.js" });

    const client = sandbox.window.LaptopRemoteRTC;
    client.active = true;
    client.authenticated = true;
    client.onStatusChange = (s) => statuses.push(s);

    client.markExpectedPowerDisconnect("SHUTDOWN");
    assert.equal(client._consumeExpectedPowerDisconnect(), true);
    assert.equal(client.active, false);
    assert.equal(statuses.length, 1);
    assert.equal(statuses[0].state, "disconnected");
    assert.match(statuses[0].detail, /shutting down/i);
});
