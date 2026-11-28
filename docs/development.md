# Development

How to set up the development environment, run the app and the tests, and build a local installer. Releases and signing are in [releasing.md](releasing.md), the overall design in [architecture.md](architecture.md).

## Environment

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


## Local installer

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

