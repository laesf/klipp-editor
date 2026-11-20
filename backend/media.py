"""Read the properties of a source video with PyAV."""

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import av


@dataclass(frozen=True)
class MediaInfo:
    duration: float
    rate: Fraction
    width: int
    height: int
    audio_streams: int = 0
    channels: int = 0
    sample_rate: int = 0
    # Seconds from the start of the file to the first video frame. FFmpeg
    # seeks from the start of the file, while cuts are counted in frames.
    video_start: float = 0.0
    # Seconds from the first video frame to the first audio sample. Speech is
    # analysed on decoded audio, which starts at its first sample, so analysis
    # times are this far behind video times.
    audio_offset: float = 0.0
    container: str = ""
    # Frames off the grid of the nominal rate, as phones and screen recorders
    # write when they skip frames. Cuts are counted in frames of that grid.
    variable_frame_rate: bool = False
    # PQ or HLG transfer, as phones record HDR by default.
    hdr: bool = False

    @property
    def fps(self) -> float:
        return float(self.rate)

    @property
    def has_audio(self) -> bool:
        return self.audio_streams > 0


# AVColorTransferCharacteristic values of SMPTE ST 2084 (PQ) and ARIB STD-B67 (HLG).
_HDR_TRANSFERS = {16, 18}


def _start(stream, fallback: float) -> float:
    if stream.start_time is None or stream.time_base is None:
        return fallback
    return float(stream.start_time * stream.time_base)


def off_grid(times: list[int], time_base: Fraction, rate: Fraction) -> bool:
    """Whether frame n strays a quarter of a frame or more from first + n / rate.

    An editor may count frame n by its index or place it at its timestamp:
    within half a frame both pick the same picture, and a quarter keeps sound
    and picture within about 10 ms at 24 fps. Jitter below that passes, while a
    dropped frame, a drifting clock or a change of rate moves every later frame
    and does not. Rounding each timestamp to the time base can add up to one
    tick, which is allowed on top.
    """
    if not times or rate <= 0:
        return False
    times = sorted(times)
    # Integers: the deviation of frame n, in frames, is ((t - first) * step - n * scale) / scale.
    step = time_base.numerator * rate.numerator
    scale = time_base.denominator * rate.denominator
    worst = max(abs((time - times[0]) * step - index * scale) for index, time in enumerate(times))
    return 4 * worst >= scale + 4 * step


def probe(path: Path) -> MediaInfo:
    """Describe the first video and audio streams as FFmpeg will decode them.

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
        file_start = container.start_time / av.time_base if container.start_time is not None else 0.0
        video_start = _start(stream, file_start)
        audio = container.streams.audio[0] if container.streams.audio else None
        width, height = stream.codec_context.width, stream.codec_context.height
        first_frame = next(container.decode(stream), None)
        if first_frame is not None and first_frame.rotation % 180:
            width, height = height, width
        rate = Fraction(rate) if rate else Fraction(0)
        container.seek(0)
        # Packet timestamps only, without decoding.
        times = [packet.pts for packet in container.demux(stream) if packet.pts is not None]
        return MediaInfo(
            duration=float(duration),
            rate=rate,
            width=width,
            height=height,
            audio_streams=len(container.streams.audio),
            channels=audio.codec_context.channels if audio else 0,
            sample_rate=audio.codec_context.sample_rate if audio else 0,
            video_start=video_start - file_start,
            audio_offset=_start(audio, video_start) - video_start if audio else 0.0,
            container=container.format.name,
            hdr=first_frame is not None and first_frame.color_trc in _HDR_TRANSFERS,
            variable_frame_rate=stream.time_base is not None and off_grid(times, stream.time_base, rate),
        )
