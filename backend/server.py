"""Local API used by the Klipp desktop application."""

import errno
import functools
import gc
import os
import platform
import queue
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections import OrderedDict
from fractions import Fraction
from pathlib import Path
from typing import Literal

import av
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
import numpy as np
from pydantic import BaseModel, Field

from engine import SAMPLE_RATE, JobCancelled, SemanticVideoEngine, Transcript, decode_audio, loudness_envelope
from media import MediaInfo, probe
import models
from nle_export import export_premiere_xml, xmeml_rate
from subtitles import generate_srt
from timeline import Clip, align_to_frames, montage


API_TOKEN = os.environ.get("KLIPP_API_TOKEN", "")
ALLOWED_ORIGINS = [
    "tauri://localhost",
    "https://tauri.localhost",
    "http://tauri.localhost",
    "http://localhost:1420",
    "http://127.0.0.1:1420",
]

app = FastAPI(title="Klipp Local Engine", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)

class _Job:
    def __init__(self, status: str) -> None:
        self.status = status
        self.progress: float | None = 0.0
        self.cancel = threading.Event()


# Every /analyze and /export request is a job, identified by the job_id the
# app sends so it can follow and cancel each video of a batch. The request
# thread runs the whole job, so helpers find it in _this_job.
_jobs: dict[str, _Job] = {}
_jobs_lock = threading.Lock()
_this_job = threading.local()

# Transcripts of recently analysed files, so trying another editing style on
# the same video does not run the model again.
_TRANSCRIPT_CACHE_SIZE = 8
_transcripts: OrderedDict[tuple, tuple[Transcript, float, np.ndarray]] = OrderedDict()
_transcripts_lock = threading.Lock()
# /inspect runs beside a job, so the probe cache has a lock of its own.
_probes: dict[tuple, MediaInfo] = {}
_probes_lock = threading.Lock()

# Decoding four speech chunks at a time makes these models 1.5-2x faster with
# the same accuracy and cuts (benchmarks/asr/README.md). Medium is 1.45x
# faster, but its peak memory rises from 2.8 to 4.0 GB, so it is batched only
# on machines with 16 GB; a 16 GB PC reports a little less to Windows.
_BATCHED_MEDIUM_MEMORY = 15 * 2**30
_BATCH_SIZES = {"tiny": 4, "base": 4, "small": 4, "medium": 4}


def _physical_memory() -> int:
    """Bytes of RAM in the machine, or 0 when the system does not say."""
    try:
        if sys.platform == "win32":
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
                    (name, ctypes.c_ulonglong)
                    for name in ("total", "avail", "total_page", "avail_page", "total_virtual", "avail_virtual", "avail_extended")
                ]

            status = MemoryStatus(dwLength=ctypes.sizeof(MemoryStatus))
            return status.total if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else 0
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, ValueError, OSError):
        return 0


def _batch_size(model_size: str) -> int | None:
    if model_size == "medium" and _physical_memory() < _BATCHED_MEDIUM_MEMORY:
        return None
    return _BATCH_SIZES.get(model_size)


def _job() -> _Job:
    return _this_job.job


def _wait_for(lock: threading.Lock, status: str) -> None:
    """Take ``lock``, showing ``status`` while waiting and honouring cancellation."""
    while not lock.acquire(timeout=0.25):
        _set_job_state(status)
        _raise_if_cancelled()


# Videos are transcribed one at a time, in the order they arrive, while the
# previous one renders. Measured on an 8-core M1 Pro with small (scratch
# benchmark): two side by side finished a pair only 12-20% sooner, for up to
# 1.5 GB more memory, and delayed the first result from 14.5 s to about 24 s.
# With MP4 output it lost overall: the hardware encoder, the bottleneck,
# started later.
_transcription_lock = threading.Lock()
# VideoToolbox encodes about 195 frames/s at 1080p on that machine whether one
# or three renders share it, so a second render would only slow the first.
_render_lock = threading.Lock()
_download_lock = threading.Lock()


def _set_job_state(status: str, progress: float | None = None) -> None:
    job = _job()
    job.status = status
    if progress is not None:
        job.progress = max(0.0, min(1.0, progress))


def _set_indeterminate_state(status: str) -> None:
    job = _job()
    job.status = status
    job.progress = None


def _begin_job(job_id: str, status: str) -> None:
    job = _Job(status)
    with _jobs_lock:
        if job_id in _jobs:
            raise HTTPException(status_code=409, detail="Questa elaborazione è già in corso.")
        _jobs[job_id] = job
    _this_job.job = job


def _end_job(job_id: str) -> None:
    with _jobs_lock:
        _jobs.pop(job_id, None)


def _raise_if_cancelled() -> None:
    if _job().cancel.is_set():
        raise JobCancelled


