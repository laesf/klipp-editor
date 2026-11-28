# Klipp

Klipp is a desktop video editor for spoken video. It transcribes the speech on your computer, cuts the pauses and false starts, and gives you either a Premiere Pro XML sequence that cuts the original file or a finished MP4. You can review the proposed cuts of a video before exporting, add SRT subtitles, and process several videos in one go.

It runs on macOS 14 or later with Apple Silicon and on Windows 10 and 11 (x64). Video and audio never leave the computer; the only network access is the one-time download of the speech model you choose.

- [User guide](GUIDE.md): install, first start, editing, Premiere, privacy, troubleshooting
- [Changelog](CHANGELOG.md)
- Downloads: the Releases page of this repository

## What it does

- **Pauses** are cut where the transcript has a gap longer than the editing style allows, and also where the audio stays below speech level inside the word timestamps, since Whisper often stretches a word over the pause after it. The padding around each cut is measured on the audio.
- **False starts**: when a phrase of two or more words is said again straight away ("oggi vi parlo di… oggi vi parlo di come"), the first take is cut. The first take must open a sentence or clause, and the speaker must stop between the takes, so a phrase repeated on purpose stays. With real Whisper on synthetic speech this found no false removals in about 28 minutes of read and formal speech; it has not been measured on creator recordings.
- **Filler words** ("ehm", "mm", and "eh", "ah", "beh" at the edge of a segment) are cut only when Whisper writes them. On real speech it often does not: in a small pilot on formal Italian speeches it wrote none of 15 annotated hesitations, so most hesitations stay in the edit.
- **Editing styles**: Natural, Dynamic, or manual control of the minimum silence and the margins.
- **Exports**: a Premiere Pro XML sequence (nothing re-encoded) or an MP4, with optional SRT subtitles. Render, XML and subtitles share one frame-exact timeline. The original video is never modified or overwritten.
- **Several videos** chosen together are processed one after another into a folder, without replacing existing files; a failed one can be retried alone.

What it does not do yet is listed in the guide: [What Klipp does not do yet](GUIDE.md#what-klipp-does-not-do-yet).

## How it works

Klipp is a [Tauri](https://tauri.app) app with a React interface and a local Python engine. The engine transcribes with [faster-whisper](https://github.com/SYSTRAN/faster-whisper) on the CPU, plans the cuts from the words and the audio level, aligns them to video frames and renders with an LGPL build of [FFmpeg](https://ffmpeg.org) that the project compiles itself. The interface talks to the engine over a loopback port with a per-session token. Details are in [docs/architecture.md](docs/architecture.md).

Transcription measurements (speed, word error rate, memory) are in [benchmarks/asr/README.md](benchmarks/asr/README.md).

## Speech models

The Whisper model is downloaded from Hugging Face the first time it is needed, at a pinned revision, and checked against known SHA-256 digests before use. An interrupted download resumes where it stopped, and installed models work offline. tiny, base, small and medium are available; small is more accurate than base and takes about three times as long.

## Building from source

Requirements: Node.js 22, Rust stable, Python 3.11 and the native build tools Tauri needs on your system. The full setup, the FFmpeg build and the tests are in [docs/development.md](docs/development.md); releases and signing in [docs/releasing.md](docs/releasing.md).

## Contributing

Bug reports with steps to reproduce are the most useful contribution: see [CONTRIBUTING.md](CONTRIBUTING.md). Questions and ideas go in Discussions. Security problems: [SECURITY.md](SECURITY.md).

## Third-party components

Klipp is built on open-source components, among them FFmpeg under the GNU Lesser General Public License 2.1. Every installer carries their licenses and notices in a `licenses` folder, and each release publishes the corresponding FFmpeg source. Details are in [docs/releasing.md](docs/releasing.md#licenses).
