from types import SimpleNamespace

import pytest

import build_notices


class FakeFile:
    def __init__(self, path, data):
        self.name = path.name
        self.path = path
        path.write_bytes(data)

    def locate(self):
        return self.path


def ctranslate2_with(monkeypatch, files):
    original = build_notices.importlib.metadata.distribution
    monkeypatch.setattr(
        build_notices.importlib.metadata,
        "distribution",
        lambda name: SimpleNamespace(files=files) if name == "ctranslate2" else original(name),
    )


def test_silero_is_noticed_and_intel_openmp_only_where_it_ships(monkeypatch, tmp_path):
    ctranslate2_with(monkeypatch, [FakeFile(tmp_path / "_ext.so", b"x")])

    names = [component["name"] for component in build_notices.bundled_without_notice()]

    assert names == ["Silero VAD"]


def test_an_unknown_intel_openmp_stops_the_build(monkeypatch, tmp_path):
    # A ctranslate2 update with another DLL needs its license checked again.
    ctranslate2_with(monkeypatch, [FakeFile(tmp_path / "libiomp5md.dll", b"another build")])

    with pytest.raises(SystemExit, match="libiomp5md.dll"):
        build_notices.bundled_without_notice()


def test_the_known_intel_openmp_brings_its_license_and_third_party_notices(monkeypatch, tmp_path):
    ctranslate2_with(monkeypatch, [FakeFile(tmp_path / "libiomp5md.dll", b"dll")])
    monkeypatch.setattr(build_notices, "INTEL_OPENMP_SHA256", build_notices.hashlib.sha256(b"dll").hexdigest())

    intel = build_notices.bundled_without_notice()[-1]

    assert [name for name, _ in intel["texts"]] == ["intel-openmp-LICENSE.txt", "intel-openmp-third-party-programs.txt"]
    assert intel["texts"][0][1].startswith("Intel End User License Agreement for Developer Tools")
    assert "LLVM OpenMP" in intel["texts"][1][1]
