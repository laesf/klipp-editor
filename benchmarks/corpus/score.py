"""Score Klipp's cuts on real recordings against what a person marked.

Not run automatically: the recordings stay outside the repository. The
corpus folder holds the videos and, for each, an Audacity label file with
the same name in ``labels/`` (``talk.mp4`` <-> ``labels/talk.txt``; File >
Export > Export Labels). Each label is ``start<TAB>end<TAB>text`` and its
text starts with a letter:

    P  a false start or retake Klipp should remove
    F  a filler ("ehm", "mm") Klipp should remove
    K  speech Klipp must keep, such as a repetition said on purpose

Run from the repository root with the backend environment, one model and
editing style at a time (the styles are the app's presets):

    .venv/bin/python benchmarks/corpus/score.py <corpus> --model base --style dynamic --output base-dynamic.json

A label counts as removed when the edit drops at least half of it, and a K
label as damaged when the edit drops more than a tenth of it. Pauses are
measured on the audio of the edit: stretches 30 dB below the speech level,
which is the 90th percentile of the loudness. Every miss is listed with its
time, so it can be checked by ear.
"""

import argparse
import json
import platform
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

import engine  # noqa: E402
import server  # noqa: E402

# The app's presets (frontend/src/App.tsx, EDITING_STYLES).
STYLES = {
    "natural": {"max_pause": 0.9, "pre_pad": 0.18, "post_pad": 0.38, "remove_fillers": False},
    "dynamic": {"max_pause": 0.45, "pre_pad": 0.1, "post_pad": 0.2, "remove_fillers": True},
}
VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv"}
REMOVED, DAMAGED = 0.5, 0.1
SILENCE_DB, WINDOW = 30.0, 0.01


def read_labels(path: Path) -> list[tuple[float, float, str, str]]:
    labels = []
    for line in path.read_text(encoding="utf-8").splitlines():
        fields = line.split("\t")
        if len(fields) < 3 or not fields[2].strip():
            continue
        kind = fields[2].strip()[0].upper()
        if kind in "PFK":
            labels.append((float(fields[0]), float(fields[1]), kind, fields[2].strip()))
    return labels


def overlap(start: float, end: float, spans: list[tuple[float, float]]) -> float:
    return sum(max(0.0, min(end, b) - max(start, a)) for a, b in spans)


def kept_pauses(samples: np.ndarray, rate: int, spans: list[tuple[float, float]], limit: float) -> list[tuple[float, float]]:
    """Silences longer than ``limit`` inside the kept spans, in source time."""
    step = int(rate * WINDOW)
    frames = samples[: len(samples) // step * step].reshape(-1, step)
    loudness = 20 * np.log10(np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1)) + 1e-9)
    quiet = loudness < np.percentile(loudness, 90) - SILENCE_DB
    pauses = []
    for start, end in spans:
        first, last = int(start / WINDOW), min(int(end / WINDOW), len(quiet))
        run_start = None
        for index in range(first, last + 1):
            silent = index < last and quiet[index]
            if silent and run_start is None:
                run_start = index
            elif not silent and run_start is not None:
                if (index - run_start) * WINDOW > limit:
                    pauses.append((run_start * WINDOW, index * WINDOW))
                run_start = None
    return pauses


def score(client: TestClient, video: Path, labels: list, settings: dict) -> dict:
    began = time.monotonic()
    response = client.post("/analyze", json={"job_id": f"corpus-{video.stem}", "video_path": str(video), **settings})
    if response.status_code != 200:
        return {"video": video.name, "error": response.json().get("detail")}
    spans = [(s["start"], s["end"]) for s in response.json()["segments"]]
    samples, rate = engine.decode_audio(str(video)), 16000
    length = len(samples) / rate
    result = {
        "video": video.name,
        "seconds": round(length, 1),
        "analysis_seconds": round(time.monotonic() - began, 1),
        "kept_seconds": round(sum(b - a for a, b in spans), 1),
        "segments": len(spans),
    }
    misses = []
    for kind, name in (("P", "false_starts"), ("F", "fillers"), ("K", "keep")):
        marked = [label for label in labels if label[2] == kind]
        hits = 0
        for start, end, _, text in marked:
            dropped = 1 - overlap(start, end, spans) / max(end - start, 1e-6)
            ok = dropped < DAMAGED if kind == "K" else dropped >= REMOVED
            hits += ok
            if not ok:
                misses.append({"kind": kind, "start": round(start, 2), "end": round(end, 2), "text": text, "dropped": round(dropped, 2)})
        result[name] = {"marked": len(marked), ("intact" if kind == "K" else "removed"): hits}
    pauses = kept_pauses(samples, rate, spans, 2 * settings["max_pause"])
    result["kept_pauses_over_twice_the_limit"] = [[round(a, 2), round(b, 2)] for a, b in pauses]
    result["misses"] = misses
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("corpus", type=Path)
    parser.add_argument("--model", default="base", choices=["tiny", "base", "small", "medium"])
    parser.add_argument("--style", default="dynamic", choices=sorted(STYLES))
    parser.add_argument("--language", default="Italiano", choices=["Auto-detect", "Italiano", "English"])
    parser.add_argument("--output", type=Path, help="write the results as JSON")
    args = parser.parse_args()

    videos = sorted(p for p in args.corpus.iterdir() if p.suffix.lower() in VIDEO_SUFFIXES)
    pairs = [(v, args.corpus / "labels" / f"{v.stem}.txt") for v in videos]
    missing = [v.name for v, labels in pairs if not labels.is_file()]
    if missing:
        print(f"no labels for: {', '.join(missing)}", file=sys.stderr)
    server.API_TOKEN = "corpus"
    client = TestClient(server.app, headers={"Authorization": "Bearer corpus"})
    settings = {"language": args.language, "model_size": args.model, **STYLES[args.style]}
    results = [score(client, v, read_labels(labels), settings) for v, labels in pairs if labels.is_file()]

    totals = {}
    for name in ("false_starts", "fillers", "keep"):
        rows = [result[name] for result in results if name in result]  # a failed video has none
        if rows:
            totals[name] = {key: sum(row[key] for row in rows) for key in rows[0]}
    report = {"model": args.model, "style": args.style, "language": args.language,
              "machine": f"{platform.system()} {platform.machine()}", "totals": totals, "videos": results}
    text = json.dumps(report, indent=2, ensure_ascii=False)
    print(text)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
