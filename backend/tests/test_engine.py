import pytest

from engine import JobCancelled, SemanticVideoEngine


def cut(audio, **options):
    options = {"max_pause": 0.45, "pre_pad": 0.1, "post_pad": 0.2, **options}
    return SemanticVideoEngine.calculate_smart_cuts(audio, **options)


def test_splits_on_long_pauses_and_sentence_ends(transcript, silence):
    transcript(
        [
            [("Ciao", 0.5, 0.8), ("a", 0.85, 0.95), ("tutti.", 1.0, 1.4)],
            [("Oggi", 1.6, 1.9), ("parliamo", 1.95, 2.5)],
            [("di", 4.0, 4.2), ("video", 4.25, 4.8)],
        ]
    )

    segments = cut(silence, remove_fillers=False)

    assert [segment["text"] for segment in segments] == ["Ciao a tutti.", "Oggi parliamo", "di video"]


def test_padding_is_split_across_short_silences(transcript, silence):
    transcript([[("Uno.", 1.0, 1.5), ("Due", 1.6, 2.0)]])

    first, second = cut(silence, remove_fillers=False)

    assert first["start"] == pytest.approx(0.9)
    assert first["end"] == pytest.approx(1.55)
    assert second["start"] == pytest.approx(1.55)
    assert second["end"] == pytest.approx(2.2)


def test_padding_stays_within_the_audio(transcript, silence):
    transcript([[("Inizio", 0.02, 0.4)], [("fine", 9.7, 9.95)]])

    first, last = cut(silence, remove_fillers=False)

    assert first["start"] == 0.0
    assert last["end"] == pytest.approx(10.0)


def test_cuts_the_audio_around_hard_fillers(transcript, silence):
    transcript([[("Allora", 1.0, 1.3), ("ehm", 1.35, 1.6), ("partiamo", 1.65, 2.1)]])

    segments = cut(silence, remove_fillers=True)

    assert [segment["text"] for segment in segments] == ["Allora", "partiamo"]
    assert segments[0]["end"] == pytest.approx(1.34)
    assert segments[1]["start"] == pytest.approx(1.61)


def test_soft_fillers_are_removed_only_at_segment_edges(transcript, silence):
    transcript([[("Eh", 1.0, 1.2), ("dico", 1.25, 1.5), ("eh", 1.55, 1.7), ("sì", 1.75, 2.0)]])

    segments = cut(silence, remove_fillers=True)

    assert " ".join(segment["text"] for segment in segments) == "dico eh sì"


def test_keeps_fillers_when_removal_is_disabled(transcript, silence):
    transcript([[("Allora", 1.0, 1.3), ("ehm", 1.35, 1.6), ("partiamo", 1.65, 2.1)]])

    segments = cut(silence, remove_fillers=False)

    assert [segment["text"] for segment in segments] == ["Allora ehm partiamo"]


def test_returns_no_segments_without_speech(transcript, silence):
    transcript([])
    assert cut(silence, remove_fillers=True) == []

    transcript([[("ehm", 1.0, 1.4)]])
    assert cut(silence, remove_fillers=True) == []


def test_segments_never_overlap(transcript, silence):
    transcript([[("Prima.", 1.0, 1.5)], [("Seconda", 1.4, 2.0)]])

    segments = cut(silence, remove_fillers=False)

    for previous, current in zip(segments, segments[1:]):
        assert previous["end"] <= current["start"]


def test_passes_language_to_whisper(transcript, silence):
    model = transcript([[("Hello", 1.0, 1.4)]])

    cut(silence, remove_fillers=False, language="en")
    assert model.options["language"] == "en"

    cut(silence, remove_fillers=False, language="auto")
    assert model.options["language"] is None


def test_stops_transcribing_when_cancelled(transcript, silence):
    consumed = []
    transcript(
        [[("Uno", 1.0, 1.4)], [("Due", 2.0, 2.4)], [("Tre", 3.0, 3.4)]],
        on_segment=lambda: consumed.append(True),
    )

    with pytest.raises(JobCancelled):
        cut(silence, remove_fillers=False, should_cancel=lambda: len(consumed) >= 2)

    assert len(consumed) == 2
