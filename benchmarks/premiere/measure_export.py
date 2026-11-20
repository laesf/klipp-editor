"""Measure how the current /export output and its Premiere XML disagree.

Frame-numbered sources (backend/tests/media_kit.py) are exported through the
real endpoint with cut points in seconds, as the app sends them. The XML is
then read on its own (source and timeline lengths, gaps) and the rendered MP4
is compared with it frame by frame and sample by sample. Premiere is not
involved: this measures Klipp's two outputs against each other.

Run from the repository root with the backend environment:

    .venv/bin/python benchmarks/premiere/measure_export.py --output results.json
"""

import argparse
import json
import platform
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1] / "backend"
sys.path[:0] = [str(BACKEND), str(BACKEND / "tests")]

from fastapi.testclient import TestClient

import media_kit
import server

TOKEN = "measure"
DURATION = 20.0


def segments_in_seconds(rng: random.Random, duration: float) -> list[tuple[float, float]]:
    """Cuts on the 10 ms grid that plan_cuts leaves after snapping to silence."""

    def snap(seconds: float) -> float:
        return (int(seconds * 100) + 0.5) / 100

    segments = []
    cursor = rng.uniform(0.1, 0.5)
    while True:
        length = rng.uniform(0.3, 2.5)
        if cursor + length > duration - 0.2:
            return segments
        segments.append((snap(cursor), snap(cursor + length)))
        cursor += length + rng.uniform(0.1, 1.0)


def export(client: TestClient, source: Path, output: Path, segments: list[tuple[float, float]]) -> None:
    request = {
        "video_path": str(source),
        "export_path": str(output),
        "segments": [
            {"id": index, "start": start, "end": end, "text": "", "selected": True}
            for index, (start, end) in enumerate(segments, start=1)
        ],
        "generate_srt": False,
        "generate_xml": True,
        "apply_zoom": False,
    }
    response = client.post("/export", json=request)
    if response.status_code != 200:
        raise RuntimeError(f"/export answered {response.status_code}: {response.text}")


def summary(report: dict) -> str:
    sample_rate = report["sample_rates"][0]
    unequal = sum("source frames on" in problem for problem in report["structure_problems"]) // 2
    offsets = report["boundary_offsets"]
    edges = "unpaired" if offsets is None else f"{sum(o != 0 for pair in offsets for o in pair)}/{2 * len(offsets)}"
    lags = report["audio_vs_picture"]
    lag_ms = "not found" if lags["range"] is None else "..".join(f"{1000 * v / sample_rate:+.1f}" for v in lags["range"])
    frames = report["frames"]
    return (
        f"{unequal}/{report['clips']} XML clips with unequal lengths; "
        f"{edges} render edges off the XML; "
        f"{frames['decoded_frames'] - frames['expected_frames']:+d} frames vs XML duration; "
        f"{report['repeated_frames']} repeated, {frames['unreadable']} unreadable; "
        f"sound vs picture {lag_ms} ms ({lags['not_found']} not found)"
    )


def git_commit() -> str:
    result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=HERE, capture_output=True, text=True, check=True)
    # The kit itself lives in backend/tests; only changes to the app matter here.
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--", "backend", ":(exclude)backend/tests"],
        cwd=BACKEND.parent, capture_output=True, text=True, check=True,
    )
    return result.stdout.strip() + (" (backend modified)" if dirty.stdout.strip() else "")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seeds", type=int, default=3, help="random cut lists per source")
    parser.add_argument("--output", type=Path, help="write the results as JSON")
    args = parser.parse_args()

    variants = [{"rate": rate} for rate in media_kit.RATES]
    variants += [{"rate": "25", "channels": 2}, {"rate": "25", "sample_rate": 44100}, {"rate": "25", "audio_delay": 0.1}]

    server.API_TOKEN = TOKEN
    runs = []
    with tempfile.TemporaryDirectory() as folder, TestClient(server.app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        for variant in variants:
            source = media_kit.make_source(Path(folder) / "source.mp4", duration=DURATION, **variant)
            info = server.probe(source)
            for seed in range(args.seeds):
                segments = segments_in_seconds(random.Random(seed), DURATION)
                output = Path(folder) / "edit.mp4"
                started = time.perf_counter()
                export(client, source, output, segments)
                elapsed = time.perf_counter() - started
                report = media_kit.check_export(output.with_name("edit_premiere.xml"), source, output)
                report.update(variant=variant, seed=seed, segments=len(segments), export_seconds=round(elapsed, 2))
                report["probed_fps"] = info.fps
                runs.append(report)
                print(f"{variant} seed {seed}: {summary(report)}", file=sys.stderr)

    results = {
        "commit": git_commit(),
        "platform": platform.platform(),
        "encoder": server.detect_hardware_config(media_kit.WIDTH, media_kit.HEIGHT, 25.0)["codec"],
        "duration": DURATION,
        "runs": runs,
    }
    text = json.dumps(results, indent=1)
    if args.output:
        args.output.write_text(text + "\n")
    else:
        print(text)


if __name__ == "__main__":
    main()
