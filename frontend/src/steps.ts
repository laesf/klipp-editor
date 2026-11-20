// The processing steps, derived from the status codes the engine reports on
// /progress (backend/server.py); their names are in i18n.ts.
export type JobMode = "full" | "analyze" | "export";

export const STEPS = [
  { id: "prep", statuses: ["preparing"] },
  { id: "download", statuses: ["downloading"] },
  { id: "audio", statuses: ["extracting_audio"] },
  { id: "model", statuses: ["loading_model"] },
  { id: "transcribe", statuses: ["transcribing", "finishing_transcript"] },
  { id: "export", statuses: ["preparing_export", "queued_render", "rendering"] },
  { id: "save", statuses: ["saving", "export_done"] },
] as const;

export type StepId = (typeof STEPS)[number]["id"];

const FIRST_EXPORT_STEP = STEPS.findIndex((step) => step.id === "export");

/** The furthest step reached after ``status``; waiting and cancelling keep the current one. */
export function advance(furthest: number, status: string): number {
  const index = STEPS.findIndex((step) => (step.statuses as readonly string[]).includes(status));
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
