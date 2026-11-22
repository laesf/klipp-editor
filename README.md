# Klipp

Klipp is a desktop video editor for Windows x64 and macOS 14 or later on Apple Silicon. Choose a Natural or Dynamic editing style, or customize the editing controls, then Klipp transcribes the speech locally and exports a Premiere Pro XML sequence or a finished MP4. You can optionally review the proposed cuts of a single video first, and create SRT subtitles. Several videos chosen together are processed one after another and saved into a folder, without replacing existing files. Its automatic edits are based on speech, pauses, and filler words; it does not yet select scenes or shots by visual content.

To install and use the app, see the [user guide](GUIDE.md).

### How the automatic edit works

- **Pauses** are cut where the transcript has a gap longer than the style's limit, and also where the audio stays below the speech level that long inside the word timestamps: on spontaneous speech Whisper often stretches a word over the pause after it. The padding around each cut is measured on the audio.
- **Filler words** ("ehm", "mm", and "eh", "ah", "beh" at the edge of a segment) are cut when Whisper writes them. On real speech it often does not: in a small pilot on formal Italian speeches it wrote none of 15 annotated hesitations, so most hesitations stay in the edit.
- **False starts**: when a phrase of two or more words is said again straight away ("oggi vi parlo di… oggi vi parlo di come"), the first take is cut and the last kept. The first take must open a sentence or clause, and the speaker must stop between the takes (0.3 s of silence on the audio) unless the first one ends on a cut-off word, so a phrase picked up from mid-sentence ("…molto difficile. Molto difficile da…") or repeated on purpose ("uno due tre, uno due tre, via") stays. With sequential decoding (medium below 16 GB of RAM) Whisper often leaves the second take out of the transcript, so the false start is not found and both takes stay in the edit. This was checked with real Whisper on synthetic speech and found no false removals in about 28 minutes of read and formal speech; it has not been measured on creator recordings. It runs with "Rimuovi riempitivi e false partenze".
- **Transcription** runs on the CPU. tiny, base and small decode four speech chunks at a time; medium does so only on machines with at least 16 GB of RAM, because it then peaks at about 4 GB instead of 2.8 GB. Recordings longer than ten minutes are transcribed in windows split at a quiet moment, which bounds memory (two hours with base peak at 2.7 GB). Measurements are in `benchmarks/asr/README.md`.

Video and audio are processed on the user's computer. The selected Whisper model is downloaded from Hugging Face the first time it is needed, at a pinned revision, and checked against known SHA-256 digests before use. Models are stored in a `models` folder in the app data folder (`~/Library/Application Support/com.klipp.desktop` on macOS, `%LOCALAPPDATA%\com.klipp.desktop` on Windows), or in `KLIPP_MODEL_DIR` when the backend runs on its own. The first analysis with each model therefore needs an internet connection; an interrupted download resumes where it stopped, and installed models work offline.

## Development

Requirements: Node.js 22, Rust stable, Python 3.11, and the native build tools required by Tauri for the current operating system.

