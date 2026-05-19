import os
import gc
import tempfile
from typing import List
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import signal

# Librerie Video/Audio
from moviepy import VideoFileClip, concatenate_videoclips
from moviepy.video.fx import Resize, Crop
from moviepy.audio.fx import AudioFadeIn, AudioFadeOut

from engine import SemanticVideoEngine
from subtitles import generate_srt
from nle_export import export_premiere_xml

app = FastAPI()

# Inizializzazione della variabile globale
current_progress = 0.0
current_status = "Inattivo"

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], 
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# MODELLI DATI
class AnalyzeRequest(BaseModel):
    video_path: str
    language: str
    model_size: str
    remove_fillers: bool
    max_pause: float
    pre_pad: float
    post_pad: float

class Segment(BaseModel):
    id: int
    start: float
    end: float
    text: str
    selected: bool

class ExportRequest(BaseModel):
    video_path: str
    export_path: str
    segments: List[Segment]
    generate_srt: bool
    generate_xml: bool
    apply_zoom: bool

def detect_hardware_config():
    """
    Individua il sistema operativo e l'hardware disponibile per selezionare
    il miglior codec H.264 accelerato via GPU.
    """
    sys_platform = platform.system()
    
    # Se si è su macOS, si usa VideoToolbox nativo di Apple
    if sys_platform == "Darwin":
        return {
            "codec": "h264_videotoolbox",
            "bitrate": "8000k",
            "ffmpeg_params": ["-pix_fmt", "yuv420p", "-movflags", "+faststart"]
        }
        
    # Configurazione di riserva standard (CPU) per Windows e Linux
    cpu_fallback = {
        "codec": "libx264",
        "preset": "medium",
        "ffmpeg_params": ["-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
    }
    
    # 2. Per Windows e Linux, si interroga FFmpeg per capire che GPU è installata
    try:
        import subprocess
        import imageio_ffmpeg
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        
        # Si chiede a FFmpeg la lista dei codec supportati dal pc
        res = subprocess.run([ffmpeg_exe, "-encoders"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=2)
        available_encoders = res.stdout
        
        # Test NVIDIA NVENC
        if "h264_nvenc" in available_encoders:
            return {
                "codec": "h264_nvenc",
                "bitrate": "8000k",
                "ffmpeg_params": ["-pix_fmt", "yuv420p", "-movflags", "+faststart"]
            }
        
        # Test AMD AMF
        elif "h264_amf" in available_encoders and sys_platform == "Windows":
            return {
                "codec": "h264_amf",
                "bitrate": "8000k",
                "ffmpeg_params": ["-pix_fmt", "yuv420p", "-movflags", "+faststart"]
            }
            
        # Test Intel QuickSync
        elif "h264_qsv" in available_encoders:
            return {
                "codec": "h264_qsv",
                "bitrate": "8000k",
                "ffmpeg_params": ["-pix_fmt", "yuv420p", "-movflags", "+faststart"]
            }
            
    except Exception:
        pass # Se il controllo fallisce, si usa la CPU
        
    return cpu_fallback

# ENDPOINT 1: ANALYZE 
@app.post("/analyze")
async def analyze_video(req: AnalyzeRequest):
    # 1. Si usereanno le variabili globali dello stato
    global current_status, current_progress
    current_progress = 0.0
    current_status = "Inizializzazione modello Whisper IA (Download al primo avvio, attendere...)"

    temp_dir = tempfile.mkdtemp()
    temp_audio = os.path.join(temp_dir, "temp_extracted_audio.wav")
    
    video = None
    try:
        video = VideoFileClip(req.video_path)
        if video.audio is None:
            raise HTTPException(status_code=400, detail="Il video non contiene traccia audio.")

        # Estrazione traccia audio temporanea
        video.audio.write_audiofile(temp_audio, fps=16000, nbytes=2, ffmpeg_params=["-ac", "1"], logger=None)
        lang_code = "auto" if req.language == "Auto-detect" else req.language[:2].lower()

        # 2. Si cambia lo stato subito prima del calcolo dell'IA
        current_status = "Analisi audio e trascrizione intelligente in corso..."

        # Chiama il SemanticVideoEngine
        raw_segments = SemanticVideoEngine.calculate_smart_cuts(
            audio_path=temp_audio,
            model_size=req.model_size,
            language=lang_code,
            remove_fillers=req.remove_fillers,
            max_pause=req.max_pause,
            pre_pad=req.pre_pad,
            post_pad=req.post_pad
        )

        react_segments = [
            {"id": i + 1, "start": seg["start"], "end": seg["end"], "text": seg["text"], "selected": True}
            for i, seg in enumerate(raw_segments)
        ]

        # 3. Si reimposta lo stato a Inattivo prima di mandare i dati a React
        current_status = "Inattivo"
        return {"segments": react_segments}

    except Exception as e:
        current_status = "Inattivo" # In caso di errore si resetta lo stato
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if video: video.close()
        try:
            if os.path.exists(temp_audio): os.remove(temp_audio)
            os.rmdir(temp_dir)
        except:
            pass
        gc.collect()

# ENDPOINT 2: PROGRESS 
@app.get("/progress")
async def get_progress():
    """
    Ritorna la stat. progresso attuale del rendering calcolato da MoviePy
    """
    global current_progress, current_status
    return {"progress": current_progress,
            "status": current_status
    }

# ENDPOINT 3: SHUTDOWN 
@app.post("/shutdown")
async def shutdown_server():
    """
    Arresta il server, dando prima il tempo a FastAPI
    di inviare la risposta HTTP di conferma a Tauri.
    """
    import threading
    import time
    import os

    def self_destruct():
        time.sleep(0.15)  # 150 millisecondi per risposta HTTP
        os._exit(0)       # Arresta uvicorn e ripulisce le risorse

    # Si avvia il timer di spegnimento in background
    threading.Thread(target=self_destruct, daemon=True).start()
    return {"status": "shutdown_initiated"}

# ENDPOINT 4: EXPORT
@app.post("/export")
async def export_video(req: ExportRequest):
    global current_status
    current_status = "Rendering video definitivo e ottimizzazione hardware..."
    
    video = None
    clips = []
    final_video = None
    montage_segments = []
    
    selected_segments = [s for s in req.segments if s.selected]
    if not selected_segments:
        raise HTTPException(status_code=400, detail="Nessun segmento selezionato.")

    try:
        video = VideoFileClip(req.video_path)
        current_time = 0.0
        prev_original_end = 0.0

        for i, seg in enumerate(selected_segments):
            start_sec = seg.start
            end_sec = min(video.duration, seg.end)
            if start_sec >= video.duration or start_sec >= end_sec:
                continue

            subclip = video.subclipped(start_sec, end_sec)
            clip_dur = subclip.duration
            gap_from_prev = start_sec - prev_original_end

            # Logica Smart Zoom
            if req.apply_zoom and i > 0 and gap_from_prev >= 0.3:
                w, h = subclip.size
                w, h = w - (w % 2), h - (h % 2)
                zoomed = subclip.with_effects([Resize(1.12)])
                subclip = zoomed.with_effects([
                    Crop(x_center=zoomed.w/2, y_center=zoomed.h/2, width=w, height=h)
                ])
            prev_original_end = end_sec

            # Dissolvenze audio 
            if subclip.audio is not None:
                fade_dur = 0.015
                subclip = subclip.with_audio(subclip.audio.with_effects(
                    [AudioFadeIn(fade_dur), AudioFadeOut(fade_dur)]))

            clips.append(subclip)

            # Preparazione dati per SRT e XML
            montage_segments.append({
                "start": current_time, "end": current_time + clip_dur, "text": seg.text,
                "master_start": start_sec, "master_end": end_sec,
                "timeline_start": current_time, "timeline_end": current_time + clip_dur,
            })
            current_time += clip_dur

        # RENDERING FINALE
        final_video = concatenate_videoclips(clips, method="chain")
        
        output_name = req.export_path

        global current_progress
        current_progress = 0.0

        def render_callback(fraction, elapsed, eta_seconds):
            global current_progress
            current_progress = fraction

        logger = RenderLogger(render_callback)

        # Configurazione base per tutti gli os
        write_kwargs = {
            "audio_codec": "aac",
            "audio_bitrate": "192k",
            "fps": video.fps,
            "threads": os.cpu_count() or 4,
            "logger": logger
        }

        # Rileva automaticamente l'hardware
        best_hw_config = detect_hardware_config()
        write_kwargs.update(best_hw_config)

        # Avvia il rendering sfruttando la GPU
        final_video.write_videofile(output_name, **write_kwargs)

        # Esportazione Sottotitoli
        if req.generate_srt:
            srt_path = os.path.splitext(output_name)[0] + ".srt"
            generate_srt(montage_segments, srt_path)
            
        # Genera l'XML solo se richiesto da React
        if req.generate_xml:
            xml_path = os.path.splitext(output_name)[0] + "_premiere.xml"
            export_premiere_xml("Klipp Sequence", req.video_path, video.fps, montage_segments, xml_path)

        current_status = "Inattivo"
        return {"status": "success", "message": f"Elaborazione completata!\nFile salvati in:\n{os.path.dirname(output_name)}"}

    except Exception as e:
        current_status = "Inattivo"
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if video: video.close()
        for c in clips:
            try: c.close()
            except: pass
        if final_video:
            try: final_video.close()
            except: pass
        gc.collect()
        
if __name__ == "__main__":
    import uvicorn
    import sys
    
    # Di base usa la 8000, ma se Rust passa un'altra porta come argomento, usa quella
    port = 8000
    if len(sys.argv) > 1:
        try:
            port = int(sys.argv[1])
        except ValueError:
            pass
            
    # reload=False. In produzione il codice è statico e immutabile
    uvicorn.run(app, host="127.0.0.1", port=8000)