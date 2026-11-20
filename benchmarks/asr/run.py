"""Measure transcription speed, accuracy and cut quality on a LibriVox reading.

Run from the repository root with the backend environment, one configuration
at a time so runs do not compete for the CPU:

    .venv/bin/python benchmarks/asr/run.py --model base --batch-size 4

Each run prints one JSON line and appends it to --output when given.
"""

import argparse
import hashlib
import json
import platform
import re
import resource
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "backend"))

from faster_whisper import decode_audio

import models
from engine import LOUDNESS_FRAME, SAMPLE_RATE, SemanticVideoEngine, loudness_envelope

AUDIO_URL = "https://www.archive.org/download/cuore_fg_librivox/cuore_01_deamicis_64kb.mp3"
AUDIO_SHA256 = "086a5a1011fcad4422712840bf3cdbae51af7e32a78dba1b7488ca386790341f"
# The recording opens with the LibriVox notice and the book title, which are
# not part of the reference text.
START = 26.0

# The editing styles of the app (frontend/src/App.tsx).
STYLES = {
    "dynamic": {"max_pause": 0.45, "pre_pad": 0.1, "post_pad": 0.2, "remove_fillers": True},
    "natural": {"max_pause": 0.9, "pre_pad": 0.18, "post_pad": 0.38, "remove_fillers": False},
}
MIN_PAUSE = 0.45


def fetch_audio(cache: Path) -> Path:
    path = cache / "cuore_01_deamicis_64kb.mp3"
    if not path.is_file():
        cache.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".part")
        urllib.request.urlretrieve(AUDIO_URL, partial)
        partial.rename(path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != AUDIO_SHA256:
        raise SystemExit(f"{path} does not match the benchmark recording; delete it to download it again.")
    return path


def words(text: str) -> list[str]:
    return re.findall(r"[a-zàèéìíòóùú]+", text.lower().replace("’", " ").replace("'", " "))


def word_error_rate(hypothesis: list[str], reference: list[str]) -> tuple[float, int]:
    """Edit distance against the best-matching start of the reference.

    The audio is cut at an arbitrary point, so the reference may end anywhere;
    returns the error rate and how many reference words were matched.
    """
    vocabulary = {word: index for index, word in enumerate(set(reference))}
    reference_ids = np.array([vocabulary[word] for word in reference])
    previous = np.arange(len(reference) + 1)
    offsets = np.arange(len(reference) + 1)
    for row, word in enumerate(hypothesis, start=1):
        mismatch = reference_ids != vocabulary.get(word, -1)
        best = np.empty_like(previous)
        best[0] = row
        best[1:] = np.minimum(previous[:-1] + mismatch, previous[1:] + 1)
        # Deletions run along the row: cost[j] = min over k <= j of best[k] + (j - k).
        previous = np.minimum.accumulate(best - offsets) + offsets
    end = int(np.argmin(previous))
    return float(previous[end]) / max(1, end), end


def speech_frames(loudness: np.ndarray) -> np.ndarray:
    """Frames the engine itself would treat as speech when fitting padding."""
    threshold = max(np.percentile(loudness, 10) * SemanticVideoEngine.SPEECH_ABOVE_FLOOR, SemanticVideoEngine.MIN_SPEECH_LEVEL)
    return loudness >= threshold


def pauses(speech: np.ndarray, min_length: float) -> list[tuple[int, int]]:
    runs, start = [], None
    for index, is_speech in enumerate(np.append(speech, True)):
        if not is_speech and start is None:
            start = index
        elif is_speech and start is not None:
            if (index - start) * LOUDNESS_FRAME >= min_length:
                runs.append((start, index))
            start = None
    return runs


def measure_cuts(transcript, duration, loudness, speech, real_pauses, style) -> dict:
    segments = SemanticVideoEngine.plan_cuts(transcript, duration, loudness=loudness, **style)
    kept = np.zeros(len(loudness), bool)
    for segment in segments:
        kept[int(segment["start"] / LOUDNESS_FRAME) : int(segment["end"] / LOUDNESS_FRAME)] = True
    energy = loudness**2
    boundaries = [
        int(time / LOUDNESS_FRAME)
        for segment in segments
        for time in (segment["start"], segment["end"])
        if 0.05 < time < duration - 0.05
    ]
    # A pause counts as handled when no more than the padding is left of it.
    cuttable = [(start, end) for start, end in real_pauses if (end - start) * LOUDNESS_FRAME > style["max_pause"]]
    padding = style["pre_pad"] + style["post_pad"] + 0.05
    left = [kept[start:end].sum() * LOUDNESS_FRAME for start, end in cuttable]
    return {
        "segments": len(segments),
        "kept": round(float(kept.mean()), 4),
        "speech_energy_lost": round(float(1 - energy[kept & speech].sum() / energy[speech].sum()), 5),
        "cuts_on_speech": int(sum(speech[min(b, len(speech) - 1)] for b in boundaries)),
        "cuts": len(boundaries),
        "pauses": len(cuttable),
        "pauses_shortened": int(sum(seconds <= padding for seconds in left)),
        "pause_silence_left_s": round(float(sum(left)), 1),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--model", choices=sorted(models.MODELS), help="a model the app ships, downloaded if needed")
    which.add_argument("--model-dir", type=Path, help="any CTranslate2 Whisper model folder")
    parser.add_argument("--batch-size", type=int, help="decode this many speech chunks at a time")
    parser.add_argument("--seconds", type=float, default=600, help="length of audio to transcribe")
    parser.add_argument("--cache", type=Path, default=HERE / ".cache", help="where the recording is kept")
    parser.add_argument("--output", type=Path, help="JSON lines file to append the result to")
    args = parser.parse_args()

    model_dir = args.model_dir or models.ensure_model(args.model)
    audio = decode_audio(str(fetch_audio(args.cache)), sampling_rate=SAMPLE_RATE)
    audio = audio[int(START * SAMPLE_RATE) : int((START + args.seconds) * SAMPLE_RATE)]
    duration = len(audio) / SAMPLE_RATE

    SemanticVideoEngine._load_model(str(model_dir))
    started = time.perf_counter()
    transcript = SemanticVideoEngine.transcribe(audio, str(model_dir), language="it", batch_size=args.batch_size)
    elapsed = time.perf_counter() - started
    # ru_maxrss is in bytes on macOS and in kilobytes on Linux.
    peak_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1e6 if sys.platform == "darwin" else 1e3)

    hypothesis = [w for segment in transcript for word in segment for w in words(word.text)]
    error_rate, matched = word_error_rate(hypothesis, words(HERE.joinpath("reference.txt").read_text(encoding="utf-8")))
    loudness = loudness_envelope(audio)
    speech = speech_frames(loudness)
    real_pauses = pauses(speech, MIN_PAUSE)

    result = {
        "model": args.model or model_dir.name,
        "batch_size": args.batch_size,
        "audio_s": duration,
        "transcribe_s": round(elapsed, 1),
        "realtime_x": round(duration / elapsed, 1),
        "peak_rss_mb": round(peak_rss),
        "words": len(hypothesis),
        "reference_words": matched,
        "wer": round(error_rate, 4),
        "cuts": {
            name: measure_cuts(transcript, duration, loudness, speech, real_pauses, style)
            for name, style in STYLES.items()
        },
        "platform": platform.platform(),
    }
    line = json.dumps(result)
    print(line)
    if args.output:
        with open(args.output, "a", encoding="utf-8") as output:
            output.write(line + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
