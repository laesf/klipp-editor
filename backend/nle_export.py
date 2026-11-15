"""Generate a Final Cut Pro 7 XML (XMEML v5) sequence importable by Premiere Pro."""

from pathlib import Path
import xml.etree.ElementTree as ET


def _rate(fps: float) -> tuple[int, bool]:
    fps = float(fps)
    for timebase in (24, 30, 48, 60, 120):
        if abs(fps - timebase * 1000 / 1001) < 0.02:
            return timebase, True
    return max(1, int(round(float(fps)))), False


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
    fps: float,
    segments: list[dict],
    output_path: str,
    *,
    width: int = 1920,
    height: int = 1080,
    duration: float | None = None,
    has_audio: bool = True,
) -> None:
    """Write a relinkable, frame-accurate XML timeline referencing the source file."""
    if not segments:
        raise ValueError("La timeline Premiere deve contenere almeno un segmento.")
    if not fps or fps <= 0:
        raise ValueError("Il frame rate deve essere maggiore di zero.")

    source = Path(master_file).expanduser().resolve()
    timebase, ntsc = _rate(fps)

    def to_frames(seconds: float) -> int:
        return max(0, int(round(float(seconds) * float(fps))))

    normalized = []
    for segment in segments:
        source_in = to_frames(segment["master_start"])
        source_out = to_frames(segment["master_end"])
        timeline_start = to_frames(segment["timeline_start"])
        timeline_end = to_frames(segment["timeline_end"])
        if source_out <= source_in or timeline_end <= timeline_start:
            raise ValueError("La timeline contiene un segmento di durata nulla.")
        normalized.append((source_in, source_out, timeline_start, timeline_end))

    sequence_duration = max(item[3] for item in normalized)
    source_duration = max(to_frames(duration or 0), max(item[1] for item in normalized))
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
        _append(file_audio, "channelcount", 2)
        audio_characteristics = ET.SubElement(file_audio, "samplecharacteristics")
        _append(audio_characteristics, "depth", 16)
        _append(audio_characteristics, "samplerate", 48000)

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
        for index, (source_in, source_out, timeline_start, timeline_end) in enumerate(normalized, start=1):
            clip_id = f"{media_type}-{index}"
            item = ET.SubElement(track, "clipitem", {"id": clip_id})
            _append(item, "name", source.stem)
            _append(item, "duration", timeline_end - timeline_start)
            _append_rate(item, timebase, ntsc)
            _append(item, "start", timeline_start)
            _append(item, "end", timeline_end)
            _append(item, "in", source_in)
            _append(item, "out", source_out)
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
