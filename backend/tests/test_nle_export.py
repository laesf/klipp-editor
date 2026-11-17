import xml.etree.ElementTree as ET
from fractions import Fraction

import pytest

from nle_export import export_premiere_xml
from timeline import Clip


def export(tmp_path, clips, rate=Fraction(30), **options):
    source = tmp_path / "clip.mp4"
    source.touch()
    output = tmp_path / "sequence.xml"
    settings = {"width": 1920, "height": 1080, "frame_count": 300, "channels": 2, "sample_rate": 48000, **options}
    export_premiere_xml("Klipp Sequence", str(source), rate, clips, str(output), **settings)
    return ET.parse(output).getroot(), source


def test_writes_linked_video_and_audio_clips_in_frames(tmp_path):
    clips = [Clip(30, 60, 0), Clip(105, 150, 30)]

    root, source = export(tmp_path, clips, width=1280, height=720, channels=1, sample_rate=44100)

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
    assert source_file.findtext("media/audio/channelcount") == "1"
    assert source_file.findtext("media/audio/samplecharacteristics/samplerate") == "44100"
    assert video_clips[1].find("file").attrib == {"id": "klipp-source"}
    assert len(video_clips[1].find("file")) == 0


@pytest.mark.parametrize(
    ("rate", "timebase", "ntsc"),
    [
        (Fraction(30000, 1001), "30", "TRUE"),
        (Fraction(24000, 1001), "24", "TRUE"),
        (Fraction(60000, 1001), "60", "TRUE"),
        (Fraction(25), "25", "FALSE"),
        (Fraction(60), "60", "FALSE"),
    ],
)
def test_marks_ntsc_frame_rates(tmp_path, rate, timebase, ntsc):
    root, _ = export(tmp_path, [Clip(0, 30, 0)], rate=rate)

    rate_element = root.find("sequence/rate")
    assert (rate_element.findtext("timebase"), rate_element.findtext("ntsc")) == (timebase, ntsc)


def test_omits_audio_tracks_for_silent_sources(tmp_path):
    root, _ = export(tmp_path, [Clip(0, 30, 0)], channels=0, sample_rate=0)

    assert root.find("sequence/media/audio") is None
    assert root.find("sequence/media/video/track/clipitem/file/media/audio") is None


def test_rejects_empty_timelines_and_missing_frame_rates(tmp_path):
    with pytest.raises(ValueError):
        export(tmp_path, [])
    with pytest.raises(ValueError):
        export(tmp_path, [Clip(0, 30, 0)], rate=Fraction(0))


def test_the_same_edit_writes_the_same_bytes(tmp_path):
    """A sequence can be diffed and written again without spurious changes."""
    source = tmp_path / "Intervista è #1 50% & co.mp4"
    source.touch()
    outputs = [tmp_path / "first.xml", tmp_path / "second.xml"]
    for output in outputs:
        export_premiere_xml(
            "Klipp", str(source), Fraction(30000, 1001), [Clip(30, 60, 0), Clip(105, 150, 30)], str(output),
            width=1920, height=1080, frame_count=300, channels=2, sample_rate=48000,
        )

    assert outputs[0].read_bytes() == outputs[1].read_bytes()
    assert ET.parse(outputs[0]).getroot().find(".//file/pathurl").text.endswith("Intervista%20%C3%A8%20%231%2050%25%20%26%20co.mp4")
