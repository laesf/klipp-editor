"""Download and locate the Whisper models used for transcription."""

import hashlib
import math
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from engine import JobCancelled

HUB_URL = "https://huggingface.co"
CHUNK_SIZE = 1 << 20


class ModelUnavailable(Exception):
    """The model is not installed and could not be downloaded; ``code`` names why for the app."""

    def __init__(self, code: str, **params) -> None:
        super().__init__(code, params)
        self.code, self.params = code, params


@dataclass(frozen=True)
class ModelFile:
    name: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Model:
    repo: str
    revision: str
    files: tuple[ModelFile, ...]

    @property
    def size(self) -> int:
        return sum(file.size for file in self.files)


_TOKENIZER = ModelFile("tokenizer.json", 2203239, "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab")
_VOCABULARY = ModelFile("vocabulary.txt", 459861, "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913")

# Pinned to a revision and checked against these digests, so every install
# runs exactly the model the app was tested with.
MODELS = {
    "tiny": Model(
        "Systran/faster-whisper-tiny",
        "d90ca5fe260221311c53c58e660288d3deb8d356",
        (
            ModelFile("config.json", 2249, "a73a28cdfe1c43ccc7202fa333d1f89c202477271407ae9a7f19afa52039cac8"),
            ModelFile("model.bin", 75538270, "dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1"),
            _TOKENIZER,
            _VOCABULARY,
        ),
    ),
    "base": Model(
        "Systran/faster-whisper-base",
        "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66",
        (
            ModelFile("config.json", 2309, "56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a"),
            ModelFile("model.bin", 145217532, "d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9"),
            _TOKENIZER,
            _VOCABULARY,
        ),
    ),
    "small": Model(
        "Systran/faster-whisper-small",
        "536b0662742c02347bc0e980a01041f333bce120",
        (
            ModelFile("config.json", 2370, "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828"),
            ModelFile("model.bin", 483546902, "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671"),
            _TOKENIZER,
            _VOCABULARY,
        ),
    ),
    "medium": Model(
        "Systran/faster-whisper-medium",
        "08e178d48790749d25932bbc082711ddcfdfbc4f",
        (
            ModelFile("config.json", 2257, "3622a2ddc41ec0e0fd4e68c13c6830f03b90c38d89aaad184de02c8c642cf807"),
            ModelFile("model.bin", 1527906378, "9b45e1009dcc4ab601eff815b61d80e60ce3fd8c74c1a14f4a282258286b51ae"),
            _TOKENIZER,
            _VOCABULARY,
        ),
    ),
}


def models_dir() -> Path:
    return Path(os.environ.get("KLIPP_MODEL_DIR") or Path.home() / ".klipp" / "models")


def model_dir(name: str) -> Path:
    return models_dir() / f"{name}-{MODELS[name].revision[:12]}"


def is_installed(name: str) -> bool:
    directory = model_dir(name)
    return all(
        (directory / file.name).is_file() and (directory / file.name).stat().st_size == file.size
        for file in MODELS[name].files
    )


def ensure_model(
    name: str,
    *,
    client: httpx.Client | None = None,
    should_cancel: Callable[[], bool] | None = None,
    on_progress: Callable[[float], None] | None = None,
) -> Path:
    """Return the folder of an installed model, downloading it first if needed.

    Files are downloaded next to their final name and only moved into place
    once their digest matches, so an interrupted download resumes where it
    stopped and a damaged one is never loaded.
    """
    model = MODELS[name]
    directory = model_dir(name)
    if is_installed(name):
        return directory

    directory.mkdir(parents=True, exist_ok=True)
    # Better to say so now than to stop with a full disk halfway through.
    remaining = sum(file.size - _downloaded(directory / file.name, file) for file in model.files)
    free = shutil.disk_usage(directory).free
    if free < remaining:
        raise ModelUnavailable("model_no_space", model=name, needed_mb=math.ceil(remaining / 1e6), free_mb=free // 1_000_000)
    report = on_progress or (lambda fraction: None)
    owns_client = client is None
    if client is None:
        client = httpx.Client(follow_redirects=True, timeout=httpx.Timeout(30, connect=10))
    try:
        completed = 0
        for file in model.files:
            target = directory / file.name
            if not (target.is_file() and target.stat().st_size == file.size):
                _download(
                    client,
                    f"{HUB_URL}/{model.repo}/resolve/{model.revision}/{file.name}",
                    file,
                    target,
                    should_cancel,
                    lambda received, done=completed: report((done + received) / model.size),
                )
            completed += file.size
    except httpx.HTTPStatusError as exc:
        # Reached, but refused or failing: a connection check would not help.
        raise ModelUnavailable("model_server_error", model=name, status=exc.response.status_code) from exc
    except httpx.HTTPError as exc:
        raise ModelUnavailable("model_offline", model=name, size_mb=round(model.size / 1e6)) from exc
    finally:
        if owns_client:
            client.close()
    return directory


def downloaded_fraction(name: str) -> float:
    """Share of the model already on disk, so a resumed download does not start from zero."""
    model, directory = MODELS[name], model_dir(name)
    return sum(_downloaded(directory / file.name, file) for file in model.files) / model.size


def _downloaded(target: Path, file: ModelFile) -> int:
    """Bytes of the file already on disk, installed or partly downloaded."""
    if target.is_file() and target.stat().st_size == file.size:
        return file.size
    partial = target.with_name(f"{target.name}.part")
    size = partial.stat().st_size if partial.is_file() else 0
    return size if size <= file.size else 0


def _download(
    client: httpx.Client,
    url: str,
    file: ModelFile,
    target: Path,
    should_cancel: Callable[[], bool] | None,
    on_progress: Callable[[int], None],
) -> None:
    partial = target.with_name(f"{target.name}.part")
    offset = partial.stat().st_size if partial.is_file() else 0
    if offset > file.size:
        partial.unlink()
        offset = 0
    digest = hashlib.sha256()
    if offset:
        with open(partial, "rb") as existing:
            for chunk in iter(lambda: existing.read(CHUNK_SIZE), b""):
                digest.update(chunk)

    headers = {"Range": f"bytes={offset}-"} if 0 < offset < file.size else {}
    if offset < file.size:
        with client.stream("GET", url, headers=headers) as response:
            response.raise_for_status()
            if response.status_code != 206 and offset:
                # The server ignored the range and is sending the whole file.
                offset = 0
                digest = hashlib.sha256()
            with open(partial, "ab" if offset else "wb") as output:
                received = offset
                for chunk in response.iter_bytes(CHUNK_SIZE):
                    if should_cancel is not None and should_cancel():
                        raise JobCancelled
                    output.write(chunk)
                    digest.update(chunk)
                    received += len(chunk)
                    on_progress(received)

    if partial.stat().st_size != file.size or digest.hexdigest() != file.sha256:
        partial.unlink()
        raise ModelUnavailable("model_corrupted")
    os.replace(partial, target)
