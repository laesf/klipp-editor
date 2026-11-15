"""Generazione sottotitoli SRT."""

def generate_srt(segments, output_path):
    """
    segments: lista di dict con 'start', 'end', 'text' (timeline montata).
    """
    with open(output_path, "w", encoding="utf-8") as f:
        for i, seg in enumerate(segments, start=1):
            start_ts = _seconds_to_srt_time(seg["start"])
            end_ts = _seconds_to_srt_time(seg["end"])
            text = " ".join(str(seg.get("text", "")).split())
            f.write(f"{i}\n{start_ts} --> {end_ts}\n{text}\n\n")

def _seconds_to_srt_time(seconds):
    total_ms = max(0, int(round(float(seconds) * 1000)))
    total_seconds, ms = divmod(total_ms, 1000)
    total_minutes, s = divmod(total_seconds, 60)
    h, m = divmod(total_minutes, 60)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
