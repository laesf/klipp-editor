import { useState, useEffect, useRef } from "react";
import { open, save } from "@tauri-apps/plugin-dialog";
import { convertFileSrc } from "@tauri-apps/api/core";

// INTERFACCIA SEGMENT
interface Segment {
  id: number;
  start: number;
  end: number;
  text: string;
  selected: boolean;
}

export default function App() {
  // STATI DELLA SIDEBAR 
  const [removeFillers, setRemoveFillers] = useState(true);
  const [smartZoom, setSmartZoom] = useState(true);
  const [generateSrt, setGenerateSrt] = useState(true);
  const [generateXml, setGenerateXml] = useState(false); // Scelta per Premiere Pro (Opzionale)

  const [pauseSlider, setPauseSlider] = useState(0.6);
  const [prePad, setPrePad] = useState(0.15);
  const [postPad, setPostPad] = useState(0.35);
  const [showAdvanced, setShowAdvanced] = useState(false);

  const [language, setLanguage] = useState("Italiano");
  const [modelSize, setModelSize] = useState("base");

  // STATI LOGICI
  const [selectedFile, setSelectedFile] = useState<string | null>(null);
  const [appStep, setAppStep] = useState<"upload" | "processing" | "editor">(
    "upload"
  );
  const [segments, setSegments] = useState<Segment[]>([]);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // STATI UX, SINCRONIZZAZIONE E PREVIEW 
  const [currentTime, setCurrentTime] = useState<number>(0);
  const [videoDuration, setVideoDuration] = useState<number>(0);
  const [renderProgress, setRenderProgress] = useState<number>(0);
  const [isTranscriptVisible, setIsTranscriptVisible] = useState(true); // Pannello a comparsa cinetica

  const videoRef = useRef<HTMLVideoElement>(null);

  // PROGRESSO DI RENDERING DAL BACKEND
  useEffect(() => {
    let interval: any;
    if (appStep === "processing") {
      interval = setInterval(async () => {
        try {
          const res = await fetch("http://127.0.0.1:8000/progress");
          const data = await res.json();
          setRenderProgress(data.progress * 100);
        } catch (e) {}
      }, 500);
    } else {
      setRenderProgress(0);
    }
    return () => clearInterval(interval);
  }, [appStep]);

  // SELEZIONE DEL FILE VIDEO LOCALE
  const handleSelectFile = async () => {
    try {
      const selected = await open({
        multiple: false,
        title: "Seleziona un video per Klipp",
        filters: [{ name: "Video", extensions: ["mp4", "mov", "mkv"] }],
      });
      if (selected) {
        setSelectedFile(selected as string);
        setErrorMsg(null);
      }
    } catch (err) {
      console.error(err);
    }
  };

  // AVVIO PROCESSO (WHISPER BACKEND)
  const handleStartIA = async () => {
    if (!selectedFile) return;
    setAppStep("processing");
    setErrorMsg(null);

    try {
      const response = await fetch("http://127.0.0.1:8000/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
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
      setSegments(data.segments);
      setAppStep("editor");
    } catch (err) {
      setErrorMsg((err as Error).message);
      setAppStep("upload");
    }
  };

  // AVVIO ESPORTAZIONE E RENDERING FINALE
  const handleExport = async () => {
    try {
      // 1. Si apre la finestra di salvataggio prima di toccare il backend
      const exportPath = await save({
        title: "Scegli dove salvare il video finale",
        filters: [{ name: "Video", extensions: ["mp4"] }],
        defaultPath: "video_klipp.mp4",
      });

      // Se l'utente chiude la finestra o fa "Annulla", si ferma 
      if (!exportPath) return;

      // 2. Se ha scelto un percorso, si fa partire la schermata di caricamento
      setAppStep("processing");

      const response = await fetch("http://127.0.0.1:8000/export", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          video_path: selectedFile,
          export_path: exportPath, // Si invia il percorso scelto a Python
          segments: segments,
          generate_srt: generateSrt,
          generate_xml: generateXml,
          apply_zoom: smartZoom,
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
    } catch (err) {
      alert((err as Error).message);
      setAppStep("editor");
    }
  };

  // FUNZIONI DI TIMELINE
  const toggleSegment = (id: number) => {
    setSegments(
      segments.map((seg) =>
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

  // CALCOLO STATISTICHE TEMPO RISPARMIATO
  const totalSelectedDuration = segments.reduce(
    (acc, seg) => (seg.selected ? acc + (seg.end - seg.start) : acc),
    0,
  );
  const timeSaved =
    videoDuration > 0 ? Math.max(0, videoDuration - totalSelectedDuration) : 0;
  const percentSaved =
    videoDuration > 0 ? (timeSaved / videoDuration) * 100 : 0;

  return (
    <div className="flex h-screen w-screen bg-bg-base text-text-primary font-sans antialiased overflow-hidden">
      {/* SIDEBAR SINISTRA */}
      {appStep !== "editor" && (
        <aside className="w-[340px] bg-bg-elevated/80 backdrop-blur-xl shadow-2xl p-8 flex flex-col justify-between h-full shrink-0 z-10">
          <div className="space-y-8 overflow-y-auto pr-2 pb-4">
            <div>
              <h1 className="text-4xl font-black tracking-tighter text-transparent bg-clip-text bg-gradient-to-br from-text-primary to-text-tertiary">
                Klipp.
              </h1>
            </div>

            {/* BOX STATISTICHE, efficienza edit live */}
            {appStep as "editor" && videoDuration > 0 && (
              <div className="p-4 bg-bg-glass/60 rounded-xl border border-border-glass animate-in fade-in duration-300">
                <h4 className="text-[10px] font-bold tracking-widest text-accent uppercase mb-2">
                  Efficienza Taglio
                </h4>
                <div className="space-y-1">
                  <div className="text-2xl font-black text-text-primary">
                    {timeSaved.toFixed(1)}s{" "}
                    <span className="text-xs font-normal text-text-secondary">
                      tagliati
                    </span>
                  </div>
                  <p className="text-xs text-text-secondary font-medium">
                    Hai rimosso il{" "}
                    <span className="text-accent font-bold">
                      {percentSaved.toFixed(0)}%
                    </span>{" "}
                    del video originale.
                  </p>
                </div>
              </div>
            )}

            <div className="space-y-4">
              <h2 className="text-[10px] font-bold tracking-widest text-text-tertiary uppercase">
                Flusso di Lavoro
              </h2>
              <label className="flex items-center justify-between group cursor-pointer">
                <span className="text-sm font-medium text-text-primary group-hover:text-accent transition-colors">
                  Rimuovi parole riempitive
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
                  onChange={(e) => setRemoveFillers(e.target.checked)}
                />
              </label>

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
                  onChange={(e) => setSmartZoom(e.target.checked)}
                />
              </label>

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

              <label className="flex items-center justify-between group cursor-pointer">
                <span className="text-sm font-medium text-text-primary group-hover:text-accent transition-colors">
                  Progetto Premiere Pro (XML)
                </span>
                <div
                  className={`w-10 h-5 rounded-full transition-colors relative ${generateXml ? "bg-accent" : "bg-bg-glass"}`}
                >
                  <div
                    className={`absolute top-1 left-1 w-3 h-3 bg-bg-base rounded-full transition-transform ${generateXml ? "translate-x-5" : ""}`}
                  />
                </div>
                <input
                  type="checkbox"
                  className="hidden"
                  checked={generateXml}
                  onChange={(e) => setGenerateXml(e.target.checked)}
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
                        setPauseSlider(parseFloat(e.target.value))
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
                      onChange={(e) => setPrePad(parseFloat(e.target.value))}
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
                      onChange={(e) => setPostPad(parseFloat(e.target.value))}
                      className="w-full h-1 bg-bg-glass accent-accent rounded-lg appearance-none cursor-pointer"
                    />
                  </div>
                </div>
              )}
            </div>
          </div>
        </aside>
      )}

      {/* AREA PRINCIPALE */}
      <main className="flex-1 p-10 flex flex-col justify-center h-full relative">
        <div className="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 w-[600px] h-[600px] bg-accent/5 rounded-full blur-[120px] -z-10 pointer-events-none" />

        <div
          className={`w-full mx-auto flex flex-col items-center transition-all duration-500 ${
            appStep === "editor" ? "max-w-6xl" : "max-w-4xl"
          }`}
        >
          {/* FASE 1: UPLOAD */}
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
                  {selectedFile
                    ? selectedFile.split("/").pop()
                    : "Importa la tua clip video"}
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
                  disabled={!selectedFile}
                  className={`relative w-full h-14 text-bg-base text-lg font-bold rounded-xl overflow-hidden transition-all duration-300 ${
                    selectedFile
                      ? "bg-accent cursor-pointer hover:shadow-[0_0_40px_rgba(220,195,170,0.3)]"
                      : "bg-text-tertiary cursor-not-allowed opacity-50"
                  }`}
                >
                  Avvia
                </button>
              </div>
            </>
          )}

          {/* FASE 2: ELABORAZIONE */}
          {appStep === "processing" && (
            <div className="flex flex-col items-center animate-in fade-in zoom-in duration-500 w-full max-w-md mx-auto">
              <div className="w-16 h-16 border-4 border-border-glass border-t-accent rounded-full animate-spin mb-6" />
              <h2 className="text-2xl font-bold text-text-primary">
                Elaborazione in corso...
              </h2>
              <p className="text-text-secondary mt-2 text-center">
                Sto lavorando al tuo video.
              </p>
              {renderProgress > 0 && (
                <div className="w-full mt-10 space-y-2 animate-in fade-in slide-in-from-bottom-2">
                  <div className="flex justify-between text-xs font-bold text-text-secondary uppercase tracking-widest">
                    <span>Rendering Finale</span>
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
            </div>
          )}

          {/* FASE 3: EDITOR CON PANNELLO A SCOMPARSA ANIMATED */}
          {appStep === "editor" && (
            <div className="w-full h-[75vh] flex bg-bg-elevated border border-border-glass rounded-3xl overflow-hidden animate-in fade-in slide-in-from-bottom-8 duration-500 shadow-2xl relative">
              {/* COLONNA SINISTRA: MONITOR VIDEO */}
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
                {/* Pulsante freccia fluttuante sul bordo del video */}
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

              {/* COLONNA DESTRA: LISTA TRASCRIZIONE SINCRO */}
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
                    // Controllo Highlight attivo al millisecondo corrispondente
                    const isActive =
                      currentTime >= seg.start && currentTime <= seg.end;
                    return (
                      <div
                        key={seg.id}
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
                    onClick={() => setAppStep("upload")}
                    className="px-5 py-3 rounded-xl border border-border-glass text-text-secondary hover:text-text-primary hover:bg-bg-glass transition-colors cursor-pointer text-sm font-bold"
                  >
                    Annulla
                  </button>
                  <button
                    onClick={handleExport}
                    className="flex-1 py-3 bg-accent text-bg-base font-bold rounded-xl hover:shadow-[0_0_20px_rgba(220,195,170,0.4)] transition-all cursor-pointer text-sm"
                  >
                    Avvia Rendering Finale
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
