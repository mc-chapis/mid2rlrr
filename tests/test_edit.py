import json
import shutil
import tempfile
import time
import unittest
import wave
from pathlib import Path
from tkinter import filedialog, messagebox
from unittest.mock import patch

import mido
from PIL import Image

from chart_preview.timeline import Timeline
from main import APP_TITLE, Mid2RlrrApp


PROJECT_ROOT = Path(__file__).resolve().parents[1]
REFERENCE = PROJECT_ROOT / "The Sin and the Sentence_Expert.rlrr"
MIDI = PROJECT_ROOT / "midi_export.mid"


class ChartWindowTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "Example_Hard.rlrr"
        self.app = Mid2RlrrApp()
        self.addCleanup(self.app.destroy)
        self.app.withdraw()
        self.errors = []
        self.app.report_callback_exception = lambda *error: self.errors.append(error)
        self.error = self._mock(messagebox, "showerror")
        self.warning = self._mock(messagebox, "showwarning")
        self.save_dialog = self._mock(filedialog, "asksaveasfilename")
        self.open_dialog = self._mock(filedialog, "askopenfilename")

    def _mock(self, obj, name):
        patcher = patch.object(obj, name)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def _save(self, copy=None, *, folder=False):
        if folder:
            self._mock(filedialog, "askdirectory").return_value = str(copy.parent.parent)
            self.app.export_folder_button.invoke()
        elif copy:
            self.save_dialog.return_value = str(copy)
            self.app.export_rlrr_button.invoke()
        else:
            self.assertFalse(self.app.update_rlrr_button.instate(["disabled"]))
            self.app.update_rlrr_button.invoke()
        self._wait_for_export()
        self.error.assert_not_called()
        return json.loads((copy or self.path).read_text(encoding="utf-8"))

    def _wait_for_export(self):
        deadline = time.monotonic() + 10
        while self.app.export_rlrr_button.instate(["disabled"]):
            self.app.update()
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        self.assertFalse(self.errors, self.errors)


class PreviewVolumeTests(ChartWindowTests):
    def test_footer_visibility_and_live_volume(self):
        app = self.app
        tab = app.chart_preview_tab
        app.attributes("-alpha", 0)
        app.deiconify()
        for selected in (app.metadata_tab, app.audio_tab, app.drumkit_tab, app.midi_tab, tab):
            app.notebook.select(selected)
            app.update()
            self.assertEqual(app.preview_volume.winfo_ismapped(), selected is tab)
            self.assertEqual(app.import_drumkit_button.winfo_ismapped(), selected is app.drumkit_tab)

        self.assertEqual(app.volume_slider.get(), 100)
        app.volume_slider.set(45)
        self.assertEqual(tab.volume_text.get(), "45%")
        tab.timeline = Timeline({"instruments": [], "events": []})
        tab.minimum = tab.position = 0
        tab.mute.state(["!disabled"])
        tab._start()
        player = tab.player
        self.assertEqual(player.volume, .45)
        app.volume_slider.set(20)
        self.assertEqual(player.volume, .2)
        tab.mute.invoke()
        self.assertEqual(player.volume, 0)
        app.volume_slider.set(60)
        self.assertEqual(player.volume, 0)
        tab.mute.invoke()
        self.assertIs(tab.player, player)
        self.assertEqual(player.volume, .6)
        tab.restart.invoke()
        self.assertEqual(tab.player.volume, .6)
        tab._pause()
        self.assertFalse(self.errors, self.errors)


