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


def test_splits_long_sentences_into_two_line_cues_of_42_characters(tmp_path):
    path = tmp_path / "video.srt"
    words = [f"parola{i:02d}" for i in range(40)]  # 8 characters each

    generate_srt([{"start": 10.0, "end": 26.0, "text": " ".join(words)}, {"start": 26.0, "end": 27.0, "text": "  "}], str(path))

    cues = path.read_text(encoding="utf-8").strip().split("\n\n")
    lines = [cue.split("\n")[2:] for cue in cues]
    assert all(1 <= len(text) <= 2 and all(len(line) <= 42 for line in text) for text in lines)
    assert " ".join(" ".join(text) for text in lines) == " ".join(words)
    times = [cue.split("\n")[1].split(" --> ") for cue in cues]
    assert times[0][0] == "00:00:10,000" and times[-1][1] == "00:00:26,000"
    assert all(previous[1] == current[0] for previous, current in zip(times, times[1:]))
    assert [cue.split("\n")[0] for cue in cues] == [str(n) for n in range(1, len(cues) + 1)]
