"""Check what Premiere Pro makes of Klipp's XML, frame by frame and sample by sample.

Not run automatically: it needs Premiere. Steps, from the repository root
with the backend environment:

1. Generate the test sources, each with the XML the exporter writes for a
   fixed list of cuts (``<source>.xml``). The XML holds absolute paths, so
   generate them on the machine that runs Premiere:

       .venv/bin/python benchmarks/premiere/roundtrip.py sources <folder>

2. In Premiere, for each XML: File > Import, then note any warning, whether it
   asks to relink media, and the sequence settings (frame rate, size, audio
   channels, start timecode) against the source.
3. Export the imported sequence with File > Export > Media: H.264 or ProRes,
   "Match Sequence Settings", same frame size, uncompressed or AAC audio at
   the source sample rate. Do not add effects or transitions.
4. Compare the exported file with the XML it came from:

       .venv/bin/python benchmarks/premiere/roundtrip.py verify <source> <xml> <exported file>

   The command prints the measurements as JSON and exits with 1 if any check
   fails. Record the Premiere version and operating system with the result.

   With every sequence exported into one folder, each file named like its
   XML (``rate-25.xml`` -> ``rate-25.mp4`` or ``.mov``), one command checks
   them all and lists the ones still missing:

       .venv/bin/python benchmarks/premiere/roundtrip.py report <folder> <exports> --output results.json

A pass needs every frame to match the XML, no repeated or unreadable frames,
and the sound within one sample of its picture. A pass shows that this
Premiere version reads this XML as Klipp means it, for these sources only.
"""

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1] / "backend"
sys.path[:0] = [str(BACKEND), str(BACKEND / "tests")]

import media_kit
from media import probe
from nle_export import export_premiere_xml
from timeline import montage

DURATION = 20.0
# Cut points as plan_cuts leaves them after snapping to silence, with one
# clip of a tenth of a second.
CUTS = [(0.505, 2.315), (3.105, 3.605), (4.015, 7.755), (8.205, 8.305), (9.005, 12.415), (13.055, 19.505)]
SOURCES = [{"name": f"rate-{rate.replace('/', '-')}.mp4", "rate": rate} for rate in media_kit.RATES] + [
    {"name": "stereo-25.mp4", "rate": "25", "channels": 2},
    {"name": "44100-25.mp4", "rate": "25", "sample_rate": 44100},
    {"name": "audio-delay-25.mp4", "rate": "25", "audio_delay": 0.1},
    {"name": "quicktime-2997.mov", "rate": "30000/1001"},
    # In and out points must stay counted from the start of the media.
    {"name": "timecode-2997.mov", "rate": "30000/1001", "timecode": "10:00:00;00"},
    {"name": "nome con spazi è à-25.mp4", "rate": "25"},
]
# Frame and sample accuracy is all or nothing, except at NTSC rates where a
# frame is not a whole number of samples.
MAX_LAG = 1


def write_sources(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for spec in SOURCES:
        options = {key: value for key, value in spec.items() if key != "name"}
        source = media_kit.make_source(folder / spec["name"], duration=DURATION, **options)
        info = probe(source)
        frame_count = int(info.duration * info.rate)
        clips = montage([{"start": start, "end": end} for start, end in CUTS], info.rate, frame_count)
        export_premiere_xml(
            source.stem, str(source), info.rate, clips, str(source.with_suffix(".xml")),
            width=info.width, height=info.height, frame_count=frame_count,
            channels=info.channels, sample_rate=info.sample_rate,
        )
        print(f"{source.name}: {info.rate} fps, {info.width}x{info.height}, {info.channels} ch", file=sys.stderr)


def failures(report: dict) -> list[str]:
    problems = list(report["structure_problems"])
    frames = report["frames"]
    if frames["mismatched"] or frames["unreadable"] or frames["decoded_frames"] != frames["expected_frames"]:
        problems.append(
            f"{frames['mismatched']} frames off the XML, {frames['unreadable']} unreadable, "
            f"{frames['decoded_frames']} decoded for {frames['expected_frames']}"
        )
    if report["repeated_frames"]:
        problems.append(f"{report['repeated_frames']} repeated frames")
    if report["boundary_offsets"] != [[0, 0]] * report["clips"]:
        problems.append(f"clip edges off the XML: {report['boundary_offsets']}")
    for name in ("audio_vs_xml", "audio_vs_picture"):
        lags = report[name]
        if lags["not_found"] or lags["range"] is None or max(map(abs, lags["range"])) > MAX_LAG:
            problems.append(f"{name}: range {lags['range']} samples, {lags['not_found']} not found")
    if report["channels"][0] != report["channels"][1] or report["sample_rates"][0] != report["sample_rates"][1]:
        problems.append(f"audio changed: channels {report['channels']}, sample rates {report['sample_rates']}")
    return problems


def report_folder(kit: Path, exports: Path, output: Path | None) -> bool:
    """Check each export against its XML and source; True when all are present and pass."""
    results = {}
    for xml in sorted(kit.glob("*.xml")):
        source = next(path for path in kit.iterdir() if path.stem == xml.stem and path.suffix in {".mp4", ".mov"})
        exported = [path for path in exports.iterdir() if path.stem == xml.stem and path.suffix.lower() in {".mp4", ".mov"}]
        if not exported:
            results[xml.stem] = None
            print(f"{'MISSING':<8}{xml.stem}")
            continue
        report = media_kit.check_export(xml, source, exported[0])
        report["failures"] = failures(report)
        results[xml.stem] = report
        status = "FAIL" if report["failures"] else "OK"
        print(f"{status:<8}{xml.stem}" + "".join(f"\n{'':<8}{problem}" for problem in report["failures"]))
    if output:
        output.write_text(json.dumps(results, indent=1), encoding="utf-8")
    return all(report is not None and not report["failures"] for report in results.values())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    sources = commands.add_parser("sources", help="write the test sources and their XML files")
    sources.add_argument("folder", type=Path)
    verify = commands.add_parser("verify", help="compare a file exported by Premiere with its XML")
    verify.add_argument("source", type=Path)
    verify.add_argument("xml", type=Path)
    verify.add_argument("exported", type=Path)
    report = commands.add_parser("report", help="check every export in a folder against the test sources")
    report.add_argument("folder", type=Path, help="the folder written by the sources command")
    report.add_argument("exports", type=Path, help="the files exported by Premiere, named like their XML")
    report.add_argument("--output", type=Path, help="write all measurements as JSON")
    args = parser.parse_args()

    if args.command == "sources":
        write_sources(args.folder)
        return
    if args.command == "report":
        sys.exit(0 if report_folder(args.folder, args.exports, args.output) else 1)
    report = media_kit.check_export(args.xml, args.source, args.exported)
    report["failures"] = failures(report)
    print(json.dumps(report, indent=1))
    sys.exit(1 if report["failures"] else 0)


if __name__ == "__main__":
    main()
