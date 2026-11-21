import inspect
import subprocess

import faster_whisper
import imageio_ffmpeg
import numpy as np
import pytest

from engine import LOUDNESS_FRAME, SAMPLE_RATE, JobCancelled, SemanticVideoEngine, Word, decode_audio, loudness_envelope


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


def words_of(sentence, start=1.0, step=0.3):
    """Words 0.25 s long and 0.05 s apart; "|" is a 0.6 s pause."""
    words, time = [], start
    for text in sentence.split():
        if text == "|":
            time += 0.6
            continue
        words.append((text, time, time + 0.25))
        time += step
    return words


def spoken(segments):
    return " ".join(segment["text"] for segment in segments)


@pytest.mark.parametrize(
    ("sentence", "kept"),
    [
        ("Ciao. Oggi vi parlo di | Oggi vi parlo di come", "Ciao. Oggi vi parlo di come"),
        # A cut-off word marks the restart even without a pause.
        ("Ciao. Oggi vi par, oggi vi parlo di come", "Ciao. oggi vi parlo di come"),
        ("Ciao, oggi vi parlo di? | Oggi vi parlo di come", "Ciao, Oggi vi parlo di come"),
    ],
)
def test_drops_the_first_take_of_a_restarted_phrase(sentence, kept):
    assert spoken(cut(words_of(sentence), remove_fillers=True)) == kept


def test_a_restart_after_a_pause_needs_no_punctuation():
    speech = [("Allora", 1.0, 1.3), ("la", 1.8, 1.9), ("prima", 1.9, 2.2), ("la", 3.0, 3.1), ("prima", 3.1, 3.4), ("cosa", 3.4, 3.7)]

    assert spoken(cut(speech, remove_fillers=True)) == "Allora la prima cosa"
    assert cut(speech, remove_fillers=True)[-1]["start"] > 2.2


@pytest.mark.parametrize(
    "sentence",
    [
        "Il risultato è stato molto difficile. Molto difficile da ottenere.",
        "Lo diciamo molto molto chiaramente.",
        "Contiamo: uno due tre, uno due tre, via.",
    ],
)
def test_keeps_repetitions_said_on_purpose(sentence):
    assert spoken(cut(words_of(sentence), remove_fillers=True)) == sentence


def test_the_pause_between_takes_is_measured_on_the_audio():
    # Whisper's timestamps leave no gap; only the audio shows whether the speaker stopped.
    speech = words_of("Ciao, oggi vi parlo di oggi vi parlo di come")
    restart, flowing = envelope(10, [(1.0, 2.5), (3.1, 5.0)]), envelope(10, [(1.0, 2.5), (2.7, 5.0)])

    assert spoken(cut(speech, remove_fillers=True, loudness=restart)) == "Ciao, oggi vi parlo di come"
    assert spoken(cut(speech, remove_fillers=True, loudness=flowing)) == "Ciao, oggi vi parlo di oggi vi parlo di come"


def test_keeps_false_starts_when_removal_is_disabled():
    sentence = "Ciao. Oggi vi parlo di | Oggi vi parlo di come si monta."

    assert spoken(cut(words_of(sentence), remove_fillers=False)) == sentence.replace("| ", "")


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


def envelope(duration, loud_spans):
    """Loudness frames for silence with speech at the given (start, end) spans."""
    frames = np.full(int(duration / LOUDNESS_FRAME), 0.001)
    for start, end in loud_spans:
        frames[int(start / LOUDNESS_FRAME) : int(end / LOUDNESS_FRAME)] = 0.3
    return frames


