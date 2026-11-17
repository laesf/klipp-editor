import { useEffect, useRef, useState } from "react";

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
  status: string;
  progress: number;
  message?: string;
}

interface Props {
  connection: { port: number; token: string } | null;
  files: string[];
  folder: string;
  settings: BatchSettings;
  engineError: string | null;
  onRestartEngine: () => void;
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

const engineGone = (error: unknown) => error instanceof TypeError;

export default function BatchQueue({ connection, files, folder, settings, engineError, onRestartEngine, onClose }: Props) {
  const [items, setItems] = useState<Item[]>(() => {
    const outputs = outputPaths(files, folder, settings.extension);
    return files.map((path, index) => ({ path, output: outputs[index], state: "queued", status: "In attesa…", progress: 0 }));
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
    if (!response.ok) throw new Error(data.detail || "Errore dal motore video.");
    return data;
  };

  const process = async (index: number, item: Item) => {
    const jobId = (phase: string) => {
      const id = `${phase}-${crypto.randomUUID()}`;
      jobs.current[index] = id;
      return id;
    };
    update(index, { state: "running", status: "In coda…", progress: 0, message: undefined });
    try {
      // A source Premiere cannot take fails now, not after its transcription.
      if (settings.extension === "xml") {
        const check = await post("/inspect", { video_path: item.path });
        if (check.premiere_problem) throw new Error(check.premiere_problem);
      }
      // Cancelling a video that waits for its turn ends it at once.
      const woken = new Promise((resolve) => (wake.current[index] = resolve));
      const request = Promise.race([analysisTurn.current, woken]).then(() => {
        if (cancelled.current[index]) throw new Error("Elaborazione annullata.");
        return post("/analyze", { job_id: jobId("analyze"), video_path: item.path, ...settings.analyze });
      });
      analysisTurn.current = request.catch(() => {});
      const analysis = await request;
      if (cancelled.current[index]) throw new Error("Elaborazione annullata.");
      await post("/export", {
        job_id: jobId("export"),
        video_path: item.path,
        export_path: item.output,
        segments: analysis.segments,
        overwrite: false,
        ...settings.export,
      });
      update(index, { state: "done", status: "Completato", progress: 1 });
    } catch (error) {
      if (cancelled.current[index]) update(index, { state: "cancelled", status: "Annullato" });
      else
        update(index, {
          state: "error",
          status: "Non riuscito",
          message: engineGone(error) ? "Il motore video si è arrestato durante l'elaborazione." : (error as Error).message,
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
        const reported = (await response.json()).jobs as Record<string, { status: string; progress: number | null }>;
        setItems((current) =>
          current.map((item, index) => {
            const job = jobs.current[index] && reported[jobs.current[index]!];
            if (item.state !== "running" || !job) return item;
            const analysing = jobs.current[index]!.startsWith("analyze");
            // Analysis is the first half of the bar, the export the second.
            const fraction = typeof job.progress === "number" ? job.progress : 0;
            return { ...item, status: job.status, progress: analysing ? fraction / 2 : 0.5 + fraction / 2 };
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
    if (!started.current[index]) return update(index, { state: "cancelled", status: "Annullato" });
    update(index, { status: "Annullamento…" });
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
        return { ...item, state: "queued", status: "In attesa…", progress: 0, message: undefined };
      }),
    );
    setRun((value) => value + 1);
  };

  const done = items.filter((item) => item.state === "done").length;
  const failed = items.filter((item) => item.state === "error" || item.state === "cancelled").length;
  const finished = !items.some((item) => item.state === "running" || item.state === "queued");

  return (
    <div className="w-full max-w-3xl flex flex-col gap-4">
      <div className="flex items-end justify-between">
        <div>
          <h2 className="text-2xl font-bold text-text-primary">
            {finished ? "Lotto completato" : `Elaborazione di ${items.length} video`}
          </h2>
          <p className="mt-1 text-sm text-text-secondary">
            {done} completati{failed > 0 ? `, ${failed} non riusciti o annullati` : ""} · salvati in {folder}
          </p>
        </div>
        {!finished && (
          <button
            type="button"
            onClick={cancelAll}
            className="px-4 py-2 rounded-xl border border-border-glass text-sm font-bold text-text-secondary hover:text-text-primary hover:bg-bg-glass cursor-pointer"
          >
            Annulla tutto
          </button>
        )}
      </div>

      {engineError && (
        <div role="alert" className="flex items-center justify-between gap-4 rounded-lg border border-danger bg-danger/10 px-4 py-3 text-sm text-danger">
          <span>{engineError}</span>
          <button
            type="button"
            onClick={onRestartEngine}
            className="shrink-0 rounded-lg border border-danger px-3 py-1.5 font-bold hover:bg-danger/20 cursor-pointer"
          >
            Riavvia il motore
          </button>
        </div>
      )}

      <ul className="max-h-[60vh] overflow-y-auto space-y-2" aria-label="Video in elaborazione">
        {items.map((item, index) => (
          <li key={item.path + index} className="rounded-xl border border-border-glass bg-bg-glass/30 p-4">
            <div className="flex items-center justify-between gap-4">
              <div className="min-w-0">
                <p className="truncate text-sm font-semibold text-text-primary">{fileName(item.path)}</p>
                <p className={`mt-0.5 truncate text-xs ${item.state === "error" ? "text-danger" : "text-text-secondary"}`}>
                  {item.message ??
                    (item.state === "done" ? fileName(item.output) : item.state === "cancelled" ? "Nessun file creato" : item.status)}
                </p>
              </div>
              {item.state === "running" || item.state === "queued" ? (
                <button
                  type="button"
                  onClick={() => cancel(index)}
                  disabled={cancelled.current[index]}
                  aria-label={`Annulla ${fileName(item.path)}`}
                  className="shrink-0 px-3 py-1.5 rounded-lg border border-border-glass text-xs font-bold text-text-secondary hover:text-text-primary disabled:opacity-50 cursor-pointer"
                >
                  Annulla
                </button>
              ) : (
                <span className={`shrink-0 text-xs font-bold ${item.state === "done" ? "text-accent" : "text-text-tertiary"}`}>
                  {item.status}
                </span>
              )}
            </div>
            {item.state === "running" && (
              <div className="mt-3 h-1.5 w-full rounded-full bg-bg-glass overflow-hidden">
                <div className="h-full bg-accent transition-all duration-500" style={{ width: `${item.progress * 100}%` }} />
              </div>
            )}
          </li>
        ))}
      </ul>

      {finished && (
        <div className="flex gap-3">
          {failed > 0 && (
            <button
              type="button"
              onClick={retry}
              disabled={!connection}
              className="px-5 py-3 rounded-xl border border-border-glass text-sm font-bold text-text-primary hover:bg-bg-glass disabled:opacity-50 cursor-pointer"
            >
              Riprova quelli non riusciti
            </button>
          )}
          <button
            type="button"
            onClick={onClose}
            className="flex-1 py-3 rounded-xl bg-accent text-bg-base text-sm font-bold cursor-pointer"
          >
            Nuovo lavoro
          </button>
        </div>
      )}
    </div>
  );
}
