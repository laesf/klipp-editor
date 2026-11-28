# Checks on other hardware

CI builds, installs and starts the unsigned Windows installer on every push, and keeps it as the `windows-installer` artifact of the run for seven days. These checks need hardware or software that CI does not have.

**Windows app.** On a Windows 10 or 11 PC without development tools, download the installer from the latest green CI run, then:

1. run it: without a signature Windows SmartScreen warns about an unknown publisher (More info > Run anyway); note the Windows version and the warning shown;
2. open Klipp: the start button changes from "Starting the engine…" within about a minute on the first start;
3. import an MP4 recorded with a phone or OBS, enable "Review the cuts before exporting", analyse it (the first analysis downloads the model), play the preview and export for Premiere and as MP4;
4. choose three videos at once and export them into a folder; cancel one while it waits;
5. end `server-backend.exe` in Task Manager during an analysis: the app says the engine stopped; "Restart the engine" brings it back and "Retry the failed ones" finishes the batch;
6. close Klipp: no `server-backend.exe` stays in Task Manager.

Send `%LOCALAPPDATA%\com.klipp.desktop\logs\backend.log` with the result: it names the encoder each render used.

**Premiere Pro import.** On the machine with Premiere, with the development environment installed, follow the steps at the top of `benchmarks/premiere/roundtrip.py`. In short: `roundtrip.py sources <folder>` writes 14 test sources and their XML; import each XML, export it with Match Sequence Settings into one folder, then `roundtrip.py report <folder> <exports> --output results.json` checks every frame and the audio and lists the missing exports.

**Other hardware.** With the development environment, `python benchmarks/batch/run.py --model small --output batch.json` measures a batch of three videos one after another and queued, with peak memory and how fast the interface would get progress. Useful on 8 GB machines and on Windows; send the JSON.

**Releases.** Code signing, notarization and the downloaded release artifacts can be checked only once signing credentials exist, on a clean Windows PC and an Apple Silicon Mac.
