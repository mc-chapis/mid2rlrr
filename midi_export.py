import math
import tempfile
from pathlib import Path

import mido

from rlrr_import import instrument_notes


TICKS_PER_BEAT = 960
HIT_TICKS = TICKS_PER_BEAT // 8
DRUM_CHANNEL = 9  # MIDI channel 10, zero-based


def _time(event):
    seconds = event.get("time")
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
        raise ValueError("Every hit and tempo change needs a valid, non-negative time.")
    return seconds


def _tempo_map(track, changes):
    """Write the conductor track and yield the time and tick anchors for each tempo."""
    # Combine simultaneous changes. The last value for each field wins.
    by_time = {}
    for change in changes:
        by_time.setdefault(_time(change), {}).update(change)
    changes = sorted(by_time.values(), key=_time)
    if not changes or changes[0]["time"] > 0:
        changes.insert(0, {"time": 0, "bpm": 120, "timeSignature": [4, 4]})

    tick = 0
    seconds = 0
    tempo = 500000
    signature = None
    for change in changes:
        bpm = change.get("bpm", 60000000 / tempo)
        if type(bpm) not in (int, float) or not math.isfinite(bpm) or bpm <= 0:
            raise ValueError("The chart contains an invalid BPM.")
        new_tempo = mido.bpm2tempo(bpm)
        if not 1 <= new_tempo <= 0xFFFFFF:
            raise ValueError(f"MIDI cannot represent a tempo of {bpm} BPM.")
        new_signature = change.get("timeSignature", signature or [4, 4])
        if (
            not isinstance(new_signature, list) or len(new_signature) != 2
            or not all(type(n) is int and n > 0 for n in new_signature)
            or new_signature[0] > 255
            or new_signature[1] & (new_signature[1] - 1)
        ):
            raise ValueError("The chart contains an invalid time signature.")

        # The old tempo governs the interval up to the change. Anchor subsequent
        # conversions at the actual tick so rounding errors don't accumulate.
        delta = max(0, mido.second2tick(change["time"] - seconds, TICKS_PER_BEAT, tempo))
        tick += delta
        seconds += mido.tick2second(delta, TICKS_PER_BEAT, tempo)
        if new_signature != signature:
            track.append(mido.MetaMessage(
                "time_signature", numerator=new_signature[0], denominator=new_signature[1],
                time=delta
            ))
            delta = 0
        # A signature-only change already has a marker. Keep repeated BPM markers too.
        if signature is None or new_tempo != tempo or new_signature == signature:
            track.append(mido.MetaMessage("set_tempo", tempo=new_tempo, time=delta))
        tempo, signature = new_tempo, new_signature
        yield change["time"], seconds, tick, tempo


def build_midi(chart, instruments, track_name, conductor_name="Tempo"):
    midi = mido.MidiFile(type=1, ticks_per_beat=TICKS_PER_BEAT, charset="utf-8")
    conductor = midi.add_track(conductor_name)
    drums = midi.add_track(track_name)
    # Legacy charts mix tempo markers into the drum hits.
    events = chart["events"]
    tempo_events = chart.get("bpmEvents") or [e for e in events if "bpm" in e]
    hits = (e for e in events if "bpm" not in e)
    changes = list(_tempo_map(conductor, tempo_events))
    by_name = {piece["name"]: (piece["class"], instrument_notes(piece)) for piece in instruments}
    if len(by_name) != len(instruments):
        raise ValueError("Give each instrument of the same class a different ID.")

    hi_hats = {}
    releases = {}
    messages = []
    index = 0
    for hit in sorted(hits, key=_time):
        velocity = hit.get("vel")
        if velocity == 0:  # MIDI treats a zero-velocity note-on as a note-off.
            continue
        name = hit.get("name")
        if not isinstance(name, str) or name not in by_name:
            raise ValueError(f'No drumkit instrument matches the chart hit "{name}".')
        drum_class, notes = by_name[name]
        note = notes[0]
        if drum_class == "BP_HiHat_C":
            if "open" in hit:
                hi_hats[name] = hit["open"]
            if hi_hats.get(name, False) and len(notes) > 1:
                note = notes[1]

        if type(velocity) not in (int, float) or not 1 <= velocity <= 127:
            raise ValueError(f"Invalid MIDI velocity for {name}.")
        while index + 1 < len(changes) and changes[index + 1][0] <= hit["time"]:
            index += 1
        _, seconds, tick, tempo = changes[index]
        start = tick + max(0, mido.second2tick(hit["time"] - seconds, TICKS_PER_BEAT, tempo))

        # Charts have no note-off times. Shorten a hit if it would overlap a retrigger.
        previous = releases.get(note)
        if previous is not None and previous.time > start:
            previous.time = start
        attack = mido.Message(
            "note_on", channel=DRUM_CHANNEL, note=note, velocity=round(velocity), time=start
        )
        release = mido.Message(
            "note_off", channel=DRUM_CHANNEL, note=note, velocity=0, time=start + HIT_TICKS
        )
        messages.extend((attack, release))
        releases[note] = release

    previous_tick = 0
    for message in sorted(messages, key=lambda m: m.time):
        tick = message.time
        message.time = tick - previous_tick
        drums.append(message)
        previous_tick = tick
    return midi


def save_midi(destination, chart, instruments, track_name):
    destination = Path(destination)
    if destination.suffix.lower() not in (".mid", ".midi"):
        raise ValueError("Choose a filename ending in .mid or .midi.")
    midi = build_midi(chart, instruments, track_name, destination.stem)
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        staged = Path(directory) / "export.mid"
        midi.save(staged)
        staged.replace(destination)
