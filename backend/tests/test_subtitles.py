from subtitles import _seconds_to_srt_time, generate_srt


def test_formats_srt_timestamps():
    assert _seconds_to_srt_time(0) == "00:00:00,000"
    assert _seconds_to_srt_time(61.2346) == "00:01:01,235"
    assert _seconds_to_srt_time(3600 + 2.5) == "01:00:02,500"
    assert _seconds_to_srt_time(-1) == "00:00:00,000"


def test_writes_numbered_cues_with_normalised_text(tmp_path):
    path = tmp_path / "video.srt"

    generate_srt(
        [
            {"start": 0.0, "end": 1.5, "text": "Ciao  a\ntutti"},
            {"start": 1.5, "end": 3.25, "text": "Oggi parliamo di video"},
        ],
        str(path),
    )

    assert path.read_text(encoding="utf-8") == (
        "1\n00:00:00,000 --> 00:00:01,500\nCiao a tutti\n\n"
        "2\n00:00:01,500 --> 00:00:03,250\nOggi parliamo di video\n\n"
    )
