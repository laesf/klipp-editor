"""Synthetic media whose frames and samples can be traced through an edit.

Each video frame shows its own index as 16 bits in two rows of cells, the
bottom row inverted. A bit is read only when its two copies clearly
disagree, so a frame softened by compression or blended by a frame rate
conversion is reported as unreadable instead of being misread. The audio is
seeded noise, so a short stretch of an edited file is located in the source
by cross-correlation down to the sample.
"""

import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import av
import imageio_ffmpeg
import numpy as np

BITS = 16
CELL_WIDTH = 20
ROW_HEIGHT = 90
WIDTH, HEIGHT = BITS * CELL_WIDTH, 2 * ROW_HEIGHT
# Two copies of a bit must differ by this much on the 8-bit gray scale, out of
# 219 for limited range video. A 50/50 blend of two frames gives 0.
MIN_STEP = 150
# Normalised cross-correlation below this means the audio was not found.
MIN_CORRELATION = 0.5
RATES = ("24000/1001", "24", "25", "30000/1001", "30", "50", "60000/1001", "60")


def make_source(
    path: Path,
    *,
    rate: str = "25",
    duration: float = 4.0,
    channels: int = 1,
    sample_rate: int = 48000,
    audio_delay: float = 0.0,
    crf: int = 18,
    timecode: str | None = None,
) -> Path:
    """Encode a frame-numbered H.264 video with one noise channel per audio channel."""
    bit = f"gt(bitand(N,pow(2,floor(X/{CELL_WIDTH}))),0)"
    luma = f"16+219*abs({bit}-gt(Y,{ROW_HEIGHT - 1}))"
    video = (
        f"color=black:size={WIDTH}x{HEIGHT}:rate={rate}:duration={duration},"
        f"format=yuv420p,geq=lum='{luma}':cb=128:cr=128"
    )
    noise = [
        f"anoisesrc=duration={duration}:color=white:sample_rate={sample_rate}:amplitude=0.25:seed={seed}"
        for seed in range(1, channels + 1)
    ]
    if channels == 1:
        audio = noise[0]
    else:
        labels = "".join(f"[c{index}]" for index in range(channels))
        audio = ";".join(f"{source}[c{index}]" for index, source in enumerate(noise))
        audio += f";{labels}amerge=inputs={channels}[out0]"
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y"]
    command += ["-f", "lavfi", "-i", video]
    if audio_delay:
        command += ["-itsoffset", str(audio_delay)]
    command += ["-f", "lavfi", "-i", audio, "-map", "0:v", "-map", "1:a"]
    command += ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p"]
    command += ["-c:a", "aac", "-b:a", "192k"]
    if timecode:
        command += ["-timecode", timecode]
    command.append(str(path))
    subprocess.run(command, check=True)
    return path


@dataclass(frozen=True)
class Frame:
    time: Fraction
    index: int | None


def read_index(gray: np.ndarray) -> int | None:
    """The index a frame shows, or None when any of its bits is unclear."""
    if gray.shape != (HEIGHT, WIDTH):
        raise ValueError(f"Expected a {WIDTH}x{HEIGHT} frame, got {gray.shape[1]}x{gray.shape[0]}.")
    cells = gray.astype(np.float64).reshape(2, ROW_HEIGHT, BITS, CELL_WIDTH)
    # Compression blurs the borders between cells, so only their middle counts.
    levels = cells[:, 20:-20, :, 5:-5].mean(axis=(1, 3))
    difference = levels[0] - levels[1]
    if np.any(np.abs(difference) < MIN_STEP):
        return None
    return int(np.sum((difference > 0).astype(np.int64) << np.arange(BITS)))


def read_frames(path: Path) -> list[Frame]:
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        return [
            Frame(frame.pts * frame.time_base, read_index(frame.reformat(format="gray").to_ndarray()))
            for frame in container.decode(stream)
        ]


@dataclass(frozen=True)
class Audio:
    start: Fraction
    rate: int
    samples: np.ndarray  # channels x samples, float


