import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, "..");
const wwwDir = path.join(rootDir, "www");
const staticDir = path.join(rootDir, "static");
const templatePath = path.join(rootDir, "templates", "remote.html");

fs.mkdirSync(wwwDir, { recursive: true });

for (const asset of ["style.css", "webrtc_client.js", "app.js", "logo.png"]) {
    fs.copyFileSync(path.join(staticDir, asset), path.join(wwwDir, asset));
}

let html = fs.readFileSync(templatePath, "utf8");
html = html.replace(
    /content="width=device-width, initial-scale=1\.0"/,
    'content="width=device-width, initial-scale=1.0, viewport-fit=cover"'
);
html = html.replace(
    /\{\{\s*url_for\('static',\s*filename='([^']+)'\)\s*\}\}/g,
    "$1"
);

fs.writeFileSync(path.join(wwwDir, "index.html"), html, "utf8");
console.log("Synced static frontend assets to www/");
