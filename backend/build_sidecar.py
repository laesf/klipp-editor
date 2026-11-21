"""Build Klipp's Python API into a platform-native folder bundled with Tauri."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

import build_notices


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
OUTPUT = ROOT / "frontend" / "src-tauri" / "binaries" / "server-backend"
ENTITLEMENTS = BACKEND / "entitlements.plist"
FFMPEG = BACKEND / "build" / "ffmpeg" / "bin" / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--codesign-identity",
        default=os.environ.get("APPLE_SIGNING_IDENTITY"),
        help="macOS signing identity applied to every bundled binary (default: $APPLE_SIGNING_IDENTITY)",
    )
    args = parser.parse_args()
    if not FFMPEG.is_file():
        raise SystemExit("Manca FFmpeg LGPL: esegui prima backend/build_ffmpeg.py.")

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
        # Development renders with imageio-ffmpeg's GPL executable; the app
        # ships the LGPL one from build_ffmpeg.py.
        "--exclude-module",
        "imageio_ffmpeg",
        # PyAV's sources import cython, but its compiled modules load first.
        "--exclude-module",
        "cython",
        "--exclude-module",
        "Cython",
        # huggingface_hub imports it only for its own downloads; models.py downloads the models.
        "--exclude-module",
        "hf_xet",
        # Nothing imports it, but an interpreter whose old setuptools left
        # pkg_resources folders behind (the GitHub macOS runner) makes it look
        # importable, and PyInstaller's runtime hook then fails on start.
        "--exclude-module",
        "pkg_resources",
        # Line editing for an interactive prompt the engine never shows; with
        # the python.org interpreter it would bring ncurses, whose notice the
        # bundle does not carry.
        "--exclude-module",
        "readline",
        "--add-binary",
        f"{FFMPEG}{os.pathsep}.",
        "--collect-all",
        "uvicorn",
    ]
    if sys.platform == "darwin" and args.codesign_identity:
        command += ["--codesign-identity", args.codesign_identity, "--osx-entitlements-file", str(ENTITLEMENTS)]
    subprocess.run([*command, "server.py"], cwd=BACKEND, check=True)

    built = dist_root / "server-backend"
    executable = built / ("server-backend.exe" if sys.platform == "win32" else "server-backend")
    if not executable.is_file():
        raise FileNotFoundError(f"PyInstaller non ha prodotto {executable}")

    gpl = [path.name for path in built.rglob("*") if any(name in path.name for name in ("x264", "x265", "imageio_ffmpeg"))]
    if gpl:
        raise SystemExit(f"Il sidecar contiene componenti GPL: {gpl}. Esegui backend/build_ffmpeg.py con questo Python.")

    # ctranslate2 loads every DLL in its folder, but Whisper runs on the CPU:
    # NVIDIA's cuDNN is never called, and its license would ship with it.
    for path in built.rglob("cudnn*.dll"):
        path.unlink()

    # For the license notices: every native library the bundle carries.
    libraries = sorted({path.name for path in built.rglob("*") if path.suffix in (".dll", ".dylib", ".so")})
    print(f"Native libraries ({len(libraries)}): {', '.join(libraries)}")

    shutil.rmtree(OUTPUT, ignore_errors=True)
    # Tauri's resource bundler cannot copy symlinks, which PyInstaller uses on
    # macOS for libraries vendored by packages, so copy their targets instead.
    shutil.copytree(built, OUTPUT, symlinks=False)
    print(f"Sidecar pronto: {OUTPUT}")
    return build_notices.main()


if __name__ == "__main__":
    raise SystemExit(main())
