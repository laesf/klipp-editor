"""Ensure all app manifests and the pushed release tag use one version, and a release names its publisher."""

import argparse
import json
from pathlib import Path
import tomllib


ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("tag", help="Release tag, for example v0.1.5")
    parser.add_argument("--release", action="store_true", help="also require the publisher and copyright a public build shows")
    args = parser.parse_args()
    tag = args.tag
    expected = tag.removeprefix("v")

    config = json.loads((ROOT / "frontend/src-tauri/tauri.conf.json").read_text())
    versions = {
        "release tag": expected,
        "Tauri config": config["version"],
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
    # Shown in About, in Windows' installed apps and in the signature; the
    # legal name is still to be decided, so nobody may ship without it.
    missing = [field for field in ("publisher", "copyright") if not config["bundle"].get(field, "").strip()]
    if args.release and missing:
        raise SystemExit(f"Set bundle.{' and bundle.'.join(missing)} in tauri.conf.json before a release.")
    print(f"Release version {expected} is consistent across app manifests.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
