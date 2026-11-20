import { useEffect, useRef, useState, type ReactNode } from "react";
import { describe, errorText, LocalizedError, useI18n, type Messages, type Params, type Text } from "./i18n";
import { Icon, type IconName } from "./icons";

export interface BatchSettings {
  analyze: Record<string, unknown>;
  export: Record<string, unknown>;
  extension: string;
}

type ItemState = "queued" | "running" | "done" | "error" | "cancelled";

interface Item {
  path: string;
  output: string;
  state: ItemState;
  // Worded at render time, so it follows a change of language.
  status: Text;
  progress: number;
  message?: Text;
}

export interface BatchSummary {
  finished: number;
  total: number;
  active: boolean;
}

interface Props {
  connection: { port: number; token: string } | null;
  files: string[];
  folder: string;
  settings: BatchSettings;
  chips: string[];
  engineError: string | null;
  restartButton: ReactNode;
  onSummary: (summary: BatchSummary) => void;
  onClose: () => void;
}

const fileName = (path: string) => path.split(/[\\/]/).pop() ?? path;

// Two sources with the same name from different folders must not end up
// writing the same output.
const outputPaths = (files: string[], folder: string, extension: string) => {
  const separator = folder.includes("\\") ? "\\" : "/";
  const used = new Set<string>();
  return files.map((path) => {
    const stem = fileName(path).replace(/\.[^.]+$/, "") || "video";
    let name = `${stem}_klipp`;
    for (let copy = 2; used.has(name.toLocaleLowerCase()); copy++) name = `${stem}_klipp (${copy})`;
    used.add(name.toLocaleLowerCase());
    return `${folder.replace(/[\\/]+$/, "")}${separator}${name}.${extension}`;
  });
};

const waiting = (t: Messages) => t.batch.waiting;

