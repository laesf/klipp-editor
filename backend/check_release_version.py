"""Ensure all app manifests and the pushed release tag use one version."""

import argparse
import json
from pathlib import Path
import tomllib


ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("tag", help="Release tag, for example v0.1.5")
    tag = parser.parse_args().tag
    expected = tag.removeprefix("v")

    versions = {
        "release tag": expected,
        "Tauri config": json.loads((ROOT / "frontend/src-tauri/tauri.conf.json").read_text())["version"],
        "npm package": json.loads((ROOT / "frontend/package.json").read_text())["version"],
        "npm lockfile": json.loads((ROOT / "frontend/package-lock.json").read_text())["version"],
    }
    cargo = tomllib.loads((ROOT / "frontend/src-tauri/Cargo.toml").read_text())
    lock = tomllib.loads((ROOT / "frontend/src-tauri/Cargo.lock").read_text())
    versions["Cargo manifest"] = cargo["package"]["version"]
    versions["Cargo lockfile"] = next(p["version"] for p in lock["package"] if p["name"] == "klipp")
    if len(set(versions.values())) != 1:
        details = ", ".join(f"{name}={value}" for name, value in versions.items())
        raise SystemExit(f"Release version mismatch: {details}")
    print(f"Release version {expected} is consistent across app manifests.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
