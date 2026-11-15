"""Build Klipp's Python API into a platform-native Tauri sidecar."""

import argparse
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
BINARIES = ROOT / "frontend" / "src-tauri" / "binaries"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", required=True, help="Rust target triple used by Tauri")
    args = parser.parse_args()

    target = args.target.strip()
    if not target or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for char in target):
        parser.error("target must be a Rust target triple")

    executable_suffix = ".exe" if "windows" in target else ""
    build_root = BACKEND / "build"
    dist_root = BACKEND / "dist"
    build_root.mkdir(parents=True, exist_ok=True)
    dist_root.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onefile",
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
            "server.py",
        ],
        cwd=BACKEND,
        check=True,
    )

    built = dist_root / f"server-backend{executable_suffix}"
    if not built.is_file():
        raise FileNotFoundError(f"PyInstaller non ha prodotto {built}")

    BINARIES.mkdir(parents=True, exist_ok=True)
    output = BINARIES / f"server-backend-{target}{executable_suffix}"
    shutil.copy2(built, output)
    if not executable_suffix:
        output.chmod(output.stat().st_mode | 0o111)
    print(f"Sidecar pronto: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
