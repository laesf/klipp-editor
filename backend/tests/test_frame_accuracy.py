import subprocess
from fractions import Fraction

import imageio_ffmpeg
import numpy as np
import pytest
from fastapi.testclient import TestClient

import media_kit
import server
from nle_export import export_premiere_xml
from timeline import Clip

TOKEN = "test-token"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(server, "API_TOKEN", TOKEN)
    with TestClient(server.app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client


@pytest.mark.parametrize("rate", media_kit.RATES)
def test_reads_every_frame_after_compression(tmp_path, rate):
    source = media_kit.make_source(tmp_path / "source.mp4", rate=rate, duration=1.0, crf=23)

    frames = media_kit.read_frames(source)

    assert [frame.index for frame in frames] == list(range(len(frames)))
    assert len(frames) == round(Fraction(rate))
    assert media_kit.compare_frames(list(range(len(frames))), frames, Fraction(rate))["off_grid"] == 0


def test_reports_blended_and_degraded_frames_instead_of_guessing(tmp_path):
    source = media_kit.make_source(tmp_path / "source.mp4", duration=1.0)
    blended = tmp_path / "blended.mp4"
    # Every frame changes many bits, which framerate would take for a scene cut
    # and copy instead of blending.
    subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-i", str(source),
         "-vf", "framerate=fps=50:scene=100", "-c:v", "libx264", "-crf", "18", "-an", str(blended)],
        check=True,
    )
    degraded = media_kit.make_source(tmp_path / "degraded.mp4", duration=1.0, crf=51)

    halfway = [frame.index for frame in media_kit.read_frames(blended)]
    assert halfway[0::2] == list(range(len(halfway[0::2])))
    # The last frame has no successor to blend with, so it stays a copy.
    assert set(halfway[1:-1:2]) == {None}
    assert all(frame.index in (None, position) for position, frame in enumerate(media_kit.read_frames(degraded)))


def test_locates_audio_to_the_sample():
    rng = np.random.default_rng(1)
    source = rng.uniform(-0.25, 0.25, 48000)
    needle = source[20017:24817] + rng.normal(0, 0.02, 4800)

    assert media_kit.locate(needle, source, 20000, 2400)[0] == 20017
    assert media_kit.locate(rng.uniform(-0.25, 0.25, 4800), source, 20000, 2400)[0] is None


def assert_exact(report, clips, tolerance):
    """Every frame where the XML puts it, and the sound within tolerance samples of its picture."""
    assert report["structure_problems"] == []
    assert report["source_unreadable"] == report["source_misnumbered"] == 0
    assert report["frames"]["unreadable"] == report["frames"]["mismatched"] == 0
    assert report["frames"]["decoded_frames"] == report["frames"]["expected_frames"]
    assert report["repeated_frames"] == 0
    assert report["boundary_offsets"] == [[0, 0]] * clips
    for summary in (report["audio_vs_xml"], report["audio_vs_picture"]):
        assert summary["not_found"] == 0
        assert max(abs(lag) for lag in summary["range"]) <= tolerance


# A frame lasts a whole number of samples at 25 fps, but not at 29.97, where
# an audio cut lands half a sample off the frame boundary.
@pytest.mark.parametrize(("rate", "tolerance"), [("25", 0), ("30000/1001", 1)])
def test_reference_edit_matches_its_xml(tmp_path, rate, tolerance):
    fps = Fraction(rate)
    source = media_kit.make_source(tmp_path / "source.mp4", rate=rate, duration=4.0, channels=2)
    frames = [(5, 30), (41, 42), (50, 77), (90, 100)]
    clips, position = [], 0
    for source_in, source_out in frames:
        clips.append(Clip(source_in, source_out, position))
        position += source_out - source_in
    xml = tmp_path / "sequence.xml"
    export_premiere_xml(
        "Test", str(source), fps, clips, str(xml),
        width=media_kit.WIDTH, height=media_kit.HEIGHT, frame_count=100, channels=2, sample_rate=48000,
    )
    sequence = media_kit.read_sequence(xml)
    edited = media_kit.render_reference(source, tmp_path / "edited.mov", sequence.video, fps)

    assert [(clip.source_in, clip.source_out) for clip in sequence.video] == frames
    assert_exact(media_kit.check_export(xml, source, edited), len(frames), tolerance)


@pytest.mark.parametrize(
    ("variant", "tolerance", "per_part"),
    [
        ({"rate": "25"}, 0, 16),
        ({"rate": "30000/1001"}, 1, 16),
        ({"rate": "60"}, 0, 16),
        ({"rate": "25", "audio_delay": 0.1}, 0, 16),
        # One clip per part, so every cut is also a join between rendered parts.
        ({"rate": "30000/1001"}, 1, 1),
    ],
)
def test_render_and_xml_cut_the_same_frames_in_sync(client, monkeypatch, tmp_path, variant, tolerance, per_part):
    monkeypatch.setattr(server, "_SEGMENTS_PER_CHUNK", per_part)
    source = media_kit.make_source(tmp_path / "source.mp4", duration=6.0, **variant)
    output = tmp_path / "edit.mp4"
    # Cut points between frames, as they arrive from an analysis made before
    # cuts were aligned to frames: 1.405 s at 25 fps lies just after the frame
    # starting at 1.400 s, which an exact-seconds trim used to keep.
    cuts = [(0.05, 1.405), (2.005, 3.0), (3.333, 3.4), (4.12, 5.9)]
    request = {
        "video_path": str(source),
        "export_path": str(output),
        "segments": [
            {"id": index, "start": start, "end": end, "text": "", "selected": True}
            for index, (start, end) in enumerate(cuts, start=1)
        ],
        "generate_srt": False,
        "generate_xml": True,
        "apply_zoom": False,
    }
    assert client.post("/export", json=request).status_code == 200

    assert_exact(media_kit.check_export(output.with_name("edit_premiere.xml"), source, output), len(cuts), tolerance)


def test_joining_many_rendered_parts_keeps_frames_on_the_grid(client, monkeypatch, tmp_path):
    # Each join between parts can be off by a fraction of a sample at 29.97
    # fps; over many joins that would add up.
    monkeypatch.setattr(server, "_SEGMENTS_PER_CHUNK", 1)
    rate = Fraction(30000, 1001)
    source = media_kit.make_source(tmp_path / "source.mp4", rate="30000/1001", duration=20.0)
    output = tmp_path / "edit.mp4"
    cuts = [(0.1 + 0.45 * index, 0.1 + 0.45 * index + 0.3) for index in range(20)]
    request = {
        "video_path": str(source),
        "export_path": str(output),
        "segments": [
            {"id": index, "start": start, "end": end, "text": "", "selected": True}
            for index, (start, end) in enumerate(cuts, start=1)
        ],
        "generate_srt": False,
        "generate_xml": True,
        "apply_zoom": False,
    }
    assert client.post("/export", json=request).status_code == 200

    assert_exact(media_kit.check_export(output.with_name("edit_premiere.xml"), source, output), len(cuts), 1)
    frames = media_kit.read_frames(output)
    assert max(abs(frame.time - position / rate) for position, frame in enumerate(frames)) < Fraction(1, 100_000)