def read_audio(path: Path) -> Audio:
    """Decode the first audio stream, refusing to paper over gaps in it."""
    with av.open(str(path)) as container:
        stream = container.streams.audio[0]
        chunks = []
        start = None
        next_time = None
        for frame in container.decode(stream):
            time = frame.pts * frame.time_base
            if start is None:
                start = time
            elif abs(time - next_time) > Fraction(1, frame.sample_rate):
                raise ValueError(f"The audio of {path.name} jumps from {float(next_time):.6f} s to {float(time):.6f} s.")
            next_time = time + Fraction(frame.samples, frame.sample_rate)
            data = frame.to_ndarray()
            if not frame.format.is_planar:
                data = data.reshape(-1, len(frame.layout.channels)).T
            if data.dtype.kind == "i":
                data = data / np.iinfo(data.dtype).max
            chunks.append(data.astype(np.float64))
        if start is None:
            raise ValueError(f"{path.name} has no audio.")
        return Audio(start, stream.sample_rate, np.concatenate(chunks, axis=1))


def locate(needle: np.ndarray, haystack: np.ndarray, around: int, search: int) -> tuple[int | None, float]:
    """Where needle starts in haystack, within search samples of around, and how well it matches."""
    first = max(0, around - search)
    window = haystack[first : around + search + len(needle)]
    if len(needle) == 0 or len(window) < len(needle):
        return None, 0.0
    size = len(window) + len(needle)
    correlation = np.fft.irfft(np.fft.rfft(window, size) * np.conj(np.fft.rfft(needle, size)), size)
    correlation = correlation[: len(window) - len(needle) + 1]
    energy = np.concatenate(([0.0], np.cumsum(window**2)))
    norms = np.sqrt((energy[len(needle) :] - energy[: -len(needle)]) * np.sum(needle**2))
    score = correlation / np.maximum(norms, 1e-12)
    best = int(np.argmax(score))
    if score[best] < MIN_CORRELATION:
        return None, float(score[best])
    return first + best, float(score[best])


@dataclass(frozen=True)
class Clip:
    start: int
    end: int
    source_in: int
    source_out: int


@dataclass(frozen=True)
class Sequence:
    rate: Fraction
    duration: int
    video: list[Clip]
    audio: list[list[Clip]]  # one list per audio track


def _rate(element: ET.Element) -> Fraction:
    timebase = int(element.findtext("rate/timebase"))
    return Fraction(timebase * 1000, 1001) if element.findtext("rate/ntsc") == "TRUE" else Fraction(timebase)


def _clips(track: ET.Element) -> list[Clip]:
    return [
        Clip(*(int(item.findtext(name)) for name in ("start", "end", "in", "out")))
        for item in track.findall("clipitem")
    ]


def read_sequence(path: Path) -> Sequence:
    sequence = ET.parse(path).getroot().find("sequence")
    video_tracks = sequence.findall("media/video/track")
    if len(video_tracks) != 1:
        raise ValueError(f"Expected one video track, found {len(video_tracks)}.")
    return Sequence(
        rate=_rate(sequence),
        duration=int(sequence.findtext("duration")),
        video=_clips(video_tracks[0]),
        audio=[_clips(track) for track in sequence.findall("media/audio/track")],
    )


