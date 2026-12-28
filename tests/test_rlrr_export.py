import json
import shutil
import tempfile
import unittest
import wave
from pathlib import Path

import mido

from midi_export import build_midi, save_midi
from rlrr_import import load_chart, load_instruments
from rlrr_export import (
    convert_midi, parse_timestamp, save_chart, save_folder, song_folder_name, suggested_filename,
    track_duration
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MIDI = PROJECT_ROOT / "midi_export.mid"
REFERENCE = PROJECT_ROOT / "The Sin and the Sentence_Expert.rlrr"


class MidiExportTests(unittest.TestCase):
    @unittest.skipUnless(MIDI.exists() and REFERENCE.exists(), "Example files unavailable")
    def test_reference_chart(self):
        reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
        hits, timing, warnings = convert_midi(mido.MidiFile(MIDI), 1, reference["instruments"])
        self.assertEqual(warnings, [])
        self.assertEqual(timing[0]["bpm"], 200)
        # The chart has an extra initial kick and four crash hits played on a China in the MIDI.
        expected = reference["events"][1:]
        self.assertEqual(len(hits), len(expected))
        changed = []
        for hit, original in zip(hits, expected):
            self.assertAlmostEqual(hit["time"], original["time"], delta=0.0001)
            for key in ("vel", "loc", "open"):
                self.assertEqual(hit.get(key), original.get(key))
            if hit["name"] != original["name"]:
                changed.append(hit["time"])
        self.assertEqual(changed, [99.6, 99.9, 100.2, 100.5])

    def test_conductor_changes_and_track_selection(self):
        midi = mido.MidiFile(type=1, ticks_per_beat=480)
        midi.add_track().extend([
            mido.MetaMessage("set_tempo", tempo=600000),
            mido.MetaMessage("set_tempo", tempo=400000, time=960),
            mido.MetaMessage("time_signature", numerator=3, denominator=4),
            mido.MetaMessage("time_signature", numerator=6, denominator=8, time=480),
        ])
        midi.add_track().extend([
            mido.Message("note_on", note=42, velocity=90, time=480),
            mido.Message("note_on", note=46, velocity=110, time=480),
            mido.Message("note_on", note=46, velocity=0, time=30),
            mido.Message("note_on", note=46, velocity=85, time=450),
            mido.Message("note_on", note=42, velocity=120, time=480),
        ])
        midi.add_track().append(mido.Message("note_on", note=42, time=30))
        kit = [{"class": "BP_HiHat_C", "name": "BP_HiHat_C_1", "midiNotes": [42, 46]}]
        hits, timing, warnings = convert_midi(midi, 1, kit)
        self.assertEqual(warnings, [])
        self.assertEqual([hit["time"] for hit in hits], [0.6, 1.2, 1.6, 2])
        self.assertEqual([hit.get("open") for hit in hits], [None, True, None, False])
        self.assertEqual(
            [(e["time"], e["bpm"], e["timeSignature"]) for e in timing],
            [(0, 100, [4, 4]), (1.2, 150, [3, 4]), (1.6, 150, [6, 8])],
        )
        recovered = build_midi({"events": hits, "bpmEvents": timing}, kit, "Drums")
        self.assertEqual(convert_midi(recovered, 1, kit), (hits, timing, []))
        self.assertEqual([m.note for m in recovered.tracks[1] if m.type == "note_on"], [42, 46, 46, 42])

    def test_export_midi_delayed_tempo_and_repeated_hits(self):
        kit = [{"class": "BP_Kick_C", "name": "BP_Kick_C_0", "midiNotes": [36, 35]}]
        chart = {
            "events": [{"name": "BP_Kick_C_0", "time": t, "vel": 90} for t in (2, 0, 0.025)],
            "bpmEvents": [{"time": 1, "bpm": 60, "timeSignature": [3, 4]}],
        }
        midi = build_midi(chart, kit, "Drums")
        self.assertEqual(
            [(m.type, m.time, m.note) for m in midi.tracks[1] if not m.is_meta],
            [("note_on", 0, 36), ("note_off", 48, 36), ("note_on", 0, 36),
             ("note_off", 120, 36), ("note_on", 2712, 36), ("note_off", 120, 36)]
        )
        hits, timing, _ = convert_midi(midi, 1, kit)
        self.assertEqual([hit["time"] for hit in hits], [0, 0.025, 2])
        self.assertEqual([(e["time"], e["bpm"]) for e in timing], [(0, 120), (1, 60)])

    def test_no_tempo_map_and_default_drum_notes(self):
        kit = [
            {"name": "BP_Kick_C_0", "class": "BP_Kick_C"},
            {"name": "BP_HiHat_C_0", "class": "BP_HiHat_C"},
            {"name": "BP_Snare_C_0", "class": "BP_Snare_C", "midiNotes": [40]},
        ]
        chart = {"recordingMetadata": {}, "instruments": kit, "events": [
            {"time": 0, "name": "BP_Kick_C_0", "vel": 100},
            {"time": 0.5, "name": "BP_HiHat_C_0", "vel": 80},
            {"time": 1, "name": "BP_HiHat_C_0", "vel": 110, "open": True},
            {"time": 1.5, "name": "BP_HiHat_C_0", "vel": 110},
            {"time": 2, "name": "BP_HiHat_C_0", "vel": 80, "open": False},
            {"time": 2.5, "name": "BP_Snare_C_0", "vel": 75},
            {"time": 3, "name": "BP_Kick_C_0", "vel": 0},
        ]}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "legacy.rlrr"
            path.write_text(json.dumps(chart), encoding="utf-8")
            loaded = load_chart(path)
            for instruments in (loaded["instruments"], load_instruments(path)):
                self.assertEqual([p["midiNotes"] for p in instruments], [[36], [42, 46], [40]])
        for data in (chart, loaded):
            midi = build_midi(data, data["instruments"], "Drums")
            self.assertEqual(midi.ticks_per_beat, 960)
            tempo = [m for m in midi.tracks[0] if m.type == "set_tempo"]
            meter = [m for m in midi.tracks[0] if m.type == "time_signature"]
            self.assertEqual([(m.time, m.tempo) for m in tempo], [(0, 500000)])
            self.assertEqual([(m.time, m.numerator, m.denominator) for m in meter], [(0, 4, 4)])
            hits = [m for m in midi.tracks[1] if m.type == "note_on"]
            self.assertEqual([m.note for m in hits], [36, 42, 46, 46, 42, 40])
            self.assertTrue(all(m.channel == 9 for m in midi.tracks[1] if not m.is_meta))

    def test_inline_tempos_and_explicit_map_precedence(self):
        kit = [{"name": "BP_Kick_C_0", "class": "BP_Kick_C", "midiNotes": [36]}]
        chart = {"events": [
            {"bpm": 120, "time": 0},
            {"bpm": 90, "time": 1, "timeSignature": [3, 4]},
            {"bpm": 60, "time": 1},
            {"name": "BP_Kick_C_0", "time": 2, "vel": 100},
        ]}
        midi = build_midi(chart, kit, "Drums")
        hits, timing, _ = convert_midi(midi, 1, kit)
        self.assertEqual(hits[0]["time"], 2)
        self.assertEqual(
            [(e["time"], e["bpm"], e["timeSignature"]) for e in timing],
            [(0, 120, [4, 4]), (1, 60, [3, 4])],
        )
        chart["bpmEvents"] = [{"time": 0, "bpm": 100}]
        midi = build_midi(chart, kit, "Drums")
        hits, timing, _ = convert_midi(midi, 1, kit)
        self.assertEqual([e["bpm"] for e in timing], [100])
        self.assertEqual(len(hits), 1)

    def test_failed_midi_export_preserves_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "original.mid"
            destination.write_bytes(b"existing")
            chart = {"events": [{"name": "missing", "time": 0, "vel": 90}], "bpmEvents": []}
            with self.assertRaisesRegex(ValueError, "missing"):
                save_midi(destination, chart, [], "Drums")
            self.assertEqual(destination.read_bytes(), b"existing")


class AudioExportTests(unittest.TestCase):
    def test_timestamp(self):
        for value in ("5025.5", "83:45.5", "1:23:45.5"):
            self.assertEqual(parse_timestamp(value), 5025.5)
        for value in ("", "-1", "1:60", "1:2:3:4", "1.5:00"):
            with self.assertRaises(ValueError):
                parse_timestamp(value)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg unavailable")
    def test_longest_track_and_preview(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            sources = [folder / "song.wav", folder / "drums.wav"]
            for path, length in zip(sources, [4, 6]):
                with wave.open(str(path), "wb") as output:
                    output.setparams((1, 2, 16000, 0, "NONE", "NONE"))
                    output.writeframes(b"\x00\x00" * 16000 * length)
            chart = {"recordingMetadata": {}}
            destination = folder / "test.rlrr"
            preview = folder / "preview.ogg"
            save_chart(destination, chart, sources, preview_start=1.5)
            saved = json.loads(destination.read_text(encoding="utf-8"))
            self.assertEqual(saved["recordingMetadata"]["length"], 6)
            self.assertAlmostEqual(track_duration(preview), 30, places=3)
            preview.write_bytes(b"existing preview")
            save_chart(destination, chart, sources)
            self.assertEqual(preview.read_bytes(), b"existing preview")

            package = folder / "Song"
            save_folder(package / "Song_Expert.rlrr", chart, sources, preview_start=1.5)
            self.assertEqual(track_duration(package / "preview.ogg"), 30)
            self.assertEqual(preview.read_bytes(), b"existing preview")
            for source in sources:
                self.assertEqual((package / source.name).read_bytes(), source.read_bytes())
            self.assertEqual((package / "Song_Expert.rlrr").read_bytes(), destination.read_bytes())


class FolderExportTests(unittest.TestCase):
    def test_copy_assets_and_refuse_existing_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            title = "My Song"
            cover = parent / "album.png"
            preview = parent / "sample.ogg"
            cover.write_bytes(b"cover")
            preview.write_bytes(b"custom preview")
            folder = parent / song_folder_name(title)
            destination = folder / suggested_filename(title, "hard")
            save_folder(destination, {}, [], assets=[cover, preview])
            self.assertEqual(
                {file.name for file in (parent / "My Song").iterdir()},
                {"My Song_Hard.rlrr", "album.png", "sample.ogg"},
            )
            self.assertEqual((folder / cover.name).read_bytes(), cover.read_bytes())
            self.assertEqual((folder / preview.name).read_bytes(), preview.read_bytes())
            with self.assertRaises(ValueError) as error:
                save_folder(destination, {"changed": True}, [])
            self.assertEqual(
                str(error.exception), '"My Song" folder already exists in destination folder - not saving'
            )
            self.assertEqual(json.loads(destination.read_text()), {})

    def test_missing_asset_leaves_no_partial_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            with self.assertRaises(FileNotFoundError):
                save_folder(parent / "Song" / "Song_Easy.rlrr", {}, [], assets=[parent / "missing.png"])
            self.assertEqual(list(parent.iterdir()), [])

    def test_conflicting_assets_are_never_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            destination = parent / "Song" / "Song_Easy.rlrr"
            with self.assertRaisesRegex(ValueError, "Two different files"):
                save_folder(destination, {}, [parent / "a" / "mix.wav", parent / "b" / "mix.wav"])
            with self.assertRaisesRegex(ValueError, "generated preview"):
                save_folder(destination, {}, [parent / "preview.ogg"], preview_start=0)
            self.assertEqual(list(parent.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
