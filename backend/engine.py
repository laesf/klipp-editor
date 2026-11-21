"""Speech-aware segment detection for Klipp."""

import contextlib
import gc
import re
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import av
from faster_whisper import BatchedInferencePipeline, WhisperModel
# Private helpers, so faster-whisper stays pinned: before an upgrade,
# test_decodes_the_same_samples_as_faster_whisper must still pass.
from faster_whisper.audio import _group_frames, _ignore_invalid_frames, _resample_frames
import faster_whisper.transcribe as whisper_transcribe
import numpy as np

SAMPLE_RATE = 16000
LOUDNESS_FRAME = 0.01


class JobCancelled(Exception):
    """Raised when the user cancels a running analysis or export."""


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float


def decode_audio(path: str) -> np.ndarray:
    """The first audio stream as 16 kHz mono, sample for sample as faster_whisper.decode_audio.

    That function keeps the recording three times over at its peak (16-bit
    buffer, float copy, scaled copy): 1.27 GB for two hours instead of 0.82.
    """
    resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    with av.open(path, mode="r", metadata_errors="ignore") as container:
        frames = _resample_frames(_group_frames(_ignore_invalid_frames(container.decode(audio=0)), 500000), resampler)
        chunks = [frame.to_ndarray().reshape(-1) for frame in frames]
    del resampler
    gc.collect()
    audio = np.empty(sum(len(chunk) for chunk in chunks), np.float32)
    position = 0
    for chunk in chunks:
        np.multiply(chunk, np.float32(1 / 32768), out=audio[position : position + len(chunk)])
        position += len(chunk)
    return audio


def loudness_envelope(audio: np.ndarray) -> np.ndarray:
    """RMS level of each 10 ms frame of 16 kHz audio."""
    frame = int(SAMPLE_RATE * LOUDNESS_FRAME)
    usable = len(audio) // frame * frame
    return np.sqrt(np.mean(np.square(audio[:usable].reshape(-1, frame)), axis=1))


# Words grouped by the speech segments Whisper returned. The grouping matters:
# soft fillers are only treated as fillers at the edge of a segment.
Transcript = list[list[Word]]


