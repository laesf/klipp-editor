"""Build the LGPL FFmpeg that Klipp ships, and PyAV against it.

The FFmpeg wheels on PyPI (PyAV's libraries, imageio-ffmpeg's executable)
link GPL encoders, so the sidecar uses this build instead:

- macOS: FFmpeg compiled from the release tarball, without --enable-gpl or
  any external codec library, so it stays LGPL 2.1. VideoToolbox encodes.
- Windows: the same tarball compiled with MSVC, also LGPL 2.1 and without
  codec libraries. Media Foundation encodes, and NVENC, AMF and QSV use the
  GPU through NVIDIA's and AMD's headers and Intel's libvpl (MIT, linked
  statically). It needs Visual Studio with the C++ tools (found with vswhere),
  CMake, and MSYS2 with make, nasm, pkgconf and diffutils.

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
# Header-only SDKs and Intel's dispatcher for the Windows GPU encoders.
NV_CODEC_HEADERS = (
    "https://github.com/FFmpeg/nv-codec-headers/releases/download/n12.2.72.0/nv-codec-headers-12.2.72.0.tar.gz",
    "c295a2ba8a06434d4bdc5c2208f8a825285210d71d91d572329b2c51fd0d4d03",
)
AMF_HEADERS = (
    "https://github.com/GPUOpen-LibrariesAndSDKs/AMF/releases/download/v1.4.36/AMF-headers-v1.4.36.tar.gz",
    "ec07ee21b820a73f5bae224e92fd3c492f52732d4885f0637f48189afdd87564",
)
LIBVPL_SOURCE = (
    "https://github.com/intel/libvpl/archive/refs/tags/v2.15.0.tar.gz",
    "7218c3b8206b123204c3827ce0cf7c008d5c693c1f58ab461958d05fe6f847b3",
)
# Inflates PNG frames and compressed MP4 headers; macOS links the system's.
ZLIB_SOURCE = (
    "https://github.com/madler/zlib/releases/download/v1.3.1/zlib-1.3.1.tar.gz",
    "9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23",
)
DEPS = BUILD / "ffmpeg-deps"
MSYS_BASH = Path(os.environ.get("MSYS2_ROOT", r"C:\msys64")) / "usr" / "bin" / "bash.exe"
SOURCES = BUILD / "ffmpeg-sources"
PYAV_SOURCE = (
    "https://files.pythonhosted.org/packages/8d/f4/f22114d30d3435e38c6af2b4870f37b864403dca6ae7af747a289ce0a18e/"
    "av-18.1.0.tar.gz",
    "47bfc286e1bc9de7ab4681fc2b575cd2460a66919d31ffe1bd5aa54fae531a28",
)
COMMON_CONFIGURE = [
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
]
MACOS_CONFIGURE = [
    *COMMON_CONFIGURE,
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
WINDOWS_CONFIGURE = [
    *COMMON_CONFIGURE,
    "--toolchain=msvc",
    # Run from MSYS2, whose host name configure rejects as a target.
    "--target-os=win64",
    "--arch=x86_64",
    "--enable-mediafoundation",
    "--enable-d3d11va",
    "--enable-dxva2",
    "--enable-ffnvcodec",
    "--enable-nvenc",
    "--enable-amf",
    # Screen capture sources Klipp does not use: AMD's includes a C++-only AMF
    # header from C, and the WinRT one is C++ built on the static runtime.
    "--disable-filter=amf_capture,gfxcapture",
    "--enable-libvpl",
    "--enable-zlib",
    # libvpl is static, and its vpl.pc names the Windows libraries it needs
    # only for MinGW. configure hands these to link.exe untranslated.
    "--extra-libs=advapi32.lib ole32.lib",
    # The DLL C runtime, like libvpl, PyAV and Python itself.
    f"--extra-cflags=-MD -I{(DEPS / 'include').as_posix()}",
    f"--extra-ldflags=-LIBPATH:{(DEPS / 'lib').as_posix()}",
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


def msvc_environment() -> dict[str, str]:
    """The environment of vcvars64.bat, loaded here so that it stays out of the
    rest of a CI job (with it, cargo in Git Bash picks Git's link.exe)."""
    if shutil.which("cl"):
        return dict(os.environ)
    vswhere = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    install = subprocess.run(
        [str(vswhere), "-latest", "-products", "*", "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
         "-property", "installationPath"], capture_output=True, text=True, check=True,
    ).stdout.strip()
    if not install:
        raise SystemExit("Serve Visual Studio con gli strumenti C++ (MSVC).")
    vcvars = Path(install) / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
    variables = subprocess.run(f'cmd /s /c ""{vcvars}" >nul && set"', capture_output=True, text=True, check=True).stdout
    # cmd prints "Path"; os.environ on Windows uses upper-case names.
    return {name.upper(): value for name, value in (line.split("=", 1) for line in variables.splitlines() if "=" in line)}


def msys(command: str, cwd: Path) -> None:
    """Run a shell command in MSYS2 with the MSVC tools first on PATH (MSYS2's link.exe is another program)."""
    if not MSYS_BASH.is_file():
        raise SystemExit("Serve MSYS2 in C:\\msys64 (o in MSYS2_ROOT).")
    env = {**msvc_environment(), "MSYS2_PATH_TYPE": "inherit", "CHERE_INVOKING": "1"}
    cl = shutil.which("cl", path=env["PATH"])
    if cl is None:
        raise SystemExit("vcvars64.bat non ha messo cl.exe nel PATH.")
    msvc = Path(cl).parent.as_posix()
    pkgconfig = (DEPS / "lib" / "pkgconfig").as_posix()
    subprocess.run(
        [str(MSYS_BASH), "-lc", f'export PATH="$(cygpath -u "{msvc}"):$PATH" PKG_CONFIG_PATH="$(cygpath -u "{pkgconfig}")"; {command}'],
        cwd=cwd, env=env, check=True,
    )


def build_windows_deps() -> None:
    shutil.rmtree(DEPS, ignore_errors=True)
    (DEPS / "include").mkdir(parents=True)
    (DEPS / "lib" / "pkgconfig").mkdir(parents=True)
    nvidia = unpack(download(*NV_CODEC_HEADERS), BUILD / "nv-codec-headers")
    shutil.copytree(nvidia / "include" / "ffnvcodec", DEPS / "include" / "ffnvcodec")
    (DEPS / "lib" / "pkgconfig" / "ffnvcodec.pc").write_text(
        (nvidia / "ffnvcodec.pc.in").read_text(encoding="utf-8").replace("@@PREFIX@@", DEPS.as_posix()), encoding="utf-8"
    )
    amd = unpack(download(*AMF_HEADERS), BUILD / "amf-headers")
    shutil.copytree(amd / "AMF", DEPS / "include" / "AMF")
    vpl = unpack(download(*LIBVPL_SOURCE), BUILD / "libvpl-source")
    build = BUILD / "libvpl-build"
    shutil.rmtree(build, ignore_errors=True)
    subprocess.run(["cmake", "-S", str(vpl), "-B", str(build), "-DBUILD_SHARED_LIBS=OFF", "-DBUILD_TESTS=OFF",
                    "-DBUILD_EXAMPLES=OFF", "-DBUILD_TOOLS=OFF"], check=True)
    subprocess.run(["cmake", "--build", str(build), "--config", "Release", "--parallel"], check=True)
    subprocess.run(["cmake", "--install", str(build), "--config", "Release", "--prefix", str(DEPS)], check=True)
    zlib = unpack(download(*ZLIB_SOURCE), BUILD / "zlib-source")
    build = BUILD / "zlib-build"
    shutil.rmtree(build, ignore_errors=True)
    subprocess.run(["cmake", "-S", str(zlib), "-B", str(build)], check=True)
    subprocess.run(["cmake", "--build", str(build), "--config", "Release", "--target", "zlibstatic", "--parallel"], check=True)
    shutil.copy2(zlib / "zlib.h", DEPS / "include")
    # FFmpeg's config.h defines HAVE_UNISTD_H as 0, which zconf.h only tests
    # with #ifdef: it would include unistd.h, which MSVC does not have.
    zconf = (build / "zconf.h").read_text(encoding="utf-8")
    if zconf.count("#ifdef HAVE_UNISTD_H") != 1:
        raise SystemExit("zconf.h non ha più il controllo di HAVE_UNISTD_H atteso.")
    (DEPS / "include" / "zconf.h").write_text(zconf.replace("#ifdef HAVE_UNISTD_H", "#if HAVE_UNISTD_H"), encoding="utf-8")
    # configure links -lz, which its MSVC toolchain turns into zlib.lib.
    shutil.copy2(build / "Release" / "zlibstatic.lib", DEPS / "lib" / "zlib.lib")


def build_ffmpeg_windows() -> None:
    # The build takes about 25 minutes on a CI runner: reuse one made by this
    # same script (CI caches the folder under the script's digest).
    stamp, script = PREFIX / "BUILT-BY.txt", hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    if stamp.is_file() and stamp.read_text(encoding="utf-8") == script:
        print(f"FFmpeg già compilato da questo build_ffmpeg.py: {PREFIX}")
        return
    build_windows_deps()
    source = unpack(download(*FFMPEG_SOURCE), BUILD / "ffmpeg-source")
    shutil.rmtree(PREFIX, ignore_errors=True)
    configure = " ".join(f"'{option}'" for option in WINDOWS_CONFIGURE)
    msys(f'./configure --prefix="$(cygpath -u \'{PREFIX}\')" {configure} || {{ tail -n 60 ffbuild/config.log; exit 1; }}; make -j{os.cpu_count()} && make install', source)
    # MSVC builds install the import libraries next to the DLLs; PyAV looks in lib.
    for library in (PREFIX / "bin").glob("*.lib"):
        shutil.move(library, PREFIX / "lib" / library.name)
    stamp.write_text(script, encoding="utf-8")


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


def member_text(archive: Path, suffix: str) -> str:
    with tarfile.open(archive) as bundle:
        (member,) = [member for member in bundle.getmembers() if member.isfile() and member.name.endswith(suffix)]
        return bundle.extractfile(member).read().decode("utf-8")


def leading_comment(source: str) -> str:
    """The license comment at the top of a C header, either style."""
    if source.lstrip().startswith("/*"):
        return source[: source.index("*/") + 2].strip()
    lines = []
    for line in source.splitlines():
        if not line.startswith("//"):
            break
        lines.append(line)
    return "\n".join(lines)


def write_notice_and_sources(configuration: str) -> None:
    """Write the FFmpeg notice shipped with the app and the source archive of each release."""
    shutil.rmtree(SOURCES, ignore_errors=True)
    SOURCES.mkdir(parents=True)
    source, pyav = download(*FFMPEG_SOURCE), download(*PYAV_SOURCE)
    archives = [source, pyav]
    texts = member_text(source, "/COPYING.LGPLv2.1")
    included = ""
    if sys.platform == "win32":
        nvidia, amd, vpl = download(*NV_CODEC_HEADERS), download(*AMF_HEADERS), download(*LIBVPL_SOURCE)
        zlib = download(*ZLIB_SOURCE)
        archives += [nvidia, amd, vpl, zlib]
        included = (
            "\nLinked in for the GPU encoders: code from NVIDIA's nv-codec-headers 12.2.72.0 and AMD's AMF headers\n"
            "1.4.36 (NVENC, AMF), and Intel's libvpl 2.15.0 dispatcher (QSV), linked statically; zlib 1.3.1,\n"
            "linked statically for compressed video and headers. Their notices:\n"
        )
        texts += "".join(f"\n\n{'=' * 78}\n{name}\n{'=' * 78}\n\n{text.strip()}" for name, text in [
            ("nv-codec-headers 12.2.72.0 (MIT)", leading_comment(member_text(nvidia, "/include/ffnvcodec/nvEncodeAPI.h"))),
            ("AMF headers 1.4.36 (MIT)", leading_comment(member_text(amd, "/AMF/core/Version.h"))),
            ("libvpl 2.15.0 (MIT)", member_text(vpl, "-2.15.0/LICENSE")),
            ("libvpl 2.15.0 third-party programs", member_text(vpl, "-2.15.0/third-party-programs.txt")),
            ("zlib 1.3.1 (zlib License)", member_text(zlib, "zlib-1.3.1/LICENSE")),
        ])
    origin = f"{FFMPEG_SOURCE[0]} (SHA-256 {FFMPEG_SOURCE[1]}), compiled by build_ffmpeg.py without changes."
    for archive in archives:
        shutil.copy2(archive, SOURCES / archive.name)
    shutil.copy2(__file__, SOURCES / Path(__file__).name)
    (SOURCES / "BUILD-INFO.txt").write_text(
        f"FFmpeg 8.1.3 for {sys.platform} {platform.machine()}\nOrigin: {origin}\n{included}"
        f"PyAV 18.1.0 compiled against it by build_ffmpeg.py.\n\n{configuration}",
        encoding="utf-8",
    )
    (PREFIX / "NOTICE.txt").write_text(
        "FFmpeg 8.1.3\nLicense: GNU Lesser General Public License, version 2.1 or later\n\n"
        "Klipp uses FFmpeg's libraries (libavcodec, libavformat, libavfilter, libavdevice, libavutil,\n"
        "libswscale, libswresample) and the ffmpeg program, unmodified, as separate shared libraries\n"
        "inside the app's engine folder (server-backend/_internal). They can be replaced by compatible\n"
        "builds of the same version.\n\n"
        f"Built from {origin}\n{included}\n"
        "The complete corresponding source code and build scripts are published with every Klipp release\n"
        "as ffmpeg-sources. FFmpeg itself is available at https://ffmpeg.org.\n\n"
        f"Build configuration:\n{configuration.strip()}\n\n{'=' * 78}\n\n{texts}",
        encoding="utf-8",
    )


def main() -> int:
    if sys.platform == "darwin":
        build_ffmpeg_macos()
    elif sys.platform == "win32":
        build_ffmpeg_windows()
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
