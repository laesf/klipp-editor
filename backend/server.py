"""Local API used by the Klipp desktop application."""

import gc
import os
import platform
import secrets
import subprocess
import sys
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Literal

import av
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from faster_whisper import decode_audio
import numpy as np
from pydantic import BaseModel, Field

from engine import SAMPLE_RATE, JobCancelled, SemanticVideoEngine, Transcript, loudness_envelope
from media import MediaInfo, probe
import models
from nle_export import export_premiere_xml
from subtitles import generate_srt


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

_job_lock = threading.Lock()
_state_lock = threading.Lock()
_cancel_requested = threading.Event()
_current_progress: float | None = 0.0
_current_status = "Inizializzazione"

# Transcripts of recently analysed files, so trying another editing style on
# the same video does not run the model again. Only touched while a job holds
# _job_lock.
_TRANSCRIPT_CACHE_SIZE = 8

# Measured on ten minutes of read Italian on an M1 Pro: decoding four speech
# chunks at a time roughly halves transcription time with the same accuracy
# and cuts for these models. Medium only gained 30 % and shortened fewer real
# pauses (34 of 48 against 42), so it keeps decoding sequentially.
_BATCH_SIZES = {"tiny": 4, "base": 4, "small": 4}
_transcripts: OrderedDict[tuple, tuple[Transcript, float, np.ndarray]] = OrderedDict()


def _set_job_state(status: str, progress: float | None = None) -> None:
    global _current_status, _current_progress
    with _state_lock:
        _current_status = status
        if progress is not None:
            _current_progress = max(0.0, min(1.0, progress))


def _set_indeterminate_state(status: str) -> None:
    global _current_status, _current_progress
    with _state_lock:
        _current_status = status
        _current_progress = None


def _begin_job(status: str) -> None:
    if not _job_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Un'altra elaborazione è già in corso.")
    _cancel_requested.clear()
    _set_job_state(status, 0.0)


def _end_job() -> None:
    _set_job_state("Inattivo", 0.0)
    _job_lock.release()


def _raise_if_cancelled() -> None:
    if _cancel_requested.is_set():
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


class AnalyzeRequest(BaseModel):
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
    video_path: str = Field(min_length=1, max_length=4096)
    export_path: str = Field(min_length=1, max_length=4096)
    segments: list[Segment] = Field(min_length=1, max_length=100000)
    generate_srt: bool
    generate_xml: bool
    apply_zoom: bool


def _input_video(path_value: str) -> Path:
    path = Path(path_value).expanduser().resolve()
    if path.suffix.lower() not in {".mp4", ".mov", ".mkv"}:
        raise HTTPException(status_code=400, detail="Formato video non supportato.")
    if not path.is_file():
        raise HTTPException(status_code=400, detail="Il file video non esiste o non è accessibile.")
    return path


def _output_video(path_value: str, source: Path) -> Path:
    path = Path(path_value).expanduser().resolve()
    if path.suffix.lower() != ".mp4":
        raise HTTPException(status_code=400, detail="Scegli un percorso di esportazione .mp4.")
    if path == source:
        raise HTTPException(status_code=400, detail="Il file esportato non può sovrascrivere il video originale.")
    if not path.parent.is_dir():
        raise HTTPException(status_code=400, detail="La cartella di destinazione non esiste.")
    return path


def _media_info(path: Path) -> MediaInfo:
    try:
        info = probe(path)
    except (av.FFmpegError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="Il video non è leggibile o è danneggiato.") from exc
    if info.fps <= 0 or info.duration <= 0:
        raise HTTPException(status_code=422, detail="Il video non ha durata o frame rate validi.")
    if not info.has_audio:
        raise HTTPException(status_code=400, detail="Il video non contiene una traccia audio.")
    return info


def _transcript_key(path: Path, req: AnalyzeRequest) -> tuple:
    stat = path.stat()
    return (str(path), stat.st_size, stat.st_mtime_ns, req.model_size, req.language)


