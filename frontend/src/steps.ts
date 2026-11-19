// The processing steps, derived from the status texts the engine reports on
// /progress (backend/server.py): keep the prefixes in sync with it.
export type JobMode = "full" | "analyze" | "export";

export const STEPS = [
  { id: "prep", label: "Preparazione del video", prefixes: ["Preparazione video"] },
  { id: "download", label: "Download del modello vocale", prefixes: ["Download del modello"] },
  { id: "audio", label: "Estrazione audio", prefixes: ["Estrazione audio"] },
  { id: "model", label: "Caricamento del modello vocale", prefixes: ["Caricamento del modello"] },
  { id: "transcribe", label: "Trascrizione", prefixes: ["Trascrizione", "Preparazione della trascrizione"] },
  { id: "export", label: "Esportazione", prefixes: ["Preparazione esportazione", "In coda per il rendering", "Rendering video"] },
  { id: "save", label: "Salvataggio", prefixes: ["Salvataggio file", "Esportazione completata"] },
] as const;

export type StepId = (typeof STEPS)[number]["id"];

const FIRST_EXPORT_STEP = STEPS.findIndex((step) => step.id === "export");

/** The furthest step reached after ``status``; waiting and cancelling keep the current one. */
export function advance(furthest: number, status: string): number {
  const index = STEPS.findIndex((step) => step.prefixes.some((prefix) => status.startsWith(prefix)));
  return Math.max(furthest, index);
}

/** The steps to list, each done, running or waiting. The download shows only when it happens. */
export function stepStates(mode: JobMode, furthest: number, downloaded: boolean) {
  const first = mode === "export" ? FIRST_EXPORT_STEP : 0;
  const last = mode === "analyze" ? FIRST_EXPORT_STEP : STEPS.length;
  const current = Math.max(furthest, first);
  return STEPS.slice(first, last)
    .filter((step) => step.id !== "download" || downloaded)
    .map((step) => {
      const index = STEPS.indexOf(step);
      return { ...step, state: index < current ? "done" : index === current ? "running" : "waiting" } as const;
    });
}

export const isExportPhase = (furthest: number) => furthest >= FIRST_EXPORT_STEP;
