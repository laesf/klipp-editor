import type { EditingStyle, ExportFormat } from "./Inspector";

const STORAGE_KEY = "klipp.settings";

export type Settings = {
  editingStyle: EditingStyle;
  removeFillers: boolean;
  smartZoom: boolean;
  generateSrt: boolean;
  exportFormat: ExportFormat;
  reviewCuts: boolean;
  pause: number;
  prePad: number;
  postPad: number;
  speechLanguage: string;
  modelSize: string;
};

export const DEFAULT_SETTINGS: Settings = {
  editingStyle: "dynamic",
  removeFillers: true,
  smartZoom: true,
  generateSrt: true,
  exportFormat: "premiere",
  reviewCuts: false,
  pause: 0.45,
  prePad: 0.1,
  postPad: 0.2,
  speechLanguage: "Italiano",
  modelSize: "base",
};

export const RANGES = {
  pause: { min: 0.4, max: 2, step: 0.1 },
  prePad: { min: 0.05, max: 0.4, step: 0.02 },
  postPad: { min: 0.1, max: 0.6, step: 0.05 },
} as const;

const oneOf = (...values: unknown[]) => (value: unknown) => values.includes(value);
const inRange = ({ min, max }: { min: number; max: number }) => (value: unknown) =>
  typeof value === "number" && value >= min && value <= max;
const isBoolean = (value: unknown) => typeof value === "boolean";

const VALID: Record<keyof Settings, (value: unknown) => boolean> = {
  editingStyle: oneOf("natural", "dynamic", "custom"),
  removeFillers: isBoolean,
  smartZoom: isBoolean,
  generateSrt: isBoolean,
  exportFormat: oneOf("premiere", "mp4"),
  reviewCuts: isBoolean,
  pause: inRange(RANGES.pause),
  prePad: inRange(RANGES.prePad),
  postPad: inRange(RANGES.postPad),
  // The values the engine accepts (backend/server.py, AnalyzeRequest).
  speechLanguage: oneOf("Auto-detect", "Italiano", "English"),
  modelSize: oneOf("tiny", "base", "small", "medium"),
};

/** The settings of the last session; a field that is missing or no longer valid takes its default. */
export function loadSettings(): Settings {
  const settings = { ...DEFAULT_SETTINGS };
  try {
    const stored: unknown = JSON.parse(globalThis.localStorage?.getItem(STORAGE_KEY) ?? "null");
    if (typeof stored !== "object" || stored === null) return settings;
    for (const key of Object.keys(VALID) as (keyof Settings)[]) {
      const value = (stored as Record<string, unknown>)[key];
      if (VALID[key](value)) (settings as Record<string, unknown>)[key] = value;
    }
  } catch {
    // Unreadable or unavailable storage: the defaults apply.
  }
  return settings;
}

export function storeSettings(settings: Settings) {
  try {
    globalThis.localStorage?.setItem(STORAGE_KEY, JSON.stringify(settings));
  } catch {
    // Without storage the settings last until Klipp closes.
  }
}
