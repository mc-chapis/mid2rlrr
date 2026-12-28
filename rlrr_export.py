import json
import math
import re
import shutil
import subprocess
import tempfile
from copy import deepcopy
from pathlib import Path, PureWindowsPath

import mido


APP_TITLE = "mid2rlrr 0.1"
PREVIEW_NAME = "preview.ogg"
INSTRUMENT_FIELDS = (
    "name", "class", "overrideData", "location", "rotation", "scale",
    "volumeMultiplier", "pitchMultiplier", "defaultKickVelocityScalar", "midiNotes"
)


def song_folder_name(title):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title.strip()).rstrip(" .")
    return name or "Untitled"


def suggested_filename(title, difficulty):
    return f"{song_folder_name(title)}_{difficulty.capitalize()}.rlrr"


def parse_timestamp(text):
    text = text.strip()
    if not re.fullmatch(r"(?:[0-9]+:){0,2}(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)", text):
        raise ValueError("Enter a preview time in seconds, MM:SS or HH:MM:SS.")
    seconds = 0
    for index, field in enumerate(text.split(":")):
        value = float(field)
        if index and value >= 60:
            raise ValueError("Each time component after a colon must be less than 60.")
        seconds = seconds * 60 + value
    if not math.isfinite(seconds):
        raise ValueError("The preview time is too large.")
    return seconds


