"""Start the compiled sidecar and export a short clip through its API.

Run after build_sidecar.py, from the repository root:

    python backend/smoke_sidecar.py

It checks that the bundle starts, carries the current API, and that its
FFmpeg and PyAV can probe, render and write a Premiere sequence. It does not
transcribe, so it needs no model and no network.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import imageio_ffmpeg

ROOT = Path(__file__).resolve().parents[1]
EXECUTABLE = ROOT / "frontend/src-tauri/binaries/server-backend" / ("server-backend.exe" if os.name == "nt" else "server-backend")
PORT = 8765
TOKEN = "smoke-test"


def call(path: str, body: dict | None = None) -> tuple[int, dict]:
    request = urllib.request.Request(
        f"http://127.0.0.1:{PORT}{path}",
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def loaded_libraries(pid: int) -> list[str]:
    """Files mapped by a running process: what it really loaded, not what the bundle holds."""
    if os.name == "nt":
        command = ["powershell", "-NoProfile", "-Command", f"(Get-Process -Id {pid}).Modules.FileName"]
        return subprocess.run(command, capture_output=True, text=True, check=True).stdout.splitlines()
    output = subprocess.run(["lsof", "-p", str(pid), "-Fn"], capture_output=True, text=True, check=True).stdout
    return [line[1:] for line in output.splitlines() if line.startswith("n/")]


def main() -> int:
    bundled = EXECUTABLE.parent / "_internal" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    license_text = " ".join(subprocess.run([str(bundled), "-hide_banner", "-L"], capture_output=True, text=True, check=True).stdout.split())
    assert "GNU Lesser General Public License" in license_text, license_text
    print("bundled ffmpeg: LGPL", re.search(r"either version ([\d.]+) of the License", license_text).group(1))
    # Every copy of libavutil states the license its FFmpeg was configured with.
    licenses = {
        re.search(rb"libavutil license: ([^\0]+)", path.read_bytes()).group(1).decode()
        for path in EXECUTABLE.parent.rglob("*avutil*")
        if path.suffix in (".dylib", ".dll")
    }
    assert licenses and all(license.startswith("LGPL") for license in licenses), licenses
    print("libavutil:", sorted(licenses))
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        source = folder / "source.mp4"
        subprocess.run(
            [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=4",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(source)],
            check=True,
        )
        environment = {**os.environ, "KLIPP_PORT": str(PORT), "KLIPP_API_TOKEN": TOKEN,
                       "KLIPP_MODEL_DIR": os.environ.get("KLIPP_MODEL_DIR", str(folder / "models")),
                       "KLIPP_EXIT_ON_STDIN_EOF": "1"}
        process = subprocess.Popen([str(EXECUTABLE)], env=environment, stdin=subprocess.PIPE)
        try:
            started = time.monotonic()
            while True:
                try:
                    if call("/health")[0] == 200:
                        break
                except OSError:
                    pass
                if process.poll() is not None or time.monotonic() - started > 60:
                    print("The sidecar did not start.", file=sys.stderr)
                    return 1
                time.sleep(0.25)
            print(f"started in {time.monotonic() - started:.1f} s")

            status, info = call("/inspect", {"video_path": str(source)})
            assert status == 200 and info["premiere_problem"] is None, (status, info)
            segments = [{"id": 1, "start": 0.4, "end": 1.6, "text": "uno", "selected": True},
                        {"id": 2, "start": 2.4, "end": 3.6, "text": "due", "selected": True}]
            for name in ("edit.xml", "edit.mp4"):
                status, result = call("/export", {"video_path": str(source), "export_path": str(folder / name),
                                                  "segments": segments, "generate_srt": True,
                                                  "generate_xml": True, "apply_zoom": False})
                assert status == 200, (name, status, result)
                print(name, "->", sorted(path.name for path in folder.iterdir() if path.name.startswith("edit")))
            assert (folder / "edit.mp4").stat().st_size > 0 and (folder / "edit_premiere.xml").exists()
            # Loads the real model through ctranslate2, which the tests replace;
            # a tone has no speech, so the analysis ends with that error.
            status, result = call("/analyze", {"video_path": str(source), "language": "Italiano", "model_size": "tiny",
                                               "remove_fillers": True, "max_pause": 0.45, "pre_pad": 0.1, "post_pad": 0.2})
            assert status == 200 or (status == 422 and result["detail"]["code"] == "no_speech"), (status, result)
            print("analysis:", status, result.get("detail", f"{len(result.get('segments', []))} segments"))
            native = sorted({Path(path).name for path in loaded_libraries(process.pid)
                             if any(name in path.lower() for name in ("ctranslate2", "cudnn", "cublas", "iomp", "openblas"))})
            assert any("ctranslate2" in name for name in native) and not any("cudnn" in name for name in native), native
            print("inference libraries loaded:", native)
            libraries = [path for path in loaded_libraries(process.pid) if "av" in path.lower()]
            assert libraries and not [path for path in libraries if "x264" in path or "x265" in path], libraries
            assert all(str(EXECUTABLE.parent) in path for path in libraries if "avcodec" in path), libraries
            print("loaded:", sorted({Path(path).name for path in libraries if "avcodec" in path or "avutil" in path}))
        finally:
            # Closing stdin is how the app stops the sidecar.
            process.stdin.close()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                print("The sidecar did not exit when its stdin closed.", file=sys.stderr)
                return 1
    print("sidecar ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
