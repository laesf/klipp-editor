"""Collect the licenses of everything Klipp ships, for the folder bundled with the app.

What is shipped is read from the build itself, not from a list kept by hand:

- the Python packages the sidecar imports at run time (requirements.txt and
  what they require, without imageio-ffmpeg, which only renders in
  development), and CPython;
- the Rust crates linked into the desktop host for the platform being built;
- the npm packages bundled into the interface, and code copied into it
  (the Lucide icon paths);
- the LGPL 2.1 FFmpeg from build_ffmpeg.py, with on Windows the notices of
  the GPU encoder SDKs and zlib linked into it;
- what the packages carry without a license of its own: the Silero VAD model
  in faster-whisper and, on Windows, Intel's OpenMP runtime in ctranslate2
  (texts in backend/licenses), and the Whisper models downloaded at first use.

Run by build_sidecar.py; the output goes to frontend/src-tauri/binaries/licenses.
"""

import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import re
import subprocess
import sys

from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "frontend" / "src-tauri" / "binaries" / "licenses"
FFMPEG = ROOT / "backend" / "build" / "ffmpeg"
LICENSES = ROOT / "backend" / "licenses"
# libiomp5md.dll in the ctranslate2 4.8.3 Windows wheel is the one in
# intel-openmp 2025.3.0, whose license and third-party notices are in
# backend/licenses. Another DLL needs its own notices checked.
INTEL_OPENMP_SHA256 = "982233366b0afcda1e0f55a0b134097e35b779613f54ddb69e685e6cd06b755f"
# ctranslate2.dll in the same wheel links oneMKL statically; its build script installs the
# oneAPI Base Toolkit 2025.3.0, whose oneMKL is under the Intel Simplified Software License.
CTRANSLATE2_DLL_SHA256 = "ca1127837d032bf8217d0cbcd68e8cef1f93bda3111eff00ced98795d9e51160"
LICENSE_FILE = re.compile(r"^(LICEN[CS]E|COPYING|NOTICE|COPYRIGHT|AUTHORS)", re.IGNORECASE)
DEVELOPMENT_ONLY = {"imageio-ffmpeg"}


def _normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def python_packages() -> list[dict]:
    pending = [Requirement(line).name for line in (ROOT / "backend" / "requirements.txt").read_text(encoding="utf-8").splitlines()
               if line.strip() and not line.startswith("#")]
    # The sidecar's launcher is PyInstaller's bootloader.
    pending.append("pyinstaller")
    seen: dict[str, dict] = {}
    while pending:
        name = _normal(pending.pop())
        if name in seen or name in DEVELOPMENT_ONLY:
            continue
        distribution = importlib.metadata.distribution(name)
        texts = [
            (str(path), path.locate().read_text(encoding="utf-8", errors="replace"))
            for path in (distribution.files or [])
            if LICENSE_FILE.match(path.name) and path.suffix not in (".py", ".pyc")
        ]
        metadata = distribution.metadata
        classifiers = [c.split(" :: ")[-1] for c in metadata.get_all("Classifier") or [] if c.startswith("License ::")]
        seen[name] = {
            "name": metadata["Name"],
            "version": distribution.version,
            "license": metadata.get("License-Expression") or (metadata.get("License") or "").split("\n")[0] or ", ".join(classifiers),
            "authors": metadata.get("Author") or metadata.get("Author-email") or "",
            "texts": texts,
        }
        if name == "pyinstaller":
            continue  # only its bootloader ships, not its build-time dependencies
        for requirement in distribution.requires or []:
            requirement = Requirement(requirement)
            if requirement.marker is None or requirement.marker.evaluate({"extra": ""}):
                pending.append(requirement.name)
    return sorted(seen.values(), key=lambda package: package["name"].lower())


def python_runtime() -> dict:
    license_path = Path(sys.base_prefix) / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "LICENSE.txt"
    if not license_path.is_file():
        license_path = Path(sys.base_prefix) / "LICENSE.txt"
    return {"name": "CPython", "version": platform.python_version(), "license": "PSF-2.0 (with OpenSSL: Apache-2.0)",
            "texts": [(license_path.name, license_path.read_text(encoding="utf-8", errors="replace"))]}