def _transcribe(path: Path, req: AnalyzeRequest) -> tuple[Transcript, float, np.ndarray]:
    key = _transcript_key(path, req)
    if key in _transcripts:
        _transcripts.move_to_end(key)
        return _transcripts[key]

    model_size = models.MODELS[req.model_size].size / 1e6

    def report_download(fraction: float) -> None:
        _set_job_state(f"Download del modello vocale: {fraction * model_size:.0f} di {model_size:.0f} MB…", fraction)

    if not models.is_installed(req.model_size):
        report_download(0.0)
    model_dir = models.ensure_model(req.model_size, should_cancel=_cancel_requested.is_set, on_progress=report_download)
    _set_job_state("Estrazione audio…", 0.05)
    audio = decode_audio(str(path), sampling_rate=SAMPLE_RATE)
    _raise_if_cancelled()
    _set_indeterminate_state("Caricamento del modello vocale…")
    transcript = SemanticVideoEngine.transcribe(
        audio,
        str(model_dir),
        language=_language_code(req.language),
        should_cancel=_cancel_requested.is_set,
        on_progress=lambda fraction: _set_job_state("Trascrizione…", 0.1 + 0.85 * fraction),
        batch_size=_BATCH_SIZES.get(req.model_size),
    )
    _transcripts[key] = (transcript, len(audio) / SAMPLE_RATE, loudness_envelope(audio))
    if len(_transcripts) > _TRANSCRIPT_CACHE_SIZE:
        _transcripts.popitem(last=False)
    return _transcripts[key]


def _language_code(language: str) -> str:
    return {"Italiano": "it", "English": "en", "Auto-detect": "auto"}[language]


def _software_encoder_config() -> dict:
    return {
        "codec": "libx264",
        "preset": "medium",
        "ffmpeg_params": ["-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart"],
    }


