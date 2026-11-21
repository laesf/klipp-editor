"""Start the built desktop app, wait for its engine, kill the app and check the engine exits too.

Run from the repository root with the path of the app's executable:

    python backend/smoke_app.py frontend/src-tauri/target/release/bundle/macos/Klipp.app/Contents/MacOS/klipp
"""

import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

IDENTIFIER = json.loads((Path(__file__).resolve().parents[1] / "frontend/src-tauri/tauri.conf.json").read_text())["identifier"]
LOG = (
    Path(os.environ.get("LOCALAPPDATA", "")) / IDENTIFIER / "logs" / "backend.log"
    if os.name == "nt"
    else Path.home() / "Library" / "Logs" / IDENTIFIER / "backend.log"
)


def engine_running() -> bool:
    if os.name == "nt":
        listing = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq server-backend.exe", "/NH"], capture_output=True, text=True
        ).stdout
        return "server-backend.exe" in listing
    return subprocess.run(["pgrep", "-f", "server-backend/server-backend"], capture_output=True).returncode == 0


def wait_for(condition, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.5)
    return False


def answers_on_logged_port(log: str, inherited_port: int) -> bool:
    """The engine tells the host the port it bound; without the token it must answer 401 there."""
    found = re.search(r"^KLIPP_PORT=(\d+)$", log, re.MULTILINE)
    if not found:
        return False
    if int(found[1]) == inherited_port:
        print(f"engine bound the KLIPP_PORT of the app's environment, {inherited_port}")
        return False
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{found[1]}/health", timeout=5)
    except urllib.error.HTTPError as error:
        print(f"engine on port {found[1]}: HTTP {error.code}")
        return error.code == 401
    except OSError:
        return False
    return False


def check_licenses(executable: Path) -> None:
    """The notices have to ship inside the app, with the FFmpeg license of this platform."""
    folder = executable.parent / "licenses" if os.name == "nt" else executable.parents[1] / "Resources" / "licenses"
    ffmpeg = (folder / "FFMPEG.txt").read_text(encoding="utf-8")
    expected = "version 3 or later" if os.name == "nt" else "version 2.1 or later"
    assert f"License: GNU Lesser General Public License, {expected}" in ffmpeg, ffmpeg[:200]
    assert "FFmpeg" in (folder / "THIRD-PARTY-NOTICES.txt").read_text(encoding="utf-8")
    print(f"licenses: {folder}")


def main() -> int:
    check_licenses(Path(sys.argv[1]))
    if engine_running():
        print("An engine is already running; close Klipp first.", file=sys.stderr)
        return 1
    # The engine must pick a free port even when the app inherits a fixed one.
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        inherited_port = probe.getsockname()[1]
    started = time.monotonic()
    app = subprocess.Popen([sys.argv[1]], env={**os.environ, "KLIPP_PORT": str(inherited_port)})
    try:
        if not wait_for(engine_running, 60):
            print("The engine did not start.", file=sys.stderr)
            return 1
        print(f"engine started in {time.monotonic() - started:.1f} s")
        # The engine logs only warnings, so a healthy one stays up and quiet.
        time.sleep(10)
        log = LOG.read_text(encoding="utf-8", errors="replace") if LOG.is_file() else ""
        print(log or "(no backend.log)")
        if (
            not engine_running()
            or not log.startswith("Klipp ")
            or "failed to start" in log
            or "stopped with code" in log
            or not answers_on_logged_port(log, inherited_port)
        ):
            print("The engine did not stay up.", file=sys.stderr)
            return 1
    finally:
        # A hard kill, like a crash: the engine has to notice on its own.
        app.kill()
        app.wait()
    if not wait_for(lambda: not engine_running(), 15):
        print("The engine outlived the app.", file=sys.stderr)
        return 1
    print("app ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
