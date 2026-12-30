"""Compile a chart into ordered lanes, visible hits and a tempo-aware grid."""

import math
from bisect import bisect_right
from typing import NamedTuple


class Hit(NamedTuple):
    time: float
    lane: int | None  # Kicks span all lanes.
    strength: int     # -1 ghost, 0 regular, 1 accent


def note_strength(velocity, settings, *, is_kick):
    if is_kick:
        return 0
    if settings.get("ghostNotes", True) and velocity < settings.get("ghostNoteThreshold", 63):
        return -1
    if settings.get("accentNotes", True) and velocity >= settings.get("accentNoteThreshold", 126):
        return 1
    return 0


def _seconds(event):
    value = event.get("time")
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("Invalid event time in chart.")
    return value


class Timeline:
    def __init__(self, chart):
        active_names = {
            event.get("name") for event in chart["events"]
            if "bpm" not in event and event.get("vel", 100)
        }
        self.lanes = []
        indices = {}
        for piece in chart["instruments"]:
            name = piece["name"]
            if name in indices:
                raise ValueError("Give each instrument of the same class a different ID.")
            if piece["class"] == "BP_Kick_C" or name not in active_names:
                indices[name] = None
            else:
                indices[name] = len(self.lanes)
                self.lanes.append(piece["class"])

        settings = chart.get("highwaySettings", {})
        self.hits = []
        legacy_tempos = []
        for event in chart["events"]:
            if "bpm" in event:
                legacy_tempos.append(event)
                continue
            name = event.get("name")
            if name not in indices:
                raise ValueError(f'No drumkit instrument matches "{name}".')
            velocity = event.get("vel", 100)
            if not velocity:
                continue
            lane = indices[name]
            strength = note_strength(velocity, settings, is_kick=lane is None)
            self.hits.append(Hit(_seconds(event), lane, strength))
        self.hits.sort(key=lambda hit: hit.time)
        self.times = [hit.time for hit in self.hits]
        self.duration = max(chart.get("recordingMetadata", {}).get("length", 0),
                            (self.times[-1] if self.times else 0) + 0.75)

        # Keep the fractional beat across tempo changes, including changes between beats.
        self.starts = [0.0]
        self.beats = [0.0]
        self.rates = [2.0]
        for change in sorted(chart.get("bpmEvents") or legacy_tempos, key=_seconds):
            start = change["time"]
            rate = change.get("bpm", self.rates[-1] * 60) / 60
            if not math.isfinite(rate) or rate <= 0:
                raise ValueError("Invalid BPM in chart.")
            if start > self.starts[-1]:
                self.beats.append(self.beats[-1] + (start - self.starts[-1]) * self.rates[-1])
                self.starts.append(start)
                self.rates.append(rate)
            else:
                self.rates[-1] = rate

    def visible(self, now, end):
        # Exclude the hit at the strike time itself, even on a paused frame.
        return self.hits[bisect_right(self.times, now):bisect_right(self.times, end)]

    def grid(self, now, end):
        """Yield (time, is_quarter) for the visible eighth notes."""
        i = max(0, bisect_right(self.starts, now) - 1)
        beat = self.beats[i] + (now - self.starts[i]) * self.rates[i]
        half = math.ceil(2 * beat)
        while True:
            while i + 1 < len(self.beats) and self.beats[i + 1] <= half / 2:
                i += 1
            time = self.starts[i] + (half / 2 - self.beats[i]) / self.rates[i]
            if time > end:
                return
            yield time, half % 2 == 0
            half += 1
