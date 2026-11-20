"""Edits counted in whole source frames, the one timing the render and the XML share.

Cut points come from the analysis in seconds of decoded audio. They are moved
once onto frame boundaries in video time; from then on every output reads the
same integer frames, so the MP4 and the Premiere sequence cut on the same
frames and picture and sound cannot drift apart.
"""

from dataclasses import dataclass
from fractions import Fraction
from math import floor

import numpy as np

from engine import LOUDNESS_FRAME


@dataclass(frozen=True)
class Clip:
    source_in: int  # first source frame shown
    source_out: int  # source frame after the last one shown
    start: int  # timeline frame the clip starts on
    text: str = ""

    @property
    def end(self) -> int:
        return self.start + self.source_out - self.source_in


def align_to_frames(
    segments: list[dict],
    rate: Fraction,
    audio_offset: float,
    loudness: np.ndarray | None,
    frame_count: int,
) -> list[dict]:
    """Move segment edges from audio time onto frame boundaries in video time.

    Each edge goes to the quieter of the two boundaries around it, so a cut
    placed in silence stays in silence. Segments that would overlap share the
    boundary, and those shorter than a frame are dropped. The result is in
    seconds of video, exact multiples of a frame.
    """

    def level(boundary: int) -> float:
        if loudness is None or not len(loudness):
            return 0.0
        index = int((boundary / rate - audio_offset) / LOUDNESS_FRAME)
        return float(loudness[min(max(index, 0), len(loudness) - 1)])

    def boundary(seconds: float) -> int:
        position = (Fraction(seconds) + Fraction(audio_offset)) * rate
        lower = floor(position)
        upper = lower + 1 if position > lower else lower
        quieter = min((lower, upper), key=lambda frame: (level(frame), abs(frame - position)))
        return min(max(quieter, 0), frame_count)

    aligned = []
    previous_end = 0
    for segment in segments:
        start = max(boundary(segment["start"]), previous_end)
        end = boundary(segment["end"])
        if end <= start:
            continue
        aligned.append({**segment, "start": float(start / rate), "end": float(end / rate)})
        previous_end = end
    return aligned


def montage(segments: list[dict], rate: Fraction, frame_count: int) -> list[Clip]:
    """Lay the segments to keep, in seconds of video, back to back in frames.

    Raises ValueError when two segments overlap.
    """
    clips: list[Clip] = []
    position = 0
    for segment in sorted(segments, key=lambda item: (item["start"], item["end"])):
        source_in = min(max(round(segment["start"] * rate), 0), frame_count)
        source_out = min(round(segment["end"] * rate), frame_count)
        if source_out <= source_in:
            continue
        if clips and source_in < clips[-1].source_out:
            raise ValueError("I segmenti selezionati si sovrappongono.")
        clips.append(Clip(source_in, source_out, position, segment.get("text", "")))
        position += source_out - source_in
    return clips
