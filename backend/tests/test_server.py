import errno
import os
import shutil
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import av
import imageio_ffmpeg
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import media_kit
import models
import server
from media import MediaInfo

TOKEN = "test-token"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(server, "API_TOKEN", TOKEN)
    server._transcripts.clear()
    server._probes.clear()
    with TestClient(server.app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client
    server._transcripts.clear()
    server._probes.clear()


@pytest.fixture
def cancel_when(monkeypatch):
    """Request cancellation as soon as the job reports the given status."""

    def install(status):
        set_job_state = server._set_job_state

        def set_state_and_cancel(current, progress=None, **params):
            set_job_state(current, progress, **params)
            if current == status:
                server._job().cancel.set()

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
    assert client.get("/progress").json() == {"jobs": {}}


def test_rejects_requests_without_the_session_token(client):
    refused = client.get("/health", headers={"Authorization": "Bearer wrong"})
    assert refused.status_code == 401
    assert refused.json() == {"detail": {"code": "unauthorized", "params": {}}}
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


def test_analysis_returns_cuts_on_video_frames(client, transcript, tmp_path):
    source = media_kit.make_source(tmp_path / "late-audio.mp4", duration=3.0, audio_delay=0.1)
    offset = server.probe(source).audio_offset
    transcript([[("Uno", 1.0, 1.6)]])

    [segment] = client.post("/analyze", json=analyze_request(source, pre_pad=0.0, post_pad=0.0)).json()["segments"]

    # Analysis runs on the decoded audio, which starts after the first frame.
    for edge, heard in ((segment["start"], 1.0), (segment["end"], 1.6)):
        assert edge * 25 == pytest.approx(round(edge * 25), abs=1e-6)
        assert abs(edge - (heard + offset)) <= 1 / 25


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


@pytest.mark.parametrize(
    ("model_size", "memory_gb", "batch_size"),
    [
        ("tiny", 4, 4),
        ("small", 8, 4),
        ("medium", 16, 4),
        ("medium", 15.7, 4),
        ("medium", 12, None),
        ("medium", 8, None),
        # The machine did not say how much RAM it has.
        ("medium", 0, None),
    ],
)
def test_medium_is_batched_only_with_16_gb_of_ram(monkeypatch, client, transcript, sample_video, model_size, memory_gb, batch_size):
    monkeypatch.setattr(server, "_physical_memory", lambda: int(memory_gb * 2**30))
    model = transcript([[("Uno", 0.5, 1.0)]])

    client.post("/analyze", json=analyze_request(sample_video, model_size=model_size))
    assert model.options.get("batch_size") == batch_size


def test_reads_the_ram_of_this_machine():
    assert 2**30 < server._physical_memory() < 2**42


def test_analysis_reports_the_model_download(client, transcript, monkeypatch, sample_video):
    transcript([[("Uno", 0.5, 1.0)]])
    states = []
    set_job_state = server._set_job_state

    def download(name, on_progress, **options):
        on_progress(0.5)
        return models.model_dir(name)

    def record(status, progress=None, **params):
        states.append((status, progress, params))
        set_job_state(status, progress, **params)

    monkeypatch.setattr(models, "is_installed", lambda name: False)
    monkeypatch.setattr(models, "ensure_model", download)
    monkeypatch.setattr(server, "_set_job_state", record)

    assert client.post("/analyze", json=analyze_request(sample_video)).status_code == 200
    assert ("downloading", 0.0, {"done_mb": 0, "total_mb": 148}) in states
    assert ("downloading", 0.5, {"done_mb": 74, "total_mb": 148}) in states


def test_a_resumed_model_download_starts_from_what_is_on_disk(client, transcript, monkeypatch, sample_video):
    # Otherwise the progress shows 0 MB until the first new chunk arrives, then jumps.
    transcript([[("Uno", 0.5, 1.0)]])
    states = []
    set_job_state = server._set_job_state

    def record(status, progress=None, **params):
        states.append((status, progress, params))
        set_job_state(status, progress, **params)

    monkeypatch.setattr(models, "is_installed", lambda name: False)
    monkeypatch.setattr(models, "downloaded_fraction", lambda name: 0.25)
    monkeypatch.setattr(models, "ensure_model", lambda name, on_progress, **options: models.model_dir(name))
    monkeypatch.setattr(server, "_set_job_state", record)

    assert client.post("/analyze", json=analyze_request(sample_video)).status_code == 200
    assert states[0] == ("downloading", 0.25, {"done_mb": 37, "total_mb": 148})


def test_analysis_explains_why_a_model_cannot_be_downloaded(client, monkeypatch, sample_video):
    def offline(name, **options):
        raise models.ModelUnavailable("model_offline", model=name, size_mb=148)

    monkeypatch.setattr(models, "is_installed", lambda name: False)
    monkeypatch.setattr(models, "ensure_model", offline)

    response = client.post("/analyze", json=analyze_request(sample_video))

    assert response.status_code == 503
    assert response.json()["detail"] == {"code": "model_offline", "params": {"model": "base", "size_mb": 148}}
    assert_idle(client)


def test_analysis_reports_videos_without_speech(client, transcript, sample_video):
    transcript([])

    response = client.post("/analyze", json=analyze_request(sample_video))

    assert response.status_code == 422
    assert response.json()["detail"] == {"code": "no_speech", "params": {}}


def test_cancel_is_a_no_op_when_idle(client):
    assert client.post("/cancel").json() == {"cancelled": False}


def test_analysis_can_be_cancelled(client, transcript, sample_video):
    transcript(
        [[("Uno", 0.5, 1.0)], [("Due", 2.0, 2.5)]],
        on_segment=lambda: server._job().cancel.set(),
    )

    response = client.post("/analyze", json=analyze_request(sample_video))

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "cancelled", "params": {}}
    assert_idle(client)

    transcript([[("Uno", 0.5, 1.0)]])
    assert client.post("/analyze", json=analyze_request(sample_video)).status_code == 200