def _cancelled_response() -> HTTPException:
    return HTTPException(status_code=409, detail="Elaborazione annullata.")


@app.middleware("http")
async def require_local_app_token(request: Request, call_next):
    # CORS preflight requests do not carry Authorization. They are constrained
    # by the explicit origin list above; all actual API requests require a token.
    if request.method != "OPTIONS":
        supplied = request.headers.get("authorization", "")
        expected = f"Bearer {API_TOKEN}" if API_TOKEN else ""
        if not expected or not secrets.compare_digest(supplied, expected):
            from fastapi.responses import JSONResponse

            return JSONResponse(status_code=401, content={"detail": "Richiesta non autorizzata."})
    return await call_next(request)


_JOB_ID = Field(default_factory=lambda: secrets.token_hex(8), pattern=r"^[A-Za-z0-9_-]{1,64}$")


class AnalyzeRequest(BaseModel):
    job_id: str = _JOB_ID
    video_path: str = Field(min_length=1, max_length=4096)
    language: Literal["Auto-detect", "Italiano", "English"]
    model_size: Literal["tiny", "base", "small", "medium"]
    remove_fillers: bool
    max_pause: float = Field(ge=0.4, le=2.0, allow_inf_nan=False)
    pre_pad: float = Field(ge=0.0, le=0.5, allow_inf_nan=False)
    post_pad: float = Field(ge=0.0, le=0.75, allow_inf_nan=False)


class Segment(BaseModel):
    id: int = Field(ge=0)
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)
    text: str = Field(max_length=10000)
    selected: bool


class ExportRequest(BaseModel):
    job_id: str = _JOB_ID
    video_path: str = Field(min_length=1, max_length=4096)
    export_path: str = Field(min_length=1, max_length=4096)
    segments: list[Segment] = Field(min_length=1, max_length=100000)
    generate_srt: bool
    generate_xml: bool
    apply_zoom: bool
    # The save dialog asks before replacing a file; a batch saved straight
    # into a folder has nobody to ask, so it refuses instead.
    overwrite: bool = True


def _input_video(path_value: str) -> Path:
    path = Path(path_value).expanduser().resolve()
    if path.suffix.lower() not in {".mp4", ".mov", ".mkv"}:
        raise HTTPException(status_code=400, detail="Formato video non supportato.")
    if not path.is_file():
        raise HTTPException(status_code=400, detail="Il file video non esiste o non è accessibile.")
    return path


# Files that an earlier engine left behind are older than this one: anything
# a running export writes is newer.
_STARTED = time.time()


def _remove_stale_temp(folder: Path) -> None:
    """Delete what an engine stopped mid-export left in the folder."""
    for path in folder.glob(".klipp-*"):
        try:
            files = [path, *path.rglob("*")] if path.is_dir() else [path]
            if max(file.stat().st_mtime for file in files) < _STARTED:
                shutil.rmtree(path) if path.is_dir() else path.unlink()
        except OSError:
            continue


def _output_path(path_value: str, source: Path) -> Path:
    """An .mp4 path renders the edit; an .xml path writes only the Premiere sequence."""
    path = Path(path_value).expanduser().resolve()
    if path.suffix.lower() not in {".mp4", ".xml"}:
        raise HTTPException(status_code=400, detail="Scegli un percorso di esportazione .mp4 o .xml.")
    if path == source:
        raise HTTPException(status_code=400, detail="Il file esportato non può sovrascrivere il video originale.")
    if not path.parent.is_dir():
        raise HTTPException(status_code=400, detail="La cartella di destinazione non esiste.")
    return path


def _probe(path: Path) -> MediaInfo:
    """Probe once per version of a file: it reads the whole file to check every frame timestamp."""
    stat = path.stat()
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    with _probes_lock:
        if key in _probes:
            return _probes[key]
    try:
        info = probe(path)
    except (av.FFmpegError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="Il video non è leggibile o è danneggiato.") from exc
    with _probes_lock:
        _probes[key] = info
        if len(_probes) > _TRANSCRIPT_CACHE_SIZE:
            _probes.pop(next(iter(_probes)))
    return info


def _media_info(path: Path) -> MediaInfo:
    info = _probe(path)
    if info.fps <= 0 or info.duration <= 0:
        raise HTTPException(status_code=422, detail="Il video non ha durata o frame rate validi.")
    if not info.has_audio:
        raise HTTPException(status_code=400, detail="Il video non contiene una traccia audio.")
    return info


