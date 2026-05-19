"""Whisper"""

import os
import gc
from faster_whisper import WhisperModel

class SemanticVideoEngine:
    HARD_FILLERS = {"ehm", "uhm", "mh", "mmm", "uh"}
    SOFT_FILLERS = {"eh", "ah", "beh"}

    _WHISPER_CACHE = os.path.expanduser(
        "~/.cache/huggingface/hub/models--Systran--faster-whisper-{size}"
    )

    @staticmethod
    def _clean_word(word_str: str) -> str:
        return "".join(c for c in word_str.lower() if c.isalpha())

    @classmethod
    def is_model_cached(cls, model_size: str) -> bool:
        return os.path.isdir(cls._WHISPER_CACHE.format(size=model_size))

    @classmethod
    def _filter_segment_words(cls, words: list, remove_fillers: bool) -> list:
        if not remove_fillers:
            return words
        words = [w for w in words if cls._clean_word(w.word) not in cls.HARD_FILLERS]
        while words and cls._clean_word(words[0].word) in cls.SOFT_FILLERS:
            words = words[1:]
        while words and cls._clean_word(words[-1].word) in cls.SOFT_FILLERS:
            words = words[:-1]
        return words

    @classmethod
    def calculate_smart_cuts(
        cls,
        audio_path: str,
        model_size: str = "base",
        language: str = "it",
        remove_fillers: bool = True,
        max_pause: float = 0.6,
        pre_pad: float = 0.15,
        post_pad: float = 0.35,
        min_clip_duration: float = 0.4,
    ) -> list:
        """
        Restituisce una lista di dizionari:
        [{"start": float, "end": float, "text": str}, ...]
        """
        model = WhisperModel(model_size, device="auto", compute_type="auto")
        raw_segments, _ = model.transcribe(
            audio_path,
            beam_size=5,
            word_timestamps=True,
            vad_filter=True,
            condition_on_previous_text=False,
            language=language if language != "auto" else None,
        )
        raw_segments = list(raw_segments)
        del model
        gc.collect()
        if not raw_segments:
            return []

        clean_segments = []
        for seg in raw_segments:
            if not seg.words:
                continue
            filtered = cls._filter_segment_words(list(seg.words), remove_fillers)
            if filtered:
                clean_segments.append(filtered)

        if not clean_segments:
            return []

        speech_blocks = [list(clean_segments[0])]
        for seg_words in clean_segments[1:]:
            gap = seg_words[0].start - speech_blocks[-1][-1].end
            if gap <= max_pause:
                speech_blocks[-1].extend(seg_words)
            else:
                speech_blocks.append(list(seg_words))

        segments = []
        for block in speech_blocks:
            start = max(0.0, block[0].start - pre_pad)
            end = block[-1].end + post_pad
            if (end - start) >= min_clip_duration:
                text = " ".join(w.word for w in block)
                segments.append({"start": start, "end": end, "text": text})

        if not segments:
            return []

        # Merge di sicurezza
        merged = [segments[0]]
        for seg in segments[1:]:
            if seg["start"] <= merged[-1]["end"]:
                merged[-1]["end"] = max(merged[-1]["end"], seg["end"])
                merged[-1]["text"] += " " + seg["text"]
            else:
                merged.append(seg)

        return merged