def detect_hardware_config(width: int = 1920, height: int = 1080, fps: float = 30.0) -> dict:
    """Choose an encoder present in the bundled FFmpeg; rendering has a CPU fallback."""
    # Keep a similar bits-per-pixel budget across common resolutions instead
    # of using one low bitrate for both HD and 4K exports.
    bitrate_kbps = max(3000, min(50000, int(round(width * height * fps * 0.12 / 1000))))
    bitrate = f"{bitrate_kbps}k"
    try:
        import imageio_ffmpeg

        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        result = subprocess.run(
            [ffmpeg_exe, "-hide_banner", "-encoders"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=5,
            check=False,
        )
        encoders = result.stdout
    except Exception:
        return _software_encoder_config()

    candidates = []
    if platform.system() == "Darwin":
        candidates.append(("h264_videotoolbox", {"bitrate": bitrate}))
    if platform.system() == "Windows":
        candidates.extend(
            [
                ("h264_nvenc", {"bitrate": bitrate}),
                ("h264_amf", {"bitrate": bitrate}),
                ("h264_qsv", {"bitrate": bitrate}),
            ]
        )
    for codec, options in candidates:
        if codec in encoders:
            return {
                "codec": codec,
                **options,
                "ffmpeg_params": ["-pix_fmt", "yuv420p", "-movflags", "+faststart"],
            }
    return _software_encoder_config()


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/analyze")
def analyze_video(req: AnalyzeRequest):
    _begin_job("Preparazione video…")
    try:
        video_path = _input_video(req.video_path)
        _media_info(video_path)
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
        raise HTTPException(status_code=500, detail=f"Errore durante l'analisi: {exc}") from exc
    finally:
        gc.collect()
        _end_job()


@app.get("/progress")
def get_progress():
    with _state_lock:
        return {"progress": _current_progress, "status": _current_status}


@app.post("/cancel")
def cancel_job():
    if not _job_lock.locked():
        return {"cancelled": False}
    _cancel_requested.set()
    _set_job_state("Annullamento…")
    return {"cancelled": True}


def _ffmpeg_filter_number(value: float) -> str:
    return f"{float(value):.6f}"


# Every decoded frame passes through each trim branch of a filter graph, so one
# graph over the whole timeline slows down with the number of cuts: an hour
# long source with 400 cuts rendered slower than real time. The timeline is
# rendered in chunks that each seek to their part of the source instead, and
# the chunks are joined without encoding the video again.
_SEGMENTS_PER_CHUNK = 16


def _run_ffmpeg(command: list[str], output_path: Path, duration: float, on_progress) -> None:
    """Run FFmpeg, reporting progress as a fraction of ``duration`` seconds of output."""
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
        try:
            assert process.stdout is not None
            for line in process.stdout:
                if _cancel_requested.is_set():
                    raise JobCancelled
                key, separator, value = line.strip().partition("=")
                if separator and key == "out_time_ms":
                    try:
                        on_progress(int(value) / (duration * 1_000_000))
                    except (ValueError, ZeroDivisionError):
                        pass
                elif separator and key == "progress" and value == "end":
                    on_progress(1.0)
            return_code = process.wait()
        except BaseException:
            process.kill()
            process.wait()
            raise

        if return_code:
            error_log.seek(0)
            error = error_log.read()[-4000:].strip()
            raise RuntimeError(error or f"FFmpeg si è chiuso con codice {return_code}.")


def _render_chunk(
    ffmpeg_exe: str,
    source_path: Path,
    output_path: Path,
    segments: list[dict],
    *,
    width: int,
    height: int,
    fps: float,
    encoder: dict,
    threads: int,
    on_progress,
) -> None:
    """Render consecutive segments to a QuickTime file with uncompressed audio."""
    window_start = segments[0]["master_start"]
    window_end = segments[-1]["master_end"]
    filters = []
    concat_inputs = []
    for index, segment in enumerate(segments):
        start = _ffmpeg_filter_number(segment["master_start"] - window_start)
        end = _ffmpeg_filter_number(segment["master_end"] - window_start)
        duration = max(0.01, segment["master_end"] - segment["master_start"])
        video_filter = (
            f"[0:v:0]trim=start={start}:end={end},setpts=PTS-STARTPTS,"
        )
        if segment["zoom"]:
            video_filter += (
                f"scale=ceil(iw*1.12/2)*2:ceil(ih*1.12/2)*2:flags=lanczos,"
            )
        video_filter += (
            f"crop={width}:{height}:floor((iw-{width})/2):floor((ih-{height})/2),"
            f"setsar=1,format=yuv420p[v{index}]"
        )
        filters.append(video_filter)

        fade = min(0.015, duration / 2)
        fade_start = max(0.0, duration - fade)
        audio_filter = (
            f"[0:a:0]atrim=start={start}:end={end},asetpts=PTS-STARTPTS,"
            f"afade=t=in:st=0:d={_ffmpeg_filter_number(fade)},"
            f"afade=t=out:st={_ffmpeg_filter_number(fade_start)}:d={_ffmpeg_filter_number(fade)}[a{index}]"
        )
        filters.append(audio_filter)
        concat_inputs.extend([f"[v{index}]", f"[a{index}]"])

    filters.append(
        "".join(concat_inputs)
        + f"concat=n={len(segments)}:v=1:a=1[vout][aout]"
    )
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
        command.extend(["-c:a", "pcm_s16le", "-r", str(fps), "-fps_mode", "cfr", "-threads", str(threads)])
        chunk_duration = sum(segment["master_end"] - segment["master_start"] for segment in segments)
        _run_ffmpeg(command, output_path, chunk_duration, on_progress)
    finally:
        if filter_path is not None:
            filter_path.unlink(missing_ok=True)


def _run_ffmpeg_render(
    ffmpeg_exe: str,
    source_path: Path,
    output_path: Path,
    segments: list[dict],
    *,
    width: int,
    height: int,
    fps: float,
    output_duration: float,
    encoder: dict,
    threads: int,
    on_progress,
) -> None:
    chunks = [segments[i : i + _SEGMENTS_PER_CHUNK] for i in range(0, len(segments), _SEGMENTS_PER_CHUNK)]
    with tempfile.TemporaryDirectory(prefix=".klipp-render-", dir=output_path.parent) as temp_dir:
        parts = []
        rendered = 0.0
        for index, chunk in enumerate(chunks):
            part = Path(temp_dir) / f"part-{index:04d}.mov"
            chunk_duration = sum(segment["master_end"] - segment["master_start"] for segment in chunk)
            _render_chunk(
                ffmpeg_exe,
                source_path,
                part,
                chunk,
                width=width,
                height=height,
                fps=fps,
                encoder=encoder,
                threads=threads,
                on_progress=lambda fraction, done=rendered, length=chunk_duration: on_progress(
                    0.97 * (done + fraction * length) / output_duration
                ),
            )
            parts.append(part)
            rendered += chunk_duration

        playlist = Path(temp_dir) / "parts.txt"
        playlist.write_text(
            "".join("file '{}'\n".format(part.as_posix().replace("'", "'\\''")) for part in parts),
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
            "192k",
            "-movflags",
            "+faststart",
        ]
        _run_ffmpeg(command, output_path, output_duration, lambda fraction: on_progress(0.97 + 0.03 * fraction))


def _render_with_fallback(
    ffmpeg_exe: str,
    source_path: Path,
    output_path: Path,
    segments: list[dict],
    *,
    width: int,
    height: int,
    fps: float,
    output_duration: float,
    threads: int,
    on_progress,
) -> None:
    encoder = detect_hardware_config(width, height, fps)
    try:
        _run_ffmpeg_render(
            ffmpeg_exe,
            source_path,
            output_path,
            segments,
            width=width,
            height=height,
            fps=fps,
            output_duration=output_duration,
            encoder=encoder,
            threads=threads,
            on_progress=on_progress,
        )
    except JobCancelled:
        raise
    except Exception:
        if encoder["codec"] == "libx264":
            raise
        output_path.unlink(missing_ok=True)
        _run_ffmpeg_render(
            ffmpeg_exe,
            source_path,
            output_path,
            segments,
            width=width,
            height=height,
            fps=fps,
            output_duration=output_duration,
            encoder=_software_encoder_config(),
            threads=threads,
            on_progress=on_progress,
        )


@app.post("/export")
def export_video(req: ExportRequest):
    _begin_job("Preparazione esportazione…")
    temp_paths: list[Path] = []
    try:
        source_path = _input_video(req.video_path)
        output_path = _output_video(req.export_path, source_path)
        selected = sorted((s for s in req.segments if s.selected), key=lambda s: (s.start, s.end))
        if not selected:
            raise HTTPException(status_code=400, detail="Seleziona almeno un segmento da esportare.")

        video = _media_info(source_path)

        current_time = 0.0
        previous_source_end = 0.0
        montage_segments = []
        target_width = max(2, video.width - video.width % 2)
        target_height = max(2, video.height - video.height % 2)

        for segment in selected:
            start = max(0.0, float(segment.start))
            end = min(video.duration, float(segment.end))
            if start >= video.duration or start >= end:
                continue
            if montage_segments and start < previous_source_end - 0.001:
                raise HTTPException(status_code=422, detail="I segmenti selezionati si sovrappongono.")

            gap_from_previous = start - previous_source_end
            zoom = req.apply_zoom and bool(montage_segments) and gap_from_previous >= 0.3
            clip_duration = end - start
            montage_segments.append(
                {
                    "start": current_time,
                    "end": current_time + clip_duration,
                    "text": " ".join(segment.text.split()),
                    "master_start": start,
                    "master_end": end,
                    "timeline_start": current_time,
                    "timeline_end": current_time + clip_duration,
                    "zoom": zoom,
                }
            )
            current_time += clip_duration
            previous_source_end = end

        if not montage_segments:
            raise HTTPException(status_code=400, detail="Nessun segmento valido da esportare.")

        def render_callback(fraction):
            _set_job_state("Rendering video…", fraction)

        import imageio_ffmpeg

        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        render_threads = min(os.cpu_count() or 4, 8)

        # Render beside the target and only replace it after all requested files
        # have been generated successfully.
        def temp_output(suffix: str) -> Path:
            fd, name = tempfile.mkstemp(prefix=f".{output_path.stem}-", suffix=suffix, dir=output_path.parent)
            os.close(fd)
            path = Path(name)
            path.unlink(missing_ok=True)
            temp_paths.append(path)
            return path

        video_temp = temp_output(".mp4")
        _render_with_fallback(
            ffmpeg_exe,
            source_path,
            video_temp,
            montage_segments,
            width=target_width,
            height=target_height,
            fps=video.fps,
            output_duration=current_time,
            threads=render_threads,
            on_progress=render_callback,
        )
        _raise_if_cancelled()

        srt_temp = None
        xml_temp = None
        if req.generate_srt:
            srt_temp = temp_output(".srt")
            generate_srt(montage_segments, str(srt_temp))
        if req.generate_xml:
            xml_temp = temp_output(".xml")
            export_premiere_xml(
                "Klipp Sequence", str(source_path), video.fps, montage_segments, str(xml_temp),
                width=target_width, height=target_height, duration=video.duration,
                has_audio=True,
            )

        _set_job_state("Salvataggio file…", 0.98)
        os.replace(video_temp, output_path)
        if srt_temp is not None:
            os.replace(srt_temp, output_path.with_suffix(".srt"))
        if xml_temp is not None:
            os.replace(xml_temp, output_path.with_name(f"{output_path.stem}_premiere.xml"))

        _set_job_state("Esportazione completata.", 1.0)
        return {
            "status": "success",
            "message": f"Esportazione completata.\n\n{output_path.parent}",
            "files": {
                "video": str(output_path),
                "srt": str(output_path.with_suffix(".srt")) if req.generate_srt else None,
                "premiere_xml": str(output_path.with_name(f"{output_path.stem}_premiere.xml")) if req.generate_xml else None,
            },
        }
    except HTTPException:
        raise
    except JobCancelled:
        raise _cancelled_response() from None
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Errore durante l'esportazione: {exc}") from exc
    finally:
        try:
            for path in temp_paths:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
        finally:
            _end_job()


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
    port = int(os.environ.get("KLIPP_PORT", "8000"))
    uvicorn.run(app, host="127.0.0.1", port=port, access_log=False, log_level="warning")