class SemanticVideoEngine:
    STRONG_PUNCTUATION = {".", "?", "!"}
    # Whisper spells hesitations inconsistently ("M", "mm", "em", "ehmm"), so
    # fillers are compared after collapsing repeated letters.
    HARD_FILLERS = {"ehm", "em", "uhm", "um", "uh", "mh", "m", "hm"}
    SOFT_FILLERS = {"eh", "ah", "beh"}
    # A take said again after a longer silence is more likely a new point.
    MAX_FALSE_START_GAP = 10.0
    MAX_FALSE_START_WORDS = 12
    CLAUSE_PAUSE = 0.3
    # Word timestamps are often 50-100 ms off, which matters most for cuts
    # around fillers inside a sentence. Boundaries move to the quietest point
    # this close to where the timestamps put them.
    SNAP_WINDOW = 0.08
    # Whisper often starts the first word after a pause too early, sometimes
    # by more than half a second, so padding is measured from the audio: a
    # frame is speech when it is 12 dB above the noise floor, or within 20 dB
    # of the loudest frame for quiet speakers.
    SPEECH_ABOVE_FLOOR = 10 ** (12 / 20)
    SPEECH_BELOW_PEAK = 10 ** (-20 / 20)
    MIN_SPEECH_LEVEL = 10 ** (-60 / 20)

    _DECODE_OPTIONS = {"beam_size": 5, "word_timestamps": True, "vad_filter": True, "condition_on_previous_text": False}
    # faster-whisper's own threshold for a decoding that repeats itself.
    LOOP_COMPRESSION_RATIO = 2.4
    # Speech the VAD hears and no word covers for this long was not decoded.
    LOST_SPEECH = 1.0
    LOST_SPEECH_MARGIN = 0.1
    TRANSCRIBE_WINDOW = 600.0
    WINDOW_SPLIT_SEARCH = 30.0

    _loaded_model = None
    _loaded_model_dir: str | None = None

    @classmethod
    def _get_or_load_model(cls, model_dir: str, batched: bool):
        if cls._loaded_model is None or cls._loaded_model_dir != model_dir:
            cls._load_model(model_dir)
        return BatchedInferencePipeline(cls._loaded_model) if batched else cls._loaded_model

    @classmethod
    def _load_model(cls, model_dir: str) -> None:
        if cls._loaded_model is not None:
            del cls._loaded_model
            cls._loaded_model = None
            cls._loaded_model_dir = None
            gc.collect()
        # CUDA libraries are not bundled with the app, so "auto" would pick a
        # GPU on NVIDIA machines and then fail to load cuBLAS/cuDNN.
        cls._loaded_model = WhisperModel(model_dir, device="cpu", compute_type="auto")
        cls._loaded_model_dir = model_dir

    @classmethod
    def _windows(cls, audio: np.ndarray) -> list[tuple[int, int]]:
        """Split long audio at its quietest moment near every TRANSCRIBE_WINDOW.

        Whisper's VAD and the batched pipeline hold several copies of all the
        audio they get at once: 3 GB for two hours with base. Windows split
        in silence keep that to a few minutes of audio and cut no word.
        """
        window = int(cls.TRANSCRIBE_WINDOW * SAMPLE_RATE)
        search = int(cls.WINDOW_SPLIT_SEARCH * SAMPLE_RATE)
        frame = int(SAMPLE_RATE * LOUDNESS_FRAME)
        bounds = [0]
        while len(audio) - bounds[-1] > window + search:
            low = bounds[-1] + window - search
            quietest = int(np.argmin(loudness_envelope(audio[low : low + 2 * search])))
            bounds.append(low + quietest * frame)
        bounds.append(len(audio))
        return list(zip(bounds, bounds[1:]))

    @staticmethod
    def _clean_filler(word_str: str) -> str:
        letters = "".join(char for char in word_str.lower() if char.isalpha())
        return re.sub(r"(.)\1+", r"\1", letters)

    @classmethod
    def transcribe(
        cls,
        audio: np.ndarray,
        model_dir: str,
        language: str = "it",
        should_cancel: Callable[[], bool] | None = None,
        on_progress: Callable[[float], None] | None = None,
        batch_size: int | None = None,
    ) -> Transcript:
        """Transcribe 16 kHz mono audio, reporting the fraction of it processed.

        With ``batch_size``, speech chunks found by the VAD are decoded that
        many at a time instead of one after the other.
        """
        model = cls._get_or_load_model(model_dir, batched=batch_size is not None)
        options = {"batch_size": batch_size} if batch_size is not None else {}
        language_code = language if language != "auto" else None
        duration = len(audio) / SAMPLE_RATE

        def check_cancel() -> None:
            if should_cancel is not None and should_cancel():
                raise JobCancelled

        def words_of(raw_segment, offset: float) -> list[Word]:
            return [
                Word(word.word, offset + max(0.0, float(word.start)), offset + max(0.0, float(word.end)))
                for word in raw_segment.words or []
            ]

        def decode_alone(window: np.ndarray, low: float, high: float) -> list:
            # At temperature 0 so the cuts stay the same from run to run
            # (Whisper's fallback samples at random). Only if that loops too
            # are repeated three-token sequences forbidden: that also garbles
            # phrases said twice, so it is kept to these spans.
            sequential = cls._get_or_load_model(model_dir, batched=False)
            span = window[int(low * SAMPLE_RATE) : int(high * SAMPLE_RATE)]
            for extra in ({}, {"no_repeat_ngram_size": 3}):
                redone, _ = sequential.transcribe(span, language=language_code, temperature=0.0, **extra, **cls._DECODE_OPTIONS)
                redone = list(redone)
                check_cancel()
                if all(segment.compression_ratio <= cls.LOOP_COMPRESSION_RATIO for segment in redone):
                    break
            return [words_of(segment, low) for segment in redone]

        transcript = []
        for begin, end in cls._windows(audio):
            window = audio[begin:end]
            with cls._recording_vad() as heard:
                raw_segments, info = model.transcribe(window, language=language_code, **cls._DECODE_OPTIONS, **options)
                # Every window is in the language detected in the first one.
                language_code = info.language
                offset = begin / SAMPLE_RATE
                # Transcription runs lazily while the generator is consumed, so each
                # segment is a natural point to report progress and to cancel.
                found = []
                for raw_segment in raw_segments:
                    check_cancel()
                    if on_progress is not None and duration > 0:
                        on_progress(min(1.0, (offset + raw_segment.end) / duration))
                    found.append(raw_segment)
            decoded = []
            for index, raw_segment in enumerate(found):
                if batch_size is None or raw_segment.compression_ratio <= cls.LOOP_COMPRESSION_RATIO:
                    decoded.append(words_of(raw_segment, 0.0))
                    continue
                # A chunk stuck repeating itself ("— — — ...") loses its words,
                # and its speech would be cut as silence. It is decoded again
                # on its own, from the previous segment to the next one.
                low = found[index - 1].end if index else 0.0
                high = found[index + 1].start if index + 1 < len(found) else len(window) / SAMPLE_RATE
                decoded.extend(decode_alone(window, low, high))
            # The batched decoder decodes each chunk once and can end it early,
            # so a sentence after a pause in the same chunk was never
            # transcribed and its speech was cut as silence. (The sequential
            # one carries on from where it stopped.)
            if batch_size is not None:
                regions = cls._speech_regions(window, heard)
                for low, high in cls._lost_speech(regions, decoded, len(window) / SAMPLE_RATE):
                    decoded.extend(decode_alone(window, low, high))
            decoded = [words for words in decoded if words]
            decoded.sort(key=lambda words: words[0].start)
            transcript.extend([Word(w.text, offset + w.start, offset + w.end) for w in words] for words in decoded)
        gc.collect()
        return transcript

    @staticmethod
    @contextlib.contextmanager
    def _recording_vad():
        """Keep what faster-whisper's VAD finds while transcribing, instead of
        running it again (5 s for 10 minutes of audio). The pipeline calls the
        function by its module-level name; faster-whisper is pinned for this."""
        original = whisper_transcribe.get_speech_timestamps
        heard = []

        def recording(audio, *args, **kwargs):
            regions = original(audio, *args, **kwargs)
            heard.append((len(audio), regions))
            return regions

        whisper_transcribe.get_speech_timestamps = recording
        try:
            yield heard
        finally:
            whisper_transcribe.get_speech_timestamps = original

    @staticmethod
    def _speech_regions(audio: np.ndarray, heard: list) -> list[tuple[float, float]]:
        """Where the VAD heard speech in this audio, in seconds."""
        regions = next((found for length, found in reversed(heard) if length == len(audio)), [])
        return [(region["start"] / SAMPLE_RATE, region["end"] / SAMPLE_RATE) for region in regions]

    @classmethod
    def _lost_speech(
        cls, regions: list[tuple[float, float]], decoded: list[list[Word]], length: float
    ) -> list[tuple[float, float]]:
        """Spans of speech no word covers, widened by a margin up to the words around them."""
        words = sorted((word.start, word.end) for segment in decoded for word in segment)
        margin = cls.LOST_SPEECH_MARGIN
        spans = []
        for start, end in regions:
            cursor = start
            for word_start, word_end in [*words, (end, end)]:
                if word_end <= cursor:
                    continue
                gap_end = min(word_start, end)
                if gap_end - cursor >= cls.LOST_SPEECH:
                    before = max([0.0, *(e for s, e in words if e <= cursor)])
                    after = min([length, *(s for s, e in words if s >= gap_end)])
                    spans.append((max(before, cursor - margin), min(after, gap_end + margin)))
                cursor = max(cursor, word_end)
                if cursor >= end:
                    break
        # The VAD can split one stretch of speech in two; a part with no word
        # at all next to a lost span is lost with it, however short. Alone it
        # is left out: short wordless regions are mostly breaths and noise.
        for start, end in regions:
            if any(word_start < end and word_end > start for word_start, word_end in words):
                continue
            for index, (low, high) in enumerate(spans):
                if start - margin < high and end + margin > low:
                    spans[index] = (min(low, max(0.0, start - margin)), max(high, min(length, end + margin)))
        # Overlapping spans would transcribe the same words twice.
        merged: list[tuple[float, float]] = []
        for low, high in sorted(spans):
            if merged and low <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], high))
            else:
                merged.append((low, high))
        return merged

    @classmethod
    def plan_cuts(
        cls,
        transcript: Transcript,
        duration: float,
        remove_fillers: bool = True,
        max_pause: float = 0.45,
        pre_pad: float = 0.10,
        post_pad: float = 0.20,
        min_clip_duration: float = 0.05,
        loudness: np.ndarray | None = None,
    ) -> list[dict[str, Any]]:
        """Choose the parts of the source to keep.

        Pure and fast, so the same transcript can be re-edited with different
        settings without running the model again. With the ``loudness_envelope``
        of the audio, padding is measured from the speech actually heard and
        cut points are moved off speech onto nearby silence.
        """
        retained_words = []
        removed_fillers = []
        for words in transcript:
            for index, word in enumerate(words):
                cleaned = cls._clean_filler(word.text)
                soft_edge_filler = cleaned in cls.SOFT_FILLERS and (index == 0 or index == len(words) - 1)
                is_filler = cleaned in cls.HARD_FILLERS or soft_edge_filler
                if remove_fillers and is_filler:
                    removed_fillers.append((word.start, word.end))
                else:
                    retained_words.append(word)

        retained_words.sort(key=lambda word: (word.start, word.end))
        if remove_fillers:
            repeated = cls._false_starts(retained_words, loudness)
            removed_fillers += [(word.start, word.end) for index, word in enumerate(retained_words) if index in repeated]
            retained_words = [word for index, word in enumerate(retained_words) if index not in repeated]
        removed_fillers.sort()
        filler_starts = [start for start, _ in removed_fillers]
        if not retained_words:
            return []

        # Build natural speech blocks first. The removed word timestamps are
        # retained separately so the audio itself can be cut around each filler.
        blocks = [[retained_words[0]]]
        for word in retained_words[1:]:
            previous = blocks[-1][-1]
            silence_gap = word.start - previous.end
            punctuation_break = any(previous.text.strip().endswith(mark) for mark in cls.STRONG_PUNCTUATION)
            if silence_gap > max_pause or punctuation_break:
                blocks.append([word])
            else:
                blocks[-1].append(word)

        raw_blocks = [
            {
                "start": block[0].start,
                "end": block[-1].end,
                "words": block,
            }
            for block in blocks
        ]

        candidates = []
        for index, block in enumerate(raw_blocks):
            start = max(0.0, block["start"] - pre_pad)
            end = min(duration, block["end"] + post_pad)

            if index > 0:
                previous = raw_blocks[index - 1]
                silence = max(0.0, block["start"] - previous["end"])
                if silence < pre_pad + post_pad:
                    start = max(start, previous["end"] + silence / 2)
            if index < len(raw_blocks) - 1:
                following = raw_blocks[index + 1]
                silence = max(0.0, following["start"] - block["end"])
                if silence < pre_pad + post_pad:
                    end = min(end, block["end"] + silence / 2)
            candidates.append((start, end, block["words"]))

        threshold = cls._speech_threshold(loudness) if loudness is not None and len(loudness) else None
        result = []
        for start, end, words in candidates:
            cursor = start
            cuts = []
            if remove_fillers:
                filler_index = bisect_left(filler_starts, start - 0.01)
                while filler_index < len(removed_fillers):
                    filler_start, filler_end = removed_fillers[filler_index]
                    if filler_start - 0.01 >= end:
                        break
                    # A few milliseconds around the model timestamp prevents a
                    # consonant tail from leaking into the exported clip.
                    cut_start = max(start, filler_start - 0.01)
                    cut_end = min(end, filler_end + 0.01)
                    if cut_end > cursor and cut_start < end:
                        cuts.append((max(cursor, cut_start), cut_end))
                    filler_index += 1
            intervals = []
            for cut_start, cut_end in cuts:
                if cut_start > cursor:
                    intervals.append((cursor, cut_start))
                cursor = max(cursor, cut_end)
            if cursor < end:
                intervals.append((cursor, end))

            for interval_start, interval_end in intervals:
                interval_words = [
                    word
                    for word in words
                    if interval_start - 0.005 <= (word.start + word.end) / 2 <= interval_end + 0.005
                ]
                if not interval_words or interval_end - interval_start < min_clip_duration:
                    continue
                pieces = [(interval_start, interval_end)]
                if threshold is not None:
                    pieces = cls._split_on_silence(
                        interval_start, interval_end, loudness, threshold, max_pause, pre_pad, post_pad, min_clip_duration
                    )
                for piece_start, piece_end, piece_words in cls._assign_words(pieces, interval_words):
                    result.append(
                        {
                            "start": piece_start,
                            "end": piece_end,
                            "text": " ".join(word.text.strip() for word in piece_words),
                        }
                    )

        # Guard against overlapping word timestamps. Keep the boundary halfway
        # between clips so a frame is never rendered twice.
        result.sort(key=lambda segment: (segment["start"], segment["end"]))
        for index in range(1, len(result)):
            previous = result[index - 1]
            current = result[index]
            if current["start"] < previous["end"]:
                boundary = (current["start"] + previous["end"]) / 2
                previous["end"] = boundary
                current["start"] = boundary
        result = [segment for segment in result if segment["end"] > segment["start"]]
        if loudness is not None and len(loudness):
            cls._fit_to_speech(result, loudness, pre_pad, post_pad, min_clip_duration)
            cls._snap_to_silence(result, loudness, duration, min_clip_duration)
        return result

    @classmethod
    def _false_starts(cls, words: list[Word], loudness: np.ndarray | None = None) -> set[int]:
        """Indices of phrases the speaker said and then started again.

        A phrase of at least two words followed straight away by the same
        words is a false start: the first take is dropped and the last kept.
        Its last word may be cut short ("vi par, vi parlo"). The first take
        must open a sentence or clause, after punctuation or a pause, as a
        restart does: a phrase picked up from the middle of the previous
        sentence ("è stato molto difficile. Molto difficile da...") is
        rhetoric. Whisper's punctuation varies between models, so only its
        presence counts, not which mark it is. Single repeated words are left
        alone, since they are usually said on purpose.

        The speaker also stops before starting again: unless the first take
        ends on a cut-off word, the takes must be apart by CLAUSE_PAUSE, of
        silence in the ``loudness`` when it is given (Whisper's timestamps
        often run over the pause) or between the timestamps otherwise. A
        phrase repeated on purpose ("uno due tre, uno due tre, via") flows on:
        0.20 s of silence on synthetic speech against 0.41-0.79 s for restarts.
        """
        keys = [re.sub(r"\W", "", word.text.lower()) for word in words]
        threshold = cls._speech_threshold(loudness) if loudness is not None and len(loudness) else None

        def stops_before(again: int) -> bool:
            last, following = words[again - 1], words[again]
            if threshold is None:
                return following.start - last.end >= cls.CLAUSE_PAUSE
            # Whisper often starts the first word after a pause too early, so
            # the pause is looked for up to the middle of the second word.
            after = words[again + 1]
            first = int((last.start + last.end) / 2 / LOUDNESS_FRAME)
            quiet = loudness[first : int((after.start + after.end) / 2 / LOUDNESS_FRAME)] < threshold
            edges = np.flatnonzero(np.diff(np.concatenate(([0], quiet.astype(np.int8), [0]))))
            return len(edges) > 0 and (edges[1::2] - edges[::2]).max() * LOUDNESS_FRAME >= cls.CLAUSE_PAUSE

        def opens_clause(position: int) -> bool:
            if position == 0:
                return True
            previous = words[position - 1]
            ends_with_mark = not previous.text.strip()[-1:].isalnum()
            return ends_with_mark or words[position].start - previous.end >= cls.CLAUSE_PAUSE

        repeated: set[int] = set()
        index = 0
        while index < len(words):
            for length in range(min(cls.MAX_FALSE_START_WORDS, (len(words) - index) // 2), 1, -1):
                again = index + length
                first, second = keys[index:again], keys[again : again + length]
                if (
                    all(first)
                    and first[:-1] == second[:-1]
                    and second[-1].startswith(first[-1])
                    and words[again].start - words[again - 1].end <= cls.MAX_FALSE_START_GAP
                    and opens_clause(index)
                    and (second[-1] != first[-1] or stops_before(again))
                ):
                    repeated.update(range(index, again))
                    index = again
                    break
            else:
                index += 1
        return repeated

    @classmethod
    def _speech_threshold(cls, loudness: np.ndarray) -> float:
        return max(float(np.percentile(loudness, 10)) * cls.SPEECH_ABOVE_FLOOR, cls.MIN_SPEECH_LEVEL)

    @staticmethod
    def _split_on_silence(
        start: float,
        end: float,
        loudness: np.ndarray,
        threshold: float,
        max_pause: float,
        pre_pad: float,
        post_pad: float,
        min_clip_duration: float,
    ) -> list[tuple[float, float]]:
        """Cut the pauses the audio has inside one kept interval.

        On spontaneous speech Whisper often stretches a word over the pause
        and the hesitation next to it, so a pause can hide inside the word
        timestamps; the gap rule in plan_cuts never sees it.
        """
        first = int(start / LOUDNESS_FRAME)
        quiet = loudness[first : int(end / LOUDNESS_FRAME)] < threshold
        # Runs of quiet frames, as [begin, end) frame indices within the interval.
        edges = np.flatnonzero(np.diff(np.concatenate(([0], quiet.astype(np.int8), [0]))))
        pieces, cursor = [], start
        for begin, stop in zip(edges[::2], edges[1::2]):
            if begin == 0 or stop == len(quiet) or (stop - begin) * LOUDNESS_FRAME <= max_pause:
                continue
            cut_start = (first + begin) * LOUDNESS_FRAME + post_pad
            cut_end = (first + stop) * LOUDNESS_FRAME - pre_pad
            if cut_start - cursor >= min_clip_duration and end - cut_end >= min_clip_duration:
                pieces.append((cursor, cut_start))
                cursor = cut_end
        pieces.append((cursor, end))
        return pieces

    @staticmethod
    def _assign_words(pieces: list[tuple[float, float]], words: list[Word]) -> list[tuple[float, float, list[Word]]]:
        """Give each word to the piece it overlaps most.

        A piece no word is given to is still sound, so it is kept, labelled
        with the word that overlaps it most.
        """
        if len(pieces) == 1:
            return [(*pieces[0], words)]

        def overlap(piece: tuple[float, float], word: Word) -> float:
            return min(piece[1], word.end) - max(piece[0], word.start)

        given: list[list[Word]] = [[] for _ in pieces]
        for word in words:
            given[max(range(len(pieces)), key=lambda index: overlap(pieces[index], word))].append(word)
        return [
            (start, end, piece_words or [max(words, key=lambda word: overlap((start, end), word))])
            for (start, end), piece_words in zip(pieces, given)
        ]

    @classmethod
    def _fit_to_speech(
        cls, segments: list[dict[str, Any]], loudness: np.ndarray, pre_pad: float, post_pad: float, min_clip_duration: float
    ) -> None:
        threshold = cls._speech_threshold(loudness)
        for segment in segments:
            first = int(segment["start"] / LOUDNESS_FRAME)
            frames = loudness[first : int(segment["end"] / LOUDNESS_FRAME)]
            if not len(frames):
                continue
            speech = np.flatnonzero(frames >= min(threshold, frames.max() * cls.SPEECH_BELOW_PEAK))
            onset = (first + speech[0]) * LOUDNESS_FRAME
            offset = (first + speech[-1] + 1) * LOUDNESS_FRAME
            start = max(segment["start"], onset - pre_pad)
            end = min(segment["end"], offset + post_pad)
            if end - start >= min_clip_duration:
                segment["start"], segment["end"] = start, end

    @classmethod
    def _snap_to_silence(
        cls, segments: list[dict[str, Any]], loudness: np.ndarray, duration: float, min_clip_duration: float
    ) -> None:
        def quietest(time: float, lower: float, upper: float) -> float:
            current = int(time / LOUDNESS_FRAME)
            first = max(0, int(max(lower, time - cls.SNAP_WINDOW) / LOUDNESS_FRAME))
            last = min(len(loudness) - 1, int(min(upper, time + cls.SNAP_WINDOW) / LOUDNESS_FRAME))
            if last <= first or not 0 <= current < len(loudness):
                return time
            best = first + int(np.argmin(loudness[first : last + 1]))
            # Leave boundaries that already sit in silence where the padding put them.
            if loudness[best] >= 0.5 * loudness[current]:
                return time
            return min(upper, max(lower, (best + 0.5) * LOUDNESS_FRAME))

        for index, segment in enumerate(segments):
            lower = segments[index - 1]["end"] if index else 0.0
            segment["start"] = quietest(segment["start"], lower, segment["end"] - min_clip_duration)
            upper = segments[index + 1]["start"] if index + 1 < len(segments) else duration
            segment["end"] = quietest(segment["end"], segment["start"] + min_clip_duration, upper)
