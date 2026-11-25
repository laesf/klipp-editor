import { createContext, useContext } from "react";

export type Locale = "it" | "en";
export type Params = Record<string, string | number>;

const STORAGE_KEY = "klipp.language";

const number = (locale: string, value: number, digits: number) =>
  value.toLocaleString(locale, { minimumFractionDigits: digits, maximumFractionDigits: digits });

const it = {
  locale: "it-IT",
  documentTitle: "Klipp — Montaggio video intelligente",
  number: (value: number, digits: number) => number("it-IT", value, digits),

  header: {
    engineReady: "Motore pronto",
    engineNotStarted: "Motore non avviato",
    engineStopped: "Motore fermo",
    engineStarting: "Avvio del motore…",
    analysis: "Analisi",
    export: "Esportazione",
    queue: (done: number, total: number) => `Coda · ${done} di ${total}`,
    videos: (count: number) => `${count} video`,
    toggleTranscript: "Mostra o nascondi la trascrizione",
    toggleSettings: "Mostra o nascondi le impostazioni",
    cancel: "Annulla",
    exportPremiere: "Esporta per Premiere",
    exportVideo: "Esporta video",
    selectOneSentence: "Seleziona almeno una frase",
    engineInactive: "Il motore video non è attivo",
  },

  engine: {
    restart: "Riavvia il motore",
    showLog: "Mostra il log",
    startFailedTitle: "Il motore video non si è avviato",
    startFailedText: "Klipp analizza i video con un motore locale, che questa volta non ha risposto. Riavvialo; se il problema persiste, riavvia Klipp o reinstallalo.",
    logNote: "I dettagli tecnici sono nel log di Klipp (backend.log).",
    stoppedOnStart: "Riavvialo per continuare: le impostazioni restano come le hai lasciate.",
    stoppedWithVideo: "Riavvialo per continuare: il video e le impostazioni restano come li hai lasciati.",
    stoppedInReview: "La revisione non è andata persa. Riavvia il motore per esportare.",
  },

  start: {
    starting: "Avvio del motore…",
    firstStart: "Il primo avvio può richiedere fino a un minuto.",
    drop: "Trascina qui i tuoi video",
    formats: "MP4, MOV o MKV · uno o più file alla volta",
    choose: "Scegli i video…",
    privacy: "Video e audio restano sul tuo computer. La connessione serve solo a scaricare il modello vocale al primo uso.",
    replace: "Sostituisci…",
    selected: (count: number) => `${count} video selezionati`,
    batchNote: "Analizzati nell’ordine della lista, tutti con le stesse impostazioni.",
    switchToMp4: "Passa al video MP4",
    startingEngine: "Avvio del motore…",
    processVideos: (count: number) => `Elabora ${count} video`,
    checking: "Controllo del video…",
    analyze: "Analizza il video",
    createSequence: "Crea la sequenza per Premiere",
    createVideo: "Crea il video montato",
    reviewFirst: "Analisi, poi revisione dei tagli · ",
    outputMp4: "Video MP4",
    outputXml: "Sequenza XML per Premiere Pro",
    withSrt: " + sottotitoli SRT",
    settings: (style: string, model: string) => ` · Stile ${style} · Modello ${model}. `,
    saveFolder: "Poi scegli la cartella in cui salvarli: i file esistenti non vengono mai sovrascritti.",
    saveFile: "Poi scegli dove salvare: l’originale non viene mai modificato.",
  },

  processing: {
    analyzing: "Analisi del video in corso",
    exporting: "Esportazione del montaggio in corso",
    editing: "Montaggio del video in corso",
    progress: "Avanzamento della fase in corso",
    cancelling: "Annullamento…",
    cancel: "Annulla",
    firstUseOnly: "solo al primo uso",
    mp4: "Video MP4",
    xml: "Sequenza XML",
  },

  steps: {
    prep: "Preparazione del video",
    download: "Download del modello vocale",
    audio: "Estrazione dell’audio",
    model: "Caricamento del modello vocale",
    transcribe: "Trascrizione",
    export: "Esportazione",
    save: "Salvataggio",
  },

  editor: {
    pause: "Pausa",
    play: "Riproduci",
    space: "spazio",
    unmute: "Riattiva l’audio",
    mute: "Disattiva l’audio",
    volume: "Volume",
    included: (selected: number, total: number) => `${selected} di ${total} ${total === 1 ? "frase inclusa" : "frasi incluse"}`,
    exitFullscreen: "Esci dallo schermo intero",
    fullscreen: "Schermo intero",
    original: "Originale",
    timeline: "Timeline dei tagli",
    toggleBlock: (included: boolean, time: string) => `${included ? "Escludi" : "Includi"} la frase a ${time}`,
    kept: "Mantenuto",
    cut: "Tagliato",
    legend: "Gli spazi tra i blocchi sono le parti già tagliate. Fai clic su un blocco per includere o escludere la sua frase.",
    transcript: "Trascrizione",
    include: (time: string) => `Includi la frase a ${time}`,
    playFrom: (time: string) => `Riproduci da ${time}`,
  },

  done: {
    title: "Montaggio pronto",
    text: "Salvato nella cartella che hai scelto. L’originale non è stato modificato.",
    original: "Originale",
    edited: "Montato",
    removed: "Tagliato",
    video: "Video MP4 montato",
    premiere_xml: "Sequenza per Premiere Pro, collegata all’originale",
    srt: "Sottotitoli SRT sincronizzati con il montaggio",
    newVideo: "Nuovo video",
    revealFinder: "Mostra nel Finder",
    revealExplorer: "Mostra in Esplora file",
  },

  dialogs: {
    openVideos: "Scegli uno o più video da montare",
    videoFilter: "Video",
    saveSequence: "Scegli dove salvare la sequenza per Premiere",
    sequenceFilter: "Sequenza Premiere Pro (XML)",
    saveVideo: "Scegli dove salvare il video montato",
    chooseFolder: "Scegli la cartella in cui salvare i montaggi",
  },

  shortcuts: { start: "Ctrl+Invio" },

  errors: {
    engineGone: "Il motore video non risponde più. Riavvialo e riprova.",
    engineDidNotStart: "Il motore video non è riuscito ad avviarsi.",
    engineFailed: "Il motore video ha segnalato un errore.",
    cannotRead: "Impossibile leggere il video selezionato.",
    cannotOpen: "Impossibile aprire il video selezionato.",
    cannotOpenDialog: "Impossibile aprire la finestra di selezione dei file.",
    cannotOpenSaveDialog: "Impossibile aprire la finestra di salvataggio.",
    dropVideos: "Trascina file video MP4, MOV o MKV.",
    sameAsSource: "Scegli un percorso diverso dal video originale.",
    noExportPath: "Non è stata scelta una destinazione per l’esportazione.",
  },

  // Codes the engine (backend/server.py, models.py) and the host (src-tauri/src/lib.rs) report.
  codes: {
    preparing: () => "Preparazione del video…",
    downloading: (p: Params) => `Download del modello vocale: ${p.done_mb} di ${p.total_mb} MB…`,
    queued: () => "In coda…",
    extracting_audio: () => "Estrazione dell’audio…",
    loading_model: () => "Caricamento del modello vocale…",
    transcribing: () => "Trascrizione…",
    finishing_transcript: () => "Preparazione della trascrizione…",
    preparing_export: () => "Preparazione dell’esportazione…",
    queued_render: () => "In coda per il rendering…",
    rendering: () => "Rendering del video…",
    saving: () => "Salvataggio dei file…",
    export_done: () => "Esportazione completata.",
    cancelling: () => "Annullamento…",

    job_running: () => "Questa elaborazione è già in corso.",
    cancelled: () => "Elaborazione annullata.",
    unauthorized: () => "Richiesta non autorizzata.",
    unsupported_format: () => "Formato video non supportato.",
    source_missing: () => "Il file video non esiste o non è accessibile.",
    export_extension: () => "Scegli come destinazione un file .mp4 o .xml.",
    export_overwrites_source: () => "Il file esportato non può sovrascrivere il video originale.",
    folder_missing: () => "La cartella di destinazione non esiste.",
    unreadable_video: () => "Il video non è leggibile o è danneggiato.",
    invalid_timing: () => "Il video non ha durata o frame rate validi.",
    no_audio: () => "Il video non contiene una traccia audio.",
    no_speech: () => "Klipp non ha trovato parlato utilizzabile. Prova con un altro video o con un modello più preciso.",
    model_offline: (p: Params) =>
      `Per scaricare il modello vocale «${p.model}» (${p.size_mb} MB) serve una connessione a internet. Controlla la connessione e riprova: il download riprenderà da dove si è fermato.`,
    model_corrupted: () => "Il modello vocale scaricato è danneggiato. Riprova per scaricarlo di nuovo.",
    model_server_error: (p: Params) =>
      `Il server da cui Klipp scarica il modello vocale «${p.model}» ha risposto con un errore (${p.status}). Riprova tra qualche minuto; se usi una rete aziendale o una VPN, prova con un’altra connessione.`,
    model_no_space: (p: Params) =>
      `Il modello vocale «${p.model}» richiede ancora ${p.needed_mb} MB, ma sul disco ne restano ${p.free_mb} MB. Libera spazio o scegli un modello più piccolo.`,
    disk_full: () => "Spazio su disco esaurito. Libera spazio o scegli un’altra cartella e riprova.",
    permission_denied: () => "Klipp non ha il permesso di scrivere nella cartella scelta. Scegli un’altra cartella.",
    render_failed: () => "Il rendering del video non è riuscito. I dettagli sono nel log di Klipp.",
    no_h264_encoder: () =>
      "Questa installazione di Windows non ha un encoder H.264, quindi Klipp non può creare l’MP4. Nelle edizioni N installa il Media Feature Pack e riavvia: su Windows 11 da Impostazioni › App › Funzionalità facoltative, su Windows 10 da Impostazioni › App › App e funzionalità › Funzionalità facoltative. In alternativa esporta la sequenza Premiere (XML), che non lo richiede.",
    unexpected: (p: Params) =>
      `Si è verificato un errore imprevisto durante ${p.action === "export" ? "l’esportazione" : "l’analisi"}. I dettagli sono nel log di Klipp.`,
    no_segments_selected: () => "Seleziona almeno una frase da esportare.",
    overlapping_segments: () => "Le frasi selezionate si sovrappongono.",
    no_valid_segments: () => "Nessuna frase valida da esportare.",
    output_exists: (p: Params) => `Nella cartella scelta esiste già ${p.name}: Klipp non lo sovrascrive.`,
    disk_space: (p: Params) =>
      `Spazio su disco insufficiente: per questo video servono circa ${number("it-IT", Number(p.needed_bytes) / 1e9, 1)} GB liberi nella cartella scelta.`,
    premiere_mkv: () =>
      "Premiere Pro non importa i file MKV. Converti la registrazione in MP4 o MOV senza ricodificarla (in OBS: Archivio › Converti le registrazioni) e riprova.",
    premiere_vfr: () =>
      "Il video ha un frame rate variabile: in Premiere audio e immagine potrebbero perdere la sincronia. Convertilo a frame rate costante oppure esporta come video MP4.",
    premiere_rate: (p: Params) =>
      `Il frame rate di ${number("it-IT", Number(p.fps), 3)} fps non è supportato nella sequenza Premiere. Esporta come video MP4.`,
    audio_streams: (p: Params) => `Il file ha ${p.count} tracce audio: Klipp analizza ed esporta solo la prima.`,
    audio_channels: (p: Params) =>
      `La prima traccia audio ha ${p.count} canali: Klipp è pensato per audio mono o stereo e la sequenza Premiere potrebbe non corrispondere alla sorgente.`,
    hdr: () =>
      "Il video è in HDR. La sequenza Premiere usa l’originale; il video MP4 resta HDR ma viene ridotto a 8 bit, quindi nelle sfumature (cielo, pareti, ombre) può comparire del banding.",

    engine_not_started: () => "Il motore video non si è avviato. Riavvia Klipp; se il problema resta, reinstallalo.",
    engine_stopped: () => "Il motore video si è fermato.",
    invalid_video: () => "Seleziona un file video MP4, MOV o MKV valido.",
    file_missing: () => "Il file non esiste più.",
  } as Record<string, (params: Params) => string>,

  inspector: {
    title: "Impostazioni",
    locked: "Bloccate",
    style: "Stile di montaggio",
    styles: { natural: "Naturale", dynamic: "Dinamico", custom: "Manuale" },
    styleNatural: "Lascia più respiro tra le frasi e mantiene il ritmo di una conversazione.",
    styleDynamic: "Riduce pause e false partenze per un montaggio più serrato.",
    styleCustom: "Regola liberamente i controlli qui sotto.",
    exportAs: "Esporta come",
    exportFormat: "Formato di esportazione",
    premiere: "Premiere Pro",
    premiereNote: "Sequenza XML sull’originale. Nessun rendering.",
    mp4: "Video MP4",
    mp4Note: "Un nuovo video con i tagli applicati.",
    reviewCuts: "Rivedi i tagli prima di esportare",
    reviewCutsMulti: "Con più video Klipp salva i montaggi direttamente nella cartella che scegli.",
    workflow: "Impostazioni del montaggio",
    removeFillers: "Rimuovi false partenze e intercalari",
    removeFillersNote: "Gli intercalari («ehm», «mm») vengono tagliati solo se la trascrizione li riconosce, e spesso non succede.",
    smartZoom: "Smart Zoom automatico",
    subtitles: "Genera sottotitoli (SRT)",
    speechModel: "Modello vocale",
    speechLanguage: "Lingua del parlato",
    speechLanguages: { "Auto-detect": "Automatica", Italiano: "Italiano", English: "Inglese" } as Record<string, string>,
    autoLanguage: "Lingua automatica",
    precision: "Precisione",
    models: { tiny: "tiny · veloce", base: "base", small: "small · alta", medium: "medium · massima" } as Record<string, string>,
    modelSize: (mb: number) => `Circa ${mb} MB, scaricati al primo uso e poi disponibili offline.`,
    styleChip: (style: string) => `Stile ${style}`,
    modelChip: (model: string) => `Modello ${model}`,
    timings: "Tempi avanzati",
    minSilence: "Silenzio minimo",
    padBefore: "Margine prima",
    padAfter: "Margine dopo",
    interface: "Interfaccia",
    engineLog: "Log per l’assistenza",
    language: "Lingua",
    interfaceLanguage: "Lingua dell’interfaccia",
  },

  batch: {
    waiting: "In attesa…",
    queued: "In coda…",
    completed: "Completato",
    cancelled: "Annullato",
    failed: "Non riuscito",
    cancelling: "Annullamento…",
    engineStopped: "Il motore video si è fermato durante l’elaborazione.",
    doneTitle: "Elaborazione completata",
    title: (count: number) => `Elaborazione di ${count} video`,
    summary: (done: number, failed: number, folder: string) =>
      `${done} ${done === 1 ? "completato" : "completati"}`
      + (failed > 0 ? `, ${failed} ${failed === 1 ? "non riuscito o annullato" : "non riusciti o annullati"}` : "")
      + ` · salvati in ${folder}`,
    cancelAll: "Annulla tutto",
    retry: "Riprova quelli non riusciti",
    newJob: "Nuova elaborazione",
    engineAlert: "I video in corso non sono stati salvati. Riavvia il motore e usa «Riprova quelli non riusciti».",
    fixedSettings: "Impostazioni fissate all’avvio",
    note: "I video vengono analizzati nell’ordine della lista e ognuno viene esportato mentre si analizza il successivo. I file esistenti non vengono mai sovrascritti.",
    list: "Video in elaborazione",
    noFile: "Nessun file creato",
    cancelItem: (name: string) => `Annulla ${name}`,
    cancel: "Annulla",
  },
};

