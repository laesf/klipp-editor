"""Speech-aware segment detection for Klipp."""

import gc
import re
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from faster_whisper import BatchedInferencePipeline, WhisperModel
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
        raw_segments, _ = model.transcribe(
            audio,
            beam_size=5,
            word_timestamps=True,
            vad_filter=True,
            condition_on_previous_text=False,
            language=language if language != "auto" else None,
            **options,
        )
        # Transcription runs lazily while the generator is consumed, so each
        # segment is a natural point to report progress and to cancel.
        duration = len(audio) / SAMPLE_RATE
        transcript = []
        for raw_segment in raw_segments:
            if should_cancel is not None and should_cancel():
                raise JobCancelled
            if on_progress is not None and duration > 0:
                on_progress(min(1.0, raw_segment.end / duration))
            transcript.append(
                [
                    Word(word.word, max(0.0, float(word.start)), max(0.0, float(word.end)))
                    for word in raw_segment.words or []
                ]
            )
        gc.collect()
        return transcript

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
            repeated = cls._false_starts(retained_words)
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
    def _false_starts(cls, words: list[Word]) -> set[int]:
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
        """
        keys = [re.sub(r"\W", "", word.text.lower()) for word in words]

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
