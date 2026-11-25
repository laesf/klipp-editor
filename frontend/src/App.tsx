import { useState, useEffect, useRef, type ReactNode } from "react";
import { open, save } from "@tauri-apps/plugin-dialog";
import { convertFileSrc, invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { getCurrentWebview } from "@tauri-apps/api/webview";
import { getCurrentWindow } from "@tauri-apps/api/window";
import BatchQueue, { type BatchSettings, type BatchSummary } from "./BatchQueue";
import Inspector, { type EditingStyle, type ExportFormat } from "./Inspector";
import { Icon, PauseIcon, PlayIcon } from "./icons";
import { advance, isExportPhase, stepStates, type JobMode } from "./steps";
import { loadSettings, storeSettings } from "./settings";
import { describe, errorText, I18n, initialLocale, LocalizedError, MESSAGES, storeLocale, type Locale, type Messages, type Params, type Text } from "./i18n";
import logo from "./logo.png";

interface BackendConnection {
  port: number;
  token: string;
}

interface Coded {
  code: string;
  params: Params;
}

interface MediaCheck {
  premiere_problem: Coded | null;
  warnings: Coded[];
}

interface Segment {
  id: number;
  start: number;
  end: number;
  text: string;
  selected: boolean;
}

interface Job {
  mode: JobMode;
  status: Coded;
  // None while the engine reports no fraction, as when it loads the model.
  progress: number | null;
  furthest: number;
  downloaded: boolean;
}

interface Result {
  files: Record<string, string | null>;
  original: number;
  kept: number;
}

const EXPORT_EXTENSIONS: Record<ExportFormat, string> = { premiere: "xml", mp4: "mp4" };

const VIDEO_EXTENSIONS = ["mp4", "mov", "mkv"];

const OUTPUT_KINDS = ["video", "premiere_xml", "srt"] as const;

const IS_MAC = navigator.userAgent.includes("Mac");
const SHORTCUT = IS_MAC ? { open: "⌘O", export: "⌘E" } : { open: "Ctrl+O", export: "Ctrl+E" };

const samePath = (first: string, second: string) =>
  first.replace(/\\/g, "/").toLocaleLowerCase() === second.replace(/\\/g, "/").toLocaleLowerCase();

const fileName = (path: string) => path.split(/[\\/]/).pop() ?? path;
const extension = (path: string) => fileName(path).split(".").pop()?.toLowerCase() ?? "";

// WebKit paints no frame for a video that only loaded its metadata; a start
// time in the URL makes it decode one.
const previewSrc = (path: string) => `${convertFileSrc(path)}#t=0.1`;

const clock = (value: number) => {
  const total = Math.max(0, Math.floor(value));
  const minutes = Math.floor(total / 60);
  const seconds = String(total % 60).padStart(2, "0");
  return minutes >= 60 ? `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}:${seconds}` : `${minutes}:${seconds}`;
};

// A cold start can take a while on Windows while antivirus software scans
// the bundled Python runtime.
const BACKEND_START_TIMEOUT_MS = 60_000;

const EDITING_STYLES: Record<Exclude<EditingStyle, "custom">, {
  maxPause: number;
  prePad: number;
  postPad: number;
  removeFillers: boolean;
  smartZoom: boolean;
}> = {
  natural: {
    maxPause: 0.9,
    prePad: 0.18,
    postPad: 0.38,
    removeFillers: false,
    smartZoom: false,
  },
  dynamic: {
    maxPause: 0.45,
    prePad: 0.1,
    postPad: 0.2,
    removeFillers: true,
    smartZoom: true,
  },
};

function Alert({ kind = "errore", title, children, action }: { kind?: "errore" | "avviso"; title?: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className={`k-alert k-alert-${kind} k-entra`} role={kind === "errore" ? "alert" : undefined}>
      <Icon name={kind === "errore" ? "alert" : "warning"} />
      <div className="min-w-0 flex-1">
        {title && <div className="k-alert-t">{title}</div>}
        {children && <div className={title ? "k-alert-m" : ""}>{children}</div>}
      </div>
      {action}
    </div>
  );
}

function Spinner({ size = 16 }: { size?: number }) {
  return <Icon name="spinner" size={size} stroke={2.2} className="k-spin" />;
}

export default function App() {
  const [locale, setLocale] = useState<Locale>(initialLocale);
  const t = MESSAGES[locale];
  const [saved] = useState(loadSettings);
  const [editingStyle, setEditingStyle] = useState<EditingStyle>(saved.editingStyle);
  const [removeFillers, setRemoveFillers] = useState(saved.removeFillers);
  const [smartZoom, setSmartZoom] = useState(saved.smartZoom);
  const [generateSrt, setGenerateSrt] = useState(saved.generateSrt);
  const [exportFormat, setExportFormat] = useState<ExportFormat>(saved.exportFormat);
  const [mediaCheck, setMediaCheck] = useState<MediaCheck | null>(null);
  const [inspecting, setInspecting] = useState(false);
  const [reviewCuts, setReviewCuts] = useState(saved.reviewCuts);

  const [pauseSlider, setPauseSlider] = useState(saved.pause);
  const [prePad, setPrePad] = useState(saved.prePad);
  const [postPad, setPostPad] = useState(saved.postPad);

  const [language, setLanguage] = useState(saved.speechLanguage);
  const [modelSize, setModelSize] = useState(saved.modelSize);
  useEffect(() => {
    storeSettings({
      editingStyle, removeFillers, smartZoom, generateSrt, exportFormat, reviewCuts,
      pause: pauseSlider, prePad, postPad, speechLanguage: language, modelSize,
    });
  }, [editingStyle, removeFillers, smartZoom, generateSrt, exportFormat, reviewCuts, pauseSlider, prePad, postPad, language, modelSize]);

  const [selectedFile, setSelectedFile] = useState<string | null>(null);
  const [batchFiles, setBatchFiles] = useState<string[]>([]);
  const [batch, setBatch] = useState<{ folder: string; settings: BatchSettings; chips: (t: Messages) => string[] } | null>(null);
  const [batchSummary, setBatchSummary] = useState<BatchSummary | null>(null);
  const [appStep, setAppStep] = useState<"upload" | "processing" | "editor" | "batch" | "done">(
    "upload",
  );
  const [segments, setSegments] = useState<Segment[]>([]);
  const [errorMsg, setErrorMsg] = useState<Text | null>(null);
  const [result, setResult] = useState<Result | null>(null);

  const [currentTime, setCurrentTime] = useState<number>(0);
  const [videoDuration, setVideoDuration] = useState<number>(0);
  const [videoSize, setVideoSize] = useState<{ width: number; height: number } | null>(null);
  const [playing, setPlaying] = useState(false);
  const [volume, setVolume] = useState(1);
  const [muted, setMuted] = useState(false);
  // Element fullscreen needs a private WebKit API on macOS, so the window goes
  // fullscreen and the player fills it.
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [backendConnection, setBackendConnection] = useState<BackendConnection | null>(null);
  const [backendError, setBackendError] = useState<Text | null>(null);
  // Whether this session's engine ever answered: a failure after that is a
  // crash, before it a start that did not happen.
  const [engineAnswered, setEngineAnswered] = useState(false);
  const [isInspectorVisible, setIsInspectorVisible] = useState(true);
  const [isTranscriptVisible, setIsTranscriptVisible] = useState(true);
  const [isDragOver, setIsDragOver] = useState(false);
  const [isCancelling, setIsCancelling] = useState(false);
  const [engineRun, setEngineRun] = useState(0);
  const cancelRequested = useRef(false);

  const videoRef = useRef<HTMLVideoElement>(null);

  const activeSegmentRef = useRef<HTMLDivElement>(null);

  const activeSegment = segments.find(
    (seg) => currentTime >= seg.start && currentTime <= seg.end
  );
  const activeSegmentId = activeSegment ? activeSegment.id : null;

  // The window, the menu bar and the next launch follow the interface language.
  useEffect(() => {
    document.documentElement.lang = locale;
    document.title = t.documentTitle;
    void invoke("set_menu_language", { language: locale }).catch(() => {});
  }, [locale]);

  const chooseLocale = (next: Locale) => {
    storeLocale(next);
    setLocale(next);
  };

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
      setBackendError(() => describe(event.payload, (t) => t.errors.engineDidNotStart));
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
              setEngineAnswered(true);
              return;
            }
            lastError = new Error(`HTTP ${response.status}`);
          } catch (error) {
            lastError = error;
          }
          await new Promise((resolve) => setTimeout(resolve, 250));
        }
        if (!stopped) {
          console.error("engine start failed", lastError);
          setBackendError(() => (t: Messages) => t.errors.engineDidNotStart);
        }
      } catch (error) {
        if (!stopped) {
          setBackendError(() => describe(String(error), (t) => t.errors.engineDidNotStart));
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
      setEngineRun((run) => run + 1);
    } catch (error) {
      setBackendError(() => describe(String(error), (t) => t.errors.engineDidNotStart));
    }
  };

  useEffect(() => {
    if (appStep !== "processing" || !backendConnection) return;
    const base = `http://127.0.0.1:${backendConnection.port}`;
    const interval = setInterval(async () => {
      try {
        const res = await fetch(`${base}/progress`, {
          headers: { Authorization: `Bearer ${backendConnection.token}` },
        });
        // This screen runs one job at a time.
        const [data] = Object.values((await res.json()).jobs ?? {}) as { progress: number | null; status: string; params: Params }[];
        if (res.ok && data) {
          setJob((current) => current && {
            ...current,
            status: data.status ? { code: data.status, params: data.params ?? {} } : current.status,
            progress: data.progress,
            furthest: advance(current.furthest, data.status),
            downloaded: current.downloaded || data.status === "downloading",
          });
        }
      } catch (e) {}
    }, 500);
    return () => clearInterval(interval);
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
        else setErrorMsg(() => describe(data.detail, (t) => t.errors.cannotRead));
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

  const resetVideo = () => {
    setSelectedFile(null);
    setSegments([]);
    setVideoDuration(0);
    setVideoSize(null);
    setCurrentTime(0);
    setPlaying(false);
    setResult(null);
  };

  const openPaths = async (paths: string[]) => {
    try {
      if (paths.length > 1) {
        resetVideo();
        setBatchFiles(paths);
        setErrorMsg(null);
        return;
      }
      const selectedPath = paths[0];
      if (selectedPath) {
        await invoke("allow_media_file", { path: selectedPath });
        setBatchFiles([]);
        resetVideo();
        setSelectedFile(selectedPath);
        setErrorMsg(null);
      }
    } catch (err) {
      console.error(err);
      setErrorMsg(() => describe(typeof err === "string" ? err : (err as Error).message, (t) => t.errors.cannotOpen));
    }
  };

  const handleSelectFile = async () => {
    try {
      const selected = await open({
        multiple: true,
        title: t.dialogs.openVideos,
        filters: [{ name: t.dialogs.videoFilter, extensions: VIDEO_EXTENSIONS }],
      });
      await openPaths(selected ?? []);
    } catch (err) {
      setErrorMsg(() => describe((err as Error).message, (t) => t.errors.cannotOpenDialog));
    }
  };

  // The host delivers dropped files as paths; the webview never sees them.
  const acceptsDrop = appStep === "upload" && Boolean(backendConnection);
  const dropRef = useRef({ acceptsDrop, openPaths });
  dropRef.current = { acceptsDrop, openPaths };
  useEffect(() => {
    const unlisten = getCurrentWebview().onDragDropEvent(({ payload }) => {
      if (!dropRef.current.acceptsDrop || payload.type === "leave") return setIsDragOver(false);
      if (payload.type !== "drop") return setIsDragOver(true);
      setIsDragOver(false);
      const videos = payload.paths.filter((path) => VIDEO_EXTENSIONS.includes(extension(path)));
      if (videos.length > 0) void dropRef.current.openPaths(videos);
      else setErrorMsg(() => (t: Messages) => t.errors.dropVideos);
    });
    return () => { void unlisten.then((stop) => stop()); };
  }, []);

  useEffect(() => {
    if (!videoRef.current) return;
    videoRef.current.volume = volume;
    videoRef.current.muted = muted;
  }, [volume, muted, appStep]);

  const setFullscreen = async (on: boolean) => {
    try {
      await getCurrentWindow().setFullscreen(on);
      setIsFullscreen(on);
    } catch (err) {
      console.error(err);
    }
  };

  // The window can also leave fullscreen from the system controls.
  useEffect(() => {
    const appWindow = getCurrentWindow();
    const unlisten = appWindow.onResized(() => void appWindow.isFullscreen().then(setIsFullscreen).catch(() => {}));
    return () => { void unlisten.then((stop) => stop()); };
  }, []);

  useEffect(() => {
    if (appStep !== "editor" && isFullscreen) void setFullscreen(false);
  }, [appStep]);

  const startJob = (mode: JobMode, status: Coded) => {
    cancelRequested.current = false;
    setIsCancelling(false);
    setJob({ mode, status, progress: 0, furthest: -1, downloaded: false });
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
    const extension = EXPORT_EXTENSIONS[exportFormat];
    const premiere = exportFormat === "premiere";
    const sourceName = fileName(source).replace(/\.[^.]+$/, "") || "video";
    const exportPath = await save({
      title: premiere ? t.dialogs.saveSequence : t.dialogs.saveVideo,
      filters: [{ name: premiere ? t.dialogs.sequenceFilter : t.dialogs.videoFilter, extensions: [extension] }],
      defaultPath: `${sourceName}_klipp.${extension}`,
    });
    if (exportPath && samePath(source, exportPath)) {
      throw new LocalizedError((t) => t.errors.sameAsSource);
    }
    return exportPath;
  };

  // The MP4 is the only output Klipp renders, so only it can carry the zoom.
  const exportOptions = () => ({
    generate_srt: generateSrt,
    generate_xml: false,
    apply_zoom: exportFormat === "mp4" && smartZoom,
  });

  // Worded when shown, so the batch chips follow a change of language.
  const settingsChips = (format: ExportFormat, style: EditingStyle, model: string, speech: string) => (t: Messages) => [
    format === "premiere" ? t.inspector.premiere : t.inspector.mp4,
    t.inspector.styleChip(t.inspector.styles[style]),
    t.inspector.modelChip(model),
    speech === "Auto-detect" ? t.inspector.autoLanguage : t.inspector.speechLanguages[speech],
  ];

  // Several videos go straight to a folder: reviewing each one would make a
  // batch as slow as doing them one by one.
  const handleStartBatch = async () => {
    try {
      const folder = await open({ directory: true, title: t.dialogs.chooseFolder });
      if (typeof folder !== "string") return;
      setBatch({
        folder,
        settings: {
          analyze: { language, model_size: modelSize, remove_fillers: removeFillers, max_pause: pauseSlider, pre_pad: prePad, post_pad: postPad },
          export: exportOptions(),
          extension: EXPORT_EXTENSIONS[exportFormat],
        },
        chips: settingsChips(exportFormat, editingStyle, modelSize, language),
      });
      setErrorMsg(null);
      setAppStep("batch");
    } catch (err) {
      setErrorMsg(() => describe((err as Error).message, (t) => t.errors.cannotOpenDialog));
    }
  };

  const closeBatch = () => {
    setBatch(null);
    setBatchSummary(null);
    setBatchFiles([]);
    setAppStep("upload");
  };

  const exportSegments = async (exportPath: string, chosen: Segment[]) => {
    const response = await fetch(`http://127.0.0.1:${backendConnection!.port}/export`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${backendConnection!.token}`,
      },
      body: JSON.stringify({
        video_path: selectedFile,
        export_path: exportPath,
        segments: chosen,
        ...exportOptions(),
      }),
    });
    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      throw new LocalizedError(describe(errorData.detail, (t) => t.errors.engineFailed));
    }
    const data = await response.json();
    const kept = chosen.reduce((total, seg) => (seg.selected ? total + seg.end - seg.start : total), 0);
    setResult({ files: data.files, original: videoDuration, kept });
    setAppStep("done");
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
        setErrorMsg(() => err instanceof LocalizedError ? err.text : describe((err as Error).message, (t) => t.errors.cannotOpenSaveDialog));
        return;
      }
    }
    startJob(reviewCuts ? "analyze" : "full", { code: "preparing", params: {} });
    setErrorMsg(null);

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
        const errorData = await response.json().catch(() => ({}));
        throw new LocalizedError(describe(errorData.detail, (t) => t.errors.engineFailed));
      }

      const data = await response.json();
      analyzedSegments = data.segments as Segment[];
      setSegments(analyzedSegments);
      if (reviewCuts) {
        setAppStep("editor");
        return;
      }

      if (!exportPath) throw new LocalizedError((t) => t.errors.noExportPath);
      if (cancelRequested.current) throw new LocalizedError((t) => t.codes.cancelled({}));
      await exportSegments(exportPath, analyzedSegments);
    } catch (err) {
      if (!cancelRequested.current) setErrorMsg(() => errorText(err));
      setAppStep(analyzedSegments ? "editor" : "upload");
    }
  };

  const handleExport = async () => {
    if (!backendConnection || !selectedFile) return;
    try {
      const exportPath = await chooseExportPath(selectedFile);
      if (!exportPath) return;
      videoRef.current?.pause();
      setErrorMsg(null);
      startJob("export", { code: "preparing_export", params: {} });
      await exportSegments(exportPath, segments);
    } catch (err) {
      if (!cancelRequested.current) setErrorMsg(() => errorText(err));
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

  const custom = <T,>(set: (value: T) => void) => (value: T) => {
    setEditingStyle("custom");
    set(value);
  };

  const cancelEditing = () => {
    setAppStep("upload");
    resetVideo();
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

  const togglePlay = () => {
    const video = videoRef.current;
    if (!video) return;
    if (video.paused) void video.play();
    else video.pause();
  };

  const seek = (time: number) => {
    if (videoRef.current) videoRef.current.currentTime = Math.min(Math.max(time, 0), videoDuration || time);
  };

  const revealResult = async () => {
    const path = result && (result.files.video ?? result.files.premiere_xml ?? result.files.srt);
    if (!path) return;
    try {
      await invoke("reveal_file", { path });
    } catch (err) {
      setErrorMsg(() => describe(String(err), (t) => t.errors.cannotOpen));
    }
  };

  const showLog = async () => {
    try {
      await invoke("reveal_log");
    } catch (err) {
      setErrorMsg(() => describe(String(err), (t) => t.errors.cannotOpen));
    }
  };

  const totalSelectedDuration = segments.reduce(
    (acc, seg) => (seg.selected ? acc + (seg.end - seg.start) : acc),
    0,
  );
  const selectedCount = segments.filter((segment) => segment.selected).length;
  const hasSelectedSegments = selectedCount > 0;
  const timelineDuration = videoDuration || segments[segments.length - 1]?.end || 1;
  const timeSaved =
    videoDuration > 0 ? Math.max(0, videoDuration - totalSelectedDuration) : 0;
  const percentSaved =
    videoDuration > 0 ? (timeSaved / videoDuration) * 100 : 0;
  const canExport = hasSelectedSegments && !premiereProblem && Boolean(backendConnection);

  // Shortcuts for the main action of each screen; Space and the arrows leave
  // focused controls alone so they keep their own keyboard behaviour.
  const keys = { appStep, canOpen: Boolean(backendConnection), canStart, canExport, isCancelling, isFullscreen, handleSelectFile, handleStartIA, handleExport, cancelJob, togglePlay, seek, currentTime, setFullscreen, setMuted };
  const keysRef = useRef(keys);
  keysRef.current = keys;
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const k = keysRef.current;
      const mod = IS_MAC ? event.metaKey : event.ctrlKey;
      const inControl = event.target instanceof HTMLElement && event.target.closest("button, input, select, textarea") !== null;
      let handled = true;
      if (mod && event.key.toLowerCase() === "o" && k.appStep === "upload" && k.canOpen) void k.handleSelectFile();
      else if (mod && event.key === "Enter" && k.appStep === "upload" && k.canStart) void k.handleStartIA();
      else if (mod && event.key.toLowerCase() === "e" && k.appStep === "editor" && k.canExport) void k.handleExport();
      else if (event.key === "Escape" && k.appStep === "processing" && !k.isCancelling) void k.cancelJob();
      else if (event.key === "Escape" && k.appStep === "editor" && k.isFullscreen) void k.setFullscreen(false);
      else if (event.key.toLowerCase() === "f" && !mod && k.appStep === "editor" && !inControl) void k.setFullscreen(!k.isFullscreen);
      else if (event.key.toLowerCase() === "m" && !mod && k.appStep === "editor" && !inControl) k.setMuted((on) => !on);
      else if (event.key === " " && k.appStep === "editor" && !inControl) k.togglePlay();
      else if (event.key === "ArrowLeft" && k.appStep === "editor" && !inControl) k.seek(k.currentTime - 5);
      else if (event.key === "ArrowRight" && k.appStep === "editor" && !inControl) k.seek(k.currentTime + 5);
      else handled = false;
      if (handled) event.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const engineFailed = Boolean(backendError) && !backendConnection;
  const engineNeverStarted = engineFailed && !engineAnswered;
  const showStartFailure = engineNeverStarted && appStep === "upload";
  const engineStopped = engineFailed && !showStartFailure;
  const restartButton = (
    <button type="button" className="k-btn k-btn-secondario" onClick={restartEngine}>{t.engine.restart}</button>
  );
  const showLogButton = (
    <button type="button" className="k-btn k-btn-secondario" onClick={showLog}>{t.engine.showLog}</button>
  );
  const stoppedAlert = (consequence: string) => engineStopped && (
    <Alert title={backendError?.(t)} action={<div className="flex flex-none gap-2">{showLogButton}{restartButton}</div>}>{consequence}</Alert>
  );

  const multi = batchFiles.length > 1;
  const exportPhase = job && (job.mode === "export" || isExportPhase(job.furthest));
  const jobPercent = job && job.progress !== null ? Math.round(job.progress * 100) : null;
  let pill = { kind: "pronto", label: t.header.engineReady, pulse: false };
  if (engineFailed) pill = { kind: "ko", label: engineNeverStarted ? t.header.engineNotStarted : t.header.engineStopped, pulse: false };
  else if (!backendConnection) pill = { kind: "avvio", label: t.header.engineStarting, pulse: true };
  else if (appStep === "processing" && job) {
    // The engine reports the download's own fraction, not the analysis'.
    const phase = job.status.code === "downloading" ? t.steps.download : exportPhase ? t.header.export : t.header.analysis;
    pill = { kind: "lavoro", label: jobPercent === null ? `${phase}…` : `${phase} · ${jobPercent}%`, pulse: true };
  } else if (appStep === "batch" && batchSummary?.active) {
    pill = { kind: "lavoro", label: t.header.queue(batchSummary.finished, batchSummary.total), pulse: true };
  }

  const documentName = multi ? t.header.videos(batchFiles.length) : selectedFile ? fileName(selectedFile) : null;
  const showInspector = (appStep === "upload" && !showStartFailure) || appStep === "processing";
  const startLabel = !backendConnection
    ? t.start.startingEngine
    : multi
      ? t.start.processVideos(batchFiles.length)
      : inspecting
        ? t.start.checking
        : reviewCuts
          ? t.start.analyze
          : exportFormat === "premiere" ? t.start.createSequence : t.start.createVideo;
  const output = exportFormat === "mp4" ? t.start.outputMp4 : t.start.outputXml;
  const summary = `${reviewCuts && !multi ? t.start.reviewFirst : ""}${output}${generateSrt ? t.start.withSrt : ""}`
    + t.start.settings(t.inspector.styles[editingStyle], modelSize)
    + (multi ? t.start.saveFolder : t.start.saveFile);
  const exportLabel = exportFormat === "premiere" ? t.header.exportPremiere : t.header.exportVideo;
  const premiereText = premiereProblem && describe(premiereProblem, (t) => t.errors.engineFailed)(t);
  const exportTitle = !hasSelectedSegments
    ? t.header.selectOneSentence
    : premiereText || (!backendConnection ? t.header.engineInactive : undefined);

  const premiereAlert = premiereText && (
    <Alert action={<button type="button" className="k-btn k-btn-secondario" onClick={() => setExportFormat("mp4")}>{t.start.switchToMp4}</button>}>
      {premiereText}
    </Alert>
  );
  const errorAlert = errorMsg && !engineStopped && <Alert>{errorMsg(t)}</Alert>;

  const playerControls = (
    <div className="flex items-center gap-3">
      <button type="button" className="k-btn k-btn-secondario k-btn-icona" aria-label={playing ? t.editor.pause : t.editor.play} onClick={togglePlay}>
        {playing ? <PauseIcon /> : <PlayIcon />}
      </button>
      <span className="t-numeri">{clock(currentTime)} <span className="text-(--testo-3)">/ {clock(timelineDuration)}</span></span>
      <span className="k-kbd k-kbd-neutro">{t.editor.space}</span>
      <div className="flex items-center gap-1.5">
        <button type="button" className="k-tb" aria-label={muted ? t.editor.unmute : t.editor.mute} aria-pressed={muted} onClick={() => setMuted(!muted)}>
          <Icon name={muted || volume === 0 ? "muto" : "volume"} />
        </button>
        <input type="range" className="k-range w-20" min={0} max={1} step={0.05} value={muted ? 0 : volume} aria-label={t.editor.volume}
          onChange={(event) => { setVolume(parseFloat(event.target.value)); setMuted(false); }} />
      </div>
      <div className="flex-1" />
      <span className="t-didascalia k-num">{t.editor.included(selectedCount, segments.length)}</span>
      {videoDuration > 0 && (
        <span className="k-chip bg-(--accento-tenue) text-(--accento-testo)">
          <Icon name="taglio" size={12} stroke={2} />
          <span>−{t.number(percentSaved, 0)}% · {t.number(timeSaved, 1)} s</span>
        </span>
      )}
      <button type="button" className="k-tb" aria-label={isFullscreen ? t.editor.exitFullscreen : t.editor.fullscreen} onClick={() => setFullscreen(!isFullscreen)}>
        <Icon name={isFullscreen ? "esciSchermo" : "schermoIntero"} />
      </button>
    </div>
  );

  const thumbnail = (className: string) => selectedFile && (
    <video src={previewSrc(selectedFile)} preload="metadata" muted className={className} />
  );

  return (
    <I18n.Provider value={{ locale, t, setLocale: chooseLocale }}>
    <div className="flex h-screen w-screen flex-col overflow-hidden bg-(--finestra)">
      {/* Toolbar, unified with the title bar on macOS */}
      <header data-tauri-drag-region
        className={`grid h-[52px] flex-none grid-cols-[1fr_auto_1fr] items-center border-b border-(--bordo-sottile) bg-(--strumenti) pr-3 ${IS_MAC ? "pl-[86px]" : "pl-[18px]"}`}>
        <div data-tauri-drag-region className="flex min-w-0 items-center gap-2">
          <img src={logo} alt="" className="h-[22px] w-[22px]" />
          <span data-tauri-drag-region className="t-intestazione">Klipp</span>
          {documentName && (
            <>
              <span data-tauri-drag-region className="text-(--testo-3)">/</span>
              <span data-tauri-drag-region className="truncate text-(--testo-2)">{documentName}</span>
            </>
          )}
        </div>
        <div data-tauri-drag-region className={`k-pill k-pill-${pill.kind}`} role="status" aria-live="polite">
          <i className={pill.pulse ? "k-pulse" : ""} />
          <span>{pill.label}</span>
        </div>
        <div data-tauri-drag-region className="flex items-center justify-end gap-2">
          {appStep === "editor" && (
            <>
              <button type="button" className={`k-tb ${isTranscriptVisible ? "is-on" : ""}`} aria-pressed={isTranscriptVisible}
                aria-label={t.header.toggleTranscript} onClick={() => setIsTranscriptVisible(!isTranscriptVisible)}>
                <Icon name="pannello" />
              </button>
              <button type="button" className="k-btn k-btn-fantasma" onClick={cancelEditing}>{t.header.cancel}</button>
              <button type="button" className="k-btn k-btn-primario" disabled={!canExport} title={exportTitle} onClick={handleExport}>
                {exportLabel}<span className="k-kbd">{SHORTCUT.export}</span>
              </button>
            </>
          )}
          {showInspector && (
            <button type="button" className={`k-tb ${isInspectorVisible ? "is-on" : ""}`} aria-pressed={isInspectorVisible}
              aria-label={t.header.toggleSettings} onClick={() => setIsInspectorVisible(!isInspectorVisible)}>
              <Icon name="impostazioni" />
            </button>
          )}
        </div>
      </header>

      <div className="flex min-h-0 flex-1">
        <main className="relative flex min-w-0 flex-1 flex-col">
          {/* Engine that never answered */}
          {showStartFailure && (
            <div className="k-entra flex flex-1 items-center justify-center p-10">
              <div className="flex w-full max-w-[440px] flex-col items-center gap-3 text-center">
                <span className="flex h-14 w-14 items-center justify-center rounded-full bg-(--errore-tenue) text-(--errore)">
                  <Icon name="motore" size={24} />
                </span>
                <h1 className="t-titolo-1 m-0 mt-1">{t.engine.startFailedTitle}</h1>
                <p className="m-0 text-(--testo-2)">{t.engine.startFailedText}</p>
                <button type="button" className="k-btn k-btn-primario mt-2" onClick={restartEngine}>
                  <Icon name="riavvia" size={14} />{t.engine.restart}
                </button>
                <p className="t-nota m-0 mt-2">{t.engine.logNote}</p>
                {showLogButton}
              </div>
            </div>
          )}

          {/* No video yet */}
          {appStep === "upload" && !showStartFailure && !selectedFile && !multi && (
            <div className="k-entra flex flex-1 flex-col items-center justify-center gap-4 px-14 py-10">
              <div className="flex w-full max-w-[620px] flex-col gap-4">
                {stoppedAlert(t.engine.stoppedOnStart)}
                {errorAlert}
                <button type="button" className={`k-drop ${isDragOver ? "is-over" : ""}`} disabled={!backendConnection} onClick={handleSelectFile}>
                  <span className="k-drop-cerchio">
                    {!backendConnection && !engineFailed ? <Spinner size={26} /> : <Icon name="importa" size={26} />}
                  </span>
                  <span className="t-titolo-1 mt-1">{!backendConnection && !engineFailed ? t.start.starting : t.start.drop}</span>
                  <span className="text-(--testo-2)">
                    {!backendConnection && !engineFailed ? t.start.firstStart : t.start.formats}
                  </span>
                  <span className="k-btn k-btn-secondario mt-2">{t.start.choose}<span className="k-kbd">{SHORTCUT.open}</span></span>
                </button>
                <div className="t-didascalia flex items-center justify-center gap-1.5">
                  <Icon name="locale" size={14} />
                  <span>{t.start.privacy}</span>
                </div>
              </div>
            </div>
          )}

          {/* One or more videos chosen */}
          {appStep === "upload" && !showStartFailure && (selectedFile || multi) && (
            <div className={`k-entra flex flex-1 justify-center overflow-auto px-12 py-6 ${isDragOver ? "bg-(--accento-tenue)" : ""}`}>
              <div className="my-auto flex w-full max-w-[560px] flex-col gap-3">
                {selectedFile ? (
                  <>
                    <div className="relative aspect-video overflow-hidden rounded-[10px] border border-(--bordo-sottile) bg-(--player) shadow-(--ombra-scheda)">
                      <video
                        key={selectedFile}
                        src={previewSrc(selectedFile)}
                        preload="metadata"
                        muted
                        onLoadedMetadata={(e) => {
                          setVideoDuration(e.currentTarget.duration);
                          setVideoSize({ width: e.currentTarget.videoWidth, height: e.currentTarget.videoHeight });
                        }}
                        className="h-full w-full object-contain"
                      />
                      {videoDuration > 0 && (
                        <span className="k-num absolute right-2.5 bottom-2.5 rounded bg-black/60 px-1.5 py-0.5 text-[11px] font-semibold text-white">
                          {clock(videoDuration)}
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-2.5">
                      <div className="min-w-0 flex-1">
                        <div className="t-titolo-2 truncate">{fileName(selectedFile)}</div>
                        <div className="mt-1.5 flex flex-wrap gap-1.5">
                          {videoDuration > 0 && <span className="k-chip">{clock(videoDuration)}</span>}
                          {videoSize && videoSize.width > 0 && <span className="k-chip">{videoSize.width} × {videoSize.height}</span>}
                          <span className="k-chip">{extension(selectedFile).toUpperCase()}</span>
                        </div>
                      </div>
                      <button type="button" className="k-btn k-btn-fantasma" onClick={handleSelectFile}>{t.start.replace}</button>
                    </div>
                  </>
                ) : (
                  <>
                    <div className="flex items-end gap-2.5">
                      <div className="min-w-0 flex-1">
                        <div className="t-titolo-1">{t.start.selected(batchFiles.length)}</div>
                        <div className="t-didascalia mt-1">{t.start.batchNote}</div>
                      </div>
                      <button type="button" className="k-btn k-btn-fantasma" onClick={handleSelectFile}>{t.start.replace}</button>
                    </div>
                    <ul className="k-scheda m-0 max-h-[320px] list-none overflow-auto p-0">
                      {batchFiles.map((path, index) => (
                        <li key={path + index} className="k-riga py-2.5">
                          <Icon name="video" className="text-(--testo-2)" />
                          <span className="min-w-0 flex-1 truncate">{fileName(path)}</span>
                          <span className="k-chip">{extension(path).toUpperCase()}</span>
                        </li>
                      ))}
                    </ul>
                  </>
                )}

                {premiereAlert}
                {mediaCheck?.warnings.map((warning) => (
                  <Alert key={warning.code} kind="avviso">{describe(warning, () => warning.code)(t)}</Alert>
                ))}
                {errorAlert}
                {stoppedAlert(t.engine.stoppedWithVideo)}

                <button type="button" className="k-btn k-btn-primario k-btn-grande mt-1 w-full" disabled={!canStart} onClick={handleStartIA}>
                  {startLabel}<span className="k-kbd">{IS_MAC ? "⌘↩" : t.shortcuts.start}</span>
                </button>
                <p className="t-didascalia m-0 text-center">{summary}</p>
              </div>
            </div>
          )}

          {/* Processing */}
          {appStep === "processing" && job && (
            <div className="k-entra flex flex-1 items-center justify-center px-14 py-10">
              <div className="flex w-full max-w-[520px] flex-col gap-5">
                <div className="flex items-center gap-3.5">
                  <div className="h-[54px] w-24 flex-none overflow-hidden rounded-md bg-(--player)">
                    {thumbnail("h-full w-full object-cover")}
                  </div>
                  <div className="min-w-0">
                    <h1 className="t-titolo-1 m-0">
                      {job.mode === "analyze" ? t.processing.analyzing : job.mode === "export" ? t.processing.exporting : t.processing.editing}
                    </h1>
                    <div className="t-didascalia mt-0.5 truncate">{selectedFile && fileName(selectedFile)}</div>
                  </div>
                </div>
                <div className="flex flex-col gap-2">
                  <div className="k-bar" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={jobPercent ?? undefined}
                    aria-label={t.processing.progress}>
                    <span className={jobPercent === null ? "k-pulse" : ""} style={{ width: `${jobPercent ?? 100}%` }} />
                  </div>
                  <div className="flex justify-between gap-3">
                    <span className="text-(--testo-2)" aria-live="polite">{isCancelling ? t.processing.cancelling : describe(job.status, () => "")(t)}</span>
                    <span className="t-numeri text-(--testo-2)">{jobPercent === null ? "" : `${jobPercent}%`}</span>
                  </div>
                </div>
                <ol className="k-scheda m-0 list-none py-1.5 pl-0">
                  {stepStates(job.mode, job.furthest, job.downloaded).map((step) => (
                    <li key={step.id} className="flex items-center gap-2.5 px-3.5 py-[7px]">
                      {step.state === "done" ? (
                        <span className="k-pop flex h-[18px] w-[18px] items-center justify-center rounded-full bg-(--ok) text-(--finestra)">
                          <Icon name="spunta" size={11} stroke={3} />
                        </span>
                      ) : step.state === "running" ? (
                        <span className="flex h-[18px] w-[18px] items-center justify-center text-(--accento-testo)"><Spinner /></span>
                      ) : (
                        <span className="flex h-[18px] w-[18px] items-center justify-center">
                          <span className="block h-3.5 w-3.5 rounded-full border-[1.5px] border-(--bordo)" />
                        </span>
                      )}
                      <span className={`flex-1 ${step.state === "waiting" ? "text-(--testo-3)" : ""} ${step.state === "running" ? "font-semibold" : ""}`}>
                        {t.steps[step.id]}
                      </span>
                      <span className="t-nota">
                        {step.id === "download" ? t.processing.firstUseOnly : step.id === "export" ? (exportFormat === "mp4" ? t.processing.mp4 : t.processing.xml) : ""}
                      </span>
                    </li>
                  ))}
                </ol>
                <div className="flex justify-center">
                  <button type="button" className="k-btn k-btn-secondario" disabled={isCancelling} onClick={cancelJob}>
                    {isCancelling ? t.processing.cancelling : t.processing.cancel}<span className="k-kbd">esc</span>
                  </button>
                </div>
              </div>
            </div>
          )}

          {appStep === "batch" && batch && (
            <BatchQueue
              connection={backendConnection}
              files={batchFiles}
              folder={batch.folder}
              settings={batch.settings}
              chips={batch.chips(t)}
              engineError={engineStopped ? backendError?.(t) ?? null : null}
              restartButton={restartButton}
              onSummary={setBatchSummary}
              onClose={closeBatch}
            />
          )}

          {/* Cut review */}
          {appStep === "editor" && selectedFile && (
            <div className="k-entra flex min-h-0 flex-1 flex-col gap-3 px-5 py-4">
              {stoppedAlert(t.engine.stoppedInReview)}
              {premiereAlert}
              {errorAlert}
              <div className={isFullscreen
                ? "fixed inset-0 z-50 flex flex-col bg-black"
                : "relative flex min-h-0 flex-1 flex-col overflow-hidden rounded-[10px] border border-(--bordo-sottile) bg-(--player)"}>
                <video
                  ref={videoRef}
                  src={convertFileSrc(selectedFile)}
                  onClick={togglePlay}
                  onPlay={() => setPlaying(true)}
                  onPause={() => setPlaying(false)}
                  onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
                  onLoadedMetadata={(e) => setVideoDuration(e.currentTarget.duration)}
                  className="min-h-0 w-full flex-1 object-contain"
                />
                {isFullscreen && <div className="k-player-barra flex-none px-5 py-3">{playerControls}</div>}
                <span className="pointer-events-none absolute top-3 left-3 rounded-[5px] bg-black/55 px-2 py-[3px] text-[11px] font-semibold text-white/85">
                  {t.editor.original}
                </span>
              </div>
              {!isFullscreen && playerControls}
              {/* A click on a block includes or excludes its sentence; elsewhere it moves the playhead. */}
              <div className="k-tl" aria-label={t.editor.timeline}
                onClick={(e) => {
                  if (e.target !== e.currentTarget) return;
                  const box = e.currentTarget.getBoundingClientRect();
                  seek(((e.clientX - box.left) / box.width) * timelineDuration);
                }}>
                {segments.map((seg) => (
                  <button key={seg.id} type="button" className={`k-tl-blocco ${seg.selected ? "k-tl-on" : "k-tl-off"}`}
                    style={{ left: `${(seg.start / timelineDuration) * 100}%`, width: `${((seg.end - seg.start) / timelineDuration) * 100}%` }}
                    aria-pressed={seg.selected}
                    aria-label={t.editor.toggleBlock(seg.selected, clock(seg.start))}
                    title={seg.text}
                    onClick={() => toggleSegment(seg.id)} />
                ))}
                <span className="k-tl-testina" style={{ left: `${(currentTime / timelineDuration) * 100}%` }} />
              </div>
              <div className="t-nota flex items-center gap-4">
                <span className="inline-flex items-center gap-1.5"><span className="block h-2 w-3.5 rounded-sm bg-(--tenuto)" />{t.editor.kept}</span>
                <span className="inline-flex items-center gap-1.5"><span className="k-tl-off block h-2 w-3.5 rounded-sm" />{t.editor.cut}</span>
                <span>{t.editor.legend}</span>
              </div>
            </div>
          )}

          {/* Export done */}
          {appStep === "done" && result && (
            <div className="k-entra flex flex-1 items-center justify-center overflow-auto p-10">
              <div className="flex w-full max-w-[520px] flex-col items-center gap-3 text-center">
                <span className="k-pop flex h-16 w-16 items-center justify-center rounded-full bg-(--ok-tenue) text-(--ok)">
                  <Icon name="spunta" size={30} stroke={2.2} />
                </span>
                <h1 className="t-titolo-grande m-0 mt-1">{t.done.title}</h1>
                <p className="m-0 text-(--testo-2)">{t.done.text}</p>
                {result.original > 0 && (
                  <div className="mt-3 grid w-full grid-cols-3 gap-px overflow-hidden rounded-[10px] border border-(--bordo-sottile) bg-(--bordo-sottile)">
                    {[
                      [t.done.original, clock(result.original), ""],
                      [t.done.edited, clock(result.kept), ""],
                      [t.done.removed, `${clock(result.original - result.kept)} · −${Math.round((1 - result.kept / result.original) * 100)}%`, "text-(--accento-testo)"],
                    ].map(([label, value, tone]) => (
                      <div key={label} className="bg-(--superficie) p-3">
                        <div className="t-nota">{label}</div>
                        <div className={`t-titolo-2 k-num mt-0.5 ${tone}`}>{value}</div>
                      </div>
                    ))}
                  </div>
                )}
                <div className="k-scheda w-full text-left">
                  {OUTPUT_KINDS.filter((kind) => result.files[kind]).map((kind) => (
                    <div key={kind} className="k-riga px-3.5 py-2.5">
                      <span className="flex h-[30px] w-[30px] items-center justify-center rounded-[7px] bg-(--accento-tenue) text-(--accento-testo)">
                        <Icon name="file" />
                      </span>
                      <div className="min-w-0 flex-1">
                        <div className="t-corpo-enf truncate">{fileName(result.files[kind]!)}</div>
                        <div className="t-nota">{t.done[kind]}</div>
                      </div>
                    </div>
                  ))}
                </div>
                {errorAlert}
                <div className="mt-2 flex gap-2">
                  <button type="button" className="k-btn k-btn-secondario" onClick={cancelEditing}>{t.done.newVideo}</button>
                  <button type="button" className="k-btn k-btn-primario" onClick={revealResult}>
                    <Icon name="cartella" size={14} />{IS_MAC ? t.done.revealFinder : t.done.revealExplorer}
                  </button>
                </div>
              </div>
            </div>
          )}
        </main>

        {showInspector && isInspectorVisible && (
          <Inspector
            locked={appStep === "processing"}
            languagePicker={appStep === "upload"}
            onShowLog={showLog}
            multi={multi}
            style={editingStyle}
            styleDescription={{ natural: t.inspector.styleNatural, dynamic: t.inspector.styleDynamic, custom: t.inspector.styleCustom }[editingStyle]}
            onStyle={chooseEditingStyle}
            format={exportFormat}
            onFormat={setExportFormat}
            reviewCuts={reviewCuts}
            onReviewCuts={setReviewCuts}
            removeFillers={removeFillers}
            onRemoveFillers={custom(setRemoveFillers)}
            smartZoom={smartZoom}
            onSmartZoom={custom(setSmartZoom)}
            generateSrt={generateSrt}
            onGenerateSrt={setGenerateSrt}
            language={language}
            onLanguage={setLanguage}
            modelSize={modelSize}
            onModelSize={setModelSize}
            pause={pauseSlider}
            onPause={custom(setPauseSlider)}
            prePad={prePad}
            onPrePad={custom(setPrePad)}
            postPad={postPad}
            onPostPad={custom(setPostPad)}
          />
        )}

        {appStep === "editor" && isTranscriptVisible && (
          <aside aria-label={t.editor.transcript} className="k-entra-laterale flex min-h-0 w-[380px] flex-none flex-col border-l border-(--bordo-sottile) bg-(--laterale)">
            <div className="flex h-11 flex-none items-center justify-between border-b border-(--bordo-sottile) px-4">
              <span className="t-intestazione">{t.editor.transcript}</span>
              <span className="t-nota k-num">{t.editor.included(selectedCount, segments.length)}</span>
            </div>
            <div className="flex min-h-0 flex-1 flex-col gap-0.5 overflow-auto p-2">
              {segments.map((seg) => {
                const isActive = activeSegmentId === seg.id;
                return (
                  <div key={seg.id} ref={isActive ? activeSegmentRef : null}
                    className={`k-frase ${isActive ? "is-play" : ""} ${seg.selected ? "" : "is-off"}`}>
                    <button type="button" role="checkbox" className="k-check mt-px" aria-checked={seg.selected}
                      aria-label={t.editor.include(clock(seg.start))} onClick={() => toggleSegment(seg.id)}>
                      <Icon name="spunta" size={10} stroke={3.4} />
                    </button>
                    <span className="k-frase-tempo">{clock(seg.start)}</span>
                    <span className="k-frase-testo flex-1" onClick={() => toggleSegment(seg.id)}>{seg.text}</span>
                    <button type="button" className="k-frase-play k-tb -mt-0.5 -mr-1 h-[22px] w-[22px]"
                      aria-label={t.editor.playFrom(clock(seg.start))} onClick={() => playSegment(seg.start)}>
                      <PlayIcon size={10} />
                    </button>
                  </div>
                );
              })}
            </div>
          </aside>
        )}
      </div>
    </div>
    </I18n.Provider>
  );
}