def render_reference(source: Path, output: Path, clips: list[Clip], rate: Fraction) -> Path:
    """Cut the source exactly as the clips say, by frame and by sample, without Klipp.

    Audio cut points are rounded to the nearest sample, so at NTSC rates,
    where a frame is not a whole number of samples, each cut can be half a
    sample off.
    """
    video_start = read_frames(source)[0].time
    audio = read_audio(source)

    def sample(frame: int) -> int:
        return round((video_start + frame / rate - audio.start) * audio.rate)

    filters, pairs = [], []
    for number, clip in enumerate(clips):
        filters.append(f"[0:v]trim=start_frame={clip.source_in}:end_frame={clip.source_out},setpts=PTS-STARTPTS[v{number}]")
        filters.append(
            f"[0:a]atrim=start_sample={sample(clip.source_in)}:end_sample={sample(clip.source_out)},"
            f"asetpts=PTS-STARTPTS[a{number}]"
        )
        pairs.append(f"[v{number}][a{number}]")
    filters.append("".join(pairs) + f"concat=n={len(clips)}:v=1:a=1[v][a]")
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(source)]
    # Without an output rate the last frame gets no duration and MOV drops it.
    command += ["-filter_complex", ";".join(filters), "-map", "[v]", "-map", "[a]", "-r", str(rate)]
    command += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", str(output)]
    subprocess.run(command, check=True)
    return output


def structure_problems(sequence: Sequence) -> list[str]:
    """Inconsistencies the XML has before any editor reads it."""
    problems = []
    for track_name, clips in [("video", sequence.video)] + [(f"audio {n}", c) for n, c in enumerate(sequence.audio, 1)]:
        previous_end = 0
        for number, clip in enumerate(clips, start=1):
            where = f"{track_name} clip {number}"
            if clip.source_out - clip.source_in != clip.end - clip.start:
                problems.append(
                    f"{where}: {clip.source_out - clip.source_in} source frames on {clip.end - clip.start} timeline frames"
                )
            if clip.start != previous_end:
                problems.append(f"{where}: starts at {clip.start}, the previous clip ends at {previous_end}")
            previous_end = clip.end
        if clips and previous_end != sequence.duration:
            problems.append(f"{track_name}: ends at {previous_end}, the sequence lasts {sequence.duration}")
    for number, (video, *audio) in enumerate(zip(sequence.video, *sequence.audio), start=1):
        if any(clip != video for clip in audio):
            problems.append(f"clip {number}: audio and video differ")
    return problems


def expected_indices(sequence: Sequence) -> list[int | None]:
    """The source frame each timeline frame should show, reading in/out as written."""
    timeline: list[int | None] = [None] * sequence.duration
    for clip in sequence.video:
        for offset in range(clip.end - clip.start):
            timeline[clip.start + offset] = clip.source_in + offset
    return timeline


def compare_frames(expected: list[int | None], frames: list[Frame], rate: Fraction) -> dict:
    """Frame by frame comparison of an edited file with the expected source indices."""
    mismatches = [
        (position, want, frame.index)
        for position, (want, frame) in enumerate(zip(expected, frames))
        if frame.index is not None and frame.index != want
    ]
    origin = frames[0].time if frames else Fraction(0)
    off_grid = sum(abs((frame.time - origin) * rate - position) > Fraction(1, 4) for position, frame in enumerate(frames))
    return {
        "expected_frames": len(expected),
        "decoded_frames": len(frames),
        "unreadable": sum(frame.index is None for frame in frames),
        "mismatched": len(mismatches),
        "mismatch_offsets": sorted({got - want for _, want, got in mismatches if want is not None}),
        "first_mismatches": mismatches[:10],
        "off_grid": off_grid,
    }


def shown_clips(frames: list[Frame]) -> tuple[list[Clip], int, int]:
    """Rebuild the clips of an edited file, splitting wherever the index does not advance by one.

    Returns the clips, the frames repeated in place (as a constant frame rate
    output adds to fill gaps) and the unreadable frames. Neither is folded
    into a clip.
    """
    clips: list[Clip] = []
    repeated = unreadable = 0
    previous = None
    for position, frame in enumerate(frames):
        if frame.index is None:
            unreadable += 1
        elif frame.index == previous:
            repeated += 1
        elif clips and previous is not None and frame.index == previous + 1 and clips[-1].end == position:
            clips[-1] = Clip(clips[-1].start, position + 1, clips[-1].source_in, frame.index + 1)
        else:
            clips.append(Clip(position, position + 1, frame.index, frame.index + 1))
        previous = frame.index
    return clips, repeated, unreadable


