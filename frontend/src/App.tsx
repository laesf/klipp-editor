import { useState, useEffect, useRef } from "react";
import { open, save } from "@tauri-apps/plugin-dialog";
import { convertFileSrc, invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import BatchQueue, { type BatchSettings } from "./BatchQueue";

interface BackendConnection {
  port: number;
  token: string;
}

interface MediaCheck {
  premiere_problem: string | null;
  warnings: string[];
}

interface Segment {
  id: number;
  start: number;
  end: number;
  text: string;
  selected: boolean;
}

type EditingStyle = "natural" | "dynamic" | "custom";

type ExportFormat = "premiere" | "mp4";

const EXPORT_FORMATS: Record<ExportFormat, {
  label: string;
  description: string;
  extension: string;
  dialogTitle: string;
  filterName: string;
}> = {
  premiere: {
    label: "Premiere Pro",
    description: "Una sequenza XML che rimanda al video originale, pronta da montare. Nessun rendering.",
    extension: "xml",
    dialogTitle: "Scegli dove salvare la sequenza per Premiere",
    filterName: "Sequenza Premiere Pro (XML)",
  },
  mp4: {
    label: "Video MP4",
    description: "Un nuovo video con i tagli applicati.",
    extension: "mp4",
    dialogTitle: "Scegli dove salvare il video montato",
    filterName: "Video",
  },
};

const samePath = (first: string, second: string) =>
  first.replace(/\\/g, "/").toLocaleLowerCase() === second.replace(/\\/g, "/").toLocaleLowerCase();

// A cold start can take a while on Windows while antivirus software scans
// the bundled Python runtime.
const BACKEND_START_TIMEOUT_MS = 60_000;

// By the Fetch standard, fetch rejects with a TypeError only on a network
// error, as when the engine has stopped; HTTP errors arrive as responses.
const jobErrorText = (err: unknown) =>
  err instanceof TypeError
    ? "Il motore video non risponde più. Riavvialo e riprova."
    : (err as Error).message;

const EDITING_STYLES: Record<Exclude<EditingStyle, "custom">, {
  label: string;
  description: string;
  maxPause: number;
  prePad: number;
  postPad: number;
  removeFillers: boolean;
  smartZoom: boolean;
}> = {
  natural: {
    label: "Naturale",
    description: "Mantiene più respiro tra le frasi e conserva un ritmo conversazionale.",
    maxPause: 0.9,
    prePad: 0.18,
    postPad: 0.38,
    removeFillers: false,
    smartZoom: false,
  },
  dynamic: {
    label: "Dinamico",
    description: "Riduce pause e intercalari per un montaggio più serrato.",
    maxPause: 0.45,
    prePad: 0.1,
    postPad: 0.2,
    removeFillers: true,
    smartZoom: true,
  },
};

export default function App() {
  const [editingStyle, setEditingStyle] = useState<EditingStyle>("dynamic");
  const [removeFillers, setRemoveFillers] = useState(true);
  const [smartZoom, setSmartZoom] = useState(true);
  const [generateSrt, setGenerateSrt] = useState(true);
  const [exportFormat, setExportFormat] = useState<ExportFormat>("premiere");
  const [mediaCheck, setMediaCheck] = useState<MediaCheck | null>(null);
  const [inspecting, setInspecting] = useState(false);
  const [reviewCuts, setReviewCuts] = useState(false);

  const [pauseSlider, setPauseSlider] = useState(0.45);
  const [prePad, setPrePad] = useState(0.10);
  const [postPad, setPostPad] = useState(0.20);
  const [showAdvanced, setShowAdvanced] = useState(false);

  const [language, setLanguage] = useState("Italiano");
  const [modelSize, setModelSize] = useState("base");

  const [selectedFile, setSelectedFile] = useState<string | null>(null);
  const [batchFiles, setBatchFiles] = useState<string[]>([]);
  const [batch, setBatch] = useState<{ folder: string; settings: BatchSettings } | null>(null);
  const [appStep, setAppStep] = useState<"upload" | "processing" | "editor" | "batch">(
    "upload",
  );
  const [segments, setSegments] = useState<Segment[]>([]);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [currentTime, setCurrentTime] = useState<number>(0);
  const [videoDuration, setVideoDuration] = useState<number>(0);
  const [renderProgress, setRenderProgress] = useState<number>(0);
  const [renderStatus, setRenderStatus] = useState("Avvio del motore locale…");
  const [backendConnection, setBackendConnection] = useState<BackendConnection | null>(null);
  const [backendError, setBackendError] = useState<string | null>(null);
  const [isTranscriptVisible, setIsTranscriptVisible] = useState(true);
  const [isCancelling, setIsCancelling] = useState(false);
  const [engineRun, setEngineRun] = useState(0);
  const cancelRequested = useRef(false);

  const videoRef = useRef<HTMLVideoElement>(null);

  const activeSegmentRef = useRef<HTMLDivElement>(null);

  const activeSegment = segments.find(
    (seg) => currentTime >= seg.start && currentTime <= seg.end
  );
  const activeSegmentId = activeSegment ? activeSegment.id : null;

  // Keep the segment being played centred in the transcript.
  useEffect(() => {
    if (activeSegmentRef.current) {
      activeSegmentRef.current.scrollIntoView({
        behavior: "smooth",
        block: "center",
      });
    }
  }, [activeSegmentId]);

  // The Rust host starts the local API with the app and exposes an ephemeral
  // port and a token that is valid for this session only.
  useEffect(() => {
    let stopped = false;
    const unlisten = listen<string>("backend-terminated", (event) => {
      stopped = true;
      setBackendConnection(null);
      setBackendError(event.payload);
    });
    const connect = async () => {
      try {
        await unlisten;
        const deadline = Date.now() + BACKEND_START_TIMEOUT_MS;
        let lastError: unknown;
        while (!stopped && Date.now() < deadline) {
          // Null until the engine has bound its port and told the host; an
          // error means it did not start, and is shown straight away.
          const connection = await invoke<BackendConnection | null>("backend_connection");
          if (!connection) {
            await new Promise((resolve) => setTimeout(resolve, 250));
            continue;
          }
          try {
            const base = `http://127.0.0.1:${connection.port}`;
            const response = await fetch(`${base}/health`, {
              headers: { Authorization: `Bearer ${connection.token}` },
              // WebKit never times out a request the engine accepted but does
              // not answer, which would hold this loop past the deadline.
              signal: AbortSignal.timeout(Math.max(deadline - Date.now(), 1)),
            });
            if (response.ok) {
              setBackendConnection(connection);
              setBackendError(null);
              setRenderStatus("Motore pronto");
              return;
            }
            lastError = new Error(`HTTP ${response.status}`);
          } catch (error) {
            lastError = error;
          }
          await new Promise((resolve) => setTimeout(resolve, 250));
        }
        if (!stopped) {
          setBackendError(`Il motore video non è riuscito ad avviarsi. ${String(lastError ?? "")}`);
        }
      } catch (error) {
        if (!stopped) {
          setBackendError(String(error));
        }
      }
    };
    void connect();
    return () => {
      stopped = true;
      void unlisten.then((stop) => stop());
    };
  }, [engineRun]);

  const restartEngine = async () => {
    try {
      await invoke("restart_backend");
      setBackendError(null);
      setRenderStatus("Avvio del motore locale…");
      setEngineRun((run) => run + 1);
    } catch (error) {
      setBackendError(String(error));
    }
  };

  useEffect(() => {
    let interval: ReturnType<typeof setInterval> | undefined;
    if (appStep === "processing" && backendConnection) {
      const base = `http://127.0.0.1:${backendConnection.port}`;
      interval = setInterval(async () => {
        try {
          const res = await fetch(`${base}/progress`, {
            headers: { Authorization: `Bearer ${backendConnection.token}` },
          });
          // This screen runs one job at a time.
          const [data] = Object.values((await res.json()).jobs ?? {}) as { progress: number | null; status: string }[];
          if (res.ok && data) {
            setRenderProgress(typeof data.progress === "number" ? data.progress * 100 : 0);
            setRenderStatus(data.status || "Elaborazione in corso…");
          }
        } catch (e) {}
      }, 500);
    } else {
      setRenderProgress(0);
    }
    return () => { if (interval) clearInterval(interval); };
  }, [appStep, backendConnection]);

  // Ask the engine about the file as soon as it is chosen, so a source that
  // cannot go to Premiere is reported before the analysis, not after it.
  useEffect(() => {
    setMediaCheck(null);
    setInspecting(false);
    if (!selectedFile || !backendConnection) return;
    let current = true;
    setInspecting(true);
    fetch(`http://127.0.0.1:${backendConnection.port}/inspect`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${backendConnection.token}` },
      body: JSON.stringify({ video_path: selectedFile }),
    })
      .then(async (response) => {
        const data = await response.json();
        if (!current) return;
        if (response.ok) setMediaCheck(data as MediaCheck);
        else setErrorMsg(data.detail || "Non riesco a leggere il video selezionato.");
      })
      .catch(() => {
        // The analysis reports an unreachable engine on its own.
      })
      .finally(() => {
        if (current) setInspecting(false);
      });
    return () => { current = false; };
  }, [selectedFile, backendConnection]);

  const premiereProblem = exportFormat === "premiere" ? mediaCheck?.premiere_problem ?? null : null;
  // Reviewing is still worth it when Premiere cannot take the file: the
  // format can be switched to MP4 before exporting.
  const canStart = batchFiles.length > 1
    ? Boolean(backendConnection)
    : Boolean(selectedFile && backendConnection) && !inspecting && !(premiereProblem && !reviewCuts);

  const handleSelectFile = async () => {
    try {
      const selected = await open({
        multiple: true,
        title: "Seleziona uno o più video per Klipp",
        filters: [{ name: "Video", extensions: ["mp4", "mov", "mkv"] }],
      });
      const paths = selected ?? [];
      if (paths.length > 1) {
        setBatchFiles(paths);
        setSelectedFile(null);
        setErrorMsg(null);
        return;
      }
      const selectedPath = paths[0];
      if (selectedPath) {
        setBatchFiles([]);
        await invoke("allow_media_file", { path: selectedPath });
        setSelectedFile(selectedPath);
        setSegments([]);
        setVideoDuration(0);
        setCurrentTime(0);
        setErrorMsg(null);
      }
    } catch (err) {
      console.error(err);
      setErrorMsg((err as Error).message || "Non riesco ad aprire il video selezionato.");
    }
  };

  const startJob = () => {
    cancelRequested.current = false;
    setIsCancelling(false);
    setAppStep("processing");
  };

  const cancelJob = async () => {
    if (!backendConnection) return;
    cancelRequested.current = true;
    setIsCancelling(true);
    try {
      await fetch(`http://127.0.0.1:${backendConnection.port}/cancel`, {
        method: "POST",
        headers: { Authorization: `Bearer ${backendConnection.token}` },
      });
    } catch {
      // The running request fails on its own if the engine is unreachable.
    }
  };

  const chooseExportPath = async (source: string): Promise<string | null> => {
    const format = EXPORT_FORMATS[exportFormat];
    const sourceName = source.split(/[\\/]/).pop()?.replace(/\.[^.]+$/, "") || "video";
    const exportPath = await save({
      title: format.dialogTitle,
      filters: [{ name: format.filterName, extensions: [format.extension] }],
      defaultPath: `${sourceName}_klipp.${format.extension}`,
    });
    if (exportPath && samePath(source, exportPath)) {
      throw new Error("Scegli un percorso diverso dal video originale.");
    }
    return exportPath;
  };

  // The MP4 is the only output Klipp renders, so only it can carry the zoom.
  const exportOptions = () => ({
    generate_srt: generateSrt,
    generate_xml: false,
    apply_zoom: exportFormat === "mp4" && smartZoom,
  });

  // Several videos go straight to a folder: reviewing each one would make a
  // batch as slow as doing them one by one.
  const handleStartBatch = async () => {
    try {
      const folder = await open({ directory: true, title: "Scegli la cartella in cui salvare i montaggi" });
      if (typeof folder !== "string") return;
      setBatch({
        folder,
        settings: {
          analyze: { language, model_size: modelSize, remove_fillers: removeFillers, max_pause: pauseSlider, pre_pad: prePad, post_pad: postPad },
          export: exportOptions(),
          extension: EXPORT_FORMATS[exportFormat].extension,
        },
      });
      setErrorMsg(null);
      setAppStep("batch");
    } catch (err) {
      setErrorMsg((err as Error).message || "Non riesco ad aprire la finestra di selezione.");
    }
  };

  const closeBatch = () => {
    setBatch(null);
    setBatchFiles([]);
    setAppStep("upload");
  };

  const handleStartIA = async () => {
    if (batchFiles.length > 1) return handleStartBatch();
    if (!selectedFile || !backendConnection) return;
    let analyzedSegments: Segment[] | null = null;
    let exportPath: string | null = null;
    if (!reviewCuts) {
      try {
        exportPath = await chooseExportPath(selectedFile);
        if (!exportPath) return;
      } catch (err) {
        setErrorMsg((err as Error).message || "Non riesco ad aprire la finestra di salvataggio.");
        return;
      }
    }
    startJob();
    setErrorMsg(null);
    setRenderStatus("Preparazione analisi…");

    try {
      const response = await fetch(`http://127.0.0.1:${backendConnection.port}/analyze`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${backendConnection.token}`,
        },
        body: JSON.stringify({
          video_path: selectedFile,
          language: language,
          model_size: modelSize,
          remove_fillers: removeFillers,
          max_pause: pauseSlider,
          pre_pad: prePad,
          post_pad: postPad,
        }),
      });

      if (!response.ok) {
        const errorData = await response.json();
        throw new Error(errorData.detail || "Errore dal motore IA");
      }

      const data = await response.json();
      analyzedSegments = data.segments as Segment[];
      setSegments(analyzedSegments);
      if (reviewCuts) {
        setAppStep("editor");
        return;
      }

      if (!exportPath) throw new Error("Percorso di esportazione mancante.");
      if (cancelRequested.current) throw new Error("Elaborazione annullata.");
      setRenderStatus("Creazione del montaggio…");
      const exportResponse = await fetch(`http://127.0.0.1:${backendConnection.port}/export`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${backendConnection.token}`,
        },
        body: JSON.stringify({
          video_path: selectedFile,
          export_path: exportPath,
          segments: analyzedSegments,
          ...exportOptions(),
        }),
      });
      if (!exportResponse.ok) {
        const errorData = await exportResponse.json();
        throw new Error(errorData.detail || "Errore durante l'esportazione.");
      }
      const exportData = await exportResponse.json();
      alert(exportData.message);
      setAppStep("upload");
      setSelectedFile(null);
      setSegments([]);
      setVideoDuration(0);
      setCurrentTime(0);
    } catch (err) {
      if (!cancelRequested.current) setErrorMsg(jobErrorText(err));
      setAppStep(analyzedSegments ? "editor" : "upload");
    }
  };

  const handleExport = async () => {
    if (!backendConnection || !selectedFile) return;
    try {
      const exportPath = await chooseExportPath(selectedFile);
      if (!exportPath) return;

      startJob();
      setRenderStatus("Preparazione esportazione…");

      const response = await fetch(`http://127.0.0.1:${backendConnection.port}/export`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${backendConnection.token}`,
        },
        body: JSON.stringify({
          video_path: selectedFile,
          export_path: exportPath,
          segments: segments,
          ...exportOptions(),
        }),
      });

      if (!response.ok) {
        const errData = await response.json();
        throw new Error(errData.detail || "Errore di esportazione");
      }

      const data = await response.json();
      alert(data.message);
      setAppStep("upload");
      setSelectedFile(null);
      setSegments([]);
      setVideoDuration(0);
      setCurrentTime(0);
    } catch (err) {
      if (!cancelRequested.current) alert(jobErrorText(err));
      setAppStep("editor");
    }
  };

  const chooseEditingStyle = (style: EditingStyle) => {
    setEditingStyle(style);
    if (style === "custom") return;
    const preset = EDITING_STYLES[style];
    setPauseSlider(preset.maxPause);
    setPrePad(preset.prePad);
    setPostPad(preset.postPad);
    setRemoveFillers(preset.removeFillers);
    setSmartZoom(preset.smartZoom);
  };

  const cancelEditing = () => {
    setAppStep("upload");
    setSelectedFile(null);
    setSegments([]);
    setVideoDuration(0);
    setCurrentTime(0);
    setErrorMsg(null);
  };

  const toggleSegment = (id: number) => {
    setSegments((current) =>
      current.map((seg) =>
        seg.id === id ? { ...seg, selected: !seg.selected } : seg,
      ),
    );
  };

  const playSegment = (start: number) => {
    if (videoRef.current) {
      videoRef.current.currentTime = start;
      videoRef.current.play();
    }
  };

  const totalSelectedDuration = segments.reduce(
    (acc, seg) => (seg.selected ? acc + (seg.end - seg.start) : acc),
    0,
  );
  const hasSelectedSegments = segments.some((segment) => segment.selected);
  const timeSaved =
    videoDuration > 0 ? Math.max(0, videoDuration - totalSelectedDuration) : 0;
  const percentSaved =
    videoDuration > 0 ? (timeSaved / videoDuration) * 100 : 0;

  return (
    <div className="flex h-screen w-screen bg-bg-base text-text-primary font-sans antialiased overflow-hidden">
      {/* Settings sidebar */}
      {(appStep === "upload" || appStep === "processing") && (
        <aside className="w-[340px] bg-bg-elevated/80 backdrop-blur-xl shadow-2xl p-8 flex flex-col justify-between h-full shrink-0 z-10">
          <div className="space-y-8 overflow-y-auto pr-2 pb-4">
            <div>
              <h1 className="text-4xl font-black tracking-tighter text-transparent bg-clip-text bg-gradient-to-br from-text-primary to-text-tertiary">
                Klipp.
              </h1>
            </div>

            <div className="space-y-3">
              <h2 className="text-[10px] font-bold tracking-widest text-text-tertiary uppercase">
                Stile di montaggio
              </h2>
              <div className="grid grid-cols-3 gap-2" role="group" aria-label="Stile di montaggio">
                {(["natural", "dynamic", "custom"] as EditingStyle[]).map((style) => {
                  const label = style === "custom" ? "Manuale" : EDITING_STYLES[style].label;
                  return (
                    <button
                      key={style}
                      type="button"
                      aria-pressed={editingStyle === style}
                      onClick={() => chooseEditingStyle(style)}
                      className={`rounded-lg border px-2 py-2 text-xs font-semibold transition-colors ${editingStyle === style ? "border-accent bg-accent/15 text-accent" : "border-border-glass text-text-secondary hover:bg-bg-glass"}`}
                    >
                      {label}
                    </button>
                  );
                })}
              </div>
              <p className="text-xs leading-relaxed text-text-secondary">
                {editingStyle === "custom"
                  ? "Regola liberamente i controlli qui sotto."
                  : EDITING_STYLES[editingStyle].description}
              </p>
            </div>

            <label className="flex items-start gap-3 rounded-xl border border-border-glass bg-bg-glass/30 p-3 text-sm cursor-pointer">
              <input
                type="checkbox"
                checked={reviewCuts}
                onChange={(event) => setReviewCuts(event.target.checked)}
                disabled={batchFiles.length > 1}
                className="mt-0.5 accent-accent"
              />
              <span>
                <span className="block font-semibold text-text-primary">Rivedi i tagli prima dell’export</span>
                <span className="mt-1 block text-xs leading-relaxed text-text-secondary">
                  {batchFiles.length > 1
                    ? "Con più video Klipp salva i montaggi direttamente nella cartella che scegli."
                    : "Se disattivato, Klipp esporta direttamente dopo l’analisi."}
                </span>
              </span>
            </label>

            <div className="space-y-3">
              <h2 className="text-[10px] font-bold tracking-widest text-text-tertiary uppercase">
                Esporta come
              </h2>
              <div role="radiogroup" aria-label="Formato di esportazione" className="grid grid-cols-2 gap-2">
                {(Object.keys(EXPORT_FORMATS) as ExportFormat[]).map((format) => (
                  <button
                    key={format}
                    type="button"
                    role="radio"
                    aria-checked={exportFormat === format}
                    onClick={() => setExportFormat(format)}
                    className={`rounded-xl border px-3 py-2 text-sm font-semibold transition-colors ${
                      exportFormat === format
                        ? "border-accent bg-accent/10 text-text-primary"
                        : "border-border-glass bg-bg-glass/30 text-text-secondary hover:text-text-primary"
                    }`}
                  >
                    {EXPORT_FORMATS[format].label}
                  </button>
                ))}
              </div>
              <p className="text-xs leading-relaxed text-text-secondary">{EXPORT_FORMATS[exportFormat].description}</p>
              {premiereProblem && (
                <p role="alert" className="text-xs leading-relaxed text-danger">{premiereProblem}</p>
              )}
              {mediaCheck?.warnings.map((warning) => (
                <p key={warning} className="text-xs leading-relaxed text-text-tertiary">{warning}</p>
              ))}
            </div>

            <div className="space-y-4">
              <h2 className="text-[10px] font-bold tracking-widest text-text-tertiary uppercase">
                Flusso di Lavoro
              </h2>
              <label className="flex items-center justify-between group cursor-pointer">
                <span className="text-sm font-medium text-text-primary group-hover:text-accent transition-colors">
                  Rimuovi riempitivi e false partenze
                </span>
                <div
                  className={`w-10 h-5 rounded-full transition-colors relative ${removeFillers ? "bg-accent" : "bg-bg-glass"}`}
                >
                  <div
                    className={`absolute top-1 left-1 w-3 h-3 bg-bg-base rounded-full transition-transform ${removeFillers ? "translate-x-5" : ""}`}
                  />
                </div>
                <input
                  type="checkbox"
                  className="hidden"
                  checked={removeFillers}
                  onChange={(e) => { setEditingStyle("custom"); setRemoveFillers(e.target.checked); }}
                />
              </label>

              {exportFormat === "mp4" && (
                <label className="flex items-center justify-between group cursor-pointer">
                  <span className="text-sm font-medium text-text-primary group-hover:text-accent transition-colors">
                    Smart Zoom automatico
                  </span>
                  <div
                    className={`w-10 h-5 rounded-full transition-colors relative ${smartZoom ? "bg-accent" : "bg-bg-glass"}`}
                  >
                    <div
                      className={`absolute top-1 left-1 w-3 h-3 bg-bg-base rounded-full transition-transform ${smartZoom ? "translate-x-5" : ""}`}
                    />
                  </div>
                  <input
                    type="checkbox"
                    className="hidden"
                    checked={smartZoom}
                    onChange={(e) => { setEditingStyle("custom"); setSmartZoom(e.target.checked); }}
                  />
                </label>
              )}

              <label className="flex items-center justify-between group cursor-pointer">
                <span className="text-sm font-medium text-text-primary group-hover:text-accent transition-colors">
                  Genera sottotitoli (SRT)
                </span>
                <div
                  className={`w-10 h-5 rounded-full transition-colors relative ${generateSrt ? "bg-accent" : "bg-bg-glass"}`}
                >
                  <div
                    className={`absolute top-1 left-1 w-3 h-3 bg-bg-base rounded-full transition-transform ${generateSrt ? "translate-x-5" : ""}`}
                  />
                </div>
                <input
                  type="checkbox"
                  className="hidden"
                  checked={generateSrt}
                  onChange={(e) => setGenerateSrt(e.target.checked)}
                />
              </label>

            </div>

            <div className="space-y-4">
              <h2 className="text-[10px] font-bold tracking-widest text-text-tertiary uppercase">
                Modello in Uso
              </h2>
              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1.5">
                  <label className="text-xs text-text-secondary">Lingua</label>
                  <select
                    value={language}
                    onChange={(e) => setLanguage(e.target.value)}
                    className="w-full bg-bg-glass text-sm font-medium rounded-lg px-3 py-2 text-text-primary focus:outline-none focus:ring-1 focus:ring-accent appearance-none cursor-pointer"
                  >
                    <option>Auto-detect</option>
                    <option>Italiano</option>
                    <option>English</option>
                  </select>
                </div>
                <div className="space-y-1.5">
                  <label className="text-xs text-text-secondary">
                    Precisione
                  </label>
                  <select
                    value={modelSize}
                    onChange={(e) => setModelSize(e.target.value)}
                    className="w-full bg-bg-glass text-sm font-medium rounded-lg px-3 py-2 text-text-primary focus:outline-none focus:ring-1 focus:ring-accent appearance-none cursor-pointer"
                  >
                    <option>tiny</option>
                    <option>base</option>
                    <option>small</option>
                    <option>medium</option>
                  </select>
                </div>
              </div>
            </div>

            <div className="pt-4 border-t border-border-glass/50">
              <button
                onClick={() => setShowAdvanced(!showAdvanced)}
                className="flex items-center text-xs font-bold tracking-widest text-text-tertiary hover:text-accent uppercase transition-colors cursor-pointer"
              >
                {showAdvanced ? "▼ Nascondi Timing" : "▶ Configura Timing"}
              </button>
              {showAdvanced && (
                <div className="space-y-5 mt-5 animate-in slide-in-from-top-2 fade-in duration-200">
                  <div className="space-y-2">
                    <div className="flex justify-between text-xs font-medium text-text-secondary">
                      <span>Silenzio minimo</span>
                      <span className="text-accent">
                        {pauseSlider.toFixed(2)}s
                      </span>
                    </div>
                    <input
                      type="range"
                      min="0.4"
                      max="2.0"
                      step="0.1"
                      value={pauseSlider}
                      onChange={(e) =>
                        { setEditingStyle("custom"); setPauseSlider(parseFloat(e.target.value)); }
                      }
                      className="w-full h-1 bg-bg-glass accent-accent rounded-lg appearance-none cursor-pointer"
                    />
                  </div>
                  <div className="space-y-2">
                    <div className="flex justify-between text-xs font-medium text-text-secondary">
                      <span>Pre-pad (respiro)</span>
                      <span className="text-accent">{prePad.toFixed(2)}s</span>
                    </div>
                    <input
                      type="range"
                      min="0.05"
                      max="0.40"
                      step="0.02"
                      value={prePad}
                      onChange={(e) => { setEditingStyle("custom"); setPrePad(parseFloat(e.target.value)); }}
                      className="w-full h-1 bg-bg-glass accent-accent rounded-lg appearance-none cursor-pointer"
                    />
                  </div>
                  <div className="space-y-2">
                    <div className="flex justify-between text-xs font-medium text-text-secondary">
                      <span>Post-pad (coda)</span>
                      <span className="text-accent">{postPad.toFixed(2)}s</span>
                    </div>
                    <input
                      type="range"
                      min="0.10"
                      max="0.60"
                      step="0.05"
                      value={postPad}
                      onChange={(e) => { setEditingStyle("custom"); setPostPad(parseFloat(e.target.value)); }}
                      className="w-full h-1 bg-bg-glass accent-accent rounded-lg appearance-none cursor-pointer"
                    />
                  </div>
                </div>
              )}
            </div>
          </div>
        </aside>
      )}

      {/* Main area */}
      <main className="flex-1 p-10 flex flex-col justify-center h-full relative">
        <div className="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 w-[600px] h-[600px] bg-accent/5 rounded-full blur-[120px] -z-10 pointer-events-none" />

        <div
          className={`w-full mx-auto flex flex-col items-center transition-all duration-500 ${
            appStep === "editor" ? "max-w-6xl" : "max-w-4xl"
          }`}
        >
          {/* Step 1: file selection */}
          {appStep === "upload" && (
            <>
              <div
                onClick={handleSelectFile}
                className="w-full aspect-[21/9] flex flex-col items-center justify-center border-2 border-dashed border-border-glass bg-bg-glass/20 backdrop-blur-sm rounded-3xl p-8 text-center transition-all duration-300 group cursor-pointer hover:border-accent/50 hover:bg-bg-glass/40 hover:scale-[1.005] hover:shadow-[0_0_30px_rgba(220,195,170,0.05)]"
              >
                <div className="text-5xl mb-5 opacity-80 group-hover:opacity-100 group-hover:-translate-y-1 transition-all duration-300">
                  🎬
                </div>
                <h3 className="text-2xl font-bold text-text-primary mb-2">
                  {batchFiles.length > 1
                    ? `${batchFiles.length} video selezionati`
                    : selectedFile
                      ? selectedFile.split(/[\\/]/).pop()
                      : "Importa uno o più video"}
                </h3>
                <p className="text-sm text-text-secondary font-medium">
                  clicca in questo riquadro per{" "}
                  <span className="text-accent">sfogliare i file</span> sul tuo
                  computer
                </p>
              </div>

              {errorMsg && (
                <div className="mt-6 p-4 w-full max-w-md bg-danger/10 border border-danger/50 text-danger rounded-lg text-sm text-center font-medium">
                  {errorMsg}
                </div>
              )}

              <div className="mt-8 w-full max-w-md">
                <button
                  onClick={handleStartIA}
                  disabled={!canStart}
                  className={`relative w-full h-14 text-bg-base text-lg font-bold rounded-xl overflow-hidden transition-all duration-300 ${
                    canStart
                      ? "bg-accent cursor-pointer hover:shadow-[0_0_40px_rgba(220,195,170,0.3)]"
                      : "bg-text-tertiary cursor-not-allowed opacity-50"
                  }`}
                >
                  {!backendConnection
                    ? "Avvio motore…"
                    : batchFiles.length > 1
                      ? `Elabora ${batchFiles.length} video`
                      : inspecting
                      ? "Controllo del video…"
                      : reviewCuts
                      ? "Analizza il video"
                      : exportFormat === "premiere" ? "Crea la sequenza per Premiere" : "Crea il video montato"}
                </button>
                {backendError && (
                  <div role="alert" className="mt-3 text-center text-sm text-danger">
                    <p>{backendError}</p>
                    <button type="button" onClick={restartEngine} className="mt-2 underline font-bold cursor-pointer">
                      Riavvia il motore
                    </button>
                  </div>
                )}
                <p className="mt-3 text-center text-xs text-text-tertiary">
                  Scegli il percorso di salvataggio e Klipp farà il resto. La prima analisi scarica il modello vocale; video e audio restano sul tuo computer.
                </p>
              </div>
            </>
          )}

          {/* Step 2: processing */}
          {appStep === "processing" && (
            <div className="flex flex-col items-center animate-in fade-in zoom-in duration-500 w-full max-w-md mx-auto">
              <div className="w-16 h-16 border-4 border-border-glass border-t-accent rounded-full animate-spin mb-6" />
              <h2 className="text-2xl font-bold text-text-primary">
                Elaborazione in corso...
              </h2>
                <p className="text-text-secondary mt-2 text-center">
                {renderStatus}
              </p>
              {renderProgress > 0 && (
                <div className="w-full mt-10 space-y-2 animate-in fade-in slide-in-from-bottom-2">
                  <div className="flex justify-between text-xs font-bold text-text-secondary uppercase tracking-widest">
                    <span className="max-w-[75%] truncate">{renderStatus}</span>
                    <span className="text-accent">
                      {renderProgress.toFixed(0)}%
                    </span>
                  </div>
                  <div className="w-full h-2 bg-bg-glass rounded-full overflow-hidden shadow-inner">
                    <div
                      className="h-full bg-accent transition-all duration-500 ease-out"
                      style={{ width: `${renderProgress}%` }}
                    />
                  </div>
                </div>
              )}
              <button
                type="button"
                onClick={cancelJob}
                disabled={isCancelling}
                className={`mt-10 px-5 py-2.5 rounded-xl border border-border-glass text-sm font-bold transition-colors ${isCancelling ? "text-text-tertiary cursor-not-allowed" : "text-text-secondary hover:text-text-primary hover:bg-bg-glass cursor-pointer"}`}
              >
                {isCancelling ? "Annullamento…" : "Annulla"}
              </button>
            </div>
          )}

          {appStep === "batch" && batch && (
            <BatchQueue
              connection={backendConnection}
              files={batchFiles}
              folder={batch.folder}
              settings={batch.settings}
              engineError={backendError}
              onRestartEngine={restartEngine}
              onClose={closeBatch}
            />
          )}

          {/* Step 3: cut review */}
          {appStep === "editor" && (
            <div className="w-full h-[75vh] flex bg-bg-elevated border border-border-glass rounded-3xl overflow-hidden animate-in fade-in slide-in-from-bottom-8 duration-500 shadow-2xl relative">
              {(backendError || errorMsg) && (
                <div role="alert" className="absolute top-3 left-1/2 -translate-x-1/2 z-40 max-w-[90%] rounded-lg border border-danger bg-bg-base px-4 py-2 text-sm text-danger shadow-xl">
                  {backendError || errorMsg}
                  {backendError && (
                    <button type="button" onClick={restartEngine} className="ml-3 underline font-bold cursor-pointer">
                      Riavvia il motore
                    </button>
                  )}
                </div>
              )}
              {/* Video preview */}
              <div
                className={`bg-black flex flex-col justify-center items-center relative transition-all duration-500 ease-in-out ${
                  isTranscriptVisible
                    ? "w-1/2 border-r border-border-glass"
                    : "w-full"
                }`}
              >
                {selectedFile && (
                  <video
                    ref={videoRef}
                    src={convertFileSrc(selectedFile)}
                    controls
                    onTimeUpdate={(e) =>
                      setCurrentTime(e.currentTarget.currentTime)
                    }
                    onLoadedMetadata={(e) =>
                      setVideoDuration(e.currentTarget.duration)
                    }
                    className="w-full max-h-full object-contain"
                  />
                )}
                <div className="absolute top-4 left-4 bg-bg-glass/80 backdrop-blur-md px-3 py-1 rounded-md border border-border-glass text-xs font-mono text-accent shadow-lg pointer-events-none">
                  Monitor Anteprima
                </div>
                {videoDuration > 0 && (
                  <div className="absolute top-4 right-16 bg-bg-elevated/80 backdrop-blur-md px-3 py-1.5 rounded-lg border border-border-glass shadow-xl pointer-events-none flex items-center gap-2">
                    <div className="w-2 h-2 rounded-full bg-accent animate-pulse" />
                    <span className="text-xs font-mono text-text-primary">
                      Taglio:{" "}
                      <strong className="text-accent">
                        -{percentSaved.toFixed(0)}%
                      </strong>{" "}
                      ({timeSaved.toFixed(1)}s)
                    </span>
                  </div>
                )}
                <button
                  onClick={() => setIsTranscriptVisible(!isTranscriptVisible)}
                  className="absolute right-4 top-1/2 -translate-y-1/2 z-30 bg-bg-elevated/90 backdrop-blur-xl border border-border-glass p-3 rounded-full text-accent hover:scale-110 hover:bg-bg-base shadow-2xl transition-all cursor-pointer group"
                >
                  <svg
                    width="18"
                    height="18"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2.5"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    className={`transition-transform duration-500 ${isTranscriptVisible ? "" : "rotate-180"}`}
                  >
                    <polyline points="9 18 15 12 9 6"></polyline>
                  </svg>
                </button>
              </div>

              {/* Transcript */}
              <div
                className={`flex flex-col bg-bg-elevated transition-all duration-500 ease-in-out origin-right ${
                  isTranscriptVisible
                    ? "w-1/2 opacity-100 translate-x-0"
                    : "w-0 opacity-0 translate-x-full overflow-hidden pointer-events-none"
                }`}
              >
                <div className="p-5 border-b border-border-glass flex justify-between items-center bg-bg-glass/30 shrink-0">
                  <h2 className="text-lg font-bold text-text-primary">
                    Trascrizione
                  </h2>
                  <span className="text-xs text-text-secondary font-medium px-3 py-1 bg-bg-base rounded-full border border-border-glass">
                    {segments.filter((s) => s.selected).length} frasi incluse
                  </span>
                </div>

                <div className="flex-1 overflow-y-auto p-4 space-y-3">
                  {segments.map((seg) => {
                    const isActive =
                      activeSegmentId === seg.id;
                    return (
                      <div
                        key={seg.id}
                        ref={isActive ? activeSegmentRef : null}
                        className={`flex items-start gap-3 p-4 rounded-xl transition-all duration-200 border ${isActive ? "bg-accent/10 border-accent ring-1 ring-accent shadow-[0_0_15px_rgba(220,195,170,0.15)]" : seg.selected ? "bg-bg-glass border-border-glass" : "bg-transparent border-transparent opacity-30"}`}
                      >
                        <input
                          type="checkbox"
                          checked={seg.selected}
                          onChange={() => toggleSegment(seg.id)}
                          className="mt-1 w-5 h-5 accent-accent cursor-pointer shrink-0"
                        />
                        <div
                          className="flex-1 cursor-pointer"
                          onClick={() => toggleSegment(seg.id)}
                        >
                          <p
                            className={`text-sm ${seg.selected ? "text-text-primary" : "text-text-secondary line-through"} ${isActive ? "font-bold text-accent" : ""}`}
                          >
                            {seg.text}
                          </p>
                        </div>
                        <button
                          onClick={(e) => {
                            e.stopPropagation();
                            playSegment(seg.start);
                          }}
                          className={`p-2 rounded-full hover:bg-accent/20 transition-colors shrink-0 ${isActive ? "text-accent bg-accent/20" : "text-text-tertiary"}`}
                        >
                          <svg
                            width="18"
                            height="18"
                            viewBox="0 0 24 24"
                            fill="currentColor"
                          >
                            <path d="M8 5v14l11-7z" />
                          </svg>
                        </button>
                      </div>
                    );
                  })}
                </div>

                <div className="p-5 border-t border-border-glass bg-bg-glass/30 flex gap-3 shrink-0">
                  <button
                    onClick={cancelEditing}
                    className="px-5 py-3 rounded-xl border border-border-glass text-text-secondary hover:text-text-primary hover:bg-bg-glass transition-colors cursor-pointer text-sm font-bold"
                  >
                    Annulla
                  </button>
                  <button
                    onClick={handleExport}
                    disabled={!hasSelectedSegments || Boolean(premiereProblem) || !backendConnection}
                    title={premiereProblem ?? undefined}
                    className={`flex-1 py-3 font-bold rounded-xl transition-all text-sm ${hasSelectedSegments && !premiereProblem ? "bg-accent text-bg-base hover:shadow-[0_0_20px_rgba(220,195,170,0.4)] cursor-pointer" : "bg-bg-glass text-text-tertiary cursor-not-allowed"}`}
                  >
                    {hasSelectedSegments
                      ? exportFormat === "premiere" ? "Esporta per Premiere" : "Esporta video"
                      : "Seleziona almeno una frase"}
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>
      </main>
    </div>
  );
}