def test_an_export_clears_what_a_stopped_engine_left_behind(client, sample_video, tmp_path):
    stale_render = tmp_path / ".klipp-render-0ld_0ld0"
    stale_render.mkdir()
    (stale_render / "chunk-0000.mov").write_bytes(b"0" * 100)
    stale_output = tmp_path / ".klipp-montaggio-0ld_0ld0.mp4"
    stale_output.write_bytes(b"0")
    before = server._STARTED - 60
    for path in (stale_render / "chunk-0000.mov", stale_render, stale_output):
        os.utime(path, (before, before))
    running = tmp_path / ".klipp-render-runn1ng_"
    running.mkdir()
    (running / "chunk-0000.mov").write_bytes(b"0")
    (tmp_path / ".klipp-notes").mkdir()
    os.utime(tmp_path / ".klipp-notes", (before, before))
    (tmp_path / ".klipp-notes" / "today.txt").write_text("written after the engine started")
    (tmp_path / ".hidden.mp4").write_bytes(b"0")
    os.utime(tmp_path / ".hidden.mp4", (before, before))

    response = client.post("/export", json=export_request(sample_video, tmp_path / "montaggio.xml", [(0.5, 1.5)]))

    assert response.status_code == 200, response.text
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        ".hidden.mp4", ".klipp-notes", ".klipp-render-runn1ng_", "montaggio.xml",
    ]


def test_an_export_leaves_files_that_only_look_like_klipp_leftovers(client, sample_video, tmp_path):
    before = server._STARTED - 60
    # Named by tempfile, as export_video names them.
    render = Path(tempfile.mkdtemp(prefix=".klipp-render-", dir=tmp_path))
    (render / "chunk-0000.mov").write_bytes(b"0")
    leftovers = [render / "chunk-0000.mov", render]
    for suffix in (".mp4", ".srt", ".xml"):
        fd, name = tempfile.mkstemp(prefix=".klipp-montaggio-", suffix=suffix, dir=tmp_path)
        os.close(fd)
        leftovers.append(Path(name))
    for path in leftovers:
        os.utime(path, (before, before))
    users = {
        ".klipp-notes": {"ideas.txt": b"del montatore"},
        ".klipp-backup.mp4": b"del montatore",
        ".klipp-render-mine": {"take.mov": b"del montatore"},
        ".klipp-montaggio-ab12cd34.mov": b"del montatore",
    }
    for name, content in users.items():
        path = tmp_path / name
        if isinstance(content, dict):
            path.mkdir()
            for child, data in content.items():
                (path / child).write_bytes(data)
                os.utime(path / child, (before, before))
        else:
            path.write_bytes(content)
        os.utime(path, (before, before))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "take.mov").write_bytes(b"del montatore")
    os.utime(elsewhere / "take.mov", (before, before))
    try:
        (tmp_path / ".klipp-render-zz99yy88").symlink_to(elsewhere, target_is_directory=True)
        users[".klipp-render-zz99yy88"] = None
    except OSError:
        pass  # Windows without the right to create symbolic links

    response = client.post("/export", json=export_request(sample_video, tmp_path / "montaggio.xml", [(0.5, 1.5)]))

    assert response.status_code == 200, response.text
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted([*users, "elsewhere", "montaggio.xml"])
    assert (tmp_path / ".klipp-notes" / "ideas.txt").read_bytes() == b"del montatore"
    assert (elsewhere / "take.mov").read_bytes() == b"del montatore"


