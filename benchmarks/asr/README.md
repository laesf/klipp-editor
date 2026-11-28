# Transcription benchmark

Measures how fast each Whisper configuration transcribes a real Italian reading, how accurate the text is, and how good the cuts are that Klipp plans from it. Use it before changing the model, the decoding options or the cut logic.

## Source

- **Audio:** *Cuore* by Edmondo De Amicis, chapter "Ottobre", read by Filippo Gioachin for LibriVox. 38 minutes, 64 kbit/s MP3, public domain. [Book page](https://librivox.org/cuore-by-edmondo-de-amicis/) · [file](https://www.archive.org/download/cuore_fg_librivox/cuore_01_deamicis_64kb.mp3) (SHA-256 `086a5a10…790341f`). `run.py` downloads it into `.cache/`, which git ignores, and checks the digest.
- **Reference text:** `reference.txt`, the ten sections of "Ottobre" from Italian Wikisource (`Cuore (1889)/Ottobre/<section>`, retrieved 2026-11-15). Wikisource's metadata, navigation and page markers were removed. The novel is in the public domain; the Wikisource transcription, by the [contributors of Italian Wikisource](https://it.wikisource.org/wiki/Cuore_(1889)/Ottobre), is available under [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) and GFDL, and `reference.txt`, adapted from it as described above, is distributed under CC BY-SA 3.0, not under the license of the rest of this repository.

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

**After pauses were also cut on the audio** (2026-11-18, engine at `92032ed`, same machine; `plan_cuts` now also cuts the pauses the loudness shows inside word timestamps):

| Model | Batch | Time | Peak RSS | WER | Pauses shortened | Silence left | Cuts on speech |
|---|---|---|---|---|---|---|---|
| base | 4 | 16.9 s | 1.8 GB | 16.6 % | 48/48 | 7.0 s | 12/318 |
| small | 4 | 45.5 s | 2.7 GB | 10.6 % | 48/48 | 6.4 s | 19/335 |
| medium | — | 166.3 s | 2.8 GB | 7.9 % | 48/48 | 10.0 s | 15/247 |
| medium | 4 | 114.3 s | 4.0 GB | 7.6 % | 48/48 | 10.9 s | 17/241 |

WER is unchanged from the first table; the transcription did not change, only how its gaps are cut. tiny and large-v3-turbo were not measured again.

**Variation between runs.** An earlier run of the same configurations, with an equivalent script, gave the same WER and cut figures (within 0.3 points of WER). Times and memory differed: small sequential took 89.0 s instead of 72.8 s, and medium at batch 4 peaked at 4.5 GB instead of 4.0 GB. Treat times as ±20 % and compare configurations measured in the same session.

## Findings

Measured:
- **Batching:** a batch of 4 makes tiny, base and small 1.5–2× faster, with WER within a point and pause handling level or better. This is why the app batches them.
- **Batch size:** a batch of 8 adds little speed over 4 but uses far more memory (base 3.0 GB against 1.9 GB).
- **medium:** batching makes it 1.45× faster (114 s against 166 s) with the same WER. It used to shorten fewer pauses (34 against 42), because its word timestamps run over them; since pauses are also cut on the audio both modes shorten 48 of 48. Its peak memory rises from 2.8 to 4.0 GB, so the app batches medium only on machines with at least 16 GB of RAM (15 GiB reported, since Windows reports a little less than is installed), and decodes it sequentially when the RAM cannot be read.
- **Loops:** the batched pipeline has no temperature fallback. With small and the audio split differently, one 30 s chunk came back as "— — —…" (compression ratio 4.03 against about 1.5) and lost 55 words, which the edit would have cut as silence. The engine now decodes such a segment again sequentially; on that run WER went from 14.0 % back to 10.1 %.
- **large-v3-turbo:** the most accurate, but its word timestamps run over pauses, so pause removal based on the gaps between words barely worked (13 of 48). It has not been measured with the pauses cut on the audio, and the app does not ship it.
- **Threads:** in an earlier run on the same machine, `cpu_threads=8` made base sequential about 3× slower than the default (84.5 s against 28.9 s).

Not yet verified:
- **Fillers:** this recording contains none. In a small pilot (three Italian speeches from the European Parliament, about 18 minutes, 15 hesitations annotated by one person), base and small, batched or not, transcribed none of the 15 as a filler: Whisper stretched the neighbouring word over them. So the word-based filler removal acts only when Whisper writes the filler, and whether batching changes that could not be measured. The pilot is formal parliamentary speech with one annotator; it is not a validation on other kinds of speech.
- **Other machines:** results on Intel Macs, Windows and machines with less memory are unknown.
- **Spontaneous speech:** how these figures carry over to unscripted speech with hesitations and several speakers is unknown.
