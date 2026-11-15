# Transcription benchmark

Measures how fast each Whisper configuration transcribes a real Italian reading, how accurate the text is, and how good the cuts are that Klipp plans from it. Use it before changing the model, the decoding options or the cut logic.

## Source

- **Audio:** *Cuore* by Edmondo De Amicis, chapter "Ottobre", read by Filippo Gioachin for LibriVox. 38 minutes, 64 kbit/s MP3, public domain. [Book page](https://librivox.org/cuore-by-edmondo-de-amicis/) · [file](https://www.archive.org/download/cuore_fg_librivox/cuore_01_deamicis_64kb.mp3) (SHA-256 `086a5a10…790341f`). `run.py` downloads it into `.cache/`, which git ignores, and checks the digest.
- **Reference text:** `reference.txt`, the ten sections of "Ottobre" from Italian Wikisource (`Cuore (1889)/Ottobre/<section>`, retrieved 2026-11-15). Wikisource's metadata, navigation and page markers were removed. The novel is in the public domain; the Wikisource transcription is available under CC BY-SA 3.0 and GFDL.

The audio is read speech by a single speaker with no hesitations. It shows speed, accuracy and pause handling, but says nothing about fillers or spontaneous speech.

## Configuration

- **Audio window:** 600 s starting at 26 s. The skipped opening is the LibriVox notice and the book title, which are not in the reference.
- **Transcription:** `SemanticVideoEngine.transcribe` with the app's own options (language `it`, beam 5, VAD, word timestamps). Only `--batch-size` varies.
- **Cuts:** `SemanticVideoEngine.plan_cuts` with audio alignment, in the app's two editing styles:
  - dynamic: pauses over 0.45 s, padding 0.10/0.20 s, fillers removed;
  - natural: pauses over 0.9 s, padding 0.18/0.38 s, fillers kept.

## Run

From the repository root, with the backend environment and one configuration at a time so runs do not compete for the CPU:

```sh
.venv/bin/python benchmarks/asr/run.py --model base --batch-size 4 --output results.jsonl
.venv/bin/python benchmarks/asr/run.py --model-dir <any CTranslate2 Whisper model folder>
```

`--model` downloads the app's pinned model into `KLIPP_MODEL_DIR` (default `~/.klipp/models`).

## Metrics

| Field | Meaning |
|---|---|
| `transcribe_s`, `realtime_x` | Time to transcribe the window once the model is loaded, and the speed relative to real time. |
| `peak_rss_mb` | Peak resident memory of the process. This includes the whole decoded chapter (about 150 MB). |
| `wer` | Word error rate against the reference. Words are compared lower-cased without punctuation. The reference may end anywhere, because the audio window does not end on a sentence. |
| `pauses_shortened` / `pauses` | Real pauses longer than the style's limit, and how many of them are shortened to no more than the padding. A pause is a run of at least 0.45 s below the speech threshold the engine itself uses: 12 dB above the 10th-percentile level, and at least −60 dBFS. |
| `pause_silence_left_s` | How much silence from those pauses is kept in the edit. |
| `cuts_on_speech` / `cuts` | Cut points that land on speech, which is likely to sound clipped. |
| `speech_energy_lost` | Share of the speech energy that the edit removes. |

## Results

MacBook Pro M1 Pro (8 cores, 16 GB), macOS 27.0.1, CPU, default thread count. Measured on 2026-11-15 with the engine at `bd3be2c`. Cut columns use the dynamic style.

| Model | Batch | Time | × real time | Peak RSS | WER | Pauses shortened | Silence left | Cuts on speech |
|---|---|---|---|---|---|---|---|---|
| tiny | — | 18.5 s | 32.4 | 1.4 GB | 24.7 % | 38/48 | 11.9 s | 43/245 |
| tiny | 4 | 10.9 s | 55.0 | 1.5 GB | 23.4 % | 40/48 | 11.8 s | 48/288 |
| base | — | 28.0 s | 21.4 | 1.5 GB | 15.7 % | 45/48 | 8.2 s | 15/315 |
| base | 4 | 16.8 s | 35.7 | 1.9 GB | 16.6 % | 43/48 | 8.6 s | 12/308 |
| base | 8 | 14.8 s | 40.4 | 3.0 GB | 16.6 % | 43/48 | 8.6 s | 12/308 |
| small | — | 72.8 s | 8.2 | 2.0 GB | 10.0 % | 43/48 | 10.1 s | 28/323 |
| small | 4 | 47.6 s | 12.6 | 2.7 GB | 10.6 % | 48/48 | 6.4 s | 19/335 |
| medium | — | 167.5 s | 3.6 | 2.8 GB | 7.9 % | 42/48 | 11.9 s | 15/235 |
| medium | 4 | 119.8 s | 5.0 | 4.0 GB | 7.6 % | 34/48 | 14.7 s | 17/213 |
| large-v3-turbo¹ | — | 103.1 s | 5.8 | 2.8 GB | 5.7 % | 13/48 | 22.8 s | 9/101 |
| large-v3-turbo¹ | 4 | 77.3 s | 7.8 | 3.7 GB | 4.5 % | 5/48 | 25.3 s | 2/18 |

¹ `mobiuslabsgmbh/faster-whisper-large-v3-turbo` at revision `0a363e9`. The app does not ship it.

**Variation between runs.** An earlier run of the same configurations, with an equivalent script, gave the same WER and cut figures (within 0.3 points of WER). Times and memory differed: small sequential took 89.0 s instead of 72.8 s, and medium at batch 4 peaked at 4.5 GB instead of 4.0 GB. Treat times as ±20 % and compare configurations measured in the same session.

## Findings

Measured:
- **Batching:** a batch of 4 makes tiny, base and small 1.5–2× faster, with WER within a point and pause handling level or better. This is why the app batches these three.
- **Batch size:** a batch of 8 adds little speed over 4 but uses far more memory (base 3.0 GB against 1.9 GB).
- **medium:** batching makes it only 1.4× faster and shortens fewer pauses (34 against 42), so it decodes sequentially.
- **large-v3-turbo:** the most accurate, but its word timestamps run over pauses, so pause removal based on the gaps between words barely works.
- **Threads:** in an earlier run on the same machine, `cpu_threads=8` made base sequential about 3× slower than the default (84.5 s against 28.9 s).

Not yet verified:
- **Soft fillers:** with batching, Whisper returns one segment per speech chunk of up to 30 s instead of roughly one per sentence (3 segments instead of 20 on a synthetic filler clip). Soft fillers ("eh", "ah", "beh") are only removed at segment edges, so batching may remove fewer of them. This recording contains none, so the effect is unmeasured.
- **Other machines:** results on Intel Macs, Windows and machines with less memory are unknown.
- **Spontaneous speech:** how these figures carry over to unscripted speech with hesitations and several speakers is unknown.