@pytest.mark.parametrize("route", ["spelling", "symlink", "hardlink"])
def test_an_export_never_replaces_the_source_through_another_path(client, sample_video, tmp_path, route):
    source = tmp_path / "Talk.MP4"
    shutil.copyfile(sample_video, source)
    original = source.read_bytes()
    target = tmp_path / "talk.mp4"
    if route == "spelling" and not target.exists():
        pytest.skip("on a case-sensitive file system another spelling is another file")
    if route != "spelling":
        target = tmp_path / "link.mp4"
        try:
            target.symlink_to(source) if route == "symlink" else os.link(source, target)
        except OSError as exc:
            pytest.skip(f"cannot create the {route} here: {exc}")

    response = client.post("/export", json=export_request(source, target, [(0.5, 1.5)], overwrite=True))

    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "export_overwrites_source"
    assert source.read_bytes() == original


@pytest.mark.parametrize("existing", ["montaggio.xml", "montaggio.srt"])
def test_a_batch_export_does_not_replace_existing_files(client, sample_video, tmp_path, existing):
    (tmp_path / existing).write_text("del montatore")
    request = export_request(sample_video, tmp_path / "montaggio.xml", [(0.5, 1.5)], generate_srt=True, overwrite=False)

    response = client.post("/export", json=request)

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "output_exists", "params": {"name": existing}}
    assert (tmp_path / existing).read_text() == "del montatore"
    assert sorted(path.name for path in tmp_path.iterdir()) == [existing]
    assert client.post("/export", json={**request, "overwrite": True}).status_code == 200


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


def test_premiere_export_writes_the_sequence_without_rendering(client, monkeypatch, sample_video, tmp_path):
    def no_render(*args, **kwargs):
        raise AssertionError("the Premiere export must not render")

    monkeypatch.setattr(server, "_render_with_fallback", no_render)
    output = tmp_path / "montaggio.xml"

    response = client.post(
        "/export", json=export_request(sample_video, output, [(0.5, 1.5), (3.0, 4.0)], generate_srt=True)
    )

    assert response.status_code == 200, response.text
    assert response.json()["files"] == {"video": None, "srt": str(tmp_path / "montaggio.srt"), "premiere_xml": str(output)}
    clips = ET.parse(output).getroot().findall("sequence/media/video/track/clipitem")
    assert [(c.findtext("in"), c.findtext("out")) for c in clips] == [("15", "45"), ("90", "120")]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["montaggio.srt", "montaggio.xml"]
    assert_idle(client)


def test_premiere_export_of_an_hour_with_a_thousand_cuts_is_quick(client, monkeypatch, sample_video, tmp_path):
    hour = MediaInfo(duration=3600.0, rate=Fraction(30000, 1001), width=1920, height=1080,
                     audio_streams=1, channels=2, sample_rate=48000)
    monkeypatch.setattr(server, "probe", lambda path: hour)
    cuts = [(3.6 * index, 3.6 * index + 2.5) for index in range(1000)]

    started = time.perf_counter()
    response = client.post("/export", json=export_request(sample_video, tmp_path / "ora.xml", cuts))

    assert response.status_code == 200, response.text
    assert time.perf_counter() - started < 2
    assert len(ET.parse(tmp_path / "ora.xml").getroot().findall("sequence/media/video/track/clipitem")) == 1000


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


