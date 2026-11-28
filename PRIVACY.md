# Privacy

Klipp is a desktop app that works on your computer. It has no accounts, no servers of its own and no analytics.

## What stays on your computer

- **Your videos and their audio** are read and processed locally. Transcripts, cut plans and exports are written only to the folders you choose, and transcripts are kept in memory only while Klipp is open.
- **Settings and the interface language** are stored in the app's local storage.
- **The engine log** (`backend.log`, see the [user guide](GUIDE.md#where-klipp-keeps-its-files)) records what the engine did, including the names and folders of the videos you opened and any errors. It stays on your computer; the current and the previous session are kept.

Klipp sends no usage data, crash reports or telemetry.

## Network access

The only connection Klipp makes is to download a speech model from Hugging Face (`huggingface.co`) the first time that model is used. The request names the model file and nothing about your videos; like any download, it reveals your IP address to Hugging Face, whose privacy policy applies. Once a model is installed, Klipp works offline.

## GitHub

Downloads, issues and discussions are hosted by GitHub, under GitHub's privacy statement. Issues and discussions are public: if you attach `backend.log`, remove the file names and folders you do not want to publish.

## Changes

Changes to what Klipp stores or sends are listed in the [changelog](CHANGELOG.md) of the release that makes them.