export default function BatchQueue({ connection, files, folder, settings, chips, engineError, restartButton, onSummary, onClose }: Props) {
  const { t } = useI18n();
  const [items, setItems] = useState<Item[]>(() => {
    const outputs = outputPaths(files, folder, settings.extension);
    return files.map((path, index) => ({ path, output: outputs[index], state: "queued", status: waiting, progress: 0 }));
  });
  // The id of the request each item is waiting on, so its progress and its
  // cancel button reach the right job.
  const jobs = useRef<(string | null)[]>(files.map(() => null));
  const cancelled = useRef<boolean[]>(files.map(() => false));
  // The engine does not serve waiting transcriptions in order, so each
  // analysis is sent once the one before it ends. Exports still overlap the
  // next transcription.
  const analysisTurn = useRef<Promise<unknown>>(Promise.resolve());
  const wake = useRef<((value?: unknown) => void)[]>([]);
  const started = useRef<boolean[]>(files.map(() => false));
  const [run, setRun] = useState(0);

  const update = (index: number, change: Partial<Item>) =>
    setItems((current) => current.map((item, i) => (i === index ? { ...item, ...change } : item)));

  const post = async (path: string, body: object) => {
    if (!connection) throw new TypeError("engine unavailable");
    const response = await fetch(`http://127.0.0.1:${connection.port}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${connection.token}` },
      body: JSON.stringify(body),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new LocalizedError(describe(data.detail, (t) => t.errors.engineFailed));
    return data;
  };

  const process = async (index: number, item: Item) => {
    const jobId = (phase: string) => {
      const id = `${phase}-${crypto.randomUUID()}`;
      jobs.current[index] = id;
      return id;
    };
    update(index, { state: "running", status: (t) => t.batch.queued, progress: 0, message: undefined });
    try {
      // A source Premiere cannot take fails now, not after its transcription.
      if (settings.extension === "xml") {
        const check = await post("/inspect", { video_path: item.path });
        if (check.premiere_problem) throw new LocalizedError(describe(check.premiere_problem, (t) => t.errors.engineFailed));
      }
      // Cancelling a video that waits for its turn ends it at once.
      const woken = new Promise((resolve) => (wake.current[index] = resolve));
      const request = Promise.race([analysisTurn.current, woken]).then(() => {
        if (cancelled.current[index]) throw new LocalizedError((t) => t.codes.cancelled({}));
        return post("/analyze", { job_id: jobId("analyze"), video_path: item.path, ...settings.analyze });
      });
      analysisTurn.current = request.catch(() => {});
      const analysis = await request;
      if (cancelled.current[index]) throw new LocalizedError((t) => t.codes.cancelled({}));
      await post("/export", {
        job_id: jobId("export"),
        video_path: item.path,
        export_path: item.output,
        segments: analysis.segments,
        overwrite: false,
        ...settings.export,
      });
      update(index, { state: "done", status: (t) => t.batch.completed, progress: 1 });
    } catch (error) {
      if (cancelled.current[index]) update(index, { state: "cancelled", status: (t) => t.batch.cancelled });
      else
        update(index, {
          state: "error",
          status: (t) => t.batch.failed,
          message: error instanceof TypeError ? (t) => t.batch.engineStopped : errorText(error),
        });
    } finally {
      jobs.current[index] = null;
      started.current[index] = false;
    }
  };

  // Every video goes to the engine at once: its queue runs one transcription
  // and one render at a time, so this only keeps the next one ready.
  useEffect(() => {
    if (!connection) return;
    // started keeps a second run of this effect (React's strict mode) from
    // sending a video twice.
    items.forEach((item, index) => {
      if (item.state === "queued" && !started.current[index] && !cancelled.current[index]) {
        started.current[index] = true;
        void process(index, item);
      }
    });
  }, [run, connection]);

  const active = items.some((item) => item.state === "running");

  useEffect(() => {
    if (!active || !connection) return;
    const interval = setInterval(async () => {
      try {
        const response = await fetch(`http://127.0.0.1:${connection.port}/progress`, {
          headers: { Authorization: `Bearer ${connection.token}` },
        });
        if (!response.ok) return;
        const reported = (await response.json()).jobs as Record<string, { status: string; params: Params; progress: number | null }>;
        setItems((current) =>
          current.map((item, index) => {
            const job = jobs.current[index] && reported[jobs.current[index]!];
            if (item.state !== "running" || !job) return item;
            const analysing = jobs.current[index]!.startsWith("analyze");
            // Analysis is the first half of the bar, the export the second.
            const fraction = typeof job.progress === "number" ? job.progress : 0;
            const status = { code: job.status, params: job.params ?? {} };
            return { ...item, status: describe(status, () => ""), progress: analysing ? fraction / 2 : 0.5 + fraction / 2 };
          }),
        );
      } catch {
        // A stopped engine is reported by the requests themselves.
      }
    }, 500);
    return () => clearInterval(interval);
  }, [active, connection]);

  const cancel = (index: number) => {
    cancelled.current[index] = true;
    if (!started.current[index]) return update(index, { state: "cancelled", status: (t) => t.batch.cancelled });
    update(index, { status: (t) => t.batch.cancelling });
    wake.current[index]?.();
    const job = jobs.current[index];
    if (job) void post("/cancel", { job_id: job }).catch(() => {});
  };

  const cancelAll = () => items.forEach((item, index) => (item.state === "running" || item.state === "queued") && cancel(index));

  const retry = () => {
    setItems((current) =>
      current.map((item, index) => {
        if (item.state !== "error" && item.state !== "cancelled") return item;
        cancelled.current[index] = false;
        return { ...item, state: "queued", status: waiting, progress: 0, message: undefined };
      }),
    );
    setRun((value) => value + 1);
  };

  const done = items.filter((item) => item.state === "done").length;
  const failed = items.filter((item) => item.state === "error" || item.state === "cancelled").length;
  const finished = !items.some((item) => item.state === "running" || item.state === "queued");

  useEffect(() => onSummary({ finished: done + failed, total: items.length, active: !finished }), [done, failed, finished]);

  return (
    <div className="k-entra flex min-h-0 flex-1 justify-center overflow-auto px-12 py-8">
      <div className="flex w-full max-w-[880px] flex-col gap-3.5">
        <div className="flex items-end gap-3">
          <div className="min-w-0 flex-1">
            <h1 className="t-titolo-1 m-0">{finished ? t.batch.doneTitle : t.batch.title(items.length)}</h1>
            <div className="t-didascalia k-num mt-1 truncate">{t.batch.summary(done, failed, folder)}</div>
          </div>
          {!finished && (
            <button type="button" className="k-btn k-btn-distruttivo" onClick={cancelAll}>{t.batch.cancelAll}</button>
          )}
          {finished && failed > 0 && (
            <button type="button" className="k-btn k-btn-secondario" onClick={retry} disabled={!connection}>
              <Icon name="riavvia" size={14} />{t.batch.retry}
            </button>
          )}
          {finished && <button type="button" className="k-btn k-btn-primario" onClick={onClose}>{t.batch.newJob}</button>}
        </div>

        {engineError && (
          <div role="alert" className="k-alert k-alert-errore">
            <Icon name="alert" />
            <div className="min-w-0 flex-1">
              <div className="k-alert-t">{engineError}</div>
              <div className="k-alert-m">{t.batch.engineAlert}</div>
            </div>
            {restartButton}
          </div>
        )}

        <div className="flex flex-wrap items-center gap-1.5">
          <span className="k-chip"><Icon name="locale" size={12} stroke={2} />{t.batch.fixedSettings}</span>
          {chips.map((chip) => <span key={chip} className="k-chip">{chip}</span>)}
          <span className="t-nota ml-1">{t.batch.note}</span>
        </div>

        <ul className="k-scheda m-0 list-none p-0 shadow-(--ombra-scheda)" aria-label={t.batch.list}>
          {items.map((item, index) => {
            const [icon, tone]: [IconName, string] = {
              queued: ["attesa", "text-(--testo-3)"],
              running: ["spinner", "text-(--accento-testo)"],
              done: ["completato", "text-(--ok)"],
              error: ["alert", "text-(--errore)"],
              cancelled: ["annullato", "text-(--testo-3)"],
            }[item.state] as [IconName, string];
            return (
              <li key={item.path + index} className="k-riga">
                <span className={`flex h-5 w-5 flex-none items-center justify-center ${tone}`}>
                  <Icon name={icon} stroke={item.state === "running" ? 2.2 : 1.8} className={item.state === "running" ? "k-spin" : item.state === "done" ? "k-pop" : ""} />
                </span>
                <div className="flex min-w-0 flex-1 flex-col gap-1">
                  <div className="t-corpo-enf truncate">{fileName(item.path)}</div>
                  <div className={`t-didascalia k-num ${item.state === "error" ? "text-(--errore)" : ""}`}>
                    {item.message?.(t) ??
                      (item.state === "done" ? fileName(item.output) : item.state === "cancelled" ? t.batch.noFile : item.status(t))}
                  </div>
                  {item.state === "running" && (
                    <div className="k-bar k-bar-sottile mt-0.5 max-w-[420px]"><span style={{ width: `${item.progress * 100}%` }} /></div>
                  )}
                </div>
                {item.state === "running" || item.state === "queued" ? (
                  <button type="button" className="k-btn k-btn-fantasma" onClick={() => cancel(index)} disabled={cancelled.current[index]}
                    aria-label={t.batch.cancelItem(fileName(item.path))}>
                    {cancelled.current[index] ? t.batch.cancelling : t.batch.cancel}
                  </button>
                ) : (
                  <span className={`k-stato ${tone}`}>{item.status(t)}</span>
                )}
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
}