def rust_crates() -> list[dict]:
    host = subprocess.run(["rustc", "-vV"], capture_output=True, text=True, encoding="utf-8", check=True).stdout
    target = re.search(r"^host: (\S+)", host, re.MULTILINE).group(1)
    metadata = json.loads(subprocess.run(
        ["cargo", "metadata", "--format-version", "1", "--filter-platform", target],
        cwd=ROOT / "frontend" / "src-tauri", capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout)
    packages = {package["id"]: package for package in metadata["packages"]}
    nodes = {node["id"]: node for node in metadata["resolve"]["nodes"]}
    root = metadata["resolve"]["root"]
    # Only what is linked into the app: build scripts and dev tools are not shipped.
    linked, pending = set(), [root]
    while pending:
        current = pending.pop()
        for dependency in nodes[current]["deps"]:
            if any(kind["kind"] is None for kind in dependency["dep_kinds"]) and dependency["pkg"] not in linked:
                linked.add(dependency["pkg"])
                pending.append(dependency["pkg"])
    crates = []
    for package_id in linked:
        package = packages[package_id]
        folder = Path(package["manifest_path"]).parent
        texts = [(path.name, path.read_text(encoding="utf-8", errors="replace")) for path in sorted(folder.iterdir())
                 if path.is_file() and LICENSE_FILE.match(path.name)]
        crates.append({"name": package["name"], "version": package["version"], "license": package["license"] or "",
                       "authors": ", ".join(package["authors"]), "texts": texts})
    return sorted(crates, key=lambda crate: (crate["name"], crate["version"]))


def npm_packages() -> list[dict]:
    modules = ROOT / "frontend" / "node_modules"
    manifest = json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    # @tailwindcss/vite generates CSS at build time; none of its code is bundled.
    pending = [name for name in manifest["dependencies"] if name != "@tailwindcss/vite"]
    found: dict[str, dict] = {}
    while pending:
        name = pending.pop()
        if name in found:
            continue
        folder = modules / name
        package = json.loads((folder / "package.json").read_text(encoding="utf-8"))
        texts = [(path.name, path.read_text(encoding="utf-8", errors="replace")) for path in sorted(folder.iterdir())
                 if path.is_file() and LICENSE_FILE.match(path.name)]
        found[name] = {"name": name, "version": package["version"], "license": package.get("license", ""), "texts": texts}
        pending.extend(package.get("dependencies", {}))
    return sorted(found.values(), key=lambda package: package["name"])


def vendored_code() -> list[dict]:
    """Code copied into the interface rather than installed as a package."""
    license_path = ROOT / "frontend" / "src" / "icons.LICENSE.txt"
    return [{"name": "Lucide icons", "version": "(icon paths in frontend/src/icons.tsx)", "license": "ISC AND MIT",
             "texts": [(license_path.name, license_path.read_text(encoding="utf-8"))]}]


def _texts(*names: str) -> list[tuple[str, str]]:
    return [(name, (LICENSES / name).read_text(encoding="utf-8")) for name in names]


def bundled_without_notice() -> list[dict]:
    """Code and models inside Python packages whose own license does not cover them."""
    components = [{"name": "Silero VAD", "version": "v6 (faster_whisper/assets/silero_vad_v6.onnx)", "license": "MIT",
                   "texts": _texts("silero-vad-LICENSE.txt")}]
    for file in importlib.metadata.distribution("ctranslate2").files or []:
        if file.name.lower() == "libiomp5md.dll":
            digest = hashlib.sha256(file.locate().read_bytes()).hexdigest()
            if digest != INTEL_OPENMP_SHA256:
                raise SystemExit(f"libiomp5md.dll in ctranslate2 is not the one whose notices are known ({digest}).")
            components.append({
                "name": "Intel OpenMP Runtime Library", "version": "5.0.20250910 (intel-openmp 2025.3.0, libiomp5md.dll in ctranslate2)",
                "license": "Intel End User License Agreement for Developer Tools",
                "texts": _texts("intel-redistribution-terms.txt", "intel-openmp-LICENSE.txt", "intel-openmp-third-party-programs.txt"),
            })
        elif file.name.lower() == "ctranslate2.dll":
            digest = hashlib.sha256(file.locate().read_bytes()).hexdigest()
            if digest != CTRANSLATE2_DLL_SHA256:
                raise SystemExit(f"ctranslate2.dll is not the one whose notices are known ({digest}).")
            components.append({
                "name": "Intel oneMKL", "version": "2025.3.0 (linked into ctranslate2.dll)",
                "license": "Intel Simplified Software License", "texts": _texts("intel-redistribution-terms.txt", "intel-mkl-LICENSE.txt"),
            })
    return components


def downloaded_models() -> list[dict]:
    """Not in the bundle: downloaded from Hugging Face the first time each is used."""
    return [{"name": "Whisper speech models (Systran/faster-whisper-tiny, -base, -small, -medium)",
             "version": "OpenAI Whisper weights converted to CTranslate2 by SYSTRAN", "license": "MIT",
             "texts": _texts("whisper-LICENSE.txt")}]


def section(title: str, components: list[dict]) -> str:
    lines = [f"{'=' * 78}\n{title}\n{'=' * 78}\n"]
    for component in components:
        lines.append(f"\n{'-' * 78}\n{component['name']} {component['version']} — {component['license'] or 'see below'}\n{'-' * 78}\n")
        if not component["texts"]:
            lines.append(f"\nCopyright the authors: {component.get('authors') or component['name']}.\n"
                         "The package includes no license file; its license is reproduced under\n"
                         "\"Standard license texts\" at the end of this file.\n")
        seen_texts = set()
        for name, text in component["texts"]:
            if text not in seen_texts:
                seen_texts.add(text)
                lines.append(f"\n[{name}]\n{text.strip()}\n")
    return "".join(lines)


# For packages that state a license without shipping its text.
MIT = """Permission is hereby granted, free of charge, to any person obtaining a copy of this software and
associated documentation files (the "Software"), to deal in the Software without restriction,
including without limitation the rights to use, copy, modify, merge, publish, distribute,
sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or
substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT
NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES
OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE."""
BSD_3 = """Redistribution and use in source and binary forms, with or without modification, are permitted
provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this list of conditions
   and the following disclaimer.
2. Redistributions in binary form must reproduce the above copyright notice, this list of
   conditions and the following disclaimer in the documentation and/or other materials provided
   with the distribution.
3. Neither the name of the copyright holder nor the names of its contributors may be used to
   endorse or promote products derived from this software without specific prior written
   permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR
IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND
FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR
CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE
USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE."""
ZLIB = """This software is provided 'as-is', without any express or implied warranty. In no event will the
authors be held liable for any damages arising from the use of this software.

Permission is granted to anyone to use this software for any purpose, including commercial
applications, and to alter it and redistribute it freely, subject to the following restrictions:

1. The origin of this software must not be misrepresented; you must not claim that you wrote the
   original software. If you use this software in a product, an acknowledgment in the product
   documentation would be appreciated but is not required.
2. Altered source versions must be plainly marked as such, and must not be misrepresented as being
   the original software.
3. This notice may not be removed or altered from any source distribution."""


def standard_texts(components: list[dict]) -> str:
    """MIT, BSD and Zlib in full; Apache 2.0 and MPL 2.0 as shipped by another package."""
    found = {"Apache-2.0": "Apache License", "MPL-2.0": "Mozilla Public License Version 2.0"}
    texts = {"MIT": MIT, "BSD-3-Clause": BSD_3, "Zlib": ZLIB}
    for component in components:
        for _, text in component["texts"]:
            for name, start in found.items():
                if name not in texts and text.lstrip().startswith(start):
                    texts[name] = text.strip()
    return f"{'=' * 78}\nStandard license texts\n{'=' * 78}\n" + "".join(
        f"\n{'-' * 78}\n{name}\n{'-' * 78}\n\n{text}\n" for name, text in texts.items()
    )


def main() -> int:
    ffmpeg_notice = FFMPEG / "NOTICE.txt"
    if not ffmpeg_notice.is_file():
        raise SystemExit("Manca l'avviso di FFmpeg: esegui prima backend/build_ffmpeg.py.")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for old in OUTPUT.iterdir():
        old.unlink()
    (OUTPUT / "FFMPEG.txt").write_text(ffmpeg_notice.read_text(encoding="utf-8"), encoding="utf-8")
    extra = bundled_without_notice()
    python, rust, npm = [python_runtime(), *python_packages(), *extra], rust_crates(), npm_packages()
    notices = "\n".join([
        "Klipp includes the following third-party software. FFmpeg, under the LGPL, is described in FFMPEG.txt.\n",
        section("Python runtime and packages (video engine)", python),
        section("Rust crates (desktop application)", rust),
        section("JavaScript packages (interface)", npm + vendored_code()),
        section("Speech models (downloaded at first use)", downloaded_models()),
        standard_texts(python + rust + npm),
    ])
    (OUTPUT / "THIRD-PARTY-NOTICES.txt").write_text(notices, encoding="utf-8")
    print(f"Avvisi pronti: {OUTPUT} (con {', '.join(component['name'] for component in extra)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