@pytest.mark.parametrize("first_cut", [0.0, 0.2])
def test_exports_rotated_phone_footage_upright(client, video_factory, tmp_path, first_cut):
    source = video_factory("portrait.mp4", duration=3, rotation=90)
    output = tmp_path / "out.mp4"

    response = client.post("/export", json=export_request(source, output, [(first_cut, 1.0), (1.5, 2.5)], apply_zoom=True))

    assert response.status_code == 200, response.text
    with av.open(str(output)) as container:
        stream = container.streams.video[0]
        assert (stream.codec_context.width, stream.codec_context.height) == (240, 320)
        # The pixels are already upright: a rotation left in the file would turn them again.
        assert next(container.decode(stream)).rotation == 0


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
    cancel_when("rendering")
    output = tmp_path / "out.mp4"

    response = client.post("/export", json=export_request(sample_video, output, [(0.5, 2.0), (3.0, 5.0)]))

    assert response.status_code == 409
    assert list(tmp_path.iterdir()) == []
    assert_idle(client)


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (OSError(errno.ENOSPC, "No space left on device"), {"code": "disk_full", "params": {}}),
        (PermissionError(errno.EACCES, "Permission denied"), {"code": "permission_denied", "params": {}}),
        (server.RenderFailed("[aac @ 0x1] Too many bits per frame\nConversion failed!"), {"code": "render_failed", "params": {}}),
        (KeyError("source_in"), {"code": "unexpected", "params": {"action": "export"}}),
    ],
)
def test_export_failures_are_explained_without_internal_details(client, monkeypatch, sample_video, tmp_path, failure, error):
    def fail(*args, **kwargs):
        raise failure

    monkeypatch.setattr(server, "_render_with_fallback", fail)

    response = client.post("/export", json=export_request(sample_video, tmp_path / "out.mp4", [(0.5, 2.0)]))

    assert response.status_code == 500
    assert response.json()["detail"] == error
    assert list(tmp_path.iterdir()) == []
    assert_idle(client)


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs POSIX permissions")
def test_export_to_a_read_only_folder_says_so(client, sample_video, tmp_path):
    folder = tmp_path / "locked"
    folder.mkdir()
    folder.chmod(0o500)
    try:
        response = client.post("/export", json=export_request(sample_video, folder / "out.xml", [(0.5, 2.0)]))
    finally:
        folder.chmod(0o700)

    assert response.status_code == 500
    assert response.json()["detail"] == {"code": "permission_denied", "params": {}}
    assert list(folder.iterdir()) == []


def test_render_needing_more_disk_than_is_free_stops_before_starting(client, monkeypatch, sample_video, tmp_path):
    monkeypatch.setattr(server.shutil, "disk_usage", lambda path: SimpleNamespace(free=1000))

    def no_render(*args, **kwargs):
        raise AssertionError("must not render without space")

    monkeypatch.setattr(server, "_render_with_fallback", no_render)
    response = client.post("/export", json=export_request(sample_video, tmp_path / "out.mp4", [(0.5, 2.0)]))

    assert response.status_code == 507
    detail = response.json()["detail"]
    assert detail["code"] == "disk_space" and detail["params"]["needed_bytes"] > 1000
    assert list(tmp_path.iterdir()) == []


def test_render_space_counts_what_the_render_writes_at_its_peak():
    info = MediaInfo(duration=600.0, rate=Fraction(30), width=1920, height=1080, audio_streams=1, channels=2, sample_rate=48000)
    sound = 80 * 48000 * 2 * 2 + 80 * 192_000 / 8

    # Two copies of the picture at the target bitrate: the rendered parts and the joined file.
    assert server._render_space(info, 80.0, {"codec": "h264_videotoolbox", "bitrate": "7465k"}) == int(2 * 7_465_000 / 8 * 80 + sound)
    # The software encoder's size is unknown, so only the sound is certain.
    assert server._render_space(info, 80.0, {"codec": "libx264", "preset": "medium"}) == int(sound)


def test_a_full_disk_is_not_retried_with_the_software_encoder(monkeypatch, tmp_path):
    encoders = []

    def full_disk(*args, encoder, **kwargs):
        encoders.append(encoder["codec"])
        raise server.RenderFailed("Error writing trailer: No space left on device")

    monkeypatch.setattr(server, "_run_ffmpeg_render", full_disk)
    with pytest.raises(server.RenderFailed):
        server._render_with_fallback(
            "ffmpeg", tmp_path / "in.mp4", tmp_path / "out.mp4", [], [],
            width=2, height=2, rate=Fraction(25), video_start=0.0, sample_rate=48000, output_duration=1.0,
            encoder={"codec": "h264_videotoolbox", "bitrate": "3000k"}, threads=1, on_progress=lambda fraction: None,
        )
    assert encoders == ["h264_videotoolbox"]