def _premiere_problem(info: MediaInfo) -> str | None:
    """Why the source cannot become a reliable Premiere sequence, if it cannot."""
    if info.container.startswith("matroska"):
        return (
            "Premiere Pro non importa i file MKV. Converti la registrazione in MP4 o MOV senza ricodificarla "
            "(in OBS: File › Remux registrazioni) e riprova."
        )
    if info.variable_frame_rate:
        return (
            "Il video ha un frame rate variabile: in Premiere audio e immagine potrebbero perdere la sincronia. "
            "Convertilo a frame rate costante oppure esporta come video MP4."
        )
    if xmeml_rate(info.rate, _frame_count(info)) is None:
        return f"Il frame rate di {info.fps:.3f} fps non è supportato per Premiere. Esporta come video MP4."
    return None


def _media_warnings(info: MediaInfo) -> list[str]:
    warnings = []
    if info.audio_streams > 1:
        warnings.append(f"Il file ha {info.audio_streams} tracce audio: Klipp analizza ed esporta solo la prima.")
    if info.channels > 2:
        warnings.append(
            f"La prima traccia audio ha {info.channels} canali: Klipp è pensato per audio mono o stereo "
            "e la sequenza Premiere potrebbe non corrispondere alla sorgente."
        )
    if info.hdr:
        warnings.append(
            "Il video è in HDR. La sequenza Premiere usa l'originale; il video MP4 resta HDR ma viene ridotto "
            "a 8 bit, quindi nelle sfumature (cielo, pareti, ombre) possono comparire bande."
        )
    return warnings


def _render_space(info: MediaInfo, output_seconds: float, encoder: dict) -> int:
    """About the bytes a render writes beside its target at its peak.

    At the peak the rendered parts, with their picture and uncompressed sound,
    sit next to the joined file, which holds the picture again with AAC sound.
    Hardware encoders write close to their target bitrate (VideoToolbox: from
    0.9 to 1.0 times it, measured); the CRF of the software encoder has no
    known size, so only the sound is counted for it and a full disk is
    reported when FFmpeg hits it.
    """
    picture = int(encoder["bitrate"].removesuffix("k")) * 1000 / 8 * output_seconds if encoder.get("bitrate") else 0
    pcm = output_seconds * info.sample_rate * max(info.channels, 1) * 2
    aac = output_seconds * _AAC_BITRATE / 8
    return int(2 * picture + pcm + aac)


def _frame_count(info: MediaInfo) -> int:
    return int(info.duration * info.rate)


def _transcript_key(path: Path, req: AnalyzeRequest) -> tuple:
    stat = path.stat()
    return (str(path), stat.st_size, stat.st_mtime_ns, req.model_size, req.language)


def _cached_transcript(key: tuple) -> tuple[Transcript, float, np.ndarray] | None:
    with _transcripts_lock:
        if key in _transcripts:
            _transcripts.move_to_end(key)
            return _transcripts[key]
    return None


def _transcribe(path: Path, req: AnalyzeRequest) -> tuple[Transcript, float, np.ndarray]:
    key = _transcript_key(path, req)
    if cached := _cached_transcript(key):
        return cached

    model_size = models.MODELS[req.model_size].size / 1e6
    cancel = _job().cancel

    def report_download(fraction: float) -> None:
        _set_job_state(f"Download del modello vocale: {fraction * model_size:.0f} di {model_size:.0f} MB…", fraction)

    _wait_for(_download_lock, "In coda…")
    try:
        if not models.is_installed(req.model_size):
            report_download(0.0)
        model_dir = models.ensure_model(req.model_size, should_cancel=cancel.is_set, on_progress=report_download)
    finally:
        _download_lock.release()
    # Waiting jobs hold no audio: a long queue costs no memory.
    _wait_for(_transcription_lock, "In coda…")
    try:
        # The same video may have been queued twice.
        if cached := _cached_transcript(key):
            return cached
        _set_job_state("Estrazione audio…", 0.05)
        audio = decode_audio(str(path))
        _raise_if_cancelled()
        _set_indeterminate_state("Caricamento del modello vocale…")
        transcript = SemanticVideoEngine.transcribe(
            audio,
            str(model_dir),
            language=_language_code(req.language),
            should_cancel=cancel.is_set,
            on_progress=lambda fraction: _set_job_state("Trascrizione…", 0.1 + 0.85 * fraction),
            batch_size=_batch_size(req.model_size),
        )
        result = (transcript, len(audio) / SAMPLE_RATE, loudness_envelope(audio))
        with _transcripts_lock:
            _transcripts[key] = result
            if len(_transcripts) > _TRANSCRIPT_CACHE_SIZE:
                _transcripts.popitem(last=False)
        return result
    finally:
        _transcription_lock.release()


def _language_code(language: str) -> str:
    return {"Italiano": "it", "English": "en", "Auto-detect": "auto"}[language]


