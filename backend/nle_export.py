"""Esportazione timeline in formato XML per Premiere Pro."""

import os

def export_premiere_xml(project_name, master_file, fps, segments, output_path):
    """
    segments: lista di dict con:
        master_start, master_end, timeline_start, timeline_end.
    """
    timebase = int(fps)
    def to_frames(sec):
        return max(0, int(round(sec * fps)))

    lines = []
    lines.append('<?xml version="1.0" encoding="UTF-8"?>')
    lines.append('<xmeml version="5">')
    lines.append('  <sequence>')
    lines.append(f'    <name>{project_name}</name>')
    lines.append(f'    <rate>{timebase}</rate>')
    lines.append(f'    <timebase>{timebase}</timebase>')
    lines.append('    <media>')
    lines.append('      <video>')
    lines.append('        <track>')

    for i, seg in enumerate(segments, start=1):
        master_start = to_frames(seg["master_start"])
        master_end   = to_frames(seg["master_end"])
        tl_start     = to_frames(seg["timeline_start"])
        tl_end       = to_frames(seg["timeline_end"])

        lines.append(f'          <clipitem id="{i}">')
        lines.append(f'            <file id="master"/>')
        lines.append(f'            <start>{tl_start}</start>')
        lines.append(f'            <end>{tl_end}</end>')
        lines.append(f'            <in>{master_start}</in>')
        lines.append(f'            <out>{master_end}</out>')
        lines.append(f'          </clipitem>')

    lines.append('        </track>')
    lines.append('      </video>')
    lines.append('    </media>')
    lines.append('  </sequence>')
    lines.append('</xmeml>')

    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))