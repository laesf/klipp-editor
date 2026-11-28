// Regenerates the desktop app icons from the approved masters.
// `tauri icon` writes a whole set from one image (Android, iOS and Store tiles too), so it runs in a
// temporary folder and only the desktop files are copied: the macOS set and PNGs from app-icon.png,
// icon.ico from app-icon-windows.png, which is framed tighter for small Windows sizes.
import { execFileSync } from "node:child_process";
import { copyFileSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const root = import.meta.dirname;
const icons = join(root, "src-tauri", "icons");
const cli = join(root, "node_modules", "@tauri-apps", "cli", "tauri.js");

function generate(master, files) {
  const out = mkdtempSync(join(tmpdir(), "klipp-icons-"));
  try {
    execFileSync(process.execPath, [cli, "icon", join(root, master), "--output", out], { cwd: root, stdio: "inherit" });
    for (const file of files) copyFileSync(join(out, file), join(icons, file));
  } finally {
    rmSync(out, { recursive: true, force: true });
  }
}

// tauri icon writes the ICNS entries in a random order; sorting them makes the file reproducible.
function sortIcns(path) {
  const data = readFileSync(path);
  const entries = [];
  for (let at = 8; at < data.length; at += data.readUInt32BE(at + 4)) {
    entries.push(data.subarray(at, at + data.readUInt32BE(at + 4)));
  }
  entries.sort((a, b) => a.subarray(0, 4).toString("latin1").localeCompare(b.subarray(0, 4).toString("latin1")));
  writeFileSync(path, Buffer.concat([data.subarray(0, 8), ...entries]));
}

generate("app-icon.png", ["icon.icns", "icon.png", "32x32.png", "64x64.png", "128x128.png", "128x128@2x.png"]);
generate("app-icon-windows.png", ["icon.ico"]);
sortIcns(join(icons, "icon.icns"));
console.log("Icons regenerated. If the change is approved, update icons.sha256 (see docs/development.md).");