@pytest.mark.parametrize(
    ("system", "software"), [("Darwin", ["h264_videotoolbox", "-allow_sw"]), ("Windows", ["h264_mf", "-pix_fmt"])]
)
def test_without_libx264_a_failed_render_retries_with_the_system_software_encoder(monkeypatch, tmp_path, system, software):
    # Klipp's LGPL FFmpeg has no libx264.
    monkeypatch.setattr(server, "_encoder_works", lambda codec, *options: codec in ("h264_videotoolbox", "h264_nvenc", "h264_mf"))
    monkeypatch.setattr(server.platform, "system", lambda: system)
    attempts = []

    def render(*args, encoder, **kwargs):
        attempts.append([encoder["codec"], encoder["ffmpeg_params"][0]])
        if len(attempts) == 1:
            raise server.RenderFailed("Error while opening encoder")

    monkeypatch.setattr(server, "_run_ffmpeg_render", render)
    server._render_with_fallback(
        "ffmpeg", tmp_path / "in.mp4", tmp_path / "out.mp4", [], [],
        width=1920, height=1080, rate=Fraction(30), video_start=0.0, sample_rate=48000, output_duration=1.0,
        encoder=server.detect_hardware_config(1920, 1080, 30.0), threads=1, on_progress=lambda fraction: None,
    )
    assert attempts[1] == software
    assert attempts[0] != attempts[1]


@pytest.mark.parametrize(("error", "attempts"), [(server.RenderStalled("no progress"), 2), (server.RenderFailed("Invalid argument"), 1)])
def test_only_a_stalled_software_render_is_tried_again(monkeypatch, tmp_path, error, attempts):
    # h264_mf has stalled from the first frame on CI runners after passing its 0.5 s probe.
    monkeypatch.setattr(server.platform, "system", lambda: "Windows")
    monkeypatch.setattr(server, "_encoder_works", lambda codec, *options: codec == "h264_mf")
    software = server._software_encoder_config("3000k")
    calls = []

    def render(*args, encoder, **kwargs):
        calls.append(encoder["codec"])
        raise error

    monkeypatch.setattr(server, "_run_ffmpeg_render", render)
    with pytest.raises(type(error)):
        server._render_with_fallback(
            "ffmpeg", tmp_path / "in.mp4", tmp_path / "out.mp4", [], [],
            width=2, height=2, rate=Fraction(25), video_start=0.0, sample_rate=48000, output_duration=1.0,
            encoder=software, threads=1, on_progress=lambda fraction: None,
        )
    assert calls == [software["codec"]] * attempts


def run_in_thread(function):
    results = []
    thread = threading.Thread(target=lambda: results.append(function()))
    thread.start()
    return thread, results


def wait_until(condition, timeout=10.0):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def test_a_second_video_waits_its_turn_and_can_be_cancelled_alone(client, transcript, sample_video):
    release = threading.Event()
    transcript([[("Uno", 0.5, 1.0)]], on_segment=lambda: release.wait(10))

    first, first_result = run_in_thread(lambda: client.post("/analyze", json=analyze_request(sample_video, job_id="first")))
    wait_until(lambda: server._transcription_lock.locked())
    second, second_result = run_in_thread(lambda: client.post("/analyze", json=analyze_request(sample_video, job_id="second")))
    wait_until(lambda: client.get("/progress").json()["jobs"].get("second", {}).get("status") == "queued")
    assert client.get("/progress").json()["jobs"]["second"]["params"] == {}

    assert client.post("/cancel", json={"job_id": "second"}).json() == {"cancelled": True}
    second.join(10)
    release.set()
    first.join(10)

    assert second_result[0].status_code == 409
    assert first_result[0].status_code == 200
    assert_idle(client)


