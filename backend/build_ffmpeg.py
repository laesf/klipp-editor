"""Build the LGPL FFmpeg that Klipp ships, and PyAV against it.

The FFmpeg wheels on PyPI (PyAV's libraries, imageio-ffmpeg's executable)
link GPL encoders, so the sidecar uses this build instead:

- macOS: FFmpeg compiled from the release tarball, without --enable-gpl or
  any external codec library, so it stays LGPL 2.1. VideoToolbox encodes.
- Windows: BtbN's LGPL shared build of the same release (LGPL 3, with
  NVENC, AMF, QSV and Media Foundation encoders).

PyAV is then compiled against that FFmpeg and installed into the running
interpreter, replacing the PyPI wheel. It needs Cython and setuptools
(and delvewheel on Windows) in that interpreter. Run before build_sidecar.py:

    .venv/bin/python backend/build_ffmpeg.py
"""

import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile


ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "backend" / "build"
PREFIX = BUILD / "ffmpeg"

FFMPEG_SOURCE = (
    "https://ffmpeg.org/releases/ffmpeg-8.1.3.tar.xz",
    "7138d28c96d9d3e3af4ee3d8cad72741f8ffb40da90c1112235dea3ecd3178a3",
)
# BtbN keeps dated releases for months, not forever: when this one is gone,
# pin a newer n8.1 build and its digest.
FFMPEG_WINDOWS = (
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-11-17-12-40/"
    "ffmpeg-n8.1.3-35-gf1acb0a266-win64-lgpl-shared-8.1.zip",
    "52e288515dfa02709336f541ff17edf1f59be38b3e714bd1861fcfd06c09c6e5",
)
# The source of that build, for the LGPL: FFmpeg at the commit BtbN built,
# and BtbN's scripts at the release, which pin every library linked in.
FFMPEG_WINDOWS_SOURCE = (
    "https://github.com/FFmpeg/FFmpeg/archive/f1acb0a2666c78d92688f4c3d2803a132f5590f6.tar.gz",
    "3d9e59cb878618b9a334d2ce752fa6d9c6896bff39947bc3c3d299e63088f68d",
)
FFMPEG_WINDOWS_SCRIPTS = (
    "https://github.com/BtbN/FFmpeg-Builds/archive/c9fe5114060e507409f7ee07edfd82efaf25d767.tar.gz",
    "fb708487f587ffbf6c80c8d34fe0f96f7da8a1f88b8b6b5d1b27d91715fa2595",
)
SOURCES = BUILD / "ffmpeg-sources"
PYAV_SOURCE = (
    "https://files.pythonhosted.org/packages/8d/f4/f22114d30d3435e38c6af2b4870f37b864403dca6ae7af747a289ce0a18e/"
    "av-18.1.0.tar.gz",
    "47bfc286e1bc9de7ab4681fc2b575cd2460a66919d31ffe1bd5aa54fae531a28",
)
MACOS_CONFIGURE = [
    "--enable-shared",
    "--disable-static",
    "--disable-doc",
    "--disable-debug",
    # Only what is listed here gets in: no library found on the build machine
    # can change the license.
    "--disable-autodetect",
    "--disable-network",
    "--disable-ffplay",
    "--disable-ffprobe",
    "--enable-videotoolbox",
    "--enable-audiotoolbox",
    "--enable-zlib",
    "--enable-bzlib",
    "--install-name-dir=@rpath",
    "--extra-cflags=-mmacosx-version-min=11.0",
    # Lets PyInstaller rewrite the library paths when it bundles them.
    "--extra-ldflags=-Wl,-headerpad_max_install_names -mmacosx-version-min=11.0",
    "--extra-ldexeflags=-Wl,-rpath,@executable_path/../lib",
]


def download(url: str, digest: str) -> Path:
    path = BUILD / "downloads" / url.rsplit("/", 1)[1]
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        path.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url) as response, open(path, "wb") as output:
            shutil.copyfileobj(response, output)
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != digest:
        raise SystemExit(f"{path.name}: SHA-256 {actual}, attesa {digest}")
    return path


def unpack(archive: Path, into: Path) -> Path:
    shutil.rmtree(into, ignore_errors=True)
    into.mkdir(parents=True)
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(into)
    else:
        with tarfile.open(archive) as bundle:
            bundle.extractall(into, filter="data")
    (top,) = into.iterdir()
    return top


def build_ffmpeg_macos() -> None:
    source = unpack(download(*FFMPEG_SOURCE), BUILD / "ffmpeg-source")
    shutil.rmtree(PREFIX, ignore_errors=True)
    env = {**os.environ, "MACOSX_DEPLOYMENT_TARGET": "11.0"}
    subprocess.run(["./configure", f"--prefix={PREFIX}", *MACOS_CONFIGURE], cwd=source, env=env, check=True)
    subprocess.run(["make", f"-j{os.cpu_count()}"], cwd=source, env=env, check=True)
    subprocess.run(["make", "install"], cwd=source, env=env, check=True)


def install_ffmpeg_windows() -> None:
    shutil.rmtree(PREFIX, ignore_errors=True)
    shutil.move(unpack(download(*FFMPEG_WINDOWS), BUILD / "ffmpeg-windows"), PREFIX)


