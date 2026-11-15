import pytest

from engine import JobCancelled, SemanticVideoEngine, Word


def transcript_of(*segments):
    return [[Word(f" {text}", start, end) for text, start, end in words] for words in segments]


def cut(*segments, duration=10.0, **options):
    options = {"max_pause": 0.45, "pre_pad": 0.1, "post_pad": 0.2, **options}
    return SemanticVideoEngine.plan_cuts(transcript_of(*segments), duration, **options)


def test_splits_on_long_pauses_and_sentence_ends():
    segments = cut(
        [("Ciao", 0.5, 0.8), ("a", 0.85, 0.95), ("tutti.", 1.0, 1.4)],
        [("Oggi", 1.6, 1.9), ("parliamo", 1.95, 2.5)],
        [("di", 4.0, 4.2), ("video", 4.25, 4.8)],
        remove_fillers=False,
    )

    assert [segment["text"] for segment in segments] == ["Ciao a tutti.", "Oggi parliamo", "di video"]


def test_padding_is_split_across_short_silences():
    first, second = cut([("Uno.", 1.0, 1.5), ("Due", 1.6, 2.0)], remove_fillers=False)

    assert first["start"] == pytest.approx(0.9)
    assert first["end"] == pytest.approx(1.55)
    assert second["start"] == pytest.approx(1.55)
    assert second["end"] == pytest.approx(2.2)


def test_padding_stays_within_the_audio():
    first, last = cut([("Inizio", 0.02, 0.4)], [("fine", 9.7, 9.95)], remove_fillers=False)

    assert first["start"] == 0.0
    assert last["end"] == pytest.approx(10.0)


def test_cuts_the_audio_around_hard_fillers():
    segments = cut([("Allora", 1.0, 1.3), ("ehm", 1.35, 1.6), ("partiamo", 1.65, 2.1)], remove_fillers=True)

    assert [segment["text"] for segment in segments] == ["Allora", "partiamo"]
    assert segments[0]["end"] == pytest.approx(1.34)
    assert segments[1]["start"] == pytest.approx(1.61)


@pytest.mark.parametrize("spelling", ["ehm", "Ehmm,", "M,", "mm", "mmm...", "em", "uhm", "Um", "hmm", "uh"])
def test_recognises_the_ways_whisper_spells_hesitations(spelling):
    segments = cut([("Allora", 1.0, 1.3), (spelling, 1.35, 1.6), ("partiamo", 1.65, 2.1)], remove_fillers=True)

    assert [segment["text"] for segment in segments] == ["Allora", "partiamo"]


@pytest.mark.parametrize("word", ["Emma", "mamma", "am", "hum", "ehi", "mi"])
def test_does_not_mistake_words_for_hesitations(word):
    segments = cut([("Allora", 1.0, 1.3), (word, 1.35, 1.6), ("partiamo", 1.65, 2.1)], remove_fillers=True)

    assert [segment["text"] for segment in segments] == [f"Allora {word} partiamo"]


def test_soft_fillers_are_removed_only_at_segment_edges():
    segments = cut([("Eh", 1.0, 1.2), ("dico", 1.25, 1.5), ("eh", 1.55, 1.7), ("sì", 1.75, 2.0)], remove_fillers=True)

    assert " ".join(segment["text"] for segment in segments) == "dico eh sì"


def test_keeps_fillers_when_removal_is_disabled():
    segments = cut([("Allora", 1.0, 1.3), ("ehm", 1.35, 1.6), ("partiamo", 1.65, 2.1)], remove_fillers=False)

    assert [segment["text"] for segment in segments] == ["Allora ehm partiamo"]


def test_returns_no_segments_without_speech():
    assert cut(remove_fillers=True) == []
    assert cut([], remove_fillers=True) == []
    assert cut([("ehm", 1.0, 1.4)], remove_fillers=True) == []


def test_segments_never_overlap():
    segments = cut([("Prima.", 1.0, 1.5)], [("Seconda", 1.4, 2.0)], remove_fillers=False)

    for previous, current in zip(segments, segments[1:]):
        assert previous["end"] <= current["start"]


def test_the_same_transcript_can_be_cut_with_different_settings():
    speech = [("Uno", 1.0, 1.3), ("due", 2.0, 2.3)]

    assert len(cut(speech, max_pause=0.5, remove_fillers=False)) == 2
    assert len(cut(speech, max_pause=1.0, remove_fillers=False)) == 1


def test_transcribe_keeps_whisper_segments_and_clamps_timestamps(transcript, silence):
    transcript([[("Ciao", -0.01, 0.4), ("a", 0.45, 0.5)], [("tutti", 1.0, 1.4)]])

    result = SemanticVideoEngine.transcribe(silence)

    assert result == [
        [Word(" Ciao", 0.0, 0.4), Word(" a", 0.45, 0.5)],
        [Word(" tutti", 1.0, 1.4)],
    ]


def test_transcribe_passes_language_to_whisper(transcript, silence):
    model = transcript([[("Hello", 1.0, 1.4)]])

    SemanticVideoEngine.transcribe(silence, language="en")
    assert model.options["language"] == "en"

    SemanticVideoEngine.transcribe(silence, language="auto")
    assert model.options["language"] is None


def test_transcribe_stops_when_cancelled(transcript, silence):
    consumed = []
    transcript(
        [[("Uno", 1.0, 1.4)], [("Due", 2.0, 2.4)], [("Tre", 3.0, 3.4)]],
        on_segment=lambda: consumed.append(True),
    )

    with pytest.raises(JobCancelled):
        SemanticVideoEngine.transcribe(silence, should_cancel=lambda: len(consumed) >= 2)

    assert len(consumed) == 2
