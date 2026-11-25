# Changelog

Each release has a section named after its version; the release workflow publishes that section as the release notes and refuses a tag without one. Until the tag, changes go under "Unreleased", which is renamed to the version when it is tagged.

## 1.0.0-rc.1

First public release.

- Cuts pauses and false starts from speech, transcribed locally with Whisper; filler words are cut only when Whisper writes them, which on real speech is rare.
- Natural and Dynamic editing styles, or custom controls; optional review of the proposed cuts of a single video.
- Exports a Premiere Pro XML sequence or an MP4, with optional SRT subtitles. Several videos chosen together are processed one after another.
- Speech models are downloaded on first use, checked against pinned SHA-256 digests, and resume after an interrupted download.
- macOS 14 or later on Apple Silicon, and Windows 10 or 11 x64.
