"""Build Klipp's Python API into a platform-native folder bundled with Tauri."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
OUTPUT = ROOT / "frontend" / "src-tauri" / "binaries" / "server-backend"
ENTITLEMENTS = BACKEND / "entitlements.plist"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--codesign-identity",
        default=os.environ.get("APPLE_SIGNING_IDENTITY"),
        help="macOS signing identity applied to every bundled binary (default: $APPLE_SIGNING_IDENTITY)",
    )
    args = parser.parse_args()

    build_root = BACKEND / "build"
    dist_root = BACKEND / "dist"
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        # A folder build starts in well under a second once cached, whereas a
        # one-file build unpacks the whole runtime to a temp folder on every
        # launch and leaves its child process behind when the parent is killed.
        "--onedir",
        "--name",
        "server-backend",
        "--distpath",
        str(dist_root),
        "--workpath",
        str(build_root),
        "--specpath",
        str(build_root),
        "--collect-all",
        "faster_whisper",
        "--collect-all",
        "ctranslate2",
        "--collect-all",
        "moviepy",
        "--collect-all",
        "imageio_ffmpeg",
        "--collect-all",
        "uvicorn",
        "--copy-metadata",
        "imageio",
    ]
    if sys.platform == "darwin" and args.codesign_identity:
        command += ["--codesign-identity", args.codesign_identity, "--osx-entitlements-file", str(ENTITLEMENTS)]
    subprocess.run([*command, "server.py"], cwd=BACKEND, check=True)

    built = dist_root / "server-backend"
    executable = built / ("server-backend.exe" if sys.platform == "win32" else "server-backend")
    if not executable.is_file():
        raise FileNotFoundError(f"PyInstaller non ha prodotto {executable}")

    shutil.rmtree(OUTPUT, ignore_errors=True)
    # Tauri's resource bundler cannot copy symlinks, which PyInstaller uses on
    # macOS for libraries vendored by packages, so copy their targets instead.
    shutil.copytree(built, OUTPUT, symlinks=False)
    print(f"Sidecar pronto: {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
