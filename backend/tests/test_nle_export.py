import xml.etree.ElementTree as ET

import pytest

from nle_export import export_premiere_xml


def timeline_segment(source_start, source_end, timeline_start):
    duration = source_end - source_start
    return {
        "master_start": source_start,
        "master_end": source_end,
        "timeline_start": timeline_start,
        "timeline_end": timeline_start + duration,
    }


def export(tmp_path, segments, fps=30.0, **options):
    source = tmp_path / "clip.mp4"
    source.touch()
    output = tmp_path / "sequence.xml"
    export_premiere_xml("Klipp Sequence", str(source), fps, segments, str(output), **options)
    return ET.parse(output).getroot(), source


def test_writes_linked_video_and_audio_clips_in_frames(tmp_path):
    segments = [timeline_segment(1.0, 2.0, 0.0), timeline_segment(3.5, 5.0, 1.0)]

    root, source = export(tmp_path, segments, width=1280, height=720, duration=10.0)

    sequence = root.find("sequence")
    assert sequence.findtext("duration") == "75"
    video_clips = sequence.findall("media/video/track/clipitem")
    audio_clips = sequence.findall("media/audio/track/clipitem")
    assert [(c.findtext("in"), c.findtext("out"), c.findtext("start"), c.findtext("end")) for c in video_clips] == [
        ("30", "60", "0", "30"),
        ("105", "150", "30", "75"),
    ]
    assert len(audio_clips) == 2
    assert [link.findtext("linkclipref") for link in video_clips[1].findall("link")] == ["video-2", "audio-2"]

    source_file = video_clips[0].find("file")
    assert source_file.findtext("pathurl") == source.resolve().as_uri()
    assert source_file.findtext("duration") == "300"
    assert source_file.findtext("media/video/samplecharacteristics/width") == "1280"
    assert video_clips[1].find("file").attrib == {"id": "klipp-source"}
    assert len(video_clips[1].find("file")) == 0


@pytest.mark.parametrize(
    ("fps", "timebase", "ntsc"),
    [(29.97, "30", "TRUE"), (23.976, "24", "TRUE"), (25.0, "25", "FALSE"), (60.0, "60", "FALSE")],
)
def test_marks_ntsc_frame_rates(tmp_path, fps, timebase, ntsc):
    root, _ = export(tmp_path, [timeline_segment(0.0, 1.0, 0.0)], fps=fps)

    rate = root.find("sequence/rate")
    assert (rate.findtext("timebase"), rate.findtext("ntsc")) == (timebase, ntsc)


def test_omits_audio_tracks_for_silent_sources(tmp_path):
    root, _ = export(tmp_path, [timeline_segment(0.0, 1.0, 0.0)], has_audio=False)

    assert root.find("sequence/media/audio") is None
    assert root.find("sequence/media/video/track/clipitem/file/media/audio") is None


def test_rejects_empty_or_zero_length_timelines(tmp_path):
    with pytest.raises(ValueError):
        export(tmp_path, [])
    with pytest.raises(ValueError):
        export(tmp_path, [timeline_segment(1.0, 1.01, 0.0)])
    with pytest.raises(ValueError):
        export(tmp_path, [timeline_segment(0.0, 1.0, 0.0)], fps=0)
