# Klipp user guide

Klipp cuts pauses and false starts out of recorded speech and gives you either a Premiere Pro sequence or a finished MP4. Everything runs on your computer.

Read [What Klipp does not do yet](#what-klipp-does-not-do-yet) before relying on it for a deadline.

## Requirements

- **macOS** 14 Sonoma or later on a Mac with Apple Silicon (M1 or later). Intel Macs are not supported.
- **Windows** 10 or 11, 64-bit (x64). On the N editions, MP4 export needs Microsoft's Media Feature Pack: on Windows 11 install it from Settings › Apps › Optional features › View features, on Windows 10 from Settings › Apps › Apps and Features › Optional features › Add a feature, then restart. The Premiere sequence works without it.
- Free disk space for the speech model you choose: from 78 MB (tiny) to 1.5 GB (medium), plus room for the exported videos.
- An internet connection the first time each speech model is used. After that Klipp works offline.

Memory use depends on the model: about 1.9 GB with base and 2.3 GB with small while analysing; medium uses up to 4 GB on computers with at least 16 GB of RAM. Klipp has not yet been tested on computers with 8 GB.

## Install

**macOS.** Open the DMG and drag Klipp into Applications, then open it from Applications.

**Windows.** Run the installer. It installs Klipp for your user account only, without administrator rights, and adds it to the Start menu. Windows SmartScreen can show "Windows protected your PC" for an app it has not seen often yet; check that the publisher shown is the one on the download page, then choose More info › Run anyway.

## Update

Klipp does not update itself yet. Quit Klipp, then install the new version over the old one: on macOS drag it into Applications and choose Replace, on Windows run the new installer. Downloaded speech models, logs and settings stay. What changed in each version is in the release notes.

## First start

The first start can take up to a minute while Klipp prepares its local engine; the button reads "Starting the engine…" until it is ready. Later starts take a few seconds.

The first analysis with each speech model downloads it (the progress shows "Downloading the speech model", "first use only"). The download is checked against fixed checksums before use, and an interrupted download resumes where it stopped.

## Edit a video

1. Drop one or more videos (MP4, MOV or MKV) on the window, or click **Choose videos…**.
2. In **Settings**, pick an editing style:
   - **Natural** leaves breathing room between sentences;
   - **Dynamic** cuts pauses and false starts for a tighter edit;
   - **Manual** lets you set the minimum silence and the margins before and after speech.
3. Choose the speech language (Italian, English or automatic) and the **Accuracy** (speech model). small is more accurate than base and takes about three times as long.
4. Choose **Export as**: **Premiere Pro** (an XML sequence that cuts the original, with nothing re-encoded) or an MP4 video. Optionally add SRT subtitles on the edited timeline.
5. To check the cuts first, turn on **Review the cuts before exporting** (one video at a time). Click a block in the cut timeline to include or exclude its sentence, and play the preview.
6. Start, then choose where to save. Klipp never modifies or overwrites the original video, and with several videos it never overwrites existing files in the folder.

Several videos chosen together are analysed in list order with the same settings and saved into the folder you choose. You can cancel one while it waits; **Retry the failed ones** runs again only those that did not finish.

## Open the sequence in Premiere Pro

In Premiere Pro choose File › Import and select the XML file. The sequence points at the original video, so keep the video where it was when you exported, or relink it in Premiere if you move it.

The import into Premiere Pro has not yet been verified on a real installation: if a sequence looks wrong (missing clips, audio out of sync, wrong frame rate), please report it with the XML and the video's details.

## What Klipp does not do yet

- **Filler words** ("um", "uh", "ehm") are cut only when the transcript picks them up, which on real speech it often does not; most hesitations stay in the edit.
- **False starts** are found when a phrase is said again straight away after a stop. Repetitions further apart, retakes of a whole take and content choices are left to you.
- Each video becomes its own edit: Klipp does not combine several clips into one sequence.
- HDR video is converted to standard range without tone mapping in the MP4 export, and variable frame rate recordings are exported at a constant frame rate.
- Smart Zoom applies only to MP4 exports. Subtitle timing inside a sentence is estimated.
- There is no undo history, and a review is not saved as a project: closing Klipp discards it. Your settings and the interface language are kept.

## Privacy

Video and audio never leave your computer. The only network access is the download of speech models from Hugging Face, the first time each one is used. Klipp sends no usage data or crash reports.

## Where Klipp keeps its files

| | macOS | Windows |
| --- | --- | --- |
| Speech models | `~/Library/Application Support/com.klipp.desktop/models` | `%LOCALAPPDATA%\com.klipp.desktop\models` |
| Log | `~/Library/Logs/com.klipp.desktop/backend.log` | `%LOCALAPPDATA%\com.klipp.desktop\logs\backend.log` |

Deleting a model folder frees its space; Klipp downloads the model again when it is next needed.

## Open-source components

Klipp includes open-source components, among them FFmpeg under the GNU Lesser General Public License 2.1. Their licenses and notices are in the `licenses` folder of the app: `Klipp.app/Contents/Resources/licenses` on macOS (Control-click Klipp › Show Package Contents), `%LOCALAPPDATA%\Klipp\licenses` on Windows. The source code of the FFmpeg build is attached to each release.

## Troubleshooting

- **"The video engine did not start" or "Engine stopped".** Click **Restart the engine**; the video and your settings stay as they were. If it keeps happening, restart Klipp.
- **The model download fails.** Klipp says why: no connection, the server refused or is busy (try again later), or not enough disk space (the message gives how much is needed).
- **A video cannot be read.** Klipp needs a video with an audio track in a common format (H.264, HEVC, ProRes; AAC or PCM audio). Try re-exporting it from the camera or phone app.
- **Reporting a problem.** Open an issue on Klipp's GitHub repository, the page you downloaded Klipp from, and describe what you did; questions and suggestions go in its Discussions. Settings › Interface › **Show the log** shows `backend.log`, which helps to find the cause. It contains technical details and can contain the names and folders of your videos, not the videos themselves. Issues are public: read the log and remove anything you do not want to share before attaching it.

## Uninstall

**macOS.** Quit Klipp and move it from Applications to the Bin. To remove the models and logs too, delete the two folders listed above.

**Windows.** Settings › Apps › Installed apps › Klipp › Uninstall. The models and logs in `%LOCALAPPDATA%\com.klipp.desktop` can be deleted afterwards.
