import random
import subprocess
import xml.etree.ElementTree as ET
from fractions import Fraction

import av
import imageio_ffmpeg
import pytest
from fastapi.testclient import TestClient

import media_kit
import server
from media import off_grid, probe
from nle_export import xmeml_rate

TOKEN = "test-token"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(server, "API_TOKEN", TOKEN)
    server._probes.clear()
    with TestClient(server.app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client
    server._probes.clear()


@pytest.fixture(scope="module")
def sources(tmp_path_factory):
    """One source per format case, all from the same frame-numbered clip."""
    folder = tmp_path_factory.mktemp("formats")
    plain = media_kit.make_source(folder / "plain.mp4", rate="30000/1001", duration=3.0)

    def ffmpeg(name, *options):
        output = folder / name
        subprocess.run(
            [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-i", str(plain), *options, str(output)],
            check=True,
        )
        return output

    return {
        "plain": plain,
        # A phone that skips frames under load keeps the timestamps of the others.
        "variable": ffmpeg("variable.mp4", "-vf", "select='not(eq(mod(n,7),3))'", "-fps_mode", "vfr", "-c:a", "copy"),
        # Phones stamp frames with a sensor clock that wobbles by milliseconds.
        "jitter": ffmpeg(
            "jitter.mp4", "-vf", "setpts='PTS+0.004*sin(N*1.7)/TB'", "-fps_mode", "passthrough",
            "-video_track_timescale", "90000", "-c:a", "copy",
        ),
        # iPhone recordings count time in 1/600 s, which 29.97 fps does not divide.
        "timescale_600": ffmpeg("timescale-600.mov", "-c", "copy", "-video_track_timescale", "600"),
        "timecode": ffmpeg("timecode.mov", "-c", "copy", "-timecode", "10:00:00;00"),
        "mkv": ffmpeg("obs.mkv", "-c", "copy"),
        "two_tracks": ffmpeg("two-tracks.mp4", "-map", "0:v", "-map", "0:a", "-map", "0:a", "-c", "copy"),
        "surround": ffmpeg("surround.mp4", "-c:v", "copy", "-af", "pan=5.1|c0=c0|c1=c0|c2=c0|c3=c0|c4=c0|c5=c0", "-c:a", "aac"),
        "odd_rate": ffmpeg("odd-rate.mp4", "-r", "25/2", "-c:a", "copy"),
        # iPhones record 10-bit HEVC with the HLG transfer by default.
        "hlg": ffmpeg(
            "hlg.mov", "-c:v", "libx265", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le",
            "-x265-params", "log-level=error:colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc",
            "-tag:v", "hvc1", "-c:a", "copy",
        ),
    }


def test_probe_tells_formats_apart(sources):
    plain = probe(sources["plain"])
    assert not plain.variable_frame_rate and plain.container.startswith("mov")
    assert probe(sources["variable"]).variable_frame_rate
    assert not probe(sources["jitter"]).variable_frame_rate
    assert not probe(sources["timescale_600"]).variable_frame_rate
    assert probe(sources["mkv"]).container.startswith("matroska")
    assert probe(sources["two_tracks"]).audio_streams == 2
    assert probe(sources["surround"]).channels == 6


NTSC = Fraction(30000, 1001)
HOUR = 108_000


def ticks(seconds, time_base):
    return [round(Fraction(second) / time_base) for second in seconds]


@pytest.mark.parametrize(
    ("times", "time_base", "rate", "variable"),
    [
        ([1001 * n for n in range(HOUR)], Fraction(1, 30000), NTSC, False),
        # A rate stored as 29.97 is 0.1 frame off 30000/1001 after an hour.
        ([1001 * n for n in range(HOUR)], Fraction(1, 30000), Fraction(2997, 100), False),
        ([1001 * n for n in range(3 * HOUR)], Fraction(1, 30000), Fraction(2997, 100), True),
        (ticks([n / NTSC for n in range(1000)], Fraction(1, 600)), Fraction(1, 600), NTSC, False),
        # Ticks of 0.6 frame round timestamps by up to 0.3 frame: not variable.
        (ticks([Fraction(n, 60) for n in range(1000)], Fraction(1, 100)), Fraction(1, 100), Fraction(60), False),
        # Frames are measured from the first one, so its jitter counts twice:
        # 4 ms either way stays within a quarter of a frame at 30 fps.
        ([3000 * n + random.Random(n).randint(-360, 360) for n in range(1000)], Fraction(1, 90000), Fraction(30), False),
        # Jitter beyond a quarter of a frame is treated as variable.
        ([3000 * n + (900 if n == 500 else 0) for n in range(1000)], Fraction(1, 90000), Fraction(30), True),
        ([1001 * n for n in range(1000) if n != 500], Fraction(1, 30000), NTSC, True),
        # A sensor running at 29.95 fps in a file that says 30.
        (ticks([n / Fraction(2995, 100) for n in range(200)], Fraction(1, 90000)), Fraction(1, 90000), Fraction(30), True),
        ([3000 * n for n in range(300)] + [900_000 + 3600 * n for n in range(1, 300)], Fraction(1, 90000), Fraction(30), True),
        # B-frames reach the demuxer out of display order.
        (sorted(range(0, 300_000, 1001), key=lambda t: (t // 3003, -t)), Fraction(1, 30000), NTSC, False),
        ([], Fraction(1, 30000), NTSC, False),
    ],
    ids=[
        "ntsc", "rounded-rate-1h", "rounded-rate-3h", "timescale-600", "coarse-timebase", "jitter",
        "one-late-frame", "dropped-frame", "drifting-clock", "rate-change", "b-frames", "no-frames",
    ],
)
def test_off_grid_tells_jitter_from_frames_that_move(times, time_base, rate, variable):
    assert off_grid(times, time_base, rate) is variable


@pytest.mark.parametrize(
    ("rate", "frame_count", "expected"),
    [
        (NTSC, 10 * HOUR, (30, True)),
        (Fraction(24000, 1001), HOUR, (24, True)),
        (Fraction(2997, 100), HOUR, (30, True)),
        (Fraction(25), 10 * HOUR, (25, False)),
        (Fraction(120), HOUR, (120, False)),
        # 29.98 fps would be written as 29.97: a frame off after 100 s.
        (Fraction(2998, 100), 300, (30, True)),
        (Fraction(2998, 100), 3000, None),
        (Fraction(25, 2), 300, None),
        (Fraction(0), 300, None),
    ],
)
def test_xmeml_expresses_rates_that_stay_on_its_frames(rate, frame_count, expected):
    assert xmeml_rate(rate, frame_count) == expected


@pytest.mark.parametrize(
    ("name", "problem"),
    [
        ("plain", None), ("timecode", None), ("jitter", None), ("mkv", "MKV"),
        ("variable", "frame rate variabile"), ("odd_rate", "12.500 fps"),
    ],
)
def test_inspect_says_whether_a_source_can_go_to_premiere(client, sources, name, problem):
    response = client.post("/inspect", json={"video_path": str(sources[name])})

    assert response.status_code == 200, response.text
    found = response.json()["premiere_problem"]
    assert found is None if problem is None else problem in found


def test_inspect_warns_about_audio_klipp_leaves_out(client, sources):
    plain = client.post("/inspect", json={"video_path": str(sources["plain"])}).json()
    two_tracks = client.post("/inspect", json={"video_path": str(sources["two_tracks"])}).json()
    surround = client.post("/inspect", json={"video_path": str(sources["surround"])}).json()

    assert plain["warnings"] == []
    hlg = client.post("/inspect", json={"video_path": str(sources["hlg"])}).json()
    assert hlg["premiere_problem"] is None
    assert hlg["warnings"] == [
        "Il video è in HDR. La sequenza Premiere usa l'originale; il video MP4 resta HDR ma viene ridotto "
        "a 8 bit, quindi nelle sfumature (cielo, pareti, ombre) possono comparire bande."
    ]
    assert two_tracks["warnings"] == ["Il file ha 2 tracce audio: Klipp analizza ed esporta solo la prima."]
    assert "6 canali" in surround["warnings"][0]


def export(client, source, output, generate_xml=False):
    request = {
        "video_path": str(source),
        "export_path": str(output),
        "segments": [{"id": 1, "start": 0.5, "end": 2.0, "text": "", "selected": True}],
        "generate_srt": False,
        "generate_xml": generate_xml,
        "apply_zoom": False,
    }
    return client.post("/export", json=request)


@pytest.mark.parametrize("name", ["mkv", "variable", "odd_rate"])
def test_premiere_export_refuses_sources_it_cannot_keep_in_sync(client, sources, tmp_path, name):
    for output, generate_xml in ((tmp_path / "edit.xml", False), (tmp_path / "edit.mp4", True)):
        response = export(client, sources[name], output, generate_xml)

        assert response.status_code == 422
        assert response.json()["detail"] == client.post("/inspect", json={"video_path": str(sources[name])}).json()["premiere_problem"]
    assert list(tmp_path.iterdir()) == []


def test_the_same_sources_still_render_to_mp4(client, sources, tmp_path):
    for name in ("mkv", "variable", "hlg"):
        assert export(client, sources[name], tmp_path / f"{name}.mp4").status_code == 200


def test_a_start_timecode_leaves_the_premiere_sequence_unchanged(client, sources, tmp_path):
    """In and out points count frames from the start of the media, whatever its timecode says."""
    def clips(name):
        assert export(client, sources[name], tmp_path / f"{name}.xml").status_code == 200
        root = ET.parse(tmp_path / f"{name}.xml").getroot()
        return [[item.findtext(tag) for tag in ("start", "end", "in", "out")] for item in root.iter("clipitem")]

    assert clips("timecode") == clips("plain")


def test_an_hdr_source_renders_to_8_bit_mp4_with_its_transfer_kept(client, sources, tmp_path):
    """Players must still read HLG pixels as HLG: dropping the tags would shift every colour."""
    assert export(client, sources["hlg"], tmp_path / "hlg.mp4").status_code == 200

    with av.open(str(tmp_path / "hlg.mp4")) as container:
        frame = next(container.decode(video=0))
    assert frame.format.name == "yuv420p"
    assert (frame.color_trc, frame.color_primaries, frame.colorspace) == (18, 9, 9)
