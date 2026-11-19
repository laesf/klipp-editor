import assert from "node:assert/strict";
import test from "node:test";
import { advance, stepStates } from "./steps.ts";

const run = (statuses: string[]) => statuses.reduce(advance, -1);
const states = (steps: { id: string; state: string }[]) => steps.map((s) => `${s.id}:${s.state}`).join(" ");

test("follows the engine statuses of an analysis and keeps the step while queued or cancelling", () => {
  const furthest = run(["Preparazione video…", "In coda…", "Estrazione audio…", "Caricamento del modello vocale…", "Trascrizione…", "Annullamento…"]);
  assert.equal(states(stepStates("analyze", furthest, false)), "prep:done audio:done model:done transcribe:running");
});

test("lists the download only when the model was downloaded", () => {
  const furthest = run(["Preparazione video…", "Download del modello vocale: 12 di 148 MB…"]);
  assert.equal(states(stepStates("full", furthest, true)),
    "prep:done download:running audio:waiting model:waiting transcribe:waiting export:waiting save:waiting");
});

test("an export alone starts at its own first step", () => {
  assert.equal(states(stepStates("export", -1, false)), "export:running save:waiting");
  assert.equal(states(stepStates("export", run(["Rendering video…", "Salvataggio file…"]), false)), "export:done save:running");
});
