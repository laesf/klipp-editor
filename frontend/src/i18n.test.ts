import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";
import { describe, errorText, initialLocale, LocalizedError, MESSAGES, storeLocale } from "./i18n.ts";

const root = join(import.meta.dirname, "..", "..");
const read = (path: string) => readFileSync(join(root, path), "utf8");

// Sample arguments for every worded function: numbers, booleans, names and engine parameters.
const SAMPLE_PARAMS = { done_mb: 12, total_mb: 148, model: "base", size_mb: 148, action: "export", name: "edit.xml", needed_bytes: 2.5e9, fps: 12.5, count: 2, status: 503, needed_mb: 486, free_mb: 120 };
const sample = (fn: (...args: never[]) => unknown) =>
  (fn as (...args: unknown[]) => unknown)(...[2, 3, "x"].slice(0, fn.length).map((value, index) => (fn.length === 1 && index === 0 && fn.toString().includes("p.") ? SAMPLE_PARAMS : value)));

function leaves(value: unknown, path = ""): [string, unknown][] {
  if (value && typeof value === "object") return Object.entries(value).flatMap(([key, child]) => leaves(child, path ? `${path}.${key}` : key));
  return [[path, value]];
}

test("English has exactly the Italian keys, each a text or a function taking the same arguments", () => {
  const it = new Map(leaves(MESSAGES.it));
  const en = new Map(leaves(MESSAGES.en));
  assert.deepEqual([...en.keys()].sort(), [...it.keys()].sort());
  for (const [key, value] of it) {
    const other = en.get(key);
    assert.equal(typeof other, typeof value, key);
    if (typeof value === "function") assert.equal((other as () => unknown).length, value.length, key);
  }
});

