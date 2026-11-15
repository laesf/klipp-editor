import subprocess
import wave
from pathlib import Path
from types import SimpleNamespace

import imageio_ffmpeg
import pytest

from engine import SemanticVideoEngine


class FakeWhisperModel:
    """Replays a fixed transcript the way WhisperModel.transcribe yields it."""

    def __init__(self, segments, on_segment=None):
        self.segments = [
            [SimpleNamespace(word=f" {text}", start=start, end=end) for text, start, end in words]
            for words in segments
        ]
        self.on_segment = on_segment
        self.options = None

    def transcribe(self, audio_path, **options):
        self.options = options

        def segments():
            for words in self.segments:
                if self.on_segment is not None:
                    self.on_segment()
                yield SimpleNamespace(words=words)

        return segments(), None


@pytest.fixture
def transcript(monkeypatch):
    """Install a fake transcript, given as segments of (word, start, end)."""

    def install(segments, on_segment=None):
        model = FakeWhisperModel(segments, on_segment)
        monkeypatch.setattr(SemanticVideoEngine, "_get_or_load_model", classmethod(lambda cls, size: model))
        return model

    return install


@pytest.fixture
def silent_wav(tmp_path: Path) -> Path:
    path = tmp_path / "audio.wav"
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\0\0" * 16000 * 10)
    return path


@pytest.fixture(scope="session")
def sample_video(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("media") / "sample.mp4"
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x240:rate=30:duration=6",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=6",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
    )
    return path
