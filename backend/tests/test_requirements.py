import re
from pathlib import Path

from packaging.requirements import Requirement

BACKEND = Path(__file__).resolve().parents[1]


def _normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _pins(text: str) -> dict[str, str]:
    pins = {}
    for line in text.splitlines():
        line = line.split("#")[0].strip().rstrip("\\").strip()
        if not line or line.startswith(("-", "--")):
            continue
        requirement = Requirement(line)
        (specifier,) = requirement.specifier
        assert specifier.operator == "==", f"{line} is not pinned to one version"
        pins[_normal(requirement.name)] = specifier.version
    return pins


def test_the_lock_pins_every_requirement_at_its_version_with_hashes():
    lock_text = (BACKEND / "requirements-lock.txt").read_text(encoding="utf-8")
    lock = _pins(lock_text)

    for name in ("requirements.txt", "requirements-build.txt", "requirements-dev.txt"):
        for package, version in _pins((BACKEND / name).read_text(encoding="utf-8")).items():
            assert lock.get(package) == version, f"{name}: {package}=={version}, lock has {lock.get(package)}"

    # pip checks hashes only when every package in the file has one.
    packages = re.findall(r"^[a-z0-9]", lock_text, flags=re.MULTILINE)
    hashed = re.findall(r"^[a-z0-9][^\n]*\\\n\s+--hash=sha256:", lock_text, flags=re.MULTILINE)
    assert len(packages) == len(hashed) == len(lock)
