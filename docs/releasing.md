# Releases

How tagged releases are built, signed and published, and what each release must carry for its third-party licenses.

## Tagged releases

Pushing a `v*` tag builds a Windows x64 installer and a macOS Apple Silicon DMG. Intel Macs are not supported: onnxruntime, which faster-whisper needs for voice detection, publishes no macOS x86_64 build after 1.23.2. GitHub creates a draft release for review, with the version's section of [CHANGELOG.md](../CHANGELOG.md) as its notes: before tagging, rename "Unreleased" to the version and bump it in `tauri.conf.json`, `package.json`, `package-lock.json`, `Cargo.toml` and `Cargo.lock`, which the workflow checks agree. The workflow requires signing credentials and stops if they are missing; unsigned desktop installers are not suitable for a public release. Builds without them, local or from a dry run, are sealed with an ad hoc signature, which starts on the Mac that built it but is rejected by Gatekeeper once the app is marked as downloaded.

To check the pipeline without signing or publishing anything, run the workflow by hand (Actions › Build Klipp desktop installers › Run workflow, or `gh workflow run release.yml --ref <branch>`). It runs the same checks and builds, installs the Windows installer, opens the DMG, checks the signature seal of the app inside and starts the app from each, and keeps the installers and the FFmpeg source as `dry-run-<target>` artifacts for seven days. A tagged release runs the same install and start check right after uploading to the draft, so a failed check marks the run red before the draft is published. A dry run does not check `bundle.publisher`, `bundle.copyright` and the changelog; a tag fails while any is missing. CI also installs the Windows installer over an installation registered as an older version and checks that the downloaded models stay, then uninstalls it and checks that no file, shortcut, uninstall entry or process is left and that the models are still there.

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


### What each distributed binary must carry

These obligations apply to anything that ships a built Klipp: release installers and the installers kept as CI artifacts, which anyone can download from a public repository. Source code alone carries none of them, beyond keeping the license files in `backend/licenses` and `frontend/src/icons.LICENSE.txt`.

| Component | Where | License | What has to go with the binary |
| --- | --- | --- | --- |
| FFmpeg 8.1.3 (libav\*, libsw\*, `ffmpeg`) | both | LGPL 2.1 or later | the license text and notice (`FFMPEG.txt`); the corresponding source and the script that built it (`ffmpeg-sources`, attached to each release and kept with each CI installer); the libraries as separate shared files that can be replaced; no terms that forbid modifying them or reverse engineering Klipp to debug such changes |
| Intel OpenMP runtime (`libiomp5md.dll`, from the ctranslate2 wheel) | Windows | Intel End User License Agreement for Developer Tools | executable form only, as part of Klipp; terms that forbid reverse engineering it (`intel-redistribution-terms.txt`); Intel's license and third-party notices; no use of Intel's name to promote Klipp |
| Intel oneMKL 2025.3.0 (linked into `ctranslate2.dll`) | Windows | Intel Simplified Software License | the license text, unmodified binaries, no reverse engineering (same terms file) |
| PyInstaller bootloader | both | GPL 2.0 or later with an exception for any program | the notice |
| CPython, Python packages, Rust crates, npm packages, Lucide icons, Silero VAD | both | permissive (MIT, BSD, Apache-2.0, ISC, PSF, Zlib, Unicode) and MPL-2.0 | their license texts and notices; MPL-2.0 files are used unmodified |

All of these are written by `build_notices.py` and `build_ffmpeg.py` during the build; `build_notices.py` stops if the two Intel files change, so a new version gets its terms checked. The Whisper models are not in the installers: they are downloaded from Hugging Face (MIT), and their license is listed in the notices.

Build locally only for testing: a local build's `FFMPEG.txt` records the build folder, which includes the local account name. Distributed installers come from CI.
