import { useState } from "react";
import { LOCALE_NAMES, useI18n, type Locale } from "./i18n";
import { Icon, type IconName } from "./icons";
import { RANGES } from "./settings";

export type EditingStyle = "natural" | "dynamic" | "custom";
export type ExportFormat = "premiere" | "mp4";

// Download sizes of the pinned model files in backend/models.py, in MB (10^6 bytes).
const MODEL_MB: Record<string, number> = { tiny: 78, base: 148, small: 486, medium: 1530 };


export function Switch({ on, label, disabled, onChange }: { on: boolean; label: string; disabled?: boolean; onChange: (on: boolean) => void }) {
  return (
    <button type="button" role="switch" className="k-switch" aria-checked={on} aria-label={label} disabled={disabled} onClick={() => onChange(!on)}>
      <span />
    </button>
  );
}

function Option({ icon, label, note, on, onChange }: { icon: IconName; label: string; note?: string; on: boolean; onChange: (on: boolean) => void }) {
  return (
    <div className="k-opzione">
      <span className="flex text-(--testo-2)"><Icon name={icon} /></span>
      <div className="min-w-0 flex-1">
        <div>{label}</div>
        {note && <div className="t-nota mt-0.5">{note}</div>}
      </div>
      <Switch on={on} label={label} onChange={onChange} />
    </div>
  );
}

function Slider({ id, label, value, min, max, step, onChange }: {
  id: string; label: string; value: number; min: number; max: number; step: number; onChange: (value: number) => void;
}) {
  const { t } = useI18n();
  return (
    <div>
      <div className="flex justify-between">
        <label htmlFor={id}>{label}</label>
        <span className="t-numeri text-(--accento-testo)">{t.number(value, 2)} s</span>
      </div>
      <input id={id} className="k-range" type="range" min={min} max={max} step={step} value={value}
        onChange={(event) => onChange(parseFloat(event.target.value))} />
    </div>
  );
}

interface Props {
  locked: boolean;
  languagePicker: boolean;
  onShowLog: () => void;
  multi: boolean;
  style: EditingStyle;
  styleDescription: string;
  onStyle: (style: EditingStyle) => void;
  format: ExportFormat;
  onFormat: (format: ExportFormat) => void;
  reviewCuts: boolean;
  onReviewCuts: (on: boolean) => void;
  removeFillers: boolean;
  onRemoveFillers: (on: boolean) => void;
  smartZoom: boolean;
  onSmartZoom: (on: boolean) => void;
  generateSrt: boolean;
  onGenerateSrt: (on: boolean) => void;
  language: string;
  onLanguage: (language: string) => void;
  modelSize: string;
  onModelSize: (model: string) => void;
  pause: number;
  onPause: (value: number) => void;
  prePad: number;
  onPrePad: (value: number) => void;
  postPad: number;
  onPostPad: (value: number) => void;
}

