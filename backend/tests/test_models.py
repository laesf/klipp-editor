import hashlib
import math

import httpx
import pytest

import models
from engine import JobCancelled

WEIGHTS = bytes(range(256)) * 4096
CONFIG = b'{"alignment_heads": []}'


@pytest.fixture(autouse=True)
def fake_model(monkeypatch, tmp_path):
    monkeypatch.setenv("KLIPP_MODEL_DIR", str(tmp_path / "models"))
    files = (
        models.ModelFile("config.json", len(CONFIG), hashlib.sha256(CONFIG).hexdigest()),
        models.ModelFile("model.bin", len(WEIGHTS), hashlib.sha256(WEIGHTS).hexdigest()),
    )
    monkeypatch.setitem(models.MODELS, "test", models.Model("klipp/test", "0123456789abcdef", files))
    monkeypatch.setattr(models, "CHUNK_SIZE", 64 * 1024)


class Hub:
    """Serves the fake model files, honouring Range requests like the Hub."""

    def __init__(self, contents=None, fail=False):
        self.contents = contents or {"config.json": CONFIG, "model.bin": WEIGHTS}
        self.fail = fail
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if self.fail:
            raise httpx.ConnectError("offline", request=request)
        assert request.url.path.startswith("/klipp/test/resolve/0123456789abcdef/")
        body = self.contents[request.url.path.rsplit("/", 1)[1]]
        if "range" in request.headers:
            start = int(request.headers["range"].removeprefix("bytes=").rstrip("-"))
            return httpx.Response(206, content=body[start:])
        return httpx.Response(200, content=body)

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self))


def test_downloads_verifies_and_reports_progress():
    hub = Hub()
    progress = []

    directory = models.ensure_model("test", client=hub.client(), on_progress=progress.append)

    assert (directory / "model.bin").read_bytes() == WEIGHTS
    assert (directory / "config.json").read_bytes() == CONFIG
    assert progress == sorted(progress)
    assert progress[-1] == pytest.approx(1.0)
    assert not list(directory.glob("*.part"))


def test_installed_models_are_used_without_the_network():
    models.ensure_model("test", client=Hub().client())
    offline = Hub(fail=True)

    assert models.is_installed("test")
    assert models.ensure_model("test", client=offline.client()) == models.model_dir("test")
    assert offline.requests == []


def test_explains_that_a_connection_is_needed_when_offline():
    with pytest.raises(models.ModelUnavailable) as raised:
        models.ensure_model("test", client=Hub(fail=True).client())

    assert (raised.value.code, raised.value.params) == ("model_offline", {"model": "test", "size_mb": round(models.MODELS["test"].size / 1e6)})

    assert not models.is_installed("test")


def test_resumes_an_interrupted_download():
    directory = models.model_dir("test")
    directory.mkdir(parents=True)
    (directory / "model.bin.part").write_bytes(WEIGHTS[:300_000])
    hub = Hub()

    models.ensure_model("test", client=hub.client())

    weights_request = next(request for request in hub.requests if request.url.path.endswith("model.bin"))
    assert weights_request.headers["range"] == "bytes=300000-"
    assert (directory / "model.bin").read_bytes() == WEIGHTS


def test_counts_what_an_interrupted_download_already_saved():
    directory = models.model_dir("test")
    assert models.downloaded_fraction("test") == 0.0
    directory.mkdir(parents=True)
    (directory / "config.json").write_bytes(CONFIG)
    (directory / "model.bin.part").write_bytes(WEIGHTS[:300_000])

    assert models.downloaded_fraction("test") == (len(CONFIG) + 300_000) / models.MODELS["test"].size


def test_restarts_when_the_server_ignores_the_range():
    directory = models.model_dir("test")
    directory.mkdir(parents=True)
    (directory / "model.bin.part").write_bytes(WEIGHTS[:300_000])

    def full_file(request):
        return httpx.Response(200, content={"config.json": CONFIG, "model.bin": WEIGHTS}[request.url.path.rsplit("/", 1)[1]])

    models.ensure_model("test", client=httpx.Client(transport=httpx.MockTransport(full_file)))

    assert (directory / "model.bin").read_bytes() == WEIGHTS


def test_never_installs_a_damaged_file():
    damaged = bytearray(WEIGHTS)
    damaged[1000] ^= 0xFF
    hub = Hub({"config.json": CONFIG, "model.bin": bytes(damaged)})

    with pytest.raises(models.ModelUnavailable, match="model_corrupted"):
        models.ensure_model("test", client=hub.client())

    directory = models.model_dir("test")
    assert not (directory / "model.bin").exists()
    assert not (directory / "model.bin.part").exists()

    models.ensure_model("test", client=Hub().client())
    assert (directory / "model.bin").read_bytes() == WEIGHTS


def test_cancelling_keeps_the_partial_download_for_later():
    progress = []

    with pytest.raises(JobCancelled):
        models.ensure_model(
            "test",
            client=Hub().client(),
            on_progress=progress.append,
            should_cancel=lambda: len(progress) >= 3,
        )

    directory = models.model_dir("test")
    kept = (directory / "model.bin.part").stat().st_size
    assert 0 < kept < len(WEIGHTS)

    hub = Hub()
    models.ensure_model("test", client=hub.client())
    assert hub.requests[-1].headers["range"] == f"bytes={kept}-"
    assert (directory / "model.bin").read_bytes() == WEIGHTS


@pytest.mark.parametrize("status", [403, 429, 503])
def test_says_the_server_failed_when_it_answers_with_an_error(status):
    hub = httpx.MockTransport(lambda request: httpx.Response(status))

    with pytest.raises(models.ModelUnavailable) as raised:
        models.ensure_model("test", client=httpx.Client(transport=hub))

    assert (raised.value.code, raised.value.params) == ("model_server_error", {"model": "test", "status": status})


def test_checks_the_free_space_before_downloading(monkeypatch):
    hub = Hub()
    monkeypatch.setattr(models.shutil, "disk_usage", lambda path: type("Usage", (), {"free": 1000})())

    with pytest.raises(models.ModelUnavailable) as raised:
        models.ensure_model("test", client=hub.client())

    assert (raised.value.code, raised.value.params) == (
        "model_no_space",
        {"model": "test", "needed_mb": math.ceil(models.MODELS["test"].size / 1e6), "free_mb": 0},
    )
    assert hub.requests == []
