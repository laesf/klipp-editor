import random
from fractions import Fraction

import numpy as np
import pytest

from engine import LOUDNESS_FRAME
from timeline import Clip, align_to_frames, montage

RATES = [Fraction(24000, 1001), Fraction(24), Fraction(25), Fraction(30000, 1001), Fraction(30), Fraction(50),
         Fraction(60000, 1001), Fraction(60)]


def random_segments(rng, duration):
    segments, cursor = [], rng.uniform(0, 0.5)
    while cursor < duration - 0.5:
        length = rng.uniform(0.05, 3.0)
        segments.append({"start": cursor, "end": min(duration, cursor + length), "text": "x"})
        cursor += length + rng.uniform(-0.03, 1.0)
    return segments


@pytest.mark.parametrize("rate", RATES)
def test_aligned_segments_sit_on_frames_without_overlapping(rate):
    rng = random.Random(7)
    loudness = np.abs(np.random.default_rng(7).normal(size=6000))
    frame_count = int(60 * rate)
    for _ in range(200):
        aligned = align_to_frames(random_segments(rng, 60), rate, rng.uniform(-0.05, 0.1), loudness, frame_count)
        frames = [(round(s["start"] * rate), round(s["end"] * rate)) for s in aligned]

        assert all(abs(s["start"] * rate - a) < 1e-6 and abs(s["end"] * rate - b) < 1e-6 for s, (a, b) in zip(aligned, frames))
        assert all(0 <= a < b <= frame_count for a, b in frames)
        assert all(b <= c for (_, b), (c, _) in zip(frames, frames[1:]))


@pytest.mark.parametrize("rate", RATES)
def test_montage_lays_clips_back_to_back_with_equal_lengths(rate):
    rng = random.Random(3)
    for _ in range(200):
        aligned = align_to_frames(random_segments(rng, 60), rate, 0.0, None, int(60 * rate))
        clips = montage(aligned, rate, int(60 * rate))

        assert len(clips) == len(aligned)
        assert clips[0].start == 0
        assert all(previous.end == clip.start for previous, clip in zip(clips, clips[1:]))
        assert all(previous.source_out <= clip.source_in for previous, clip in zip(clips, clips[1:]))
        assert all(clip.end - clip.start == clip.source_out - clip.source_in > 0 for clip in clips)


def test_edges_move_to_the_quieter_frame_boundary():
    rate = Fraction(25)
    loudness = np.ones(1000)
    # Frame 10 starts at 0.40 s, frame 11 at 0.44 s; only 0.44 s is quiet.
    loudness[int(0.44 / LOUDNESS_FRAME)] = 0.0

    [segment] = align_to_frames([{"start": 0.405, "end": 2.0}], rate, 0.0, loudness, 250)

    assert segment["start"] == pytest.approx(0.44)
    assert segment["end"] == pytest.approx(2.0)


def test_audio_offset_moves_cuts_into_video_time():
    # The audio starts 0.08 s after the first frame, so 1.0 s of audio is
    # 1.08 s of video.
    [segment] = align_to_frames([{"start": 1.0, "end": 2.0}], Fraction(25), 0.08, None, 250)

    assert (segment["start"], segment["end"]) == (pytest.approx(1.08), pytest.approx(2.08))


def test_drops_segments_shorter_than_a_frame_and_rejects_overlaps():
    rate = Fraction(25)
    assert align_to_frames([{"start": 1.001, "end": 1.002}], rate, 0.0, None, 250) == []
    assert montage([{"start": 1.0, "end": 1.0}], rate, 250) == []
    with pytest.raises(ValueError):
        montage([{"start": 1.0, "end": 2.0}, {"start": 1.5, "end": 3.0}], rate, 250)
    assert montage([{"start": 0.0, "end": 1.0, "text": "a"}], rate, 250) == [Clip(0, 25, 0, "a")]
