# Klipp

Klipp is a desktop video editor for Windows and macOS. Choose a Natural or Dynamic editing style, or customize the editing controls, then Klipp transcribes the speech locally and automatically exports a finished MP4. You can optionally review the proposed cuts first, create SRT subtitles, or export a Premiere Pro compatible XML sequence. Its automatic edits are based on speech, pauses, and filler words; it does not yet select scenes or shots by visual content.

Video and audio are processed on the user's computer. The selected Whisper model is downloaded from Hugging Face the first time it is needed, at a pinned revision, and checked against known SHA-256 digests before use. Models are stored in a `models` folder in the app data folder (`~/Library/Application Support/com.klipp.app` on macOS, `%LOCALAPPDATA%\com.klipp.app` on Windows), or in `KLIPP_MODEL_DIR` when the backend runs on its own. The first analysis with each model therefore needs an internet connection; an interrupted download resumes where it stopped, and installed models work offline.

## Development

Requirements: Node.js 22, Rust stable, Python 3.11, and the native build tools required by Tauri for the current operating system.

Install the backend dependencies in a virtual environment at the repository root:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/requirements-dev.txt
```

On Windows PowerShell:

```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements-dev.txt
```

In development on macOS the Rust host runs the API with `.venv/bin/python`; on Windows it uses the `python` on `PATH`, so start the app from the activated environment.

Tauri checks that the bundled sidecar exists even in development, so build it once:

```sh
python backend/build_sidecar.py
```

Then start the desktop app:

```sh
cd frontend
npm ci
npm run tauri dev
```

The Rust host starts the Python API for development. A release build bundles a native sidecar, so users do not need Python, Node.js, or Rust installed. The backend output is written to `backend.log` in the app log folder (`~/Library/Logs/com.klipp.app` on macOS, `%LOCALAPPDATA%\com.klipp.app\logs` on Windows).

Run the backend tests with:

```sh
cd backend
python -m pytest
```

## Build a local installer

Run from the repository root in a terminal with the Python dependencies installed. The sidecar is built for the operating system and architecture of the Python interpreter running the script, so it must match the Tauri target. On macOS, pass `--codesign-identity` (or set `APPLE_SIGNING_IDENTITY`) with a Developer ID identity to sign every bundled binary for notarization.

Windows x64:

```powershell
python backend/build_sidecar.py
cd frontend
npm ci
npm run tauri build -- --target x86_64-pc-windows-msvc --bundles nsis
```

macOS Apple Silicon:

```sh
python backend/build_sidecar.py
cd frontend
npm ci
npm run tauri build -- --target aarch64-apple-darwin --bundles dmg
```

For an Intel Mac, use the `x86_64-apple-darwin` target on an Intel Mac.

## Tagged releases

Pushing a `v*` tag builds a Windows x64 installer, a macOS Intel DMG, and a macOS Apple Silicon DMG. GitHub creates a draft release for review. The workflow requires signing credentials and stops if they are missing; unsigned desktop installers are not suitable for a public paid release.

Configure these GitHub Actions secrets:

| Secret | Purpose |
| --- | --- |
| `WINDOWS_CERTIFICATE` | Base64 encoded Authenticode PFX certificate |
| `WINDOWS_CERTIFICATE_PASSWORD` | Password for the PFX certificate |
| `APPLE_CERTIFICATE` | Base64 encoded Developer ID Application `.p12` certificate |
| `APPLE_CERTIFICATE_PASSWORD` | Password for the `.p12` certificate |
| `APPLE_SIGNING_IDENTITY` | Full Developer ID Application identity name |
| `APPLE_ID` | Apple Developer account email |
| `APPLE_PASSWORD` | App-specific Apple password |
| `APPLE_TEAM_ID` | Apple Developer Team ID |

## Release checks still requiring real machines

Before publishing a release, install each generated package on a clean Windows machine, an Intel Mac, and an Apple Silicon Mac. Exercise first-run model download, offline startup after the model is cached, video preview, edits around fillers, MP4/SRT export, and XML import in the supported Premiere Pro versions. Code signing and notarization also need to be confirmed from the downloaded release artifacts.
