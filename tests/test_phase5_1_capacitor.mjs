import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, "..");

test("capacitor.config.json is configured for secure Android WebView", () => {
    const cfg = JSON.parse(fs.readFileSync(path.join(rootDir, "capacitor.config.json"), "utf8"));
    assert.equal(cfg.appId, "com.laptopremote.app");
    assert.equal(cfg.appName, "Laptop Remote");
    assert.equal(cfg.webDir, "www");
    assert.equal(cfg.server?.androidScheme, "https");
});

test("www static bundle has no Jinja2 templates and preserves all controls", () => {
    for (const file of ["index.html", "style.css", "webrtc_client.js", "app.js", "logo.png"]) {
        assert.ok(fs.existsSync(path.join(rootDir, "www", file)), `Missing www/${file}`);
    }

    const html = fs.readFileSync(path.join(rootDir, "www", "index.html"), "utf8");
    assert.ok(!html.includes("{{"), "www/index.html must not contain Jinja2 {{ expressions");
    assert.ok(html.includes('href="style.css"'));
    assert.ok(html.includes('src="webrtc_client.js"'));
    assert.ok(html.includes('src="app.js"'));
    assert.ok(html.includes('id="tab-home"'));
    assert.ok(html.includes('id="tab-touchpad"'));
    assert.ok(html.includes('id="tab-controls"'));
    assert.ok(html.includes('id="tab-settings"'));
    assert.ok(html.includes('class="bottom-nav"'));

    for (const cmd of [
        "VOLDOWN", "PLAY", "VOLUP", "BACKWARD", "FORWARD",
        "UP", "LEFT", "DOWN", "RIGHT",
        "UP_m", "LEFT_m", "DOWN_m", "RIGHT_m",
        "CLICK", "DOUBLE_CLICK", "RIGHT_CLICK",
        "MINIMIZE", "MAXIMIZE", "ALT_TAB"
    ]) {
        assert.ok(html.includes(`'${cmd}'`), `Missing control button for ${cmd}`);
    }
});

test("Android project assets and permissions are synced", () => {
    const publicDir = path.join(rootDir, "android", "app", "src", "main", "assets", "public");
    for (const file of ["index.html", "style.css", "webrtc_client.js", "app.js", "logo.png"]) {
        assert.ok(fs.existsSync(path.join(publicDir, file)), `Missing synced asset ${file}`);
    }

    const manifest = fs.readFileSync(
        path.join(rootDir, "android", "app", "src", "main", "AndroidManifest.xml"),
        "utf8"
    );
    assert.ok(manifest.includes("android.permission.INTERNET"));
    assert.ok(manifest.includes("android.permission.ACCESS_NETWORK_STATE"));
});

test("webrtc_client.js and app.js load cleanly in Capacitor WebView context", () => {
    const fakeEl = () => ({
        textContent: "",
        value: "",
        classList: { add() {}, remove() {} },
        addEventListener() {}
    });
    const elements = new Map();
    const storage = new Map();

    const sandbox = {
        console,
        TextEncoder,
        TextDecoder,
        setTimeout,
        clearTimeout,
        setInterval: () => 1,
        clearInterval() {},
        addEventListener() {},
        localStorage: {
            getItem: (k) => (storage.has(k) ? storage.get(k) : null),
            setItem: (k, v) => storage.set(k, String(v)),
            removeItem: (k) => storage.delete(k)
        },
        document: {
            getElementById: (id) => {
                if (!elements.has(id)) elements.set(id, fakeEl());
                return elements.get(id);
            },
            querySelectorAll: () => []
        },
        Capacitor: {
            isNativePlatform: () => true
        }
    };
    sandbox.window = sandbox;

    const rtcCode = fs.readFileSync(path.join(rootDir, "www", "webrtc_client.js"), "utf8");
    const appCode = fs.readFileSync(path.join(rootDir, "www", "app.js"), "utf8");

    vm.runInNewContext(rtcCode, sandbox, { filename: "webrtc_client.js" });
    vm.runInNewContext(appCode, sandbox, { filename: "app.js" });

    assert.ok(sandbox.LaptopRemoteRTC, "LaptopRemoteRTC should be attached to window");
    assert.equal(typeof sandbox.sendCommand, "function");
    assert.equal(typeof sandbox.pairWebRTCDevice, "function");
    assert.equal(typeof sandbox.connectWebRTC, "function");
    assert.equal(typeof sandbox.disconnectWebRTC, "function");
    assert.equal(typeof sandbox.forgetWebRTCDevice, "function");
    assert.equal(typeof sandbox.switchTab, "function");
    sandbox.switchTab("touchpad");
    assert.equal(elements.get("status-text").textContent, "WebRTC Offline");
});