def test_a_job_id_already_running_is_refused(client, transcript, sample_video):
    release = threading.Event()
    transcript([[("Uno", 0.5, 1.0)]], on_segment=lambda: release.wait(10))
    first, result = run_in_thread(lambda: client.post("/analyze", json=analyze_request(sample_video, job_id="same")))
    wait_until(lambda: "same" in client.get("/progress").json()["jobs"])

    assert client.post("/analyze", json=analyze_request(sample_video, job_id="same")).status_code == 409
    release.set()
    first.join(10)
    assert result[0].status_code == 200


def test_videos_render_one_at_a_time(client, monkeypatch, sample_video, tmp_path):
    rendering = []
    most = []

    def render(ffmpeg, source, output, *args, **kwargs):
        rendering.append(output)
        most.append(len(rendering))
        time.sleep(0.3)
        output.write_bytes(b"video")
        rendering.remove(output)

    monkeypatch.setattr(server, "_render_with_fallback", render)
    exports = [
        run_in_thread(
            lambda name=name: client.post(
                "/export", json=export_request(sample_video, tmp_path / f"{name}.mp4", [(0.5, 2.0)], job_id=name)
            )
        )
        for name in ("one", "two")
    ]
    for thread, _ in exports:
        thread.join(10)

    assert [results[0].status_code for _, results in exports] == [200, 200]
    assert max(most) == 1
    assert (tmp_path / "one.mp4").read_bytes() == (tmp_path / "two.mp4").read_bytes() == b"video"


def test_the_same_video_queued_twice_is_transcribed_once(client, transcript, sample_video):
    release = threading.Event()
    model = transcript([[("Uno", 0.5, 1.0)]], on_segment=lambda: release.wait(10))

    first, first_result = run_in_thread(lambda: client.post("/analyze", json=analyze_request(sample_video, job_id="first")))
    wait_until(lambda: server._transcription_lock.locked())
    second, second_result = run_in_thread(lambda: client.post("/analyze", json=analyze_request(sample_video, job_id="second")))
    wait_until(lambda: client.get("/progress").json()["jobs"].get("second", {}).get("status") == "queued")
    release.set()
    first.join(10)
    second.join(10)

    assert first_result[0].json() == second_result[0].json()
    assert model.calls == 1


def test_a_compiled_in_encoder_without_its_hardware_is_skipped(monkeypatch):
    # The Windows CI runner has NVENC in FFmpeg but no NVIDIA driver.
    monkeypatch.setattr(server.platform, "system", lambda: "Windows")
    monkeypatch.setattr(server, "_encoder_works", lambda codec, *options: codec in ("h264_qsv", "h264_mf"))
    assert server.detect_hardware_config()["codec"] == "h264_qsv"



def test_windows_without_any_h264_encoder_says_so_before_rendering(monkeypatch):
    # Windows N editions have no Media Foundation H.264 encoder, and Klipp's
    # LGPL FFmpeg has no other software one.
    monkeypatch.setattr(server.platform, "system", lambda: "Windows")
    monkeypatch.setattr(server, "_encoder_works", lambda codec, *options: False)
    with pytest.raises(HTTPException) as raised:
        server.detect_hardware_config()
    assert raised.value.status_code == 422
    assert raised.value.detail == {"code": "no_h264_encoder", "params": {}}


def test_encoders_are_probed_on_this_machine():
    assert server._encoder_works("libx264")  # development FFmpeg
    assert not server._encoder_works("no_such_encoder")


def silent_ffmpeg():
    # Stands in for an encoder that hangs without printing anything.
    return [sys.executable, "-c", "import time; time.sleep(30)"]


def test_an_ffmpeg_that_stops_moving_is_stopped(tmp_path):
    server._this_job.job = server._Job("")
    started = time.monotonic()
    with pytest.raises(server.RenderStalled, match="no progress"):
        server._run_ffmpeg(silent_ffmpeg(), tmp_path / "out.mov", 1.0, lambda fraction: None, stall_after=1)
    assert time.monotonic() - started < 5


def test_a_silent_ffmpeg_can_still_be_cancelled(tmp_path):
    job = server._this_job.job = server._Job("")
    threading.Timer(0.5, job.cancel.set).start()
    started = time.monotonic()
    with pytest.raises(server.JobCancelled):
        server._run_ffmpeg(silent_ffmpeg(), tmp_path / "out.mov", 1.0, lambda fraction: None, stall_after=60)
    assert time.monotonic() - started < 5