def build_pyav() -> None:
    source = unpack(download(*PYAV_SOURCE), BUILD / "pyav-source")
    env = dict(os.environ)
    if sys.platform == "darwin":
        env["MACOSX_DEPLOYMENT_TARGET"] = "11.0"
        env["LDFLAGS"] = f"-Wl,-headerpad_max_install_names -Wl,-rpath,{PREFIX / 'lib'}"
    dist = BUILD / "pyav-wheel"
    shutil.rmtree(dist, ignore_errors=True)
    subprocess.run(
        [sys.executable, "setup.py", "-q", "bdist_wheel", f"--ffmpeg-dir={PREFIX}", "--dist-dir", str(dist)],
        cwd=source,
        env=env,
        check=True,
    )
    (wheel,) = dist.glob("av-*.whl")
    if sys.platform == "win32":
        # Windows does not search PATH for the DLLs of an extension module:
        # delvewheel copies them into the wheel and adds their folder.
        repaired = dist / "repaired"
        subprocess.run(
            [sys.executable, "-m", "delvewheel", "repair", "--add-path", str(PREFIX / "bin"), "-w", str(repaired), str(wheel)],
            check=True,
        )
        (wheel,) = repaired.glob("av-*.whl")
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--no-deps", "--force-reinstall", str(wheel)], check=True
    )


def license_texts(archive: Path, names: list[str]) -> str:
    with tarfile.open(archive) as bundle:
        members = {Path(member.name).name: member for member in bundle.getmembers() if member.isfile()}
        return "\n\n".join(bundle.extractfile(members[name]).read().decode() for name in names)


def write_notice_and_sources(configuration: str) -> None:
    """Write the FFmpeg notice shipped with the app and the source archive of each release."""
    shutil.rmtree(SOURCES, ignore_errors=True)
    SOURCES.mkdir(parents=True)
    pyav = download(*PYAV_SOURCE)
    if sys.platform == "darwin":
        source = download(*FFMPEG_SOURCE)
        archives = [source, pyav]
        version, license_name = "8.1.3", "GNU Lesser General Public License, version 2.1 or later"
        texts = license_texts(source, ["COPYING.LGPLv2.1"])
        origin = f"{FFMPEG_SOURCE[0]} (SHA-256 {FFMPEG_SOURCE[1]}), compiled by build_ffmpeg.py without changes."
    else:
        source = download(*FFMPEG_WINDOWS_SOURCE)
        archives = [source, download(*FFMPEG_WINDOWS_SCRIPTS), download(*FFMPEG_WINDOWS), pyav]
        version = "8.1.3 (commit f1acb0a266)"
        license_name = "GNU Lesser General Public License, version 3 or later"
        # The LGPL 3 is a set of additional permissions on top of the GPL 3.
        texts = license_texts(source, ["COPYING.LGPLv3", "COPYING.GPLv3"])
        origin = (f"the LGPL shared build by BtbN/FFmpeg-Builds, {FFMPEG_WINDOWS[0]}, from FFmpeg commit "
                  f"f1acb0a266 and the build scripts at BtbN commit c9fe511, which also pin each library linked into it.")
    for archive in archives:
        shutil.copy2(archive, SOURCES / archive.name)
    shutil.copy2(__file__, SOURCES / Path(__file__).name)
    (SOURCES / "BUILD-INFO.txt").write_text(
        f"FFmpeg {version} for {sys.platform} {platform.machine()}\nOrigin: {origin}\n"
        f"PyAV 18.1.0 compiled against it by build_ffmpeg.py.\n\n{configuration}",
        encoding="utf-8",
    )
    (PREFIX / "NOTICE.txt").write_text(
        f"FFmpeg {version}\nLicense: {license_name}\n\n"
        "Klipp uses FFmpeg's libraries (libavcodec, libavformat, libavfilter, libavdevice, libavutil,\n"
        "libswscale, libswresample) and the ffmpeg program, unmodified, as separate shared libraries\n"
        "inside the app's engine folder (server-backend/_internal). They can be replaced by compatible\n"
        "builds of the same version.\n\n"
        f"Built from {origin}\n\n"
        "The complete corresponding source code and build scripts are published with every Klipp release\n"
        "as ffmpeg-sources. FFmpeg itself is available at https://ffmpeg.org.\n\n"
        f"Build configuration:\n{configuration.strip()}\n\n{'=' * 78}\n\n{texts}",
        encoding="utf-8",
    )


def main() -> int:
    if sys.platform == "darwin":
        build_ffmpeg_macos()
    elif sys.platform == "win32":
        install_ffmpeg_windows()
    else:
        raise SystemExit("Klipp si distribuisce solo per macOS e Windows.")
    build_pyav()
    executable = PREFIX / "bin" / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")
    configuration = subprocess.run(
        [executable, "-hide_banner", "-buildconf"], capture_output=True, text=True, check=True
    ).stdout
    if "--enable-gpl" in configuration or "--enable-nonfree" in configuration:
        raise SystemExit("La build di FFmpeg non è LGPL.")
    write_notice_and_sources(configuration)
    print(f"FFmpeg LGPL pronto: {executable}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