class MidiCountTests(ChartWindowTests):
    def setUp(self):
        super().setUp()
        self.midi = self.app.midi_tab
        self.app.attributes("-alpha", 0)
        self.app.deiconify()
        self.app.notebook.select(self.midi)
        self.app.update()
        self.assertFalse(self.midi.note_summary.winfo_ismapped())
        source = mido.MidiFile()
        source.add_track()
        track = source.add_track()
        for note, velocity in ((38, 63), (38, 90), (38, 126), (36, 127), (44, 50), (44, 50), (44, 0)):
            track.append(mido.Message("note_on", note=note, velocity=velocity))
        track.append(mido.Message("note_off", note=44))
        source.add_track().append(mido.Message("note_on", note=44))
        self.midi._set_midi("test.mid", source)

    def _import_kit(self):
        self.app.notebook.select(self.app.drumkit_tab)
        self.app.update()
        self.path.write_text(json.dumps({"instruments": [
            {"class": "BP_Snare_C", "midiNotes": [38]},
            {"class": "BP_Kick_C", "midiNotes": [36]},
        ]}), encoding="utf-8")
        self.open_dialog.return_value = str(self.path)
        self.app.import_drumkit_button.invoke()
        self.app.notebook.select(self.midi)

    def _check_counts(self, regular, ghost, accent, ignored):
        self.app.update()
        self.assertFalse(self.errors, self.errors)
        self.assertTrue(self.midi.note_summary.winfo_ismapped())
        lines = self.midi.note_counts.cget("text").splitlines()
        total = regular + ghost + accent
        self.assertEqual([int(line.split()[0]) for line in lines[:-1]], [regular, ghost, accent])
        self.assertEqual(lines[-1], f"{total} total valid {'note' if total == 1 else 'notes'}")
        warning = self.midi.ignored_notes
        self.assertEqual(int(warning.cget("text").split()[0]), ignored)
        self.assertEqual(str(warning.cget("foreground")), "red" if ignored else "")
        if total:
            chart, _ = self.app._preview_source()
            strengths = [hit.strength for hit in Timeline(chart).hits]
            self.assertEqual([strengths.count(s) for s in (0, -1, 1)], [regular, ghost, accent])

    def test_track_mapping_and_unload(self):
        self._check_counts(0, 0, 0, 6)
        self._import_kit()
        self._check_counts(3, 0, 1, 2)
        self.midi.track_input.current(0)
        self._check_counts(0, 0, 0, 0)
        self.midi.track_input.current(2)
        self._check_counts(0, 0, 0, 1)
        self.midi.unload_midi_button.invoke()
        self.app.update()
        self.assertFalse(self.midi.note_summary.winfo_ismapped())

    def test_switching_tabs_commits_pending_midi_id(self):
        self._import_kit()
        self.midi.track_input.current(2)
        self._check_counts(0, 0, 0, 1)
        row = self.app.drumkit_tab.rows[0]
        for note, matched in ((44, 1), (38, 0)):
            self.app.notebook.select(self.app.drumkit_tab)
            self.app.update()
            if not row.details.winfo_ismapped():
                row.toggle.invoke()
                self.app.update()
            first_note = row.details.winfo_children()[2]
            entry = first_note.winfo_children()[1]
            entry.focus_set()
            self.app.update()
            entry.delete(0, "end")
            entry.insert(0, str(note))
            # Switch directly from the edited field without pressing Enter.
            self.app.notebook.select(self.midi)
            self._check_counts(matched, 0, 0, 1 - matched)

    def test_velocity_and_toggle_changes(self):
        self._import_kit()
        # At the default thresholds, velocity 63 is regular and 126 is accented.
        self._check_counts(3, 0, 1, 2)
        self.midi.ghost_note_velocity_var.set("90")
        self._check_counts(2, 1, 1, 2)
        self.midi.ghost_note_velocity_var.set("91")
        self._check_counts(1, 2, 1, 2)
        self.midi.accent_note_velocity_var.set("127")
        self._check_counts(2, 2, 0, 2)
        self.midi.ghost_notes_enabled_var.set(False)
        self._check_counts(4, 0, 0, 2)
        self.midi.accent_note_velocity_var.set("90")
        self._check_counts(2, 0, 2, 2)
        self.midi.accent_notes_enabled_var.set(False)
        self._check_counts(4, 0, 0, 2)


