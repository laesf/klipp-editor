import av
import pytest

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
