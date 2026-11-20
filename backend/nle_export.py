"""Generate a Final Cut Pro 7 XML (XMEML v5) sequence importable by Premiere Pro."""

from fractions import Fraction
from pathlib import Path
import xml.etree.ElementTree as ET

from timeline import Clip


def xmeml_rate(rate: Fraction, frame_count: int) -> tuple[int, bool] | None:
    """The timebase and NTSC flag of a frame rate, or None when XMEML cannot express it.

    XMEML counts whole frames per second, with NTSC rates written as the next
    whole number and ntsc TRUE. A rate that is only close to one of these, like
    29.97 for 30000/1001, is accepted while the difference adds up to less
    than a quarter of a frame over the source's frames.
    """
    if rate <= 0:
        return None
    whole = max(1, round(rate))
    candidates = [(Fraction(whole), (whole, False))]
    candidates += [(Fraction(timebase * 1000, 1001), (timebase, True)) for timebase in (24, 30, 48, 60, 120)]
    nominal, timebase_and_ntsc = min(candidates, key=lambda candidate: abs(candidate[0] - rate))
    if frame_count * abs(nominal - rate) / rate >= Fraction(1, 4):
        return None
    return timebase_and_ntsc


def _append(parent: ET.Element, name: str, value: object) -> ET.Element:
    child = ET.SubElement(parent, name)
    child.text = str(value)
    return child


def _append_rate(parent: ET.Element, timebase: int, ntsc: bool) -> None:
    rate = ET.SubElement(parent, "rate")
    _append(rate, "timebase", timebase)
    _append(rate, "ntsc", "TRUE" if ntsc else "FALSE")


def export_premiere_xml(
    project_name: str,
    master_file: str,
    rate: Fraction,
    clips: list[Clip],
    output_path: str,
    *,
    width: int,
    height: int,
    frame_count: int,
    channels: int,
    sample_rate: int,
) -> None:
    """Write a relinkable XML timeline of the clips, referencing the whole source file."""
    if not clips:
        raise ValueError("La timeline Premiere deve contenere almeno un segmento.")
    timebase_and_ntsc = xmeml_rate(rate, frame_count)
    if timebase_and_ntsc is None:
        raise ValueError(f"Il frame rate di {float(rate):.3f} fps non è supportato per Premiere.")

    source = Path(master_file).expanduser().resolve()
    timebase, ntsc = timebase_and_ntsc
    has_audio = channels > 0
    sequence_duration = clips[-1].end
    source_duration = max(frame_count, max(clip.source_out for clip in clips))
    file_id = "klipp-source"
    file_element = ET.Element("file", {"id": file_id})
    _append(file_element, "name", source.name)
    _append(file_element, "pathurl", source.as_uri())
    _append_rate(file_element, timebase, ntsc)
    _append(file_element, "duration", source_duration)
    file_media = ET.SubElement(file_element, "media")
    file_video = ET.SubElement(file_media, "video")
    _append(file_video, "duration", source_duration)
    characteristics = ET.SubElement(file_video, "samplecharacteristics")
    _append(characteristics, "width", width)
    _append(characteristics, "height", height)
    _append_rate(characteristics, timebase, ntsc)
    if has_audio:
        file_audio = ET.SubElement(file_media, "audio")
        _append(file_audio, "duration", source_duration)
        _append(file_audio, "channelcount", channels)
        audio_characteristics = ET.SubElement(file_audio, "samplecharacteristics")
        _append(audio_characteristics, "depth", 16)
        _append(audio_characteristics, "samplerate", sample_rate)

    root = ET.Element("xmeml", {"version": "5"})
    sequence = ET.SubElement(root, "sequence", {"id": "klipp-sequence"})
    _append(sequence, "name", project_name)
    _append(sequence, "duration", sequence_duration)
    _append_rate(sequence, timebase, ntsc)
    timecode = ET.SubElement(sequence, "timecode")
    _append(timecode, "string", "00:00:00:00")
    _append(timecode, "frame", 0)
    _append(timecode, "displayformat", "NDF")

    media = ET.SubElement(sequence, "media")
    video = ET.SubElement(media, "video")
    video_format = ET.SubElement(video, "format")
    sequence_characteristics = ET.SubElement(video_format, "samplecharacteristics")
    _append(sequence_characteristics, "width", width)
    _append(sequence_characteristics, "height", height)
    _append(sequence_characteristics, "fielddominance", "none")
    _append_rate(sequence_characteristics, timebase, ntsc)

    def add_track(parent: ET.Element, media_type: str, track_index: int) -> None:
        track = ET.SubElement(parent, "track")
        _append(track, "enabled", "TRUE")
        _append(track, "locked", "FALSE")
        for index, clip in enumerate(clips, start=1):
            clip_id = f"{media_type}-{index}"
            item = ET.SubElement(track, "clipitem", {"id": clip_id})
            _append(item, "name", source.stem)
            _append(item, "duration", clip.end - clip.start)
            _append_rate(item, timebase, ntsc)
            _append(item, "start", clip.start)
            _append(item, "end", clip.end)
            _append(item, "in", clip.source_in)
            _append(item, "out", clip.source_out)
            _append(item, "enabled", "TRUE")
            _append(item, "anamorphic", "FALSE")
            if media_type == "video" and index == 1:
                item.append(file_element)
            else:
                ET.SubElement(item, "file", {"id": file_id})
            source_track = ET.SubElement(item, "sourcetrack")
            _append(source_track, "mediatype", media_type)
            _append(source_track, "trackindex", track_index)

            link = ET.SubElement(item, "link")
            _append(link, "linkclipref", f"video-{index}")
            _append(link, "mediatype", "video")
            _append(link, "trackindex", 1)
            _append(link, "clipindex", index)
            if has_audio:
                link = ET.SubElement(item, "link")
                _append(link, "linkclipref", f"audio-{index}")
                _append(link, "mediatype", "audio")
                _append(link, "trackindex", 1)
                _append(link, "clipindex", index)

    add_track(video, "video", 1)
    if has_audio:
        audio = ET.SubElement(media, "audio")
        add_track(audio, "audio", 1)

    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    with open(output_path, "wb") as output:
        output.write(b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n')
        tree.write(output, encoding="UTF-8", xml_declaration=False)