class FirstExportTests(ChartWindowTests):
    def setUp(self):
        super().setUp()
        self.app.metadata_tab.title_var.set("Example")
        kit = self.path.with_name("kit.rlrr")
        kit.write_text('{"instruments":[{"class":"BP_Snare_C","midiNotes":[38]}]}', encoding="utf-8")
        self.open_dialog.return_value = str(kit)
        self.app.import_drumkit_button.invoke()
        self.app.notebook.select(self.app.midi_tab)
        self.app.midi_tab.difficulty_var.set("Hard")
        self._import_midi(90)

    def _import_midi(self, velocity):
        path = self.path.with_suffix(".mid")
        midi = mido.MidiFile()
        midi.add_track().append(mido.Message("note_on", note=38, velocity=velocity, time=480))
        midi.save(path)
        self.open_dialog.return_value = str(path)
        self.app.midi_tab.browse_midi_button.invoke()

    def test_first_file_export_then_update_with_new_midi(self):
        app = self.app
        original_midi = app.midi_tab.midi_file
        self.path = self.path.with_name("custom.rlrr")
        saved = self._save(self.path)
        self.assertEqual(app.chart_path, self.path)
        self.assertEqual(app.opened_chart, saved)
        self.assertEqual(app.title(), f"{APP_TITLE} - custom.rlrr")
        self.assertEqual(app.notebook.select(), str(app.midi_tab))
        self.assertIs(app.midi_tab.midi_file, original_midi)
        self.assertEqual(app.file_menu.entrycget("Export MIDI", "state"), "disabled")
        self._import_midi(120)
        self.assertEqual(self._save()["events"][0]["vel"], 120)
        self.save_dialog.assert_called_once()

    def test_first_folder_export_then_update_without_midi(self):
        app = self.app
        self.path = self.path.parent / "Example" / self.path.name
        saved = self._save(self.path, folder=True)
        self.assertEqual(app.chart_path, self.path)
        app.midi_tab.unload_midi_button.invoke()
        self.assertEqual(app.file_menu.entrycget("Export MIDI", "state"), "normal")
        app.metadata_tab.artist_var.set("Updated")
        updated = self._save()
        self.assertEqual(updated["recordingMetadata"]["artist"], "Updated")
        for key in ("events", "bpmEvents"):
            self.assertEqual(updated[key], saved[key])
        self.save_dialog.assert_not_called()

    def test_cancelled_or_failed_first_export_stays_new(self):
        self.save_dialog.return_value = ""
        self.app.export_rlrr_button.invoke()
        self.assertIsNone(self.app.chart_path)
        self.save_dialog.return_value = str(self.path)
        with patch("main.save_chart", side_effect=OSError("Save failed")):
            self.app.export_rlrr_button.invoke()
            self._wait_for_export()
        self.error.assert_called_once()
        self.assertIsNone(self.app.chart_path)
        self.assertIsNone(self.app.opened_chart)
        self.assertTrue(self.app.update_rlrr_button.instate(["disabled"]))


