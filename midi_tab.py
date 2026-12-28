import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import mido
from mido.midifiles.meta import KeySignatureError


MIDI_EXTENSIONS = (".mid", ".midi")
DIFFICULTIES = ("Easy", "Medium", "Hard", "Expert")
MAX_MIDI_VELOCITY = 127


class MidiTab(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent, padding=12)
        self.midi_file = None
        self.midi_path_var = tk.StringVar(self)
        self.track_var = tk.StringVar(self)
        self.difficulty_var = tk.StringVar(self, value="Expert")
        self.ghost_notes_enabled_var = tk.BooleanVar(self, value=True)
        self.ghost_note_velocity_var = tk.StringVar(self, value="63")
        self.accent_notes_enabled_var = tk.BooleanVar(self, value=True)
        self.accent_note_velocity_var = tk.StringVar(self, value="126")

        self.columnconfigure((1, 3), weight=1, uniform="midi_fields")
        self._build_file_controls()
        self._build_track_and_difficulty_controls()
        self.ghost_note_velocity_input = self._build_note_controls(
            "Ghost Notes", self.ghost_notes_enabled_var, self.ghost_note_velocity_var, column=0
        )
        self.accent_note_velocity_input = self._build_note_controls(
            "Accent Notes", self.accent_notes_enabled_var, self.accent_note_velocity_var, column=2
        )
        self.unload_midi_button = ttk.Button(
            self, text="Unload MIDI", command=lambda: self._set_midi("", None), state="disabled"
        )
        self.unload_midi_button.grid(row=3, column=0, columnspan=2, sticky="w")

    def load_settings(self, highway, filename):
        self._set_midi("", None)
        difficulty = Path(filename).stem.rpartition("_")[2].capitalize()
        self.difficulty_var.set(difficulty if difficulty in DIFFICULTIES else "Expert")
        self.ghost_notes_enabled_var.set(bool(highway.get("ghostNotes", True)))
        self.accent_notes_enabled_var.set(bool(highway.get("accentNotes", True)))
        self.ghost_note_velocity_var.set(str(int(highway.get("ghostNoteThreshold", 63))))
        self.accent_note_velocity_var.set(str(int(highway.get("accentNoteThreshold", 126))))

    def _build_file_controls(self):
        ttk.Label(self, text="File").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=(0, 8))
        file_controls = ttk.Frame(self)
        file_controls.grid(row=0, column=1, columnspan=3, sticky="ew", pady=(0, 8))
        file_controls.columnconfigure(0, weight=1)
        self.midi_file_input = ttk.Entry(
            file_controls, width=1, textvariable=self.midi_path_var, state="readonly"
        )
        self.midi_file_input.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.browse_midi_button = ttk.Button(
            file_controls, text="Browse...", command=self._choose_midi
        )
        self.browse_midi_button.grid(row=0, column=1)

    def _build_track_and_difficulty_controls(self):
        ttk.Label(self, text="Track").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=(0, 8))
        self.track_input = ttk.Combobox(
            self, width=1, textvariable=self.track_var, state="disabled"
        )
        self.track_input.grid(row=1, column=1, sticky="ew", padx=(0, 16), pady=(0, 8))

        ttk.Label(self, text="Difficulty").grid(
            row=1, column=2, sticky="w", padx=(0, 8), pady=(0, 8)
        )
        self.difficulty_input = ttk.Combobox(
            self, width=1, textvariable=self.difficulty_var, values=DIFFICULTIES, state="readonly"
        )
        self.difficulty_input.grid(row=1, column=3, sticky="ew", pady=(0, 8))

    def _build_note_controls(self, label, enabled_var, velocity_var, column):
        ttk.Checkbutton(self, text=label, variable=enabled_var).grid(
            row=2, column=column, sticky="w", padx=(0, 8), pady=(0, 12)
        )
        velocity_input = ttk.Spinbox(
            self,
            from_=0,
            to=MAX_MIDI_VELOCITY,
            width=5,
            textvariable=velocity_var,
            validate="key",
            validatecommand=(self.register(self._valid_velocity), "%P"),
        )
        velocity_input.grid(row=2, column=column + 1, sticky="w", pady=(0, 12))
        default = velocity_var.get()
        velocity_input.bind("<FocusOut>", lambda event: self._restore_empty_velocity(event, default))
        return velocity_input

    @staticmethod
    def _valid_velocity(value):
        return not value or (
            len(value) <= 3 and value.isascii() and value.isdigit() and int(value) <= MAX_MIDI_VELOCITY
        )

    @staticmethod
    def _restore_empty_velocity(event, default):
        if not event.widget.get():
            event.widget.set(default)

    def _choose_midi(self):
        path = filedialog.askopenfilename(
            parent=self,
            title="Select MIDI File",
            filetypes=[("MIDI files", tuple(f"*{extension}" for extension in MIDI_EXTENSIONS))],
        )
        if not path:
            return
        if Path(path).suffix.lower() not in MIDI_EXTENSIONS:
            messagebox.showerror("MIDI File", "Choose a .mid or .midi file.", parent=self)
            return

        try:
            midi_file = mido.MidiFile(filename=path)
        except (OSError, EOFError, ValueError, LookupError, KeySignatureError) as error:
            messagebox.showerror(
                "MIDI File", "Could not read the selected MIDI file.", detail=str(error), parent=self
            )
            return
        self._set_midi(path, midi_file)

    def _set_midi(self, path, midi_file):
        tracks = midi_file.tracks if midi_file is not None else ()
        track_labels = tuple(
            f"{index}: {track.name.strip() or f'Track {index}'}"
            for index, track in enumerate(tracks, start=1)
        )
        self.midi_file = midi_file
        self.midi_path_var.set(path)
        self.track_input.configure(
            values=track_labels, state="readonly" if track_labels else "disabled"
        )
        if track_labels:
            # A conductor track often comes before the playable tracks.
            first_playable = next(
                (i for i, track in enumerate(tracks)
                 if any(m.type == "note_on" and m.velocity for m in track)),
                0,
            )
            self.track_input.current(first_playable)
        else:
            self.track_var.set("")
        self.unload_midi_button.state(["disabled" if midi_file is None else "!disabled"])