export type Messages = typeof it;

const en: Messages = {
  locale: "en-US",
  documentTitle: "Klipp — Smart video editing",
  number: (value: number, digits: number) => number("en-US", value, digits),

  header: {
    engineReady: "Engine ready",
    engineNotStarted: "Engine not started",
    engineStopped: "Engine stopped",
    engineStarting: "Starting the engine…",
    analysis: "Analysis",
    export: "Export",
    queue: (done: number, total: number) => `Queue · ${done} of ${total}`,
    videos: (count: number) => `${count} ${count === 1 ? "video" : "videos"}`,
    toggleTranscript: "Show or hide the transcript",
    toggleSettings: "Show or hide the settings",
    cancel: "Cancel",
    exportPremiere: "Export for Premiere",
    exportVideo: "Export video",
    selectOneSentence: "Select at least one sentence",
    engineInactive: "The video engine is not running",
  },

  engine: {
    restart: "Restart the engine",
    showLog: "Show the log",
    startFailedTitle: "The video engine did not start",
    startFailedText: "Klipp analyses videos with a local engine, which did not respond this time. Restart it; if the problem persists, restart Klipp or reinstall it.",
    logNote: "The technical details are in the Klipp log (backend.log).",
    stoppedOnStart: "Restart it to continue: your settings stay as you left them.",
    stoppedWithVideo: "Restart it to continue: the video and your settings stay as you left them.",
    stoppedInReview: "Your review is safe. Restart the engine to export.",
  },

  start: {
    starting: "Starting the engine…",
    firstStart: "The first start can take up to a minute.",
    drop: "Drop your videos here",
    formats: "MP4, MOV or MKV · one or more files at a time",
    choose: "Choose videos…",
    privacy: "Video and audio stay on your computer. Internet is only needed to download the speech model the first time.",
    replace: "Replace…",
    selected: (count: number) => `${count} ${count === 1 ? "video" : "videos"} selected`,
    batchNote: "Analysed in list order, with the same settings for all of them.",
    switchToMp4: "Switch to MP4 video",
    startingEngine: "Starting the engine…",
    processVideos: (count: number) => `Process ${count} ${count === 1 ? "video" : "videos"}`,
    checking: "Checking the video…",
    analyze: "Analyse the video",
    createSequence: "Create the Premiere sequence",
    createVideo: "Create the edited video",
    reviewFirst: "Analysis, then cut review · ",
    outputMp4: "MP4 video",
    outputXml: "XML sequence for Premiere Pro",
    withSrt: " + SRT subtitles",
    settings: (style: string, model: string) => ` · ${style} style · ${model} model. `,
    saveFolder: "Then choose the folder to save them in: existing files are never overwritten.",
    saveFile: "Then choose where to save: the original is never modified.",
  },

  processing: {
    analyzing: "Analysing the video",
    exporting: "Exporting the edit",
    editing: "Editing the video",
    progress: "Progress of the current step",
    cancelling: "Cancelling…",
    cancel: "Cancel",
    firstUseOnly: "first use only",
    mp4: "MP4 video",
    xml: "XML sequence",
  },

  steps: {
    prep: "Preparing the video",
    download: "Downloading the speech model",
    audio: "Extracting audio",
    model: "Loading the speech model",
    transcribe: "Transcription",
    export: "Export",
    save: "Saving",
  },

  editor: {
    pause: "Pause",
    play: "Play",
    space: "space",
    unmute: "Unmute",
    mute: "Mute",
    volume: "Volume",
    included: (selected: number, total: number) => `${selected} of ${total} ${total === 1 ? "sentence" : "sentences"} included`,
    exitFullscreen: "Exit full screen",
    fullscreen: "Full screen",
    original: "Original",
    timeline: "Cut timeline",
    toggleBlock: (included: boolean, time: string) => `${included ? "Exclude" : "Include"} the sentence at ${time}`,
    kept: "Kept",
    cut: "Cut",
    legend: "The gaps between blocks are the parts already cut. Click a block to include or exclude its sentence.",
    transcript: "Transcript",
    include: (time: string) => `Include the sentence at ${time}`,
    playFrom: (time: string) => `Play from ${time}`,
  },

  done: {
    title: "Your edit is ready",
    text: "Saved in the folder you chose. The original was not modified.",
    original: "Original",
    edited: "Edited",
    removed: "Removed",
    video: "Edited MP4 video",
    premiere_xml: "Premiere Pro sequence, linked to the original",
    srt: "SRT subtitles on the edited timeline",
    newVideo: "New video",
    revealFinder: "Show in Finder",
    revealExplorer: "Show in File Explorer",
  },

  dialogs: {
    openVideos: "Select one or more videos for Klipp",
    videoFilter: "Video",
    saveSequence: "Choose where to save the Premiere sequence",
    sequenceFilter: "Premiere Pro sequence (XML)",
    saveVideo: "Choose where to save the edited video",
    chooseFolder: "Choose the folder to save the edits in",
  },

  shortcuts: { start: "Ctrl+Enter" },

  errors: {
    engineGone: "The video engine is no longer responding. Restart it and try again.",
    engineDidNotStart: "The video engine could not start.",
    engineFailed: "The video engine reported an error.",
    cannotRead: "Klipp cannot read the selected video.",
    cannotOpen: "Klipp cannot open the selected video.",
    cannotOpenDialog: "Klipp cannot open the file chooser.",
    cannotOpenSaveDialog: "Klipp cannot open the save dialog.",
    dropVideos: "Drop MP4, MOV or MKV video files.",
    sameAsSource: "Choose a location other than the original video.",
    noExportPath: "No export location was chosen.",
  },

  codes: {
    preparing: () => "Preparing the video…",
    downloading: (p: Params) => `Downloading the speech model: ${p.done_mb} of ${p.total_mb} MB…`,
    queued: () => "Queued…",
    extracting_audio: () => "Extracting audio…",
    loading_model: () => "Loading the speech model…",
    transcribing: () => "Transcribing…",
    finishing_transcript: () => "Preparing the transcript…",
    preparing_export: () => "Preparing the export…",
    queued_render: () => "Waiting to render…",
    rendering: () => "Rendering the video…",
    saving: () => "Saving files…",
    export_done: () => "Export complete.",
    cancelling: () => "Cancelling…",

    job_running: () => "This job is already running.",
    cancelled: () => "Job cancelled.",
    unauthorized: () => "Unauthorised request.",
    unsupported_format: () => "Unsupported video format.",
    source_missing: () => "The video file does not exist or cannot be accessed.",
    export_extension: () => "Choose an .mp4 or .xml export location.",
    export_overwrites_source: () => "The exported file cannot overwrite the original video.",
    folder_missing: () => "The destination folder does not exist.",
    unreadable_video: () => "The video cannot be read or is damaged.",
    invalid_timing: () => "The video has no valid duration or frame rate.",
    no_audio: () => "The video has no audio track.",
    no_speech: () => "Klipp found no usable speech. Try another video or a more accurate model.",
    model_offline: (p: Params) =>
      `Downloading the “${p.model}” speech model (${p.size_mb} MB) needs an internet connection. Check your connection and try again: the download will resume where it stopped.`,
    model_corrupted: () => "The downloaded speech model is damaged. Try again to download it anew.",
    model_server_error: (p: Params) =>
      `The server Klipp downloads the “${p.model}” speech model from answered with an error (${p.status}). Try again in a few minutes; on a company network or a VPN, try another connection.`,
    model_no_space: (p: Params) =>
      `The “${p.model}” speech model still needs ${p.needed_mb} MB, but the disk has ${p.free_mb} MB left. Free up space or choose a smaller model.`,
    disk_full: () => "The disk is full. Free up space or choose another folder and try again.",
    permission_denied: () => "Klipp is not allowed to write to the chosen folder. Choose another folder.",
    render_failed: () => "Rendering the video failed. The details are in the Klipp log.",
    no_h264_encoder: () =>
      "This Windows has no H.264 encoder, so Klipp cannot create the MP4. On the N editions, install the Media Feature Pack and restart: on Windows 11 from Settings › Apps › Optional features, on Windows 10 from Settings › Apps › Apps and Features › Optional features. Otherwise export the Premiere sequence (XML), which does not need it.",
    unexpected: (p: Params) =>
      `An unexpected error occurred during the ${p.action === "export" ? "export" : "analysis"}. The details are in the Klipp log.`,
    no_segments_selected: () => "Select at least one sentence to export.",
    overlapping_segments: () => "The selected sentences overlap.",
    no_valid_segments: () => "There are no valid sentences to export.",
    output_exists: (p: Params) => `${p.name} already exists in the chosen folder: Klipp does not overwrite it.`,
    disk_space: (p: Params) =>
      `Not enough disk space: this video needs about ${number("en-US", Number(p.needed_bytes) / 1e9, 1)} GB free in the chosen folder.`,
    premiere_mkv: () =>
      "Premiere Pro does not import MKV files. Convert the recording to MP4 or MOV without re-encoding it (in OBS: File › Remux Recordings) and try again.",
    premiere_vfr: () =>
      "The video has a variable frame rate: in Premiere, sound and picture could drift out of sync. Convert it to a constant frame rate or export as MP4 video.",
    premiere_rate: (p: Params) =>
      `A frame rate of ${number("en-US", Number(p.fps), 3)} fps is not supported for Premiere. Export as MP4 video.`,
    audio_streams: (p: Params) => `The file has ${p.count} audio tracks: Klipp analyses and exports only the first.`,
    audio_channels: (p: Params) =>
      `The first audio track has ${p.count} channels: Klipp is designed for mono or stereo audio, and the Premiere sequence may not match the source.`,
    hdr: () =>
      "The video is HDR. The Premiere sequence uses the original; the MP4 video stays HDR but is reduced to 8 bits, so banding may appear in gradients (sky, walls, shadows).",

    engine_not_started: () => "The video engine did not start. Restart Klipp; if the problem persists, reinstall it.",
    engine_stopped: () => "The video engine stopped.",
    invalid_video: () => "Select a valid MP4, MOV or MKV video file.",
    file_missing: () => "The file no longer exists.",
  },

  inspector: {
    title: "Settings",
    locked: "Locked",
    style: "Editing style",
    styles: { natural: "Natural", dynamic: "Dynamic", custom: "Manual" },
    styleNatural: "Leaves more breathing room between sentences and keeps a conversational pace.",
    styleDynamic: "Cuts pauses and false starts for a tighter edit.",
    styleCustom: "Adjust the controls below freely.",
    exportAs: "Export as",
    exportFormat: "Export format",
    premiere: "Premiere Pro",
    premiereNote: "XML sequence on the original. No rendering.",
    mp4: "MP4 video",
    mp4Note: "A new video with the cuts applied.",
    reviewCuts: "Review the cuts before exporting",
    reviewCutsMulti: "With several videos, Klipp saves the edits straight into the folder you choose.",
    workflow: "Workflow",
    removeFillers: "Remove false starts and filler words",
    removeFillersNote: "Filler words (“um”, “uh”) are cut only when the transcript picks them up, which often it does not.",
    smartZoom: "Automatic Smart Zoom",
    subtitles: "Generate subtitles (SRT)",
    speechModel: "Speech model",
    speechLanguage: "Speech language",
    speechLanguages: { "Auto-detect": "Automatic", Italiano: "Italian", English: "English" },
    autoLanguage: "Automatic language",
    precision: "Accuracy",
    models: { tiny: "tiny · fast", base: "base", small: "small · accurate", medium: "medium · best" },
    modelSize: (mb: number) => `About ${mb} MB, downloaded on first use and then available offline.`,
    styleChip: (style: string) => `${style} style`,
    modelChip: (model: string) => `${model} model`,
    timings: "Advanced timing",
    minSilence: "Minimum silence",
    padBefore: "Margin before",
    padAfter: "Margin after",
    interface: "Interface",
    engineLog: "Log for support",
    language: "Language",
    interfaceLanguage: "Interface language",
  },

  batch: {
    waiting: "Waiting…",
    queued: "Queued…",
    completed: "Done",
    cancelled: "Cancelled",
    failed: "Failed",
    cancelling: "Cancelling…",
    engineStopped: "The video engine stopped during processing.",
    doneTitle: "Batch complete",
    title: (count: number) => `Processing ${count} ${count === 1 ? "video" : "videos"}`,
    summary: (done: number, failed: number, folder: string) =>
      `${done} done`
      + (failed > 0 ? `, ${failed} failed or cancelled` : "")
      + ` · saved in ${folder}`,
    cancelAll: "Cancel all",
    retry: "Retry the failed ones",
    newJob: "New job",
    engineAlert: "The videos in progress were not saved. Restart the engine and use “Retry the failed ones”.",
    fixedSettings: "Settings fixed at start",
    note: "Analysed in list order; each video exports while the next one is analysed. Existing files are never overwritten.",
    list: "Videos being processed",
    noFile: "No file created",
    cancelItem: (name: string) => `Cancel ${name}`,
    cancel: "Cancel",
  },
};