def _run(tool, *args):
    try:
        result = subprocess.run(
            [tool, "-v", "error", *args], capture_output=True, text=True,
            encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
    except FileNotFoundError as error:
        raise ValueError(f"Could not find {tool}. Install FFmpeg and add it to PATH.") from error
    if result.returncode:
        raise ValueError(result.stderr.strip() or f"{tool} failed.")
    return result.stdout.strip()


def track_duration(path):
    output = _run(
        "ffprobe", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", "-i", path
    )
    try:
        duration = float(output)
    except ValueError:
        duration = 0
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError(f"Could not determine the length of {Path(path).name}.")
    return duration


def _render_preview(path, tracks, start):
    # Seek each stem independently. Shorter stems may have ended before the preview.
    active = [source for source, duration in tracks if duration > start]
    if not active:
        raise ValueError("The preview timestamp must be before the end of the audio.")
    args = []
    for source in active:
        args.extend(["-ss", f"{start:.6f}", "-t", "30", "-i", source])
    duration = min(30, max(length for _, length in tracks) - start)
    inputs = "".join(f"[{i}:a:0]" for i in range(len(active)))
    filters = (
        f"{inputs}amix=inputs={len(active)}:duration=longest:dropout_transition=0,"
        "aformat=sample_rates=44100:channel_layouts=stereo,"
        "afade=t=in:st=0:d=1,"
        f"afade=t=out:st={max(0, duration - 2):.6f}:d={min(2, duration):.6f},"
        "apad=whole_dur=30,atrim=duration=30"
    )
    _run(
        "ffmpeg", "-nostdin", *args, "-filter_complex", filters, "-vn",
        "-c:a", "libvorbis", "-q:a", "5", path
    )


def save_chart(destination, chart, audio_paths, preview_start=None):
    destination = Path(destination)
    tracks = [(Path(path), track_duration(path)) for path in audio_paths]
    if tracks:
        chart["recordingMetadata"]["length"] = max(duration for _, duration in tracks)

    # Stage both outputs so encoding or serialization failures leave existing files alone.
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        staged_chart = Path(directory) / "export.rlrr"
        with staged_chart.open("w", encoding="utf-8") as output:
            json.dump(chart, output, ensure_ascii=False, allow_nan=False, indent="\t")
            output.write("\n")
        if preview_start is not None:
            preview = destination.with_name(PREVIEW_NAME)
            if any(source.resolve() == preview.resolve() for source, _ in tracks):
                raise ValueError("The preview would overwrite an input track. Choose another folder.")
            staged_preview = Path(directory) / PREVIEW_NAME
            _render_preview(staged_preview, tracks, preview_start)
            staged_preview.replace(preview)
        staged_chart.replace(destination)


def check_new_folder(folder):
    if folder.exists() or folder.is_symlink():
        raise ValueError(f'"{folder.name}" folder already exists in destination folder - not saving')


def save_folder(destination, chart, audio_paths, preview_start=None, *, assets=()):
    """Export a chart and its assets into a new folder named by destination.parent."""
    destination = Path(destination)
    folder = destination.parent
    check_new_folder(folder)
    sources = {}
    for path in [*audio_paths, *assets]:
        source = Path(path)
        key = source.name.casefold()
        if preview_start is not None and key == PREVIEW_NAME:
            raise ValueError(f'An input file named "{source.name}" conflicts with the generated preview.')
        if key in sources and sources[key] != source:
            raise ValueError(f'Two different files are named "{source.name}". Rename one before exporting.')
        sources[key] = source

    # Publish only a complete song folder, including when copying or encoding fails.
    with tempfile.TemporaryDirectory(dir=folder.parent) as directory:
        staged = Path(directory) / "song"
        staged.mkdir()
        for source in sources.values():
            shutil.copy2(source, staged / source.name)
        tracks = [staged / Path(path).name for path in audio_paths]
        save_chart(staged / destination.name, chart, tracks, preview_start)
        check_new_folder(folder)
        staged.rename(folder)


def _timeline(midi_file, track_index):
    # Format 1 generally stores timing in a conductor track. Format 2 tracks are independent.
    for index, track in enumerate(midi_file.tracks):
        if midi_file.type == 2 and index != track_index:
            continue
        tick = 0
        for message in track:
            tick += message.time
            if message.type in ("set_tempo", "time_signature"):
                yield tick, message
            elif index == track_index and message.type == "note_on" and message.velocity:
                yield tick, message


def convert_midi(midi_file, track_index, instruments):
    if midi_file is None or not 0 <= track_index < len(midi_file.tracks):
        raise ValueError("Load a MIDI file and select a track.")
    if midi_file.ticks_per_beat <= 0:
        raise ValueError("This MIDI file does not use ticks per beat.")
    if not instruments:
        raise ValueError("Import a drumkit before exporting.")
    if len({piece["name"] for piece in instruments}) != len(instruments):
        raise ValueError("Give each instrument of the same class a different ID.")

    mapping = {}
    duplicates = set()
    for piece in instruments:
        for note in piece["midiNotes"]:
            if mapping.setdefault(note, piece) is not piece:
                duplicates.add(note)

    events = []
    unmapped = set()
    used_duplicates = set()
    hi_hats = {}
    tempo = 500000
    signature = [4, 4]
    bpm_events = [{"bpm": 120, "time": 0, "timeSignature": signature, "swing": 1, "delay": 1}]
    previous_tick = 0
    seconds = 0
    for tick, message in sorted(_timeline(midi_file, track_index), key=lambda item: item[0]):
        seconds += mido.tick2second(tick - previous_tick, midi_file.ticks_per_beat, tempo)
        previous_tick = tick
        time = round(seconds, 9)
        if message.type != "note_on":
            if message.type == "set_tempo":
                tempo = message.tempo
                if tempo <= 0:
                    raise ValueError("The MIDI contains an invalid tempo.")
            else:
                signature = [message.numerator, message.denominator]
            change = {
                "bpm": 60000000 / tempo, "time": time, "timeSignature": signature,
                "swing": 1, "delay": 1
            }
            if bpm_events[-1]["time"] == time:
                bpm_events[-1] = change
            else:
                bpm_events.append(change)
            continue

        piece = mapping.get(message.note)
        if piece is None:
            unmapped.add(message.note)
            continue
        if message.note in duplicates:
            used_duplicates.add(message.note)
        name = piece["name"]
        event = {"name": name, "time": time, "vel": message.velocity, "loc": 0}
        if piece["class"] == "BP_HiHat_C":
            # The first MIDI ID is closed, the second is open. State persists between hits.
            is_open = message.note != piece["midiNotes"][0]
            if is_open != hi_hats.get(name, False):
                event["open"] = is_open
                hi_hats[name] = is_open
        events.append(event)

    if not events:
        if unmapped:
            raise ValueError("None of the selected track's notes match the drumkit MIDI IDs.")
        raise ValueError("The selected MIDI track contains no notes.")
    warnings = []
    if unmapped:
        warnings.append("Skipped unmapped MIDI IDs " + ", ".join(map(str, sorted(unmapped))))
    if used_duplicates:
        ids = ", ".join(map(str, sorted(used_duplicates)))
        warnings.append(f"Used the first instrument for shared MIDI IDs {ids}")
    return events, bpm_events, warnings


def build_chart(metadata, audio, drumkit, midi, existing=None):
    source = existing or {}
    original_metadata = source.get("recordingMetadata", {})
    original_audio = source.get("audioFileData", {})
    instruments = [
        {key: deepcopy(piece[key]) for key in INSTRUMENT_FIELDS if key in piece}
        for piece in drumkit.instruments
    ]
    if existing is not None and midi.midi_file is None:
        events, bpm_events = source["events"], source["bpmEvents"]
        warnings = []
    else:
        events, bpm_events, warnings = convert_midi(
            midi.midi_file, midi.track_input.current(), instruments
        )
    length = events[-1].get("time", 0) if events else 0
    if audio.song_tracks.paths or audio.drum_tracks.paths or midi.midi_file is None:
        length = original_metadata.get("length", length)
    preview = ""
    mode = audio.preview_mode_var.get()
    if mode == "timestamp":
        preview = PREVIEW_NAME
    elif mode == "file":
        preview = PureWindowsPath(audio.preview_file_var.get()).name
        if not preview:
            raise ValueError("Choose a preview audio file.")
    chart = {
        **{key: value for key, value in source.items() if key not in ("editorData", "bookmarks")},
        "version": 0.9,
        "authoringTool": APP_TITLE,
        "recordingMetadata": {
            **original_metadata,
            "title": metadata.title_var.get(),
            "description": metadata.description_text.get("1.0", "end-1c"),
            "coverImagePath": PureWindowsPath(metadata.album_art_path or "").name,
            "artist": metadata.artist_var.get(),
            "creator": metadata.creator_var.get(),
            "length": length,
            "complexity": int(metadata.complexity_var.get()),
            "albumName": metadata.album_var.get(),
            "genres": [g.strip() for g in metadata.genre_var.get().split(",") if g.strip()],
        },
        "audioFileData": {
            **original_audio,
            "songTracks": [PureWindowsPath(p).name for p in audio.song_tracks.paths],
            "drumTracks": [PureWindowsPath(p).name for p in audio.drum_tracks.paths],
            "songPreview": preview,
            "spectrogramTracks": [PureWindowsPath(p).name for p in original_audio.get("spectrogramTracks", [])],
            "calibrationOffset": original_audio.get("calibrationOffset", 0),
        },
        "highwaySettings": {
            **source.get("highwaySettings", {}),
            "ghostNotes": midi.ghost_notes_enabled_var.get(),
            "accentNotes": midi.accent_notes_enabled_var.get(),
            "ghostNoteThreshold": int(midi.ghost_note_velocity_var.get() or 63),
            "accentNoteThreshold": int(midi.accent_note_velocity_var.get() or 126),
        },
        "instruments": instruments,
        "events": events,
        "bpmEvents": bpm_events,
    }
    return chart, warnings
