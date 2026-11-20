"""Measure a batch of videos through the real API: one after another, then queued.

The point is to check the queue on machines other than the one it was tuned
on (8 GB of RAM, fewer cores, Windows): total time, time to the first result,
peak memory, how fast /progress answers under load, and that the cuts are the
same both ways.

The sources are generated from the LibriVox recording of benchmarks/asr, at
different durations, frame rates and sizes. Run from the repository root with
the backend environment, one model at a time:

    .venv/bin/python benchmarks/batch/run.py --model small --output batch.json

Set KLIPP_MODEL_DIR to reuse a folder of downloaded models. On this M1 Pro
(8 cores, 16 GB) with small: 107.3 s one after another, 77.7 s queued,
first result after 14.7 s, 2.29 GB peak, /progress within 17 ms.
"""

import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "benchmarks" / "asr")]

import imageio_ffmpeg  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import server  # noqa: E402
from run import fetch_audio  # noqa: E402

# (name, size, frame rate, start in the recording, seconds)
SOURCES = [
    ("hd-30", "1920x1080", "30", 0, 180),
    ("720p-25", "1280x720", "25", 180, 300),
    ("ntsc-short", "1920x1080", "30000/1001", 480, 60),
]


def make_sources(folder: Path, audio: Path) -> list[Path]:
    paths = []
    for name, size, rate, start, seconds in SOURCES:
        path = folder / f"{name}.mp4"
        if not path.exists():
            subprocess.run(
                [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y",
                 "-f", "lavfi", "-i", f"testsrc2=size={size}:rate={rate}", "-ss", str(start), "-t", str(seconds),
                 "-i", str(audio), "-shortest", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                 "-c:a", "aac", "-ar", "48000", str(path)],
                check=True,
            )
        paths.append(path)
    return paths


def physical_memory_gb() -> float:
    try:
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30, 1)
    except (AttributeError, ValueError, OSError):
        return 0.0


def peak_memory_gb() -> float:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                (name, ctypes.c_size_t)
                for name in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                             "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")
            ]

        counters = Counters(cb=ctypes.sizeof(Counters))
        ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb)
        return round(counters.PeakWorkingSetSize / 2**30, 2)
    import resource

    # ru_maxrss is in bytes on macOS and in kilobytes on Linux.
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / (2**30 if sys.platform == "darwin" else 2**20), 2)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="small", choices=["tiny", "base", "small", "medium"])
    parser.add_argument("--format", default="mp4", choices=["mp4", "xml"])
    parser.add_argument("--output", type=Path, help="write the results as JSON")
    args = parser.parse_args()

    server.API_TOKEN = "benchmark"
    client = TestClient(server.app, headers={"Authorization": "Bearer benchmark"})
    settings = {"language": "Italiano", "model_size": args.model, "remove_fillers": True,
                "max_pause": 0.7, "pre_pad": 0.1, "post_pad": 0.2}

    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        videos = make_sources(folder, fetch_audio(ROOT / "benchmarks" / "asr" / ".cache"))

        def process(video: Path, tag: str):
            analysis = client.post("/analyze", json={"job_id": f"a-{tag}", "video_path": str(video), **settings})
            assert analysis.status_code == 200, analysis.text
            analysed = time.monotonic()
            export = client.post("/export", json={
                "job_id": f"e-{tag}", "video_path": str(video), "export_path": str(folder / f"{tag}.{args.format}"),
                "segments": analysis.json()["segments"], "generate_srt": False, "generate_xml": False, "apply_zoom": False,
            })
            assert export.status_code == 200, export.text
            return analysis.json()["segments"], analysed

        process(videos[-1], "warm-up")  # downloads and loads the model once
        server._transcripts.clear()
        started = time.monotonic()
        sequential = [process(video, f"seq-{index}") for index, video in enumerate(videos)]
        sequential_seconds = time.monotonic() - started

        server._transcripts.clear()
        queued: dict[int, tuple] = {}
        threads = [
            threading.Thread(target=lambda index=index, video=video: queued.update({index: process(video, f"queue-{index}")}))
            for index, video in enumerate(videos)
        ]
        latencies = []
        started = time.monotonic()
        for thread in threads:
            thread.start()
        while any(thread.is_alive() for thread in threads):
            asked = time.monotonic()
            client.get("/progress")
            latencies.append(time.monotonic() - asked)
            time.sleep(0.2)
        for thread in threads:
            thread.join()
        queued_seconds = time.monotonic() - started

    result = {
        "machine": {"platform": platform.platform(), "processor": platform.processor(), "cpus": os.cpu_count(),
                    "memory_gb": physical_memory_gb()},
        "model": args.model,
        "format": args.format,
        "sources": [source[0] for source in SOURCES],
        "sequential_seconds": round(sequential_seconds, 1),
        "queued_seconds": round(queued_seconds, 1),
        "first_result_queued_seconds": round(min(analysed for _, analysed in queued.values()) - started, 1),
        "same_cuts": all(queued[index][0] == sequential[index][0] for index in range(len(videos))),
        "slowest_progress_ms": round(max(latencies) * 1000),
        "peak_memory_gb": peak_memory_gb(),
    }
    print(json.dumps(result, indent=2))
    if args.output:
        args.output.write_text(json.dumps(result, indent=2) + "\n")
    return 0 if result["same_cuts"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
