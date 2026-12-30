import json
import math
import re
from collections import Counter
from pathlib import Path, PureWindowsPath


# Older charts omit midiNotes. Keep closed and open hi-hat IDs in import order.
DEFAULT_NOTES = {
    "BP_Kick_C": (36,),
    "BP_Snare_C": (38,),
    "BP_HiHat_C": (42, 46),
    "BP_Tom1_C": (48,),
    "BP_Tom2_C": (47,),
    "BP_FloorTom_C": (43,),
    "BP_Crash13_C": (55,),
    "BP_Crash15_C": (49,),
    "BP_Crash17_C": (57,),
    "BP_Ride17_C": (53,),
    "BP_Ride20_C": (53,),
    "BP_China15_C": (52,),
}


def instrument_notes(piece, *, preset=False):
    drum_class = piece["class"]
    notes = piece.get("midiNotes", [])
    if not isinstance(notes, list):
        raise ValueError(f"Invalid MIDI IDs for {drum_class}.")
    # Some drum layouts repeat the open hi-hat note in both slots.
    if not notes or (preset and len(notes) == 2 and notes[0] == notes[1]):
        if "closedMidiNote" in piece and "openMidiNote" in piece:
            notes = [piece["closedMidiNote"], piece["openMidiNote"]]
    if any(type(note) is not int or not 0 <= note <= 127 for note in notes):
        raise ValueError(f"MIDI IDs for {drum_class} must be integers from 0 to 127.")
    return notes or list(DEFAULT_NOTES.get(drum_class, (0,)))


def asset_path(folder, filename):
    """Resolve chart assets next to the chart, using the same basenames as export."""
    return str(folder / PureWindowsPath(filename).name) if filename else ""


def _read_rlrr(path):
    text = Path(path).read_text(encoding="utf-8-sig")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Some charts accepted by Paradiddle have trailing commas. Skip quoted strings.
        cleaned = re.sub(r'"(?:[^"\\]|\\.)*"|,(?=\s*[\]}])',
                         lambda m: "" if m[0] == "," else m[0], text)
        return json.loads(cleaned)


def load_chart(path):
    path = Path(path)
    if path.suffix.lower() != ".rlrr":
        raise ValueError("Choose a .rlrr chart.")
    chart = _read_rlrr(path)
    if not isinstance(chart, dict) or not isinstance(chart.get("recordingMetadata"), dict):
        raise ValueError("Choose a Paradiddle song chart.")
    metadata = chart["recordingMetadata"]
    audio = chart.setdefault("audioFileData", {})
    highway = chart.setdefault("highwaySettings", {})
    if not isinstance(audio, dict) or not isinstance(highway, dict):
        raise ValueError("Invalid audio or highway settings.")
    if chart.get("bpmEvents") is None:
        chart["bpmEvents"] = []
    for key in ("events", "bpmEvents"):
        entries = chart.get(key)
        if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
            raise ValueError(f"Invalid or missing {key} in the chart.")
        # Some charts store event times as quoted seconds.
        for entry in entries:
            time = entry.get("time")
            if isinstance(time, str):
                try:
                    seconds = float(time)
                except ValueError:
                    raise ValueError(f"Invalid event time in {key}.") from None
                if not _is_number(seconds) or seconds < 0:
                    raise ValueError(f"Invalid event time in {key}.")
                entry["time"] = seconds
    for key in ("title", "artist", "creator", "description", "albumName", "coverImagePath"):
        if not isinstance(metadata.get(key, ""), str):
            raise ValueError(f"Invalid {key} in recording metadata.")
    for obj, key in ((metadata, "genres"), (audio, "songTracks"), (audio, "drumTracks"),
                     (audio, "spectrogramTracks")):
        items = obj.get(key, [])
        if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
            raise ValueError(f"Invalid {key} in the chart.")
    if not isinstance(audio.get("songPreview", ""), str):
        raise ValueError("Invalid song preview.")
    if not _is_number(metadata.get("length", 0)) or not _is_number(metadata.get("complexity", 0)):
        raise ValueError("Invalid song length or complexity.")
    for key in ("ghostNoteThreshold", "accentNoteThreshold"):
        if key in highway and (not _is_number(highway[key]) or not 0 <= highway[key] <= 127):
            raise ValueError(f"Invalid {key} in the chart.")
    _prepare_instruments(chart, preserve_ids=True)
    return chart


def _is_number(value):
    return type(value) in (float, int) and math.isfinite(value)


def load_instruments(path):
    return _prepare_instruments(_read_rlrr(path), preserve_ids=False)


def _prepare_instruments(data, *, preserve_ids):
    instruments = data.get("instruments") if isinstance(data, dict) else None
    if not isinstance(instruments, list) or (not instruments and not preserve_ids):
        raise ValueError("The file doesn't contain a drumkit.")

    counts = Counter()
    for index, piece in enumerate(instruments, start=1):
        if not isinstance(piece, dict):
            raise ValueError(f"Instrument {index} is invalid.")
        drum_class = piece.get("class")
        if not isinstance(drum_class, str) or not drum_class.strip():
            raise ValueError(f"Instrument {index} has no class.")
        if preserve_ids:
            # Events refer to these names, even when the kit is in a different order.
            name = piece.get("name")
            if not isinstance(name, str) or not name:
                raise ValueError(f"Instrument {index} has no name.")
            try:
                int(name.rsplit("_", 1)[-1])
            except ValueError:
                raise ValueError(f"Instrument {index} has no numeric ID.") from None
        else:
            piece["name"] = f"{drum_class}_{counts[drum_class]}"
            counts[drum_class] += 1

        if not isinstance(piece.setdefault("overrideData", "None"), str):
            raise ValueError(f"Invalid overrideData for {drum_class}.")
        for key, default in (("location", 0), ("scale", 1)):
            values = piece.setdefault(key, [default] * 3)
            if not isinstance(values, list) or len(values) != 3 or not all(map(_is_number, values)):
                raise ValueError(f"Invalid {key} for {drum_class}.")
        if not _is_number(piece.setdefault("pitchMultiplier", 1)):
            raise ValueError(f"Invalid pitch for {drum_class}.")
        volume = piece.setdefault("volumeMultiplier", 1)
        if not _is_number(volume) or not 0 <= volume <= 1:
            raise ValueError(f"Volume for {drum_class} must be between 0 and 1.")
        if drum_class == "BP_Kick_C" or "defaultKickVelocityScalar" in piece:
            velocity = piece.setdefault("defaultKickVelocityScalar", 1)
            if not _is_number(velocity) or not 0 <= velocity <= 1:
                raise ValueError(f"Invalid kick velocity for {drum_class}.")

        piece["midiNotes"] = instrument_notes(piece, preset=not preserve_ids)
    return instruments
