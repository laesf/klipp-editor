"""Speech-aware segment detection for Klipp."""

import gc
import re
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from faster_whisper import WhisperModel
import numpy as np

SAMPLE_RATE = 16000


class JobCancelled(Exception):
    """Raised when the user cancels a running analysis or export."""


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float


# Words grouped by the speech segments Whisper returned. The grouping matters:
# soft fillers are only treated as fillers at the edge of a segment.
Transcript = list[list[Word]]


class SemanticVideoEngine:
    STRONG_PUNCTUATION = {".", "?", "!"}
    # Whisper spells hesitations inconsistently ("M", "mm", "em", "ehmm"), so
    # fillers are compared after collapsing repeated letters.
    HARD_FILLERS = {"ehm", "em", "uhm", "um", "uh", "mh", "m", "hm"}
    SOFT_FILLERS = {"eh", "ah", "beh"}

    _loaded_model = None
    _loaded_model_size: str | None = None

    @classmethod
    def _get_or_load_model(cls, model_size: str):
        if cls._loaded_model is not None and cls._loaded_model_size == model_size:
            return cls._loaded_model
        if cls._loaded_model is not None:
            del cls._loaded_model
            cls._loaded_model = None
            cls._loaded_model_size = None
            gc.collect()
        # CUDA libraries are not bundled with the app, so "auto" would pick a
        # GPU on NVIDIA machines and then fail to load cuBLAS/cuDNN.
        cls._loaded_model = WhisperModel(model_size, device="cpu", compute_type="auto")
        cls._loaded_model_size = model_size
        return cls._loaded_model

    @staticmethod
    def _clean_filler(word_str: str) -> str:
        letters = "".join(char for char in word_str.lower() if char.isalpha())
        return re.sub(r"(.)\1+", r"\1", letters)

    @classmethod
    def transcribe(
        cls,
        audio: np.ndarray,
        model_size: str = "base",
        language: str = "it",
        should_cancel: Callable[[], bool] | None = None,
    ) -> Transcript:
        model = cls._get_or_load_model(model_size)
        raw_segments, _ = model.transcribe(
            audio,
            beam_size=5,
            word_timestamps=True,
            vad_filter=True,
            condition_on_previous_text=False,
            language=language if language != "auto" else None,
        )
        # Transcription runs lazily while the generator is consumed, which makes
        # each segment a natural cancellation point.
        transcript = []
        for raw_segment in raw_segments:
            if should_cancel is not None and should_cancel():
                raise JobCancelled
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
    ) -> list[dict[str, Any]]:
        """Choose the parts of the source to keep.

        Pure and fast, so the same transcript can be re-edited with different
        settings without running the model again.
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
                if interval_words and interval_end - interval_start >= min_clip_duration:
                    result.append(
                        {
                            "start": interval_start,
                            "end": interval_end,
                            "text": " ".join(word.text.strip() for word in interval_words),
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
        return [segment for segment in result if segment["end"] > segment["start"]]
