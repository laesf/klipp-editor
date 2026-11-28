# Klipp

[![CI](https://github.com/laesf/klipp-editor/actions/workflows/ci.yml/badge.svg)](https://github.com/laesf/klipp-editor/actions/workflows/ci.yml) [![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

Klipp removes the dead time from recorded speech. You give it a talk, a lesson or a video to camera; it transcribes the speech on your computer, cuts the pauses and false starts, and exports either a Premiere Pro sequence that cuts the original file or a finished MP4.

It runs on macOS 14 or later with Apple Silicon and on Windows 10 and 11 (x64). Video and audio stay on your computer: the only download is the speech model, the first time you use it.

There is no binary release yet. Installers will appear under [Releases](https://github.com/laesf/klipp-editor/releases) once they are signed; until then Klipp can be built from source. The [user guide](GUIDE.md) covers installation and use, [PRIVACY.md](PRIVACY.md) what the app stores, and the [changelog](CHANGELOG.md) what each version changed.

## What it cuts

Pauses are cut where the transcript has a gap longer than the editing style allows. Whisper often stretches a word over the silence that follows it, so Klipp also looks at the audio level inside the word timestamps, and it measures the padding around each cut on the audio rather than on the transcript.

A false start is a phrase of two or more words said again straight away ("oggi vi parlo di… oggi vi parlo di come"): Klipp keeps the last take. The first take has to open a sentence or a clause and the speaker has to stop before repeating it, so that a phrase repeated on purpose ("uno due tre, uno due tre, via") stays. On about 28 minutes of read and formal speech this removed nothing it should have kept; it has not yet been measured on creator recordings.

Filler words ("ehm", "mm", and "eh", "ah", "beh" at the edge of a segment) are cut only when Whisper writes them down, and on real speech it usually does not: in a small test on formal Italian speeches it wrote none of 15 hesitations. Expect most of them to stay in the edit.

You choose between a Natural and a Dynamic style, or set the minimum silence and the margins yourself, and you can review the cuts of a video before exporting it. The Premiere XML re-encodes nothing; the MP4, the XML and the optional SRT subtitles are built from the same frame-exact timeline. Several videos can be processed in one go into a folder. Klipp never modifies or overwrites the original file. The guide lists [what it does not do yet](GUIDE.md#what-klipp-does-not-do-yet).

## How it is built

Klipp is a [Tauri](https://tauri.app) app: a React interface, a small Rust host and a Python engine that runs as a local process. The engine transcribes with [faster-whisper](https://github.com/SYSTRAN/faster-whisper) on the CPU, plans the cuts from the words and the audio, moves every cut to the quietest frame boundary nearby, and renders with an LGPL build of [FFmpeg](https://ffmpeg.org) compiled by the project. [docs/architecture.md](docs/architecture.md) describes the pieces; speed, accuracy and memory measurements are in [benchmarks/asr/README.md](benchmarks/asr/README.md).

The speech models (tiny, base, small, medium) come from Hugging Face at a pinned revision and are checked against known SHA-256 digests. small is noticeably more accurate than base and takes about three times as long.

To build Klipp you need Node.js 22, Rust, Python 3.11 and the native tools Tauri requires; [docs/development.md](docs/development.md) has the steps, including the FFmpeg build, and [docs/releasing.md](docs/releasing.md) the release process.

## Contributing

The most useful contribution right now is a bug report with the steps that reproduce it. [CONTRIBUTING.md](CONTRIBUTING.md) explains what to include and how pull requests are checked. Questions and ideas belong in Discussions; security issues go through [SECURITY.md](SECURITY.md).

## License

Klipp is released under the [Apache License 2.0](LICENSE). A few files and the third-party components in the installers have their own licenses, listed in [NOTICE](NOTICE); among them is FFmpeg, under the LGPL 2.1, whose source is published with every release.

The name Klipp and its icon identify the builds published here. If you distribute your own build, please give it a different name and icon.