test("every text in both languages is worded, without undefined or NaN", () => {
  for (const [locale, messages] of Object.entries(MESSAGES)) {
    for (const [key, value] of leaves(messages)) {
      const text = typeof value === "function" ? String(sample(value as () => unknown)) : String(value);
      assert.ok(text.trim().length > 0, `${locale} ${key} is empty`);
      assert.doesNotMatch(text, /undefined|NaN|\[object/, `${locale} ${key}: ${text}`);
    }
  }
});

test("counts agree with their noun in both languages", () => {
  assert.equal(MESSAGES.it.editor.included(1, 1), "1 di 1 frase inclusa");
  assert.equal(MESSAGES.it.editor.included(2, 5), "2 di 5 frasi incluse");
  assert.equal(MESSAGES.en.editor.included(1, 1), "1 of 1 sentence included");
  assert.equal(MESSAGES.en.editor.included(2, 5), "2 of 5 sentences included");
  assert.equal(MESSAGES.en.batch.title(1), "Processing 1 video");
  assert.equal(MESSAGES.it.batch.summary(1, 2, "/x"), "1 completato, 2 non riusciti o annullati · salvati in /x");
});

test("numbers follow the interface language", () => {
  assert.equal(MESSAGES.it.number(0.45, 2), "0,45");
  assert.equal(MESSAGES.en.number(0.45, 2), "0.45");
  assert.match(MESSAGES.it.codes.disk_space({ needed_bytes: 2.5e9 }), /circa 2,5 GB/);
  assert.match(MESSAGES.en.codes.disk_space({ needed_bytes: 2.5e9 }), /about 2.5 GB/);
});

// The codes the engine and the host send, read from their sources.
function emittedCodes() {
  const server = read("backend/server.py");
  const models = read("backend/models.py");
  const host = read("frontend/src-tauri/src/lib.rs");
  const patterns: [string, RegExp][] = [
    [server, /_error\(\d+, "(\w+)"/g],
    [server, /\{"code": "(\w+)"/g],
    [server, /_set_(?:job|indeterminate)_state\("(\w+)"/g],
    [server, /_wait_for\(\w+, "(\w+)"\)/g],
    [server, /_begin_job\([^,]+, "(\w+)"\)/g],
    [server, /job\.status, job\.params = "(\w+)"/g],
    [models, /ModelUnavailable\("(\w+)"/g],
    [host, /Err\("(\w+)"\.into\(\)\)/g],
    [host, /Some\("(\w+)"\.into\(\)\)/g],
    [host, /record_backend_failure\(&\w+, "(\w+)"\)/g],
  ];
  return new Set(patterns.flatMap(([source, pattern]) => [...source.matchAll(pattern)].map((match) => match[1])));
}

test("every code the engine and the host report has a text, and every text has a code", () => {
  const emitted = emittedCodes();
  assert.ok(emitted.size > 40, `only ${emitted.size} codes found: the patterns no longer match the sources`);
  const worded = new Set(Object.keys(MESSAGES.it.codes));
  assert.deepEqual([...emitted].filter((code) => !worded.has(code)), [], "codes without a text");
  assert.deepEqual([...worded].filter((code) => !emitted.has(code)), [], "texts no code uses");
});

test("the engine sends no sentences to the interface any more", () => {
  const server = read("backend/server.py");
  assert.doesNotMatch(server, /detail="|detail=f"|detail=str\(/);
  assert.doesNotMatch(read("frontend/src-tauri/src/lib.rs"), /Err\("[^"]* [^"]*"\.into\(\)\)/);
});

test("the screens hold no text outside the dictionaries", () => {
  for (const file of ["App.tsx", "Inspector.tsx", "BatchQueue.tsx"]) {
    const source = read(`frontend/src/${file}`).replace(/\{\/\*[\s\S]*?\*\/\}|^\s*\/\/.*$/gm, "");
    // Text between tags (code between TypeScript generics has brackets or "="), and the attributes people and screen readers see.
    const jsxText = [...source.matchAll(/>\s*([^<>{}();=]*?[A-Za-zÀ-ÿ]{2,}[^<>{}();=]*?)\s*</g)].map((match) => match[1]);
    const attributes = [...source.matchAll(/(?:aria-label|title|label|placeholder|alt)="([^"]+)"/g)].map((match) => match[1]);
    // Typographic marks and Italian letters only appear in words meant for people.
    const literals = [...source.matchAll(/["`]([^"`\n]*[àèéìòù’…«»][^"`\n]*)["`]/g)].map((match) => match[1]);
    const allowed = new Set(["Klipp", "esc"]);
    const found = [...jsxText, ...attributes, ...literals].filter((text) => !allowed.has(text.trim()) && !/^\$\{\w+\}…$/.test(text));
    assert.deepEqual(found, [], file);
  }
});

test("the interface starts in the chosen language, else in English whatever the system language", () => {
  const storage = new Map<string, string>();
  const fake = { getItem: (key: string) => storage.get(key) ?? null, setItem: (key: string, value: string) => void storage.set(key, value) };
  Object.defineProperty(globalThis, "localStorage", { value: fake, configurable: true });
  const system = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  Object.defineProperty(globalThis, "navigator", { value: { language: "it-IT", languages: ["it-IT"] }, configurable: true });
  try {
    assert.equal(initialLocale(), "en");
    storeLocale("it");
    assert.equal(initialLocale(), "it");
    storeLocale("en");
    assert.equal(initialLocale(), "en");
    storage.set("klipp.language", "fr");
    assert.equal(initialLocale(), "en");

    Object.defineProperty(globalThis, "localStorage", {
      get() { throw new Error("storage disabled"); },
      configurable: true,
    });
    assert.equal(initialLocale(), "en");
    assert.doesNotThrow(() => storeLocale("en"));
  } finally {
    delete (globalThis as { localStorage?: unknown }).localStorage;
    if (system) Object.defineProperty(globalThis, "navigator", system);
  }
});

test("engine and host errors are worded in the language shown, other messages pass through", () => {
  const fallback = () => "fallback";
  const offline = describe({ code: "model_offline", params: { model: "small", size_mb: 486 } }, fallback);
  assert.match(offline(MESSAGES.it), /modello vocale «small» \(486 MB\)/);
  assert.match(offline(MESSAGES.en), /“small” speech model \(486 MB\)/);
  assert.equal(describe("engine_stopped", fallback)(MESSAGES.en), "The video engine stopped.");
  assert.equal(describe("Operation not permitted (os error 1)", fallback)(MESSAGES.it), "Operation not permitted (os error 1)");
  assert.equal(describe("toString", fallback)(MESSAGES.it), "toString");
  assert.equal(describe([{ loc: ["body"], msg: "field required" }], fallback)(MESSAGES.it), "fallback");
  assert.equal(describe({ code: "not_a_code" }, fallback)(MESSAGES.it), "fallback");
  assert.equal(describe(undefined, fallback)(MESSAGES.it), "fallback");

  assert.equal(errorText(new TypeError("Load failed"))(MESSAGES.en), MESSAGES.en.errors.engineGone);
  assert.equal(errorText(new LocalizedError((t) => t.codes.cancelled({})))(MESSAGES.it), "Elaborazione annullata.");
});
