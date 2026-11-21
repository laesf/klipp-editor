import assert from "node:assert/strict";
import test from "node:test";
import { DEFAULT_SETTINGS, loadSettings, storeSettings } from "./settings.ts";

test("settings come back from the last session, and an invalid field falls back to its default", () => {
  const storage = new Map<string, string>();
  const fake = { getItem: (key: string) => storage.get(key) ?? null, setItem: (key: string, value: string) => void storage.set(key, value) };
  Object.defineProperty(globalThis, "localStorage", { value: fake, configurable: true });
  try {
    assert.deepEqual(loadSettings(), DEFAULT_SETTINGS);

    const chosen = { ...DEFAULT_SETTINGS, editingStyle: "custom", exportFormat: "mp4", reviewCuts: true, pause: 1.2, modelSize: "small", speechLanguage: "English" } as const;
    storeSettings(chosen);
    assert.deepEqual(loadSettings(), chosen);

    storage.set("klipp.settings", JSON.stringify({ ...chosen, modelSize: "large", pause: 9, reviewCuts: "yes", editingStyle: null, unknown: 1 }));
    assert.deepEqual(loadSettings(), { ...chosen, modelSize: "base", pause: 0.45, reviewCuts: false, editingStyle: "dynamic" });

    for (const broken of ["{", "[]", "42", "null"]) {
      storage.set("klipp.settings", broken);
      assert.deepEqual(loadSettings(), DEFAULT_SETTINGS, broken);
    }

    Object.defineProperty(globalThis, "localStorage", {
      get() { throw new Error("storage disabled"); },
      configurable: true,
    });
    assert.deepEqual(loadSettings(), DEFAULT_SETTINGS);
    assert.doesNotThrow(() => storeSettings(chosen));
  } finally {
    delete (globalThis as { localStorage?: unknown }).localStorage;
  }
});
