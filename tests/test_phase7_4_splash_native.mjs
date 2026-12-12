import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, "..");

test("@capacitor/splash-screen is installed and configured in capacitor.config.json", () => {
    const pkg = JSON.parse(fs.readFileSync(path.join(rootDir, "package.json"), "utf8"));
    assert.ok(pkg.dependencies["@capacitor/splash-screen"], "@capacitor/splash-screen must be installed");

    const capConfig = JSON.parse(fs.readFileSync(path.join(rootDir, "capacitor.config.json"), "utf8"));
    assert.equal(capConfig.appId, "com.laptopremote.app");
    const splash = capConfig.plugins && capConfig.plugins.SplashScreen;
    assert.ok(splash, "SplashScreen plugin config must exist");
    assert.equal(splash.backgroundColor, "#000000");
    assert.equal(splash.androidSplashResourceName, "splash");
    assert.equal(splash.androidScaleType, "FIT_CENTER");
    assert.equal(splash.launchAutoHide, true);
    assert.equal(splash.showSpinner, false);
});

test("Android 12+ splash icon, legacy splash drawables, and launcher background use black (#000000)", () => {
    const resDir = path.join(rootDir, "android", "app", "src", "main", "res");
    assert.ok(fs.existsSync(path.join(resDir, "drawable-nodpi", "splash_icon.png")));
    assert.ok(fs.existsSync(path.join(resDir, "drawable", "splash.png")));
    assert.ok(fs.existsSync(path.join(resDir, "drawable-port-xxhdpi", "splash.png")));
    assert.ok(fs.existsSync(path.join(resDir, "drawable-land-xxhdpi", "splash.png")));

    const launcherBg = fs.readFileSync(path.join(resDir, "values", "ic_launcher_background.xml"), "utf8");
    assert.match(launcherBg, /#000000/);
});

test("Android styles.xml and colors.xml configure Android 12+ SplashScreen and Black (#010505) bars", () => {
    const resDir = path.join(rootDir, "android", "app", "src", "main", "res");
    const colorsXml = fs.readFileSync(path.join(resDir, "values", "colors.xml"), "utf8");
    assert.match(colorsXml, /<color name="brand_black">#010505<\/color>/);
    assert.match(colorsXml, /<color name="brand_neon_cyan">#59DCDC<\/color>/);

    const stylesXml = fs.readFileSync(path.join(resDir, "values", "styles.xml"), "utf8");
    assert.match(stylesXml, /windowSplashScreenBackground/);
    assert.match(stylesXml, /@drawable\/splash_icon/);
    assert.match(stylesXml, /postSplashScreenTheme.*@style\/AppTheme\.NoActionBar/);
    assert.match(stylesXml, /android:statusBarColor/);
    assert.match(stylesXml, /android:navigationBarColor/);
});

test("AndroidManifest.xml and MainActivity.java configure portrait, adjustResize, and dark WebView/bars", () => {
    const manifest = fs.readFileSync(
        path.join(rootDir, "android", "app", "src", "main", "AndroidManifest.xml"),
        "utf8"
    );
    assert.match(manifest, /android:screenOrientation="portrait"/);
    assert.match(manifest, /android:windowSoftInputMode="adjustResize"/);

    const mainActivity = fs.readFileSync(
        path.join(rootDir, "android", "app", "src", "main", "java", "com", "laptopremote", "app", "MainActivity.java"),
        "utf8"
    );
    assert.match(mainActivity, /#010505/);
    assert.match(mainActivity, /setStatusBarColor/);
    assert.match(mainActivity, /setNavigationBarColor/);
    assert.match(mainActivity, /setBackgroundColor/);
});