export default function Inspector(props: Props) {
  const [showTimings, setShowTimings] = useState(false);
  const [showInterface, setShowInterface] = useState(false);
  const { locale, t, setLocale } = useI18n();
  const ti = t.inspector;
  return (
    <aside aria-label={ti.title} className="k-entra-laterale flex min-h-0 w-[300px] flex-none flex-col border-l border-(--bordo-sottile) bg-(--laterale)">
      <div className="flex h-11 flex-none items-center justify-between px-4">
        <span className="t-intestazione">{ti.title}</span>
        {props.locked && (
          <span className="t-nota inline-flex items-center gap-1"><Icon name="locale" size={12} stroke={2} />{ti.locked}</span>
        )}
      </div>
      {/* inert keeps locked controls out of the tab order as well as the pointer */}
      <div className={`min-h-0 flex-1 overflow-auto transition-opacity duration-200 ${props.locked ? "opacity-50" : ""}`} inert={props.locked}>
        <div className="k-sezione">
          <span className="t-sezione">{ti.style}</span>
          <div className="k-seg" role="group" aria-label={ti.style}>
            {(["natural", "dynamic", "custom"] as EditingStyle[]).map((style) => (
              <button key={style} type="button" className={`k-seg-item ${props.style === style ? "is-on" : ""}`}
                aria-pressed={props.style === style} onClick={() => props.onStyle(style)}>
                {ti.styles[style]}
              </button>
            ))}
          </div>
          <p className="t-nota m-0">{props.styleDescription}</p>
        </div>

        <div className="k-sezione">
          <span className="t-sezione">{ti.exportAs}</span>
          <div role="radiogroup" aria-label={ti.exportFormat} className="grid grid-cols-2 gap-2">
            {([
              ["premiere", ti.premiere, ti.premiereNote, "sequenza"],
              ["mp4", ti.mp4, ti.mp4Note, "video"],
            ] as const).map(([format, label, description, icon]) => (
              <button key={format} type="button" role="radio" aria-checked={props.format === format}
                className={`k-formato ${props.format === format ? "is-on" : ""}`} onClick={() => props.onFormat(format)}>
                <span className="k-formato-icona"><Icon name={icon} size={18} /></span>
                <span className="t-corpo-enf">{label}</span>
                <span className="t-nota">{description}</span>
              </button>
            ))}
          </div>
          <div className="k-opzione">
            <div className="min-w-0 flex-1">
              <div>{ti.reviewCuts}</div>
              {props.multi && <div className="t-nota mt-0.5">{ti.reviewCutsMulti}</div>}
            </div>
            <Switch on={props.reviewCuts && !props.multi} label={ti.reviewCuts} disabled={props.multi} onChange={props.onReviewCuts} />
          </div>
        </div>

        <div className="k-sezione">
          <span className="t-sezione">{ti.workflow}</span>
          <Option icon="riempitivi" label={ti.removeFillers} note={ti.removeFillersNote} on={props.removeFillers} onChange={props.onRemoveFillers} />
          {/* The MP4 is the only output Klipp renders, so only it can carry the zoom. */}
          {props.format === "mp4" && (
            <Option icon="zoom" label={ti.smartZoom} on={props.smartZoom} onChange={props.onSmartZoom} />
          )}
          <Option icon="sottotitoli" label={ti.subtitles} on={props.generateSrt} onChange={props.onGenerateSrt} />
        </div>

        <div className="k-sezione">
          <span className="t-sezione">{ti.speechModel}</span>
          <div className="flex items-center gap-2.5">
            <label htmlFor="k-lingua" className="flex-1">{ti.speechLanguage}</label>
            <select id="k-lingua" className="k-select w-[132px]" value={props.language} onChange={(event) => props.onLanguage(event.target.value)}>
              {Object.entries(ti.speechLanguages).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </div>
          <div className="flex items-center gap-2.5">
            <label htmlFor="k-modello" className="flex-1">{ti.precision}</label>
            <select id="k-modello" className="k-select w-[132px]" value={props.modelSize} onChange={(event) => props.onModelSize(event.target.value)}>
              {Object.entries(ti.models).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </div>
          <p className="t-nota m-0">{ti.modelSize(MODEL_MB[props.modelSize])}</p>
        </div>

        <div className="k-sezione">
          <button type="button" className="flex items-center gap-1.5 border-0 bg-transparent p-0 text-(--testo-2)"
            aria-expanded={showTimings} onClick={() => setShowTimings(!showTimings)}>
            <Icon name="freccia" size={12} stroke={2.2} className={`transition-transform duration-200 ${showTimings ? "rotate-90" : ""}`} />
            <span className="t-sezione">{ti.timings}</span>
          </button>
          {showTimings && (
            <div className="k-entra flex flex-col gap-3">
              <Slider id="k-pausa" label={ti.minSilence} value={props.pause} {...RANGES.pause} onChange={props.onPause} />
              <Slider id="k-pre" label={ti.padBefore} value={props.prePad} {...RANGES.prePad} onChange={props.onPrePad} />
              <Slider id="k-post" label={ti.padAfter} value={props.postPad} {...RANGES.postPad} onChange={props.onPostPad} />
            </div>
          )}
        </div>
      </div>
      {props.languagePicker && (
      <div className="k-sezione flex-none">
        <button type="button" className="flex items-center gap-1.5 border-0 bg-transparent p-0 text-(--testo-2)"
          aria-expanded={showInterface} onClick={() => setShowInterface(!showInterface)}>
          <Icon name="freccia" size={12} stroke={2.2} className={`transition-transform duration-200 ${showInterface ? "rotate-90" : ""}`} />
          <span className="t-sezione">{ti.interface}</span>
        </button>
        {showInterface && (
          <div className="k-entra flex flex-col gap-3">
            <div className="flex items-center gap-2.5">
              <label htmlFor="k-lingua-app" className="flex-1">{ti.language}</label>
              <select id="k-lingua-app" className="k-select w-[132px]" aria-label={ti.interfaceLanguage} value={locale} onChange={(event) => setLocale(event.target.value as Locale)}>
                {Object.entries(LOCALE_NAMES).map(([value, name]) => <option key={value} value={value} lang={value}>{name}</option>)}
              </select>
            </div>
            <div className="flex items-center gap-2.5">
              <span className="flex-1">{ti.engineLog}</span>
              <button type="button" className="k-btn k-btn-secondario" onClick={props.onShowLog}>{t.engine.showLog}</button>
            </div>
          </div>
        )}
      </div>
      )}
    </aside>
  );
}
