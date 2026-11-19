import { useState } from "react";
import { Icon, type IconName } from "./icons";

export type EditingStyle = "natural" | "dynamic" | "custom";
export type ExportFormat = "premiere" | "mp4";

// Download sizes of the pinned model files in backend/models.py, in MB (10^6 bytes).
const MODEL_MB: Record<string, number> = { tiny: 78, base: 148, small: 486, medium: 1530 };

const STYLE_LABELS: Record<EditingStyle, string> = { natural: "Naturale", dynamic: "Dinamico", custom: "Manuale" };

export const styleLabel = (style: EditingStyle) => STYLE_LABELS[style];

const seconds = (value: number) => `${value.toFixed(2).replace(".", ",")} s`;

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
  return (
    <div>
      <div className="flex justify-between">
        <label htmlFor={id}>{label}</label>
        <span className="t-numeri text-(--accento-testo)">{seconds(value)}</span>
      </div>
      <input id={id} className="k-range" type="range" min={min} max={max} step={step} value={value}
        onChange={(event) => onChange(parseFloat(event.target.value))} />
    </div>
  );
}

interface Props {
  locked: boolean;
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
  return (
    <aside aria-label="Impostazioni" className="k-entra-laterale flex min-h-0 w-[300px] flex-none flex-col border-l border-(--bordo-sottile) bg-(--laterale)">
      <div className="flex h-11 flex-none items-center justify-between px-4">
        <span className="t-intestazione">Impostazioni</span>
        {props.locked && (
          <span className="t-nota inline-flex items-center gap-1"><Icon name="locale" size={12} stroke={2} />Bloccate</span>
        )}
      </div>
      {/* inert keeps locked controls out of the tab order as well as the pointer */}
      <div className={`min-h-0 flex-1 overflow-auto transition-opacity duration-200 ${props.locked ? "opacity-50" : ""}`} inert={props.locked}>
        <div className="k-sezione">
          <span className="t-sezione">Stile di montaggio</span>
          <div className="k-seg" role="group" aria-label="Stile di montaggio">
            {(["natural", "dynamic", "custom"] as EditingStyle[]).map((style) => (
              <button key={style} type="button" className={`k-seg-item ${props.style === style ? "is-on" : ""}`}
                aria-pressed={props.style === style} onClick={() => props.onStyle(style)}>
                {STYLE_LABELS[style]}
              </button>
            ))}
          </div>
          <p className="t-nota m-0">{props.styleDescription}</p>
        </div>

        <div className="k-sezione">
          <span className="t-sezione">Esporta come</span>
          <div role="radiogroup" aria-label="Formato di esportazione" className="grid grid-cols-2 gap-2">
            {([
              ["premiere", "Premiere Pro", "Sequenza XML sull’originale. Nessun rendering.", "sequenza"],
              ["mp4", "Video MP4", "Un nuovo video con i tagli applicati.", "video"],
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
              <div>Rivedi i tagli prima dell’export</div>
              {props.multi && <div className="t-nota mt-0.5">Con più video Klipp salva i montaggi direttamente nella cartella che scegli.</div>}
            </div>
            <Switch on={props.reviewCuts && !props.multi} label="Rivedi i tagli prima dell’export" disabled={props.multi} onChange={props.onReviewCuts} />
          </div>
        </div>

        <div className="k-sezione">
          <span className="t-sezione">Flusso di lavoro</span>
          <Option icon="riempitivi" label="Rimuovi riempitivi e false partenze" on={props.removeFillers} onChange={props.onRemoveFillers} />
          {/* The MP4 is the only output Klipp renders, so only it can carry the zoom. */}
          {props.format === "mp4" && (
            <Option icon="zoom" label="Smart Zoom automatico" on={props.smartZoom} onChange={props.onSmartZoom} />
          )}
          <Option icon="sottotitoli" label="Genera sottotitoli (SRT)" on={props.generateSrt} onChange={props.onGenerateSrt} />
        </div>

        <div className="k-sezione">
          <span className="t-sezione">Modello vocale</span>
          <div className="flex items-center gap-2.5">
            <label htmlFor="k-lingua" className="flex-1">Lingua</label>
            <select id="k-lingua" className="k-select w-[132px]" value={props.language} onChange={(event) => props.onLanguage(event.target.value)}>
              <option value="Auto-detect">Automatica</option>
              <option value="Italiano">Italiano</option>
              <option value="English">English</option>
            </select>
          </div>
          <div className="flex items-center gap-2.5">
            <label htmlFor="k-modello" className="flex-1">Precisione</label>
            <select id="k-modello" className="k-select w-[132px]" value={props.modelSize} onChange={(event) => props.onModelSize(event.target.value)}>
              <option value="tiny">tiny · rapida</option>
              <option value="base">base</option>
              <option value="small">small · precisa</option>
              <option value="medium">medium · massima</option>
            </select>
          </div>
          <p className="t-nota m-0">Circa {MODEL_MB[props.modelSize]} MB, scaricati al primo uso e poi disponibili offline.</p>
        </div>

        <div className="k-sezione">
          <button type="button" className="flex items-center gap-1.5 border-0 bg-transparent p-0 text-(--testo-2)"
            aria-expanded={showTimings} onClick={() => setShowTimings(!showTimings)}>
            <Icon name="freccia" size={12} stroke={2.2} className={`transition-transform duration-200 ${showTimings ? "rotate-90" : ""}`} />
            <span className="t-sezione">Tempi avanzati</span>
          </button>
          {showTimings && (
            <div className="k-entra flex flex-col gap-3">
              <Slider id="k-pausa" label="Silenzio minimo" value={props.pause} min={0.4} max={2} step={0.1} onChange={props.onPause} />
              <Slider id="k-pre" label="Margine prima" value={props.prePad} min={0.05} max={0.4} step={0.02} onChange={props.onPrePad} />
              <Slider id="k-post" label="Margine dopo" value={props.postPad} min={0.1} max={0.6} step={0.05} onChange={props.onPostPad} />
            </div>
          )}
        </div>
      </div>
    </aside>
  );
}