def test_measures_loudness_in_ten_millisecond_frames():
    audio = np.zeros(SAMPLE_RATE, dtype=np.float32)
    audio[SAMPLE_RATE // 2 :] = 0.5

    loudness = loudness_envelope(audio)

    assert len(loudness) == 100
    assert loudness[:50].max() == 0
    assert loudness[50:] == pytest.approx(0.5)


def test_moves_filler_cuts_off_speech():
    # Whisper placed "ehm" at 1.35-1.60, but it really ends at 1.66 and the
    # next word starts at 1.72.
    speech = [("Allora", 1.0, 1.3), ("ehm", 1.35, 1.6), ("partiamo", 1.65, 2.1)]
    loudness = envelope(10, [(1.0, 1.3), (1.35, 1.66), (1.72, 2.1)])

    plain = cut(speech, remove_fillers=True)
    snapped = cut(speech, remove_fillers=True, loudness=loudness)

    assert loudness[int(plain[1]["start"] / LOUDNESS_FRAME)] > 0.1
    assert 1.66 <= snapped[1]["start"] < 1.72
    assert [segment["text"] for segment in snapped] == ["Allora", "partiamo"]


def test_measures_padding_from_the_speech_actually_heard():
    # Whisper puts "Oggi" 0.6 s before it is spoken, as it often does after a pause.
    speech = [("Ciao.", 0.5, 0.9)], [("Oggi", 1.85, 2.6)]
    loudness = envelope(10, [(0.5, 0.9), (2.45, 2.6)])

    first, second = cut(*speech, remove_fillers=False, loudness=loudness)

    assert second["start"] == pytest.approx(2.45 - 0.1)
    assert second["end"] == pytest.approx(2.6 + 0.2)
    assert first["start"] == pytest.approx(0.5 - 0.1)


def test_padding_is_never_extended_beyond_the_transcript():
    speech = [("Uno", 1.0, 1.3)]
    loudness = envelope(10, [(0.7, 1.6)])

    plain = cut(speech, remove_fillers=False)
    fitted = cut(speech, remove_fillers=False, loudness=loudness)

    assert fitted[0]["start"] >= plain[0]["start"]
    assert fitted[0]["end"] <= plain[0]["end"]


def test_leaves_recordings_without_silence_alone():
    speech = [("Ciao.", 0.5, 0.9)], [("Oggi", 1.85, 2.6)]
    music_bed = np.full(1000, 0.2)
    music_bed[int(2.45 / LOUDNESS_FRAME) : int(2.6 / LOUDNESS_FRAME)] = 0.3

    assert cut(*speech, remove_fillers=False, loudness=music_bed) == cut(*speech, remove_fillers=False)


def test_finds_quiet_speakers():
    speech = [("piano", 1.0, 1.8)]
    loudness = envelope(10, [(1.4, 1.8)]) * 0.01

    (segment,) = cut(speech, remove_fillers=False, loudness=loudness)

    assert segment["start"] == pytest.approx(1.4 - 0.1)


def test_keeps_boundaries_that_are_already_silent():
    speech = [("Uno", 1.0, 1.3)], [("due", 3.0, 3.3)]
    loudness = envelope(10, [(1.0, 1.3), (3.0, 3.3)])

    assert cut(*speech, remove_fillers=False, loudness=loudness) == cut(*speech, remove_fillers=False)


def test_cuts_a_pause_hidden_inside_a_word_timestamp():
    # On real speech Whisper stretched "sappiamo" over a 1 s pause and the hesitation after it.
    speech = [("Come", 0.5, 0.9), ("sappiamo", 1.0, 3.2), ("oggi", 3.2, 3.6)]
    loudness = envelope(10, [(0.5, 1.5), (2.6, 3.6)])

    first, second = cut(speech, remove_fillers=False, loudness=loudness)

    assert first["end"] == pytest.approx(1.5 + 0.2)
    assert second["start"] == pytest.approx(2.6 - 0.1)
    assert first["text"] == "Come"
    assert second["text"] == "sappiamo oggi"


def test_keeps_short_silences_inside_words():
    speech = [("Uno", 0.5, 1.6)]
    loudness = envelope(10, [(0.5, 0.9), (1.3, 1.6)])

    assert len(cut(speech, remove_fillers=False, loudness=loudness)) == 1


def test_snapping_never_overlaps_neighbouring_segments():
    speech = [("Uno.", 1.0, 1.5), ("Due", 1.6, 2.0)]
    loudness = envelope(10, [(0.8, 1.58), (1.52, 2.3)])

    segments = cut(speech, remove_fillers=False, loudness=loudness)

    for previous, current in zip(segments, segments[1:]):
        assert previous["end"] <= current["start"]
    for segment in segments:
        assert segment["end"] - segment["start"] >= 0.05


def test_transcribe_keeps_whisper_segments_and_clamps_timestamps(transcript, silence):
    transcript([[("Ciao", -0.01, 0.4), ("a", 0.45, 0.5)], [("tutti", 1.0, 1.4)]])

    result = SemanticVideoEngine.transcribe(silence, "model", "model")

    assert result == [
        [Word(" Ciao", 0.0, 0.4), Word(" a", 0.45, 0.5)],
        [Word(" tutti", 1.0, 1.4)],
    ]


def test_transcribe_passes_language_and_batch_size_to_whisper(transcript, silence):
    model = transcript([[("Hello", 1.0, 1.4)]])

    SemanticVideoEngine.transcribe(silence, "model", language="en")
    assert model.options["language"] == "en"
    assert "batch_size" not in model.options

    SemanticVideoEngine.transcribe(silence, "model", batch_size=4)
    assert model.options["batch_size"] == 4

    SemanticVideoEngine.transcribe(silence, "model", language="auto")
    assert model.options["language"] is None


def test_transcribes_long_audio_in_windows_split_in_silence(transcript):
    audio = np.full(SAMPLE_RATE * 1200, 0.1, dtype=np.float32)
    pause = SAMPLE_RATE * 612
    audio[pause : pause + SAMPLE_RATE] = 0
    model = transcript([[("Ciao", 0.5, 0.9)]])

    result = SemanticVideoEngine.transcribe(audio, "model", language="auto")

    assert model.calls == 2
    assert result[0] == [Word(" Ciao", 0.5, 0.9)]
    (word,) = result[1]
    assert 612 <= word.start - 0.5 <= 613
    # The second window keeps the language detected in the first.
    assert model.options["language"] == "it"


def looping(model, looping_calls):
    """Make the first ``looping_calls`` transcriptions of a fake model come back as loops."""
    original, calls = model.transcribe, []

    def transcribe(audio, **options):
        calls.append(options)
        segments, info = original(audio, **options)
        segments = list(segments)
        if len(calls) <= looping_calls:
            segments[0].compression_ratio = 4.0
        return iter(segments), info

    model.transcribe = transcribe
    return calls


@pytest.mark.parametrize(("sequential_loops", "forbids_repeats"), [(0, False), (1, True)])
def test_decodes_again_a_batched_chunk_stuck_in_a_loop(monkeypatch, silence, sequential_loops, forbids_repeats):
    from conftest import FakeWhisperModel

    batched = FakeWhisperModel([[("Poi", 1.0, 1.2), ("—", 1.2, 1.3)], [("Fine.", 8.0, 8.4)]])
    looping(batched, 1)
    sequential = FakeWhisperModel([[("Poi", 0.5, 0.7), ("entrò", 0.8, 1.1)]])
    calls = looping(sequential, sequential_loops)
    models = {True: batched, False: sequential}
    monkeypatch.setattr(SemanticVideoEngine, "_get_or_load_model", classmethod(lambda cls, model_dir, batched: models[batched]))

    result = SemanticVideoEngine.transcribe(silence, "model", batch_size=4)

    # The loop is decoded again from the start of the window up to the next segment.
    assert result == [[Word(" Poi", 0.5, 0.7), Word(" entrò", 0.8, 1.1)], [Word(" Fine.", 8.0, 8.4)]]
    assert all(call["temperature"] == 0.0 and "batch_size" not in call for call in calls)
    # Repeats are forbidden only when the plain decoding loops as well.
    assert [call.get("no_repeat_ngram_size") for call in calls] == ([None, 3] if forbids_repeats else [None])


def test_decodes_again_speech_that_no_word_covers(monkeypatch, silence):
    from conftest import FakeWhisperModel

    # The batched decoder ends the chunk after the first sentence, so the
    # one said after the pause is never decoded and would be cut as silence.
    batched = FakeWhisperModel([[("Oggi", 0.5, 2.0), ("parlo", 2.0, 4.0), ("tempo.", 4.0, 5.8)]])
    sequential = FakeWhisperModel([[("Uno", 0.2, 0.5), ("via.", 0.5, 2.2)]])
    models = {True: batched, False: sequential}
    monkeypatch.setattr(SemanticVideoEngine, "_get_or_load_model", classmethod(lambda cls, model_dir, batched: models[batched]))
    monkeypatch.setattr(SemanticVideoEngine, "_speech_regions", staticmethod(lambda audio, heard: [(0.4, 6.0), (6.1, 6.6), (8.2, 10.6)]))

    result = SemanticVideoEngine.transcribe(silence, "model", batch_size=4)

    # Only the uncovered region goes back, with a little margin, on its own and at temperature 0.
    assert sequential.calls == 1
    assert sequential.options["temperature"] == 0.0 and "batch_size" not in sequential.options
    assert result == [
        [Word(" Oggi", 0.5, 2.0), Word(" parlo", 2.0, 4.0), Word(" tempo.", 4.0, 5.8)],
        [Word(" Uno", pytest.approx(8.3), pytest.approx(8.6)), Word(" via.", pytest.approx(8.6), pytest.approx(10.3))],
    ]


def test_decodes_again_speech_the_vad_split_in_two(monkeypatch, silence):
    from conftest import FakeWhisperModel

    # The last word is in a region of its own, shorter than LOST_SPEECH,
    # right after the one nobody decoded: both go back as one span.
    batched = FakeWhisperModel([[("Oggi", 0.5, 2.0), ("tempo.", 2.0, 3.9)]])
    sequential = FakeWhisperModel([[("Uno", 0.2, 1.5), ("via.", 2.7, 3.3)]])
    models = {True: batched, False: sequential}
    monkeypatch.setattr(SemanticVideoEngine, "_get_or_load_model", classmethod(lambda cls, model_dir, batched: models[batched]))
    monkeypatch.setattr(SemanticVideoEngine, "_speech_regions", staticmethod(lambda audio, heard: [(0.4, 4.0), (6.0, 8.5), (8.5, 9.3)]))

    spans = []
    original = sequential.transcribe
    sequential.transcribe = lambda audio, **options: spans.append(len(audio) / SAMPLE_RATE) or original(audio, **options)

    result = SemanticVideoEngine.transcribe(silence, "model", batch_size=4)

    # From 0.1 s before the first region to 0.1 s after the second.
    assert spans == [pytest.approx(3.5)]
    assert result[1][-1] == Word(" via.", pytest.approx(8.6), pytest.approx(9.2))


def test_decodes_overlapping_lost_spans_once(monkeypatch, silence):
    from conftest import FakeWhisperModel

    # Lost speech on both sides of the boundary between two regions: widened
    # by their margins the two spans overlap, and decoding both would
    # transcribe the words at the boundary twice.
    batched = FakeWhisperModel([[("Oggi", 0.5, 2.0)]])
    sequential = FakeWhisperModel([[("Uno", 0.2, 0.6)]])
    models = {True: batched, False: sequential}
    monkeypatch.setattr(SemanticVideoEngine, "_get_or_load_model", classmethod(lambda cls, model_dir, batched: models[batched]))
    monkeypatch.setattr(SemanticVideoEngine, "_speech_regions", staticmethod(lambda audio, heard: [(0.4, 2.1), (3.0, 5.0), (5.0, 7.0)]))
    spans = []
    original = sequential.transcribe
    sequential.transcribe = lambda audio, **options: spans.append(len(audio) / SAMPLE_RATE) or original(audio, **options)

    SemanticVideoEngine.transcribe(silence, "model", batch_size=4)

    assert spans == [pytest.approx(4.2)]


def test_leaves_alone_speech_the_words_cover(monkeypatch, silence):
    from conftest import FakeWhisperModel

    batched = FakeWhisperModel([[("Oggi", 0.5, 2.0), ("parlo", 2.0, 4.0), ("tempo.", 4.0, 5.8)], [("Uno", 8.3, 8.6), ("via.", 8.6, 10.3)]])
    sequential = FakeWhisperModel([])
    models = {True: batched, False: sequential}
    monkeypatch.setattr(SemanticVideoEngine, "_get_or_load_model", classmethod(lambda cls, model_dir, batched: models[batched]))
    monkeypatch.setattr(SemanticVideoEngine, "_speech_regions", staticmethod(lambda audio, heard: [(0.4, 6.0), (8.2, 10.6)]))

    SemanticVideoEngine.transcribe(silence, "model", batch_size=4)

    assert sequential.calls == 0


def test_transcribe_reports_progress_through_the_audio(transcript, silence):
    transcript([[("Uno", 1.0, 2.5)], [("Due", 4.0, 5.0)], [("Tre", 9.0, 10.0)]])
    progress = []

    SemanticVideoEngine.transcribe(silence, "model", on_progress=progress.append)

    assert progress == [pytest.approx(0.25), pytest.approx(0.5), pytest.approx(1.0)]


def test_transcribe_stops_when_cancelled(transcript, silence):
    consumed = []
    transcript(
        [[("Uno", 1.0, 1.4)], [("Due", 2.0, 2.4)], [("Tre", 3.0, 3.4)]],
        on_segment=lambda: consumed.append(True),
    )

    with pytest.raises(JobCancelled):
        SemanticVideoEngine.transcribe(silence, "model", should_cancel=lambda: len(consumed) >= 2)

    assert len(consumed) == 2


def test_decodes_the_same_samples_as_faster_whisper(tmp_path):
    # Stereo AAC at 44.1 kHz, long enough for several of the 500,000-sample
    # groups faster-whisper resamples at a time. decode_audio builds on its
    # private helpers, so an upgrade that changes them fails here.
    path = tmp_path / "speech.m4a"
    subprocess.run([
        imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi",
        "-i", "aevalsrc=0.3*sin(440*2*PI*t)|0.2*sin(587*2*PI*t)+0.05*(random(0)-0.5):s=44100:d=25",
        "-c:a", "aac", str(path),
    ], check=True)

    ours = decode_audio(str(path))
    theirs = faster_whisper.decode_audio(str(path))

    assert ours.dtype == theirs.dtype == np.float32
    assert len(ours) == pytest.approx(25 * SAMPLE_RATE, rel=0.01)
    np.testing.assert_array_equal(ours, theirs)


def test_hears_the_vad_the_batched_pipeline_runs():
    # _recording_vad replaces faster-whisper's module-level function, so an
    # upgrade that imports it differently would silently disable the check
    # for speech the batched decoder dropped.
    assert "get_speech_timestamps(audio, vad_parameters)" in inspect.getsource(faster_whisper.BatchedInferencePipeline.transcribe)
    with SemanticVideoEngine._recording_vad() as heard:
        import faster_whisper.transcribe as module

        module.get_speech_timestamps(np.zeros(SAMPLE_RATE, dtype=np.float32), faster_whisper.vad.VadOptions())
    assert heard == [(SAMPLE_RATE, [])]
    assert module.get_speech_timestamps is faster_whisper.vad.get_speech_timestamps
