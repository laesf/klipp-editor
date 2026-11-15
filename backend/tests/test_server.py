import os
import xml.etree.ElementTree as ET

import av
import imageio_ffmpeg
import pytest
from fastapi.testclient import TestClient

import models
import server

TOKEN = "test-token"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(server, "API_TOKEN", TOKEN)
    server._transcripts.clear()
    with TestClient(server.app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client
    server._transcripts.clear()


@pytest.fixture
def cancel_when(monkeypatch):
    """Request cancellation as soon as the job reports the given status."""

    def install(status):
        set_job_state = server._set_job_state

        def set_state_and_cancel(current, progress=None):
            set_job_state(current, progress)
            if current == status:
                server._cancel_requested.set()

        monkeypatch.setattr(server, "_set_job_state", set_state_and_cancel)

    return install


def analyze_request(video_path, **overrides):
    return {
        "video_path": str(video_path),
        "language": "Italiano",
        "model_size": "base",
        "remove_fillers": True,
        "max_pause": 0.45,
        "pre_pad": 0.1,
        "post_pad": 0.2,
        **overrides,
    }


def export_request(video_path, export_path, segments, **overrides):
    return {
        "video_path": str(video_path),
        "export_path": str(export_path),
        "segments": [
            {"id": index, "start": start, "end": end, "text": f"Frase {index}", "selected": True}
            for index, (start, end) in enumerate(segments, start=1)
        ],
        "generate_srt": False,
        "generate_xml": False,
        "apply_zoom": False,
        **overrides,
    }


def duration_of(path):
    _, seconds = imageio_ffmpeg.count_frames_and_secs(str(path))
    return seconds


def assert_idle(client):
    assert client.get("/progress").json()["status"] == "Inattivo"


def test_rejects_requests_without_the_session_token(client):
    assert client.get("/health", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/health", headers={"Authorization": ""}).status_code == 401
    assert client.get("/health").json() == {"status": "ok"}


def test_rejects_every_request_when_no_token_is_configured(client, monkeypatch):
    monkeypatch.setattr(server, "API_TOKEN", "")

    assert client.get("/health", headers={"Authorization": "Bearer "}).status_code == 401


def test_validates_analysis_input(client, tmp_path):
    unsupported = tmp_path / "clip.avi"
    unsupported.touch()

    assert client.post("/analyze", json=analyze_request(unsupported)).status_code == 400
    assert client.post("/analyze", json=analyze_request(tmp_path / "missing.mp4")).status_code == 400
    assert client.post("/analyze", json=analyze_request(unsupported, model_size="large")).status_code == 422
    assert client.post("/analyze", json=analyze_request(unsupported, max_pause=5)).status_code == 422
    assert_idle(client)


def test_rejects_unreadable_or_silent_videos(client, tmp_path, video_factory):
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not a video")
    silent = video_factory("silent.mp4", duration=1, audio=False)

    assert client.post("/analyze", json=analyze_request(broken)).status_code == 422
    assert client.post("/analyze", json=analyze_request(silent)).status_code == 400
    assert client.post("/export", json=export_request(silent, tmp_path / "out.mp4", [(0.1, 0.5)])).status_code == 400
    assert_idle(client)


def test_analysis_returns_selectable_segments(client, transcript, sample_video):
    transcript([[("Ciao", 0.5, 0.9), ("a", 0.95, 1.0), ("tutti.", 1.05, 1.5)], [("Oggi", 3.0, 3.4)]])

    response = client.post("/analyze", json=analyze_request(sample_video))

    assert response.status_code == 200
    segments = response.json()["segments"]
    assert [(s["id"], s["text"], s["selected"]) for s in segments] == [
        (1, "Ciao a tutti.", True),
        (2, "Oggi", True),
    ]
    assert_idle(client)


def test_reanalysing_with_other_settings_reuses_the_transcript(client, transcript, sample_video):
    model = transcript([[("Uno", 0.5, 1.0)], [("due", 1.8, 2.2)]])

    tight = client.post("/analyze", json=analyze_request(sample_video, max_pause=0.5)).json()["segments"]
    loose = client.post("/analyze", json=analyze_request(sample_video, max_pause=2.0)).json()["segments"]

    assert model.calls == 1
    assert [s["text"] for s in tight] == ["Uno", "due"]
    assert [s["text"] for s in loose] == ["Uno due"]


def test_another_model_or_a_changed_file_is_transcribed_again(client, transcript, video_factory):
    video = video_factory(duration=2)
    model = transcript([[("Uno", 0.5, 1.0)]])

    client.post("/analyze", json=analyze_request(video))
    client.post("/analyze", json=analyze_request(video, model_size="small"))
    assert model.calls == 2

    stat = video.stat()
    os.utime(video, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    client.post("/analyze", json=analyze_request(video))
    assert model.calls == 3


def test_medium_is_transcribed_without_batching(client, transcript, sample_video):
    model = transcript([[("Uno", 0.5, 1.0)]])

    client.post("/analyze", json=analyze_request(sample_video, model_size="base"))
    assert model.options["batch_size"] == 4

    client.post("/analyze", json=analyze_request(sample_video, model_size="medium"))
    assert "batch_size" not in model.options


def test_analysis_reports_the_model_download(client, transcript, monkeypatch, sample_video):
    transcript([[("Uno", 0.5, 1.0)]])
    states = []
    set_job_state = server._set_job_state

    def download(name, on_progress, **options):
        on_progress(0.5)
        return models.model_dir(name)

    def record(status, progress=None):
        states.append((status, progress))
        set_job_state(status, progress)

    monkeypatch.setattr(models, "is_installed", lambda name: False)
    monkeypatch.setattr(models, "ensure_model", download)
    monkeypatch.setattr(server, "_set_job_state", record)

    assert client.post("/analyze", json=analyze_request(sample_video)).status_code == 200
    assert ("Download del modello vocale: 0 di 148 MB…", 0.0) in states
    assert ("Download del modello vocale: 74 di 148 MB…", 0.5) in states


def test_analysis_explains_why_a_model_cannot_be_downloaded(client, monkeypatch, sample_video):
    def offline(name, **options):
        raise models.ModelUnavailable("Serve una connessione a internet.")

    monkeypatch.setattr(models, "is_installed", lambda name: False)
    monkeypatch.setattr(models, "ensure_model", offline)

    response = client.post("/analyze", json=analyze_request(sample_video))

    assert response.status_code == 503
    assert response.json()["detail"] == "Serve una connessione a internet."
    assert_idle(client)


def test_analysis_reports_videos_without_speech(client, transcript, sample_video):
    transcript([])

    response = client.post("/analyze", json=analyze_request(sample_video))

    assert response.status_code == 422


def test_cancel_is_a_no_op_when_idle(client):
    assert client.post("/cancel").json() == {"cancelled": False}


def test_analysis_can_be_cancelled(client, transcript, sample_video):
    transcript(
        [[("Uno", 0.5, 1.0)], [("Due", 2.0, 2.5)]],
        on_segment=server._cancel_requested.set,
    )

    response = client.post("/analyze", json=analyze_request(sample_video))

    assert response.status_code == 409
    assert response.json()["detail"] == "Elaborazione annullata."
    assert_idle(client)

    transcript([[("Uno", 0.5, 1.0)]])
    assert client.post("/analyze", json=analyze_request(sample_video)).status_code == 200


def test_exports_the_selected_segments_with_subtitles_and_xml(client, sample_video, tmp_path):
    output = tmp_path / "montaggio.mp4"
    request = export_request(
        sample_video,
        output,
        [(0.5, 1.5), (3.0, 4.0)],
        generate_srt=True,
        generate_xml=True,
        apply_zoom=True,
    )
    request["segments"].append({"id": 3, "start": 4.5, "end": 5.5, "text": "Scartata", "selected": False})

    response = client.post("/export", json=request)

    assert response.status_code == 200, response.text
    files = response.json()["files"]
    assert files["video"] == str(output)
    assert duration_of(output) == pytest.approx(2.0, abs=0.1)
    srt = (tmp_path / "montaggio.srt").read_text(encoding="utf-8")
    assert "00:00:01,000 --> 00:00:02,000\nFrase 2" in srt
    assert "Scartata" not in srt
    xml = ET.parse(tmp_path / "montaggio_premiere.xml").getroot()
    assert len(xml.findall("sequence/media/video/track/clipitem")) == 2
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "montaggio.mp4",
        "montaggio.srt",
        "montaggio_premiere.xml",
    ]
    assert_idle(client)


def test_long_timelines_are_rendered_in_chunks_and_joined_seamlessly(client, monkeypatch, sample_video, tmp_path):
    monkeypatch.setattr(server, "_SEGMENTS_PER_CHUNK", 2)
    output = tmp_path / "out.mp4"
    cuts = [(0.2, 0.9), (1.1, 1.7), (2.0, 2.4), (2.9, 3.8), (4.4, 5.6)]

    response = client.post("/export", json=export_request(sample_video, output, cuts))

    assert response.status_code == 200, response.text
    expected = sum(end - start for start, end in cuts)
    with av.open(str(output)) as container:
        video, audio = container.streams.video[0], container.streams.audio[0]
        frames = sum(1 for _ in container.decode(video))
        assert frames == pytest.approx(expected * 30, abs=1)
        assert float(audio.duration * audio.time_base) == pytest.approx(expected, abs=0.05)
    assert [path.name for path in tmp_path.iterdir()] == ["out.mp4"]


def test_exports_rotated_phone_footage_upright(client, video_factory, tmp_path):
    source = video_factory("portrait.mp4", duration=3, rotation=90)
    output = tmp_path / "out.mp4"

    response = client.post("/export", json=export_request(source, output, [(0.2, 1.0), (1.5, 2.5)], apply_zoom=True))

    assert response.status_code == 200, response.text
    with av.open(str(output)) as container:
        stream = container.streams.video[0]
        assert (stream.codec_context.width, stream.codec_context.height) == (240, 320)


def test_export_rejects_invalid_timelines(client, sample_video, tmp_path):
    output = tmp_path / "out.mp4"

    overlapping = client.post("/export", json=export_request(sample_video, output, [(0.5, 2.0), (1.5, 3.0)]))
    assert overlapping.status_code == 422

    overwrite = client.post("/export", json=export_request(sample_video, sample_video, [(0.5, 2.0)]))
    assert overwrite.status_code == 400

    wrong_format = client.post("/export", json=export_request(sample_video, tmp_path / "out.mov", [(0.5, 2.0)]))
    assert wrong_format.status_code == 400

    nothing_selected = export_request(sample_video, output, [(0.5, 2.0)])
    nothing_selected["segments"][0]["selected"] = False
    assert client.post("/export", json=nothing_selected).status_code == 400

    assert not output.exists()
    assert_idle(client)


def test_export_can_be_cancelled_without_leaving_files(client, cancel_when, sample_video, tmp_path):
    cancel_when("Rendering video…")
    output = tmp_path / "out.mp4"

    response = client.post("/export", json=export_request(sample_video, output, [(0.5, 2.0), (3.0, 5.0)]))

    assert response.status_code == 409
    assert list(tmp_path.iterdir()) == []
    assert_idle(client)
