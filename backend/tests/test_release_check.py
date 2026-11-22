import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "backend" / "check_release_version.py"


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)


def test_a_release_needs_the_publisher_and_copyright_while_a_dry_run_does_not():
    config = json.loads((ROOT / "frontend/src-tauri/tauri.conf.json").read_text())
    tag = f"v{config['version']}"

    assert run(tag).returncode == 0
    assert run("v0.0.0").returncode != 0
    release = run(tag, "--release")
    if all(config["bundle"].get(field) for field in ("publisher", "copyright")):
        assert release.returncode == 0
    else:
        assert release.returncode != 0 and "publisher" in release.stderr + release.stdout


def test_release_notes_are_the_section_of_the_version():
    spec = importlib.util.spec_from_file_location("check_release_version", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    changelog = "# Changelog\n\n## 0.3.0\n\n- Newer.\n\n## 0.2.0\n\n- Faster export.\n- Fewer cuts.\n\n## 0.1.0\n\n- First.\n"

    assert module.release_notes(changelog, "0.2.0") == "- Faster export.\n- Fewer cuts."
    assert module.release_notes(changelog, "0.1.0") == "- First."
    assert module.release_notes(changelog, "0.2") == ""