export const MESSAGES: Record<Locale, Messages> = { it, en };

/** Each language named in itself, as language pickers show them. */
export const LOCALE_NAMES: Record<Locale, string> = { it: "Italiano", en: "English" };

const isLocale = (value: unknown): value is Locale => value === "it" || value === "en";

/** The language chosen in Klipp, else English whatever the system language. */
export function initialLocale(): Locale {
  try {
    const stored = globalThis.localStorage?.getItem(STORAGE_KEY);
    if (isLocale(stored)) return stored;
  } catch {
    // Storage can be unavailable; English still applies.
  }
  return "en";
}

export function storeLocale(locale: Locale) {
  try {
    globalThis.localStorage?.setItem(STORAGE_KEY, locale);
  } catch {
    // Without storage the choice lasts until Klipp closes.
  }
}

/** Text worded at render time, so it follows a change of language while on screen. */
export type Text = (t: Messages) => string;

/** An error whose message is worded in the current language. */
export class LocalizedError extends Error {
  readonly text: Text;

  constructor(text: Text) {
    super("localized error");
    this.text = text;
  }
}

/**
 * Words a code from the engine ({code, params}) or the host (a bare code). Other strings
 * are system messages and are shown as they are; anything else gets ``fallback``.
 */
export const describe = (value: unknown, fallback: Text): Text => (t) => {
  const word = (code: string) => (Object.prototype.hasOwnProperty.call(t.codes, code) ? t.codes[code] : undefined);
  if (typeof value === "string") return word(value)?.({}) ?? (value || fallback(t));
  if (value && typeof value === "object" && typeof (value as { code?: unknown }).code === "string") {
    const { code, params } = value as { code: string; params?: Params };
    const worded = word(code);
    if (worded) return worded(params ?? {});
  }
  return fallback(t);
};

/** The text of a failed job: a stopped engine, a worded error, or a system message. */
export const errorText = (error: unknown): Text => {
  // By the Fetch standard, fetch rejects with a TypeError only on a network
  // error, as when the engine has stopped; HTTP errors arrive as responses.
  if (error instanceof TypeError) return (t) => t.errors.engineGone;
  if (error instanceof LocalizedError) return error.text;
  return describe(typeof error === "string" ? error : (error as Error)?.message, (t) => t.errors.engineFailed);
};

export const I18n = createContext<{ locale: Locale; t: Messages; setLocale: (locale: Locale) => void }>({
  locale: "it",
  t: it,
  setLocale: () => {},
});

export const useI18n = () => useContext(I18n);
