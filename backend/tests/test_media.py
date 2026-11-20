from fractions import Fraction

import av
import pytest

import media_kit
from media import probe


def test_describes_a_regular_clip(video_factory):
    info = probe(video_factory(duration=2))

    assert (info.width, info.height) == (320, 240)
    assert info.fps == pytest.approx(30)
    assert info.duration == pytest.approx(2, abs=0.1)
    assert info.has_audio


@pytest.mark.parametrize("rotation", [90, -90])
def test_reports_the_displayed_size_of_rotated_clips(video_factory, rotation):
    info = probe(video_factory(duration=1, rotation=rotation))

    assert (info.width, info.height) == (240, 320)


def test_detects_clips_without_audio(video_factory):
    assert not probe(video_factory(duration=1, audio=False)).has_audio


def test_rejects_files_that_are_not_videos(tmp_path):
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not a video")

    with pytest.raises(av.FFmpegError):
        probe(broken)


@pytest.mark.parametrize(("rate", "expected"), [("30000/1001", Fraction(30000, 1001)), ("25", Fraction(25))])
def test_reads_the_exact_frame_rate_and_audio_layout(tmp_path, rate, expected):
    info = probe(media_kit.make_source(tmp_path / "source.mp4", rate=rate, duration=1.0, channels=2, sample_rate=44100))

    assert info.rate == expected
    assert (info.audio_streams, info.channels, info.sample_rate) == (1, 2, 44100)
    assert info.video_start == info.audio_offset == 0


def test_measures_how_late_the_audio_starts(tmp_path):
    info = probe(media_kit.make_source(tmp_path / "source.mp4", duration=1.0, audio_delay=0.1))

    # The AAC encoder adds 1024 priming samples before the delayed sound, and
    # decoding starts with them.
    assert info.audio_offset == pytest.approx(0.1 - 1024 / 48000, abs=0.001)