def ffmpeg_executable() -> str:
    """The FFmpeg that renders: $KLIPP_FFMPEG, the LGPL build inside the sidecar, or imageio-ffmpeg's in development."""
    if path := os.environ.get("KLIPP_FFMPEG"):
        return path
    if getattr(sys, "frozen", False):
        return str(Path(sys._MEIPASS) / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg"))
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


@functools.cache
def _encoder_works(codec: str, *options: str) -> bool:
    """Encode half a second of a test picture with ``codec``.

    Being compiled into FFmpeg says nothing about the machine: NVENC needs an
    NVIDIA driver, and on a CI runner without a GPU Media Foundation once
    hung for two minutes without a line of output.
    """
    try:
        return subprocess.run(
            [ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-f", "lavfi",
             "-i", "color=size=320x240:rate=30:duration=0.5", "-c:v", codec, *options,
             "-pix_fmt", "yuv420p", "-f", "null", "-"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
            check=False,
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _bitrate(width: int, height: int, fps: float) -> str:
    # Keep a similar bits-per-pixel budget across common resolutions instead
    # of using one low bitrate for both HD and 4K exports.
    return f"{max(3000, min(50000, int(round(width * height * fps * 0.12 / 1000))))}k"


def _software_encoder_config(bitrate: str) -> dict:
    """The CPU encoder of this FFmpeg.

    Development builds have libx264. The LGPL build Klipp ships has none, so
    it asks the system: VideoToolbox may fall back to Apple's software
    encoder, and Media Foundation has one on every Windows but the N editions,
    which are left with OpenH264.
    """
    common = ["-pix_fmt", "yuv420p", "-movflags", "+faststart"]
    if platform.system() == "Darwin" and not _encoder_works("libx264"):
        return {"codec": "h264_videotoolbox", "bitrate": bitrate, "ffmpeg_params": ["-allow_sw", "1", *common]}
    if platform.system() == "Windows" and not _encoder_works("libx264"):
        codec = "h264_mf" if _encoder_works("h264_mf", "-b:v", "1M") else "libopenh264"
        return {"codec": codec, "bitrate": bitrate, "ffmpeg_params": common}
    return {"codec": "libx264", "preset": "medium", "ffmpeg_params": ["-crf", "18", *common]}


def detect_hardware_config(width: int = 1920, height: int = 1080, fps: float = 30.0) -> dict:
    """Choose a hardware encoder that works on this machine; rendering has a CPU fallback."""
    bitrate = _bitrate(width, height, fps)
    candidates = {"Darwin": ["h264_videotoolbox"], "Windows": ["h264_nvenc", "h264_amf", "h264_qsv"]}
    for codec in candidates.get(platform.system(), []):
        if _encoder_works(codec, "-b:v", "1M"):
            return {"codec": codec, "bitrate": bitrate, "ffmpeg_params": ["-pix_fmt", "yuv420p", "-movflags", "+faststart"]}
    return _software_encoder_config(bitrate)


@app.get("/health")
async def health():
    return {"status": "ok"}


class InspectRequest(BaseModel):
    video_path: str = Field(min_length=1, max_length=4096)


@app.post("/inspect")
def inspect_video(req: InspectRequest):
    """Describe a source before any work starts, so the app can warn about it."""
    info = _media_info(_input_video(req.video_path))
    return {
        "premiere_problem": _premiere_problem(info),
        "warnings": _media_warnings(info),
    }


@app.post("/analyze")
def analyze_video(req: AnalyzeRequest):
    _begin_job(req.job_id, "Preparazione video…")
    try:
        video_path = _input_video(req.video_path)
        info = _media_info(video_path)
        transcript, duration, loudness = _transcribe(video_path, req)
        raw_segments = SemanticVideoEngine.plan_cuts(
            transcript,
            duration,
            remove_fillers=req.remove_fillers,
            max_pause=req.max_pause,
            pre_pad=req.pre_pad,
            post_pad=req.post_pad,
            loudness=loudness,
        )
        raw_segments = align_to_frames(raw_segments, info.rate, info.audio_offset, loudness, _frame_count(info))

        if not raw_segments:
            raise HTTPException(
                status_code=422,
                detail="Non ho trovato parlato utilizzabile. Prova un altro video o un modello più preciso.",
            )
        _set_job_state("Preparazione della trascrizione…", 0.95)
        return {
            "segments": [
                {"id": i, "start": seg["start"], "end": seg["end"], "text": seg["text"], "selected": True}
                for i, seg in enumerate(raw_segments, start=1)
            ]
        }
    except HTTPException:
        raise
    except JobCancelled:
        raise _cancelled_response() from None
    except models.ModelUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise _failure("l'analisi", exc) from exc
    finally:
        gc.collect()
        _end_job(req.job_id)


# Async, so the event loop answers at once even when every worker thread is
# busy with a queued job.
@app.get("/progress")
async def get_progress():
    with _jobs_lock:
        return {"jobs": {job_id: {"status": job.status, "progress": job.progress} for job_id, job in _jobs.items()}}


class CancelRequest(BaseModel):
    job_id: str | None = None


@app.post("/cancel")
async def cancel_job(req: CancelRequest | None = None):
    """Cancel one job, or every job when no job_id is given."""
    with _jobs_lock:
        jobs = [job for job_id, job in _jobs.items() if req is None or req.job_id in (None, job_id)]
    for job in jobs:
        job.cancel.set()
        job.status = "Annullamento…"
    return {"cancelled": bool(jobs)}


def _ffmpeg_filter_number(value: float) -> str:
    return f"{float(value):.6f}"


# Every decoded frame passes through each trim branch of a filter graph, so one
# graph over the whole timeline slows down with the number of cuts: an hour
# long source with 400 cuts rendered slower than real time. The timeline is
# rendered in chunks that each seek to their part of the source instead, and
# the chunks are joined without encoding the video again.
_SEGMENTS_PER_CHUNK = 16
_AAC_BITRATE = 192_000


class RenderFailed(RuntimeError):
    """FFmpeg exited with an error; the message is the end of its log."""


def _out_of_space(exc: Exception) -> bool:
    return (isinstance(exc, OSError) and exc.errno == errno.ENOSPC) or "No space left on device" in str(exc)


def _failure(action: str, exc: Exception) -> HTTPException:
    """A message the user can act on, with the details left in the backend log."""
    traceback.print_exception(exc, file=sys.stderr)
    text = str(exc)
    if _out_of_space(exc):
        detail = "Spazio su disco esaurito. Libera spazio o scegli un'altra cartella e riprova."
    elif isinstance(exc, PermissionError) or "Permission denied" in text:
        detail = "Klipp non ha il permesso di scrivere nella cartella scelta. Scegli un'altra cartella."
    elif isinstance(exc, RenderFailed):
        detail = "Il rendering del video non è riuscito. I dettagli sono nel log di Klipp."
    else:
        detail = f"Si è verificato un errore imprevisto durante {action}. I dettagli sono nel log di Klipp."
    return HTTPException(status_code=500, detail=detail)


def _run_ffmpeg(command: list[str], output_path: Path, duration: float, on_progress, *, stall_after: float) -> None:
    """Run FFmpeg, reporting progress as a fraction of ``duration`` seconds of output.

    FFmpeg is stopped when its output has not moved for ``stall_after``
    seconds: an encoder can hang without exiting or printing an error.
    """
    command = [*command, "-stats_period", "0.5", "-progress", "pipe:1", "-nostats", str(output_path)]
    with tempfile.TemporaryFile(mode="w+t", encoding="utf-8", errors="replace") as error_log:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=error_log,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        lines: queue.Queue[str | None] = queue.Queue()

        def read() -> None:
            assert process.stdout is not None
            for line in process.stdout:
                lines.put(line)
            lines.put(None)

        threading.Thread(target=read, daemon=True).start()
        try:
            position, moved = None, time.monotonic()
            while True:
                _raise_if_cancelled()
                try:
                    line = lines.get(timeout=0.5)
                except queue.Empty:
                    line = ""
                if line is None:
                    break
                key, separator, value = line.strip().partition("=")
                if separator and key == "out_time_ms" and value != position:
                    position, moved = value, time.monotonic()
                    try:
                        on_progress(int(value) / (duration * 1_000_000))
                    except (ValueError, ZeroDivisionError):
                        pass
                elif separator and key == "progress" and value == "end":
                    on_progress(1.0)
                if time.monotonic() - moved > stall_after:
                    raise RenderFailed(f"FFmpeg made no progress for {stall_after:.0f} s.")
            return_code = process.wait()
        except BaseException:
            process.kill()
            process.wait()
            raise

        if return_code:
            error_log.seek(0)
            error = error_log.read()[-4000:].strip()
            raise RenderFailed(error or f"FFmpeg exited with code {return_code}.")


def _render_chunk(
    ffmpeg_exe: str,
    source_path: Path,
    output_path: Path,
    clips: list[Clip],
    zooms: list[bool],
    *,
    width: int,
    height: int,
    rate: Fraction,
    video_start: float,
    sample_rate: int,
    encoder: dict,
    threads: int,
    on_progress,
) -> None:
    """Render consecutive clips to a QuickTime file with uncompressed audio."""

    def at(frame: int) -> Fraction:
        return Fraction(video_start) + frame / rate

    def timeline_samples(frame: int) -> int:
        return round(frame * sample_rate / rate)

    # Video is trimmed half a frame before each boundary, so a timestamp
    # rounded by the container cannot drop or add a frame; audio is trimmed on
    # the boundary itself, so sound and picture cut at the same instant.
    half_frame = 1 / (2 * rate)
    window_start = max(Fraction(0), at(clips[0].source_in) - half_frame)
    window_end = at(clips[-1].source_out)
    filters = []
    for index, (clip, zoom) in enumerate(zip(clips, zooms)):
        video_in = _ffmpeg_filter_number(max(Fraction(0), at(clip.source_in) - half_frame - window_start))
        video_out = _ffmpeg_filter_number(at(clip.source_out) - half_frame - window_start)
        video_filter = f"[0:v:0]trim=start={video_in}:end={video_out},setpts=PTS-STARTPTS,"
        if zoom:
            video_filter += (
                f"scale=ceil(iw*1.12/2)*2:ceil(ih*1.12/2)*2:flags=lanczos,"
            )
        video_filter += (
            f"crop={width}:{height}:floor((iw-{width})/2):floor((ih-{height})/2),"
            f"setsar=1,format=yuv420p,"
            # The decoder has already turned the picture upright. FFmpeg 7.1
            # still passes the source rotation on when a clip starts at the
            # first frame, and players would then turn it a second time.
            f"sidedata=mode=delete:type=DISPLAYMATRIX[v{index}]"
        )
        filters.append(video_filter)

        duration = float((clip.source_out - clip.source_in) / rate)
        fade = min(0.015, duration / 2)
        fade_start = max(0.0, duration - fade)
        audio_in = _ffmpeg_filter_number(at(clip.source_in) - window_start)
        # Timestamps are shifted by the cut, not by the first sample: where the
        # audio starts after the picture, the gap is filled with silence
        # instead of pulling the sound early. At 29.97 fps a frame is not a
        # whole number of samples, so each clip gets the samples between its
        # edges on the timeline and rounding never adds up.
        samples = timeline_samples(clip.end) - timeline_samples(clip.start)
        audio_filter = (
            f"[0:a:0]atrim=start={audio_in}:end={_ffmpeg_filter_number(at(clip.source_out) - window_start)},"
            f"asetpts=PTS-{audio_in}/TB,aresample=async=1:first_pts=0,"
            f"apad=whole_len={samples},atrim=end_sample={samples},"
            f"afade=t=in:st=0:d={_ffmpeg_filter_number(fade)},"
            f"afade=t=out:st={_ffmpeg_filter_number(fade_start)}:d={_ffmpeg_filter_number(fade)}[a{index}]"
        )
        filters.append(audio_filter)

    # Picture and sound are joined separately: a joint concat pads each clip's
    # audio to the length of its frames, which shifts the sound of later clips.
    count = len(clips)
    filters.append("".join(f"[v{index}]" for index in range(count)) + f"concat=n={count}:v=1:a=0[vout]")
    filters.append("".join(f"[a{index}]" for index in range(count)) + f"concat=n={count}:v=0:a=1[aout]")
    filter_graph = ";".join(filters)
    filter_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".ffscript", delete=False) as graph_file:
            graph_file.write(filter_graph)
            filter_path = Path(graph_file.name)
        command = [
            ffmpeg_exe,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-ss",
            _ffmpeg_filter_number(window_start),
            "-t",
            _ffmpeg_filter_number(window_end - window_start),
            "-i",
            str(source_path),
            "-filter_complex_threads",
            str(min(threads, 4)),
            "-filter_complex_script",
            str(filter_path),
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            "-c:v",
            encoder["codec"],
        ]
        if encoder.get("preset"):
            command.extend(["-preset", encoder["preset"]])
        if encoder.get("bitrate"):
            command.extend(["-b:v", encoder["bitrate"]])
        command.extend(encoder.get("ffmpeg_params", []))
        command.extend(["-c:a", "pcm_s16le", "-r", str(rate), "-fps_mode", "cfr", "-threads", str(threads)])
        chunk_duration = float((clips[-1].end - clips[0].start) / rate)
        # Clips cut out of the chunk are still decoded without any output, so
        # the whole window may pass before the output moves.
        _run_ffmpeg(command, output_path, chunk_duration, on_progress, stall_after=60 + float(window_end - window_start))
    finally:
        if filter_path is not None:
            filter_path.unlink(missing_ok=True)


def _run_ffmpeg_render(
    ffmpeg_exe: str,
    source_path: Path,
    output_path: Path,
    clips: list[Clip],
    zooms: list[bool],
    *,
    width: int,
    height: int,
    rate: Fraction,
    video_start: float,
    sample_rate: int,
    output_duration: float,
    encoder: dict,
    threads: int,
    on_progress,
) -> None:
    starts = range(0, len(clips), _SEGMENTS_PER_CHUNK)
    with tempfile.TemporaryDirectory(prefix=".klipp-render-", dir=output_path.parent) as temp_dir:
        parts = []
        durations = []
        rendered = 0.0
        for index, first in enumerate(starts):
            chunk = clips[first : first + _SEGMENTS_PER_CHUNK]
            part = Path(temp_dir) / f"part-{index:04d}.mov"
            chunk_duration = float((chunk[-1].end - chunk[0].start) / rate)
            _render_chunk(
                ffmpeg_exe,
                source_path,
                part,
                chunk,
                zooms[first : first + _SEGMENTS_PER_CHUNK],
                width=width,
                height=height,
                rate=rate,
                video_start=video_start,
                sample_rate=sample_rate,
                encoder=encoder,
                threads=threads,
                on_progress=lambda fraction, done=rendered, length=chunk_duration: on_progress(
                    0.97 * (done + fraction * length) / output_duration
                ),
            )
            parts.append(part)
            durations.append(Fraction(chunk[-1].end - chunk[0].start) / rate)
            rendered += chunk_duration

        playlist = Path(temp_dir) / "parts.txt"
        # The demuxer would place each part after its longer stream; the
        # duration of its frames keeps both streams on the frame grid.
        playlist.write_text(
            "".join(
                "file '{}'\nduration {}\n".format(part.as_posix().replace("'", "'\\''"), _ffmpeg_filter_number(duration))
                for part, duration in zip(parts, durations)
            ),
            encoding="utf-8",
        )
        # The audio is encoded once over the joined timeline, so AAC priming
        # samples never add gaps between chunks.
        command = [
            ffmpeg_exe,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(playlist),
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            str(_AAC_BITRATE),
            "-movflags",
            "+faststart",
        ]
        _run_ffmpeg(
            command, output_path, output_duration, lambda fraction: on_progress(0.97 + 0.03 * fraction),
            stall_after=60 + output_duration,
        )


def _render_with_fallback(
    ffmpeg_exe: str,
    source_path: Path,
    output_path: Path,
    clips: list[Clip],
    zooms: list[bool],
    *,
    width: int,
    height: int,
    rate: Fraction,
    video_start: float,
    sample_rate: int,
    output_duration: float,
    encoder: dict,
    threads: int,
    on_progress,
) -> None:
    options = dict(
        width=width,
        height=height,
        rate=rate,
        video_start=video_start,
        sample_rate=sample_rate,
        output_duration=output_duration,
        threads=threads,
        on_progress=on_progress,
    )
    try:
        print(f"Rendering with {encoder['codec']}", file=sys.stderr, flush=True)
        _run_ffmpeg_render(ffmpeg_exe, source_path, output_path, clips, zooms, encoder=encoder, **options)
    except JobCancelled:
        raise
    except Exception as exc:
        software = _software_encoder_config(encoder.get("bitrate") or _bitrate(width, height, float(rate)))
        # The software encoder would only fill the same disk, more slowly.
        if encoder == software or _out_of_space(exc):
            raise
        output_path.unlink(missing_ok=True)
        print(f"{encoder['codec']} failed, rendering with {software['codec']}: {exc}", file=sys.stderr, flush=True)
        _run_ffmpeg_render(ffmpeg_exe, source_path, output_path, clips, zooms, encoder=software, **options)


@app.post("/export")
def export_video(req: ExportRequest):
    _begin_job(req.job_id, "Preparazione esportazione…")
    temp_paths: list[Path] = []
    try:
        source_path = _input_video(req.video_path)
        output_path = _output_path(req.export_path, source_path)
        _remove_stale_temp(output_path.parent)
        render = output_path.suffix.lower() == ".mp4"
        selected = sorted((s for s in req.segments if s.selected), key=lambda s: (s.start, s.end))
        if not selected:
            raise HTTPException(status_code=400, detail="Seleziona almeno un segmento da esportare.")

        video = _media_info(source_path)
        try:
            clips = montage(
                [{"start": segment.start, "end": segment.end, "text": " ".join(segment.text.split())} for segment in selected],
                video.rate,
                _frame_count(video),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if not clips:
            raise HTTPException(status_code=400, detail="Nessun segmento valido da esportare.")
        if (req.generate_xml or not render) and (problem := _premiere_problem(video)):
            raise HTTPException(status_code=422, detail=problem)
        xml_path = output_path.with_name(f"{output_path.stem}_premiere.xml") if render else output_path
        targets = [output_path, *[output_path.with_suffix(".srt")] * req.generate_srt, *[xml_path] * (render and req.generate_xml)]
        if not req.overwrite and (existing := next((path for path in targets if path.exists()), None)):
            raise HTTPException(
                status_code=409,
                detail=f"Esiste già {existing.name} nella cartella scelta: Klipp non lo sovrascrive.",
            )
        target_width = max(2, video.width - video.width % 2)
        target_height = max(2, video.height - video.height % 2)
        # Zoom in on a clip that follows a pause, to hide the jump in the picture.
        zoom_after = round(0.3 * video.rate)
        zooms = [
            req.apply_zoom and index > 0 and clip.source_in - clips[index - 1].source_out >= zoom_after
            for index, clip in enumerate(clips)
        ]
        output_duration = clips[-1].end / video.rate

        # Write beside the target and only replace it after all requested files
        # have been generated successfully.
        def temp_output(suffix: str) -> Path:
            fd, name = tempfile.mkstemp(prefix=f".klipp-{output_path.stem}-", suffix=suffix, dir=output_path.parent)
            os.close(fd)
            path = Path(name)
            path.unlink(missing_ok=True)
            temp_paths.append(path)
            return path

        outputs: dict[str, tuple[Path, Path] | None] = {"video": None, "srt": None, "premiere_xml": None}
        if render:
            encoder = detect_hardware_config(target_width, target_height, float(video.rate))
            needed = _render_space(video, float(output_duration), encoder)
            if shutil.disk_usage(output_path.parent).free < needed:
                raise HTTPException(
                    status_code=507,
                    detail=f"Spazio su disco insufficiente: per questo video servono circa {needed / 1e9:.1f} GB "
                    "liberi nella cartella scelta.",
                )

            video_temp = temp_output(".mp4")
            _wait_for(_render_lock, "In coda per il rendering…")
            try:
                _render_with_fallback(
                    ffmpeg_executable(),
                    source_path,
                    video_temp,
                    clips,
                    zooms,
                    width=target_width,
                    height=target_height,
                    rate=video.rate,
                    video_start=video.video_start,
                    sample_rate=video.sample_rate,
                    output_duration=float(output_duration),
                    encoder=encoder,
                    threads=min(os.cpu_count() or 4, 8),
                    on_progress=lambda fraction: _set_job_state("Rendering video…", fraction),
                )
            finally:
                _render_lock.release()
            _raise_if_cancelled()
            outputs["video"] = (video_temp, output_path)
        if req.generate_srt:
            srt_temp = temp_output(".srt")
            generate_srt(
                [{"start": float(c.start / video.rate), "end": float(c.end / video.rate), "text": c.text} for c in clips],
                str(srt_temp),
            )
            outputs["srt"] = (srt_temp, output_path.with_suffix(".srt"))
        if req.generate_xml or not render:
            xml_temp = temp_output(".xml")
            export_premiere_xml(
                source_path.stem, str(source_path), video.rate, clips, str(xml_temp),
                width=video.width, height=video.height, frame_count=_frame_count(video),
                channels=video.channels, sample_rate=video.sample_rate,
            )
            outputs["premiere_xml"] = (xml_temp, xml_path)

        _set_job_state("Salvataggio file…", 0.98)
        for written in outputs.values():
            if written is not None:
                os.replace(*written)

        _set_job_state("Esportazione completata.", 1.0)
        return {
            "status": "success",
            "message": f"Esportazione completata.\n\n{output_path.parent}",
            "files": {name: str(written[1]) if written else None for name, written in outputs.items()},
        }
    except HTTPException:
        raise
    except JobCancelled:
        raise _cancelled_response() from None
    except Exception as exc:
        raise _failure("l'esportazione", exc) from exc
    finally:
        try:
            for path in temp_paths:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
        finally:
            _end_job(req.job_id)


def _exit_when_stdin_closes() -> None:
    # The desktop host holds the write end of our stdin for as long as it
    # runs, so EOF means it has exited or crashed without stopping us.
    while sys.stdin.buffer.read(1024):
        pass
    os._exit(0)


if __name__ == "__main__":
    import multiprocessing

    import uvicorn

    # In the frozen sidecar, helper processes started by multiprocessing (such
    # as its resource tracker) re-run this executable; without this call each
    # one would start a second server.
    multiprocessing.freeze_support()
    if os.environ.get("KLIPP_EXIT_ON_STDIN_EOF") == "1":
        threading.Thread(target=_exit_when_stdin_closes, daemon=True).start()
    # The server binds its own port, a free one unless KLIPP_PORT asks for
    # one, and tells the host which: a port the host reserved and released
    # could be taken by another process before the server bound it.
    listener = socket.socket()
    # As uvicorn did: a fixed port stays usable while the last run's
    # connections are in TIME_WAIT. Not on Windows, where the option lets a
    # second socket bind a port that is already in use.
    if os.name != "nt":
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", int(os.environ.get("KLIPP_PORT", "0"))))
    print(f"KLIPP_PORT={listener.getsockname()[1]}", flush=True)
    uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning")).run(sockets=[listener])
