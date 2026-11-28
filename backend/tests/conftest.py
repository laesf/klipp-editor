import subprocess
from pathlib import Path
from types import SimpleNamespace

import imageio_ffmpeg
import numpy as np
import pytest

from engine import SAMPLE_RATE, SemanticVideoEngine
import models


class FakeWhisperModel:
    """Replays a fixed transcript the way WhisperModel.transcribe yields it."""

    def __init__(self, segments, on_segment=None):
        self.segments = [
            [SimpleNamespace(word=f" {text}", start=start, end=end) for text, start, end in words]
            for words in segments
        ]
        self.on_segment = on_segment
        self.options = None
        self.calls = 0

    def transcribe(self, audio, **options):
        self.options = options
        self.calls += 1

        def segments():
            for words in self.segments:
                if self.on_segment is not None:
                    self.on_segment()
                yield SimpleNamespace(
                    words=words, start=words[0].start if words else 0.0, end=words[-1].end if words else 0.0, compression_ratio=1.5
                )

        return segments(), SimpleNamespace(language=options.get("language") or "it")


@pytest.fixture(autouse=True)
def empty_models_dir(monkeypatch, tmp_path):
    """Tests never see the models installed on this machine."""
    monkeypatch.setenv("KLIPP_MODEL_DIR", str(tmp_path / "models"))


@pytest.fixture
def transcript(monkeypatch):
    """Install a fake transcript, given as segments of (word, start, end)."""

    def install(segments, on_segment=None):
        model = FakeWhisperModel(segments, on_segment)
        monkeypatch.setattr(SemanticVideoEngine, "_get_or_load_model", classmethod(lambda cls, model_dir, batched: model))
        monkeypatch.setattr(models, "ensure_model", lambda name, **options: Path(name))
        return model

    return install


@pytest.fixture
def silence() -> np.ndarray:
    return np.zeros(SAMPLE_RATE * 10, dtype=np.float32)


def make_video(path: Path, *, duration: float = 6, audio: bool = True, rotation: int = 0) -> Path:
    """Encode a 320x240 test pattern, optionally with a tone and a display rotation."""
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
    command += ["-f", "lavfi", "-i", f"testsrc2=size=320x240:rate=30:duration={duration}"]
    if audio:
        command += ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={duration}"]
    command += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if audio:
        command += ["-c:a", "aac", "-shortest"]
    if not rotation:
        subprocess.run([*command, str(path)], check=True)
        return path
    unrotated = path.with_name(f"{path.stem}-unrotated{path.suffix}")
    subprocess.run([*command, str(unrotated)], check=True)
    subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-display_rotation:v:0", str(rotation),
         "-i", str(unrotated), "-c", "copy", str(path)],
        check=True,
    )
    unrotated.unlink()
    return path


@pytest.fixture(scope="session")
def sample_video(tmp_path_factory) -> Path:
    return make_video(tmp_path_factory.mktemp("media") / "sample.mp4")


@pytest.fixture
def video_factory(tmp_path):
    def create(name="clip.mp4", **options) -> Path:
        return make_video(tmp_path / name, **options)

    return create
