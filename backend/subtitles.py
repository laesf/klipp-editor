"""SRT subtitle generation."""

# The usual broadcast and platform limits for a readable subtitle.
MAX_LINE = 42
MAX_LINES = 2


def generate_srt(segments, output_path):
    """Write an SRT file from segments timed on the edited timeline."""
    cues = [cue for seg in segments for cue in _cues(seg["start"], seg["end"], str(seg.get("text", "")))]
    with open(output_path, "w", encoding="utf-8") as f:
        for i, (start, end, text) in enumerate(cues, start=1):
            f.write(f"{i}\n{_seconds_to_srt_time(start)} --> {_seconds_to_srt_time(end)}\n{text}\n\n")


def _cues(start, end, text):
    lines = []
    for word in text.split():
        if lines and len(lines[-1]) + 1 + len(word) <= MAX_LINE:
            lines[-1] += " " + word
        else:
            lines.append(word)
    blocks = ["\n".join(lines[i:i + MAX_LINES]) for i in range(0, len(lines), MAX_LINES)]
    # Word timings do not reach the export, and a segment is continuous
    # speech once its pauses are cut, so each block gets its share of the
    # segment in proportion to its characters.
    total = sum(len(block) for block in blocks)
    done = 0
    for block in blocks:
        cue_start = start + (end - start) * done / total
        done += len(block)
        yield cue_start, start + (end - start) * done / total, block


def _seconds_to_srt_time(seconds):
    total_ms = max(0, int(round(float(seconds) * 1000)))
    total_seconds, ms = divmod(total_ms, 1000)
    total_minutes, s = divmod(total_seconds, 60)
    h, m = divmod(total_minutes, 60)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