def boundary_offsets(expected: list[Clip], shown: list[Clip]) -> list[list[int]] | None:
    """Per clip, how many source frames the edited file starts and ends off the XML.

    None when the edited file does not have one clip per XML clip, so they
    cannot be paired.
    """
    if len(shown) != len(expected):
        return None
    return [[got.source_in - want.source_in, got.source_out - want.source_out] for want, got in zip(expected, shown)]


def audio_lags(
    clips: list[Clip],
    rate: Fraction,
    source_video_start: Fraction,
    source: Audio,
    edited_frames: list[Frame],
    edited: Audio,
    *,
    chunk: float = 0.1,
    search: float = 0.25,
) -> list[list[int | None]]:
    """Per clip and channel, how many samples the audio is off the source frames of its picture.

    The clips are those the XML asks for, or those the edited file actually
    shows. A positive lag means the sound comes from later in the source than
    the picture, so it is early. The middle of each clip is used, away from
    any fade at the cuts. Audio is compared with the time the edited file
    actually shows the frame, which can drift from the nominal frame grid
    when parts are joined.
    """
    if source.rate != edited.rate:
        raise ValueError(f"Sample rate changed from {source.rate} to {edited.rate}.")
    sample_rate = source.rate
    channels = min(len(source.samples), len(edited.samples))
    lags = []
    for clip in clips:
        count = int(min(Fraction(chunk), Fraction(clip.end - clip.start, 2) / rate) * sample_rate)
        middle = Fraction(clip.start + clip.end, 2)
        position = min(int(middle), len(edited_frames) - 1)
        source_time = source_video_start + (clip.source_in + middle - clip.start) / rate
        edited_time = edited_frames[position].time + (middle - position) / rate
        source_first = round((source_time - source.start) * sample_rate) - count // 2
        edited_first = round((edited_time - edited.start) * sample_rate) - count // 2
        clip_lags = []
        for channel in range(channels):
            needle = edited.samples[channel, max(0, edited_first) : edited_first + count]
            found, _ = locate(needle, source.samples[channel], source_first, int(search * sample_rate))
            clip_lags.append(None if found is None else found - source_first)
        lags.append(clip_lags)
    return lags


def _lag_summary(lags: list[list[int | None]]) -> dict:
    flat = [lag for clip in lags for lag in clip]
    found = [lag for lag in flat if lag is not None]
    return {
        "per_clip": lags,
        "range": [min(found), max(found)] if found else None,
        "not_found": len(flat) - len(found),
    }


def check_export(sequence_path: Path, source_path: Path, edited_path: Path) -> dict:
    """Everything the kit measures about an edited file made from an XML."""
    sequence = read_sequence(sequence_path)
    source_frames = read_frames(source_path)
    edited_frames = read_frames(edited_path)
    source_audio = read_audio(source_path)
    edited_audio = read_audio(edited_path)
    shown, repeated, _ = shown_clips(edited_frames)
    starts = (source_frames[0].time, source_audio, edited_frames, edited_audio)
    return {
        "rate": str(sequence.rate),
        "clips": len(sequence.video),
        "structure_problems": structure_problems(sequence),
        "source_unreadable": sum(frame.index is None for frame in source_frames),
        "source_misnumbered": sum(
            frame.index is not None and frame.index != position for position, frame in enumerate(source_frames)
        ),
        "frames": compare_frames(expected_indices(sequence), edited_frames, sequence.rate),
        "shown_clips": [[clip.source_in, clip.source_out] for clip in shown],
        "repeated_frames": repeated,
        "boundary_offsets": boundary_offsets(sequence.video, shown),
        "audio_vs_xml": _lag_summary(audio_lags(sequence.video, sequence.rate, *starts)),
        "audio_vs_picture": _lag_summary(audio_lags(shown, sequence.rate, *starts)),
        "channels": [len(source_audio.samples), len(edited_audio.samples)],
        "sample_rates": [source_audio.rate, edited_audio.rate],
    }
