"""Read the properties of a source video with PyAV."""

from dataclasses import dataclass
from pathlib import Path

import av


@dataclass(frozen=True)
class MediaInfo:
    duration: float
    fps: float
    width: int
    height: int
    has_audio: bool


def probe(path: Path) -> MediaInfo:
    """Describe the first video stream as FFmpeg will decode it.

    Width and height are the displayed size: FFmpeg applies the rotation
    stored by phones when decoding, so a portrait clip recorded as landscape
    pixels is reported as portrait.
    """
    with av.open(str(path)) as container:
        if not container.streams.video:
            raise ValueError("Il file non contiene una traccia video.")
        stream = container.streams.video[0]
        rate = stream.guessed_rate or stream.average_rate
        if container.duration is not None:
            duration = container.duration / av.time_base
        elif stream.duration is not None and stream.time_base is not None:
            duration = float(stream.duration * stream.time_base)
        else:
            duration = 0.0
        width, height = stream.codec_context.width, stream.codec_context.height
        first_frame = next(container.decode(stream), None)
        if first_frame is not None and first_frame.rotation % 180:
            width, height = height, width
        return MediaInfo(
            duration=float(duration),
            fps=float(rate) if rate else 0.0,
            width=width,
            height=height,
            has_audio=bool(container.streams.audio),
        )