@unittest.skipUnless(REFERENCE.exists() and MIDI.exists(), "Example files unavailable")
class EditTests(ChartWindowTests):
    def setUp(self):
        super().setUp()
        self.original = json.loads(REFERENCE.read_text(encoding="utf-8"))
        self.path.write_text(json.dumps(self.original), encoding="utf-8")
        self.open_dialog.return_value = str(self.path)
        self.app.file_menu.invoke("Open")
        self.app.update()
        self.assertFalse(self.errors, self.errors)
        self.error.assert_not_called()

    def test_update_metadata_without_local_assets(self):
        app = self.app
        self.assertEqual(app.metadata_tab.title_var.get(), "The Sin and the Sentence")
        self.assertEqual(app.metadata_tab.album_art_path, str(self.path.parent / "album.png"))
        self.assertEqual(app.midi_tab.difficulty_var.get(), "Hard")
        self.assertEqual(app.audio_tab.song_tracks.listbox.get(0), "rg_trivium_tsats.ogg")
        self.assertEqual(app.drumkit_tab.instruments, self.original["instruments"])
        app.metadata_tab.description_text.insert("1.0", "New description")
        saved = self._save()
        self.assertEqual(saved["authoringTool"], APP_TITLE)
        self.assertEqual(saved["recordingMetadata"]["description"], "New description")
        self.assertEqual(saved["recordingMetadata"]["length"], self.original["recordingMetadata"]["length"])
        for key in ("audioFileData", "instruments", "events", "bpmEvents", "highwaySettings"):
            self.assertEqual(saved[key], self.original[key])
        self.save_dialog.assert_not_called()
        self.warning.assert_not_called()
        app.metadata_tab.title_var.set("New title")
        self.assertEqual(self._save()["recordingMetadata"]["title"], "New title")
        self.warning.assert_called_once_with(
            "Update .rlrr",
            "WARNING: The song title has been changed. After closing the program, please rename the "
            "file and its parent folder accordingly, or use Export folder to generate a correctly named one.",
            parent=app
        )

    def test_midi_replaces_notes_and_unload_reuses_saved_chart(self):
        midi = self.app.midi_tab
        self.open_dialog.return_value = str(MIDI)
        midi.browse_midi_button.invoke()
        copy = self._save(self.path.with_name("copy.rlrr"))
        self.assertEqual(len(copy["events"]), 4276)
        self.assertEqual(copy["bpmEvents"][0]["bpm"], 200)
        midi.unload_midi_button.invoke()
        saved = self._save()
        self.assertEqual(saved["events"], self.original["events"])
        self.assertEqual(saved["bpmEvents"], self.original["bpmEvents"])
        midi.browse_midi_button.invoke()
        self.assertEqual(self._save()["events"], copy["events"])
        midi.unload_midi_button.invoke()
        updated = self._save()
        for key in ("events", "bpmEvents"):
            self.assertEqual(updated[key], copy[key])

    def test_export_midi_menu_and_round_trip(self):
        menu = self.app.file_menu
        midi = self.app.midi_tab
        self.assertEqual(menu.entrycget("Export MIDI", "state"), "normal")
        self.save_dialog.return_value = ""
        menu.invoke("Export MIDI")
        self.assertEqual(self.save_dialog.call_args.kwargs["initialfile"], "Example_Hard.mid")
        self.open_dialog.return_value = str(MIDI)
        midi.browse_midi_button.invoke()
        self.assertEqual(menu.entrycget("Export MIDI", "state"), "disabled")
        chart = self.path.with_name(REFERENCE.name)
        self._save(chart)
        midi.unload_midi_button.invoke()
        self.assertEqual(menu.entrycget("Export MIDI", "state"), "normal")
        self.app.file_menu.invoke("New")
        self.assertEqual(menu.entrycget("Export MIDI", "state"), "disabled")

        self.open_dialog.return_value = str(chart)
        menu.invoke("Open")
        self.app.update()
        output = chart.with_name(MIDI.name)
        self.save_dialog.return_value = str(output)
        menu.invoke("Export MIDI")
        self.assertFalse(self.errors, self.errors)
        self.error.assert_not_called()
        original = mido.MidiFile(MIDI)
        recovered = mido.MidiFile(output)
        self.assertEqual(recovered.type, original.type)
        self.assertEqual(recovered.ticks_per_beat, 960)
        self.assertEqual(recovered.ticks_per_beat, 2 * original.ticks_per_beat)
        self.assertEqual(len(recovered.tracks), len(original.tracks))
        for source, result in zip(original.tracks, recovered.tracks):
            self.assertEqual(list(result), [msg.copy(time=2 * msg.time) for msg in source])
            for msg in result:
                if msg.type in ("note_on", "note_off"):
                    self.assertEqual(msg.channel, 9)
        self.assertAlmostEqual(recovered.length, original.length)

    def test_bad_open_and_new(self):
        app = self.app
        invalid = self.path.with_name("drumkit.rlrr")
        invalid.write_text('{"instruments": []}', encoding="utf-8")
        self.open_dialog.return_value = str(invalid)
        app.file_menu.invoke("Open")
        self.error.assert_called_once()
        self.assertEqual(app.chart_path, self.path)
        self.assertEqual(app.metadata_tab.title_var.get(), "The Sin and the Sentence")
        self.open_dialog.return_value = str(MIDI)
        app.midi_tab.browse_midi_button.invoke()
        app.notebook.select(app.drumkit_tab)
        app.file_menu.invoke("New")
        app.update()
        self.assertFalse(self.errors, self.errors)
        self.assertIsNone(app.chart_path)
        self.assertIsNone(app.opened_chart)
        self.assertIsNone(app.midi_tab.midi_file)
        self.assertTrue(app.update_rlrr_button.instate(["disabled"]))
        self.assertTrue(app.midi_tab.unload_midi_button.instate(["disabled"]))
        self.assertEqual(app.title(), APP_TITLE)
        self.assertEqual(app.notebook.select(), str(app.metadata_tab))
        self.assertEqual(app.metadata_tab.title_var.get(), "")
        self.assertIsNone(app.metadata_tab.album_art_path)
        self.assertEqual(app.audio_tab.song_tracks.paths, [])
        self.assertEqual(app.drumkit_tab.instruments, [])
        self.assertEqual(app.midi_tab.difficulty_var.get(), "Expert")

    def test_open_another_chart_resets_previous_inputs(self):
        app = self.app
        folder = self.path.parent
        other = folder / "Other_Easy.rlrr"
        Image.new("RGB", (20, 20)).save(folder / "cover.png")
        for name in ("mix.wav", "drums.wav", "sample.wav"):
            with wave.open(str(folder / name), "wb") as output:
                output.setparams((1, 2, 8000, 0, "NONE", "NONE"))
                output.writeframes(b"\x00\x00" * 8000)
        chart = self.original
        chart["recordingMetadata"].update(
            title="Other", coverImagePath="cover.png", genres=["Metal", "Rock"], length=1,
            description="Two\nlines"
        )
        chart["audioFileData"].update(
            songTracks=["mix.wav"], drumTracks=["drums.wav"], songPreview="sample.wav"
        )
        chart["highwaySettings"].update(ghostNotes=False, accentNoteThreshold=115)
        other.write_text(json.dumps(chart), encoding="utf-8")
        self.open_dialog.return_value = str(MIDI)
        app.midi_tab.browse_midi_button.invoke()
        app.audio_tab.preview_timestamp_var.set("12")
        self.open_dialog.return_value = str(other)
        app.file_menu.invoke("Open")
        app.update()
        self.assertEqual(app.chart_path, other)
        self.assertIsNone(app.midi_tab.midi_file)
        self.assertEqual(app.midi_tab.difficulty_var.get(), "Easy")
        self.assertIsNotNone(app.metadata_tab._album_art_preview)
        self.assertEqual(app.audio_tab.song_tracks.paths, [str(folder / "mix.wav")])
        self.assertEqual(app.audio_tab.drum_tracks.paths, [str(folder / "drums.wav")])
        self.assertEqual(app.audio_tab.preview_mode_var.get(), "file")
        self.assertEqual(app.audio_tab.preview_file_var.get(), str(folder / "sample.wav"))
        self.assertEqual(app.audio_tab.preview_timestamp_var.get(), "")
        self.path = other
        saved = self._save()
        for key in ("recordingMetadata", "audioFileData", "highwaySettings"):
            self.assertEqual(saved[key], chart[key])
        if shutil.which("ffprobe"):
            package = folder / "Other"
            exported = self._save(package / "Other_Easy.rlrr", folder=True)
            self.assertEqual(exported["events"], chart["events"])
            self.assertEqual(exported["bpmEvents"], chart["bpmEvents"])
            for name in ("mix.wav", "drums.wav", "sample.wav", "cover.png"):
                self.assertEqual((folder / name).read_bytes(), (package / name).read_bytes())
            self.assertEqual(app.chart_path, other)
        app.file_menu.invoke("New")
        self.assertEqual(app.audio_tab.preview_mode_var.get(), "none")
        self.assertEqual(app.audio_tab.preview_file_var.get(), "")
        self.assertEqual(app.audio_tab.drum_tracks.paths, [])
        self.assertIsNone(app.metadata_tab._album_art_preview)
        self.assertTrue(app.midi_tab.ghost_notes_enabled_var.get())
        self.assertEqual(app.midi_tab.accent_note_velocity_var.get(), "126")


if __name__ == "__main__":
    unittest.main()
