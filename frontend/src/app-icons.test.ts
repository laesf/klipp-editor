import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";

// `npx tauri icon` rewrites every platform's icons from one image; this catches it and any other
// unapproved change. After an approved change, regenerate icons.sha256 as docs/development.md explains.
const root = join(import.meta.dirname, "..");
const locked = new Map(
  readFileSync(join(root, "icons.sha256"), "utf8").split(/\r?\n/).filter(Boolean)
    .map((line) => [line.slice(66), line.slice(0, 64)]),
);
const sha256 = (path: string) => createHash("sha256").update(readFileSync(join(root, path))).digest("hex");

test("the icon masters, the toolbar logo and every bundled icon match the approved hashes", () => {
  for (const [path, hash] of locked) assert.equal(sha256(path), hash, `${path} differs from icons.sha256`);
});

test("the icons folder holds only approved files", () => {
  const files = readdirSync(join(root, "src-tauri", "icons"), { recursive: true, withFileTypes: true })
    .filter((entry) => entry.isFile() && !entry.name.startsWith("."))
    .map((entry) => join(entry.parentPath, entry.name).slice(root.length + 1).replaceAll("\\", "/"));
  for (const file of files) assert.ok(locked.has(file), `${file} is not in icons.sha256`);
});