Install the backend dependencies in a virtual environment at the repository root:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r backend/requirements-lock.txt
```

On Windows PowerShell:

```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --require-hashes -r backend/requirements-lock.txt
```

`backend/requirements-lock.txt` pins every package the backend, its build and its tests install, transitive ones included, with their hashes for Windows and macOS; CI and release builds install from it. The `requirements*.txt` files list the direct requirements. After changing one, regenerate the lock with the `uv pip compile` command at its top; the backend tests fail while the two disagree.

In development the Rust host runs the API with the Python of this environment: `.venv/bin/python` on macOS, `.venv\Scripts\python.exe` on Windows. The API binds a free loopback port itself and prints it as `KLIPP_PORT=<port>` for the host; set `KLIPP_PORT` to choose the port when running `backend/server.py` or the sidecar on its own.

The app ships an LGPL build of FFmpeg instead of the GPL builds that come with PyAV and imageio-ffmpeg on PyPI. Build it once per environment: it compiles FFmpeg 8.1.3 (on Windows with Visual Studio's C++ tools, CMake and MSYS2's `make nasm pkgconf diffutils`; about 25 minutes on a CI runner, reused while `build_ffmpeg.py` is unchanged), then compiles PyAV against it and installs it into the active environment:

```sh
python backend/build_ffmpeg.py
```

Tauri checks that the bundled sidecar exists even in development, so build it once. It also writes the license notices bundled with the app (`frontend/src-tauri/binaries/licenses`), which list the npm packages and Rust crates, so run `npm ci` in `frontend` first:

```sh
python backend/build_sidecar.py
```

Then start the desktop app:

```sh
cd frontend
npm ci
npm run tauri dev
```

The Rust host starts the Python API for development. A release build bundles a native sidecar, so users do not need Python, Node.js, or Rust installed. The backend output is written to `backend.log` in the app log folder (`~/Library/Logs/com.klipp.desktop` on macOS, `%LOCALAPPDATA%\com.klipp.desktop\logs` on Windows).

Run the backend tests with:

```sh
cd backend
python -m pytest
```

## Build a local installer

Run from the repository root in a terminal with the Python dependencies installed. The sidecar is built for the operating system and architecture of the Python interpreter running the script, so it must match the Tauri target. On macOS, pass `--codesign-identity` (or set `APPLE_SIGNING_IDENTITY`) with a Developer ID identity to sign every bundled binary for notarization.

Windows x64:

```powershell
python backend/build_ffmpeg.py
npm ci --prefix frontend
python backend/build_sidecar.py
cd frontend
npm run tauri build -- --target x86_64-pc-windows-msvc --bundles nsis
```

macOS Apple Silicon:

```sh
python backend/build_ffmpeg.py
npm ci --prefix frontend
python backend/build_sidecar.py
cd frontend
npm run tauri build -- --target aarch64-apple-darwin --bundles dmg
```


## Interface languages

The interface is in Italian and English. It starts in English unless another language was chosen under Settings › Interface, on the main screen; the choice is kept in the web view's storage and applies at once to the whole app, the macOS menu bar included (items macOS adds by itself, and the open and save panels, follow the system language).

Every text people see lives in `frontend/src/i18n.ts`. The engine and the Tauri host never send sentences: statuses, errors and warnings are codes with parameters (`{"code": "output_exists", "params": {"name": "…"}}` in an API `detail`, a bare code such as `engine_stopped` from the host), worded by the interface in the current language. `npm test` fails when a language misses a text, when the engine or the host reports a code with no text, or when a screen holds text outside the dictionaries.

## App icon

The approved icon artwork lives in two 1024×1024 RGBA masters in `frontend`:

- `app-icon.png`: macOS framing (the tile is 824 px wide, with the whole shadow); it is also the default input of `tauri icon`;
- `app-icon-windows.png`: tighter framing for Windows, so the monogram stays readable at 16–32 px.

The toolbar logo `frontend/src/logo.png` is the tile alone, without the shadow.

Regenerate the bundled desktop icons with:

```sh
cd frontend
npm run icons
```

This builds the macOS set and the PNGs from `app-icon.png` and `icon.ico` from `app-icon-windows.png`, and leaves the Android, iOS and Store icons alone. Do not run `npx tauri icon` directly: it rewrites every platform's icons from a single image.

`frontend/icons.sha256` holds the SHA-256 of the masters, the logo and every file in `src-tauri/icons`, and `npm test` (also run by CI) fails on any other content. After an approved icon change, update it from `frontend`:

```sh
shasum -a 256 app-icon.png app-icon-windows.png src/logo.png $(find src-tauri/icons -type f ! -name '.*' | sort) > icons.sha256
```

## Tagged releases

Pushing a `v*` tag builds a Windows x64 installer and a macOS Apple Silicon DMG. Intel Macs are not supported: onnxruntime, which faster-whisper needs for voice detection, publishes no macOS x86_64 build after 1.23.2. GitHub creates a draft release for review, with the version's section of [CHANGELOG.md](CHANGELOG.md) as its notes: before tagging, rename "Unreleased" to the version and bump it in `tauri.conf.json`, `package.json`, `package-lock.json`, `Cargo.toml` and `Cargo.lock`, which the workflow checks agree. The workflow requires signing credentials and stops if they are missing; unsigned desktop installers are not suitable for a public release.

To check the pipeline without signing or publishing anything, run the workflow by hand (Actions › Build Klipp desktop installers › Run workflow, or `gh workflow run release.yml --ref <branch>`). It runs the same checks and builds, installs the Windows installer and opens the DMG and starts the app from each, and keeps the installers and the FFmpeg source as `dry-run-<target>` artifacts for seven days. A tagged release runs the same install and start check right after uploading to the draft, so a failed check marks the run red before the draft is published. A dry run does not check `bundle.publisher`, `bundle.copyright` and the changelog; a tag fails while any is missing. CI also installs the Windows installer over an installation registered as an older version and checks that the downloaded models stay.

The draft release is created in this repository. To create it in another one, such as a public distribution repository, set the repository variables `RELEASE_OWNER` and `RELEASE_REPO` and the secret `RELEASE_TOKEN`, a token with write access to that repository's contents. A tag with a hyphen, such as `v1.0.0-rc.1`, makes a prerelease.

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

## Licenses

Every bundle carries a `licenses` folder (`Klipp.app/Contents/Resources/licenses` on macOS, next to `klipp.exe` on Windows):

- `FFMPEG.txt`: the FFmpeg version, its license (LGPL 2.1 or later on both platforms), on Windows the notices of NVIDIA's and AMD's encoder headers, Intel's libvpl and zlib linked into it, the build configuration and where the source is published;
- `THIRD-PARTY-NOTICES.txt`: CPython, the Python packages the engine imports, the Rust crates linked into the app and the npm packages bundled into the interface, with their license files.

`build_ffmpeg.py` also collects the corresponding source in `backend/build/ffmpeg-sources`: the FFmpeg and PyAV source archives, on Windows those of nv-codec-headers, the AMF headers, libvpl and zlib, the build script and its configuration. The release workflow attaches it to the draft release as `ffmpeg-sources-<target>.zip`.

## Checks on other machines

CI builds, installs and starts the unsigned Windows installer on every push, and keeps it as the `windows-installer` artifact of the run for seven days. These checks need hardware or software that CI does not have.

**Windows app.** On a Windows 10 or 11 PC without development tools, download the installer from the latest green CI run, then:

1. run it: without a signature Windows SmartScreen warns about an unknown publisher (More info > Run anyway); note the Windows version and the warning shown;
2. open Klipp: the start button changes from "Avvio motore…" within about a minute on the first start;
3. import an MP4 recorded with a phone or OBS, enable "Rivedi i tagli", analyse it (the first analysis downloads the model), play the preview and export for Premiere and as MP4;
4. choose three videos at once and export them into a folder; cancel one while it waits;
5. end `server-backend.exe` in Task Manager during an analysis: the app says the engine stopped; "Riavvia il motore" brings it back and "Riprova quelli non riusciti" finishes the batch;
6. close Klipp: no `server-backend.exe` stays in Task Manager.

Send `%LOCALAPPDATA%\com.klipp.desktop\logs\backend.log` with the result: it names the encoder each render used.

**Premiere Pro import.** On the machine with Premiere, with the development environment installed, follow the steps at the top of `benchmarks/premiere/roundtrip.py`. In short: `roundtrip.py sources <folder>` writes 14 test sources and their XML; import each XML, export it with Match Sequence Settings into one folder, then `roundtrip.py report <folder> <exports> --output results.json` checks every frame and the audio and lists the missing exports.

**Other hardware.** With the development environment, `python benchmarks/batch/run.py --model small --output batch.json` measures a batch of three videos one after another and queued, with peak memory and how fast the interface would get progress. Useful on 8 GB machines and on Windows; send the JSON.

**Releases.** Code signing, notarization and the downloaded release artifacts can be checked only once signing credentials exist, on a clean Windows PC and an Apple Silicon Mac.
