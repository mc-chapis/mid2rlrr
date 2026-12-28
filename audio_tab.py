import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from rlrr_import import asset_path


AUDIO_EXTENSIONS = (".mp3", ".ogg", ".wav")


def _select_audio_file(parent, title):
    path = filedialog.askopenfilename(
        parent=parent,
        title=title,
        filetypes=[("Audio files", tuple(f"*{extension}" for extension in AUDIO_EXTENSIONS))],
    )
    if path and Path(path).suffix.lower() not in AUDIO_EXTENSIONS:
        messagebox.showerror("Audio File", "Choose an MP3, OGG, or WAV file.", parent=parent)
        return ""
    return path


class _TrackList(ttk.LabelFrame):
    def __init__(self, parent, label, picker_title):
        super().__init__(parent, text=label, padding=8)
        self.paths = []
        self._picker_title = picker_title
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        self.listbox = tk.Listbox(
            self,
            width=1,
            height=4,
            font="TkDefaultFont",
            selectmode=tk.BROWSE,
            exportselection=False,
            activestyle="none",
        )
        self.listbox.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.listbox.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.listbox.configure(yscrollcommand=scrollbar.set)

        buttons = ttk.Frame(self)
        buttons.grid(row=0, column=2, sticky="n", padx=(6, 0))
        self.add_button = ttk.Button(buttons, text="+", width=3, command=self._add_track)
        self.add_button.pack(fill="x")
        self.remove_button = ttk.Button(
            buttons, text="-", width=3, command=self._remove_track, state="disabled"
        )
        self.remove_button.pack(fill="x", pady=(6, 0))
        self.listbox.bind("<<ListboxSelect>>", self._update_remove_button)

    def set_paths(self, paths):
        self.paths = list(paths)
        self.listbox.delete(0, tk.END)
        for path in self.paths:
            self.listbox.insert(tk.END, Path(path).name)
        self._update_remove_button()

    def _add_track(self):
        path = _select_audio_file(self, self._picker_title)
        if not path:
            return
        self.paths.append(path)
        self.listbox.insert(tk.END, Path(path).name)
        self.listbox.see(tk.END)

    def _remove_track(self):
        selected = self.listbox.curselection()
        if not selected:
            return
        index = selected[0]
        self.paths.pop(index)
        self.listbox.delete(index)
        self._update_remove_button()

    def _update_remove_button(self, _event=None):
        state = "!disabled" if self.listbox.curselection() else "disabled"
        self.remove_button.state([state])


class AudioTab(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent, padding=12)
        self.preview_mode_var = tk.StringVar(self, value="none")
        self.preview_timestamp_var = tk.StringVar(self)
        self.preview_file_var = tk.StringVar(self)
        self.columnconfigure((0, 1), weight=1, uniform="tracks")
        self.rowconfigure(1, weight=1)

        self._build_preview_controls()
        self.song_tracks = _TrackList(self, "Song tracks", "Add Song Track")
        self.song_tracks.grid(row=1, column=0, sticky="nsew", padx=(0, 4))
        self.drum_tracks = _TrackList(self, "Drum tracks", "Add Drum Track")
        self.drum_tracks.grid(row=1, column=1, sticky="nsew", padx=(4, 0))

    def load_settings(self, audio, folder):
        self.song_tracks.set_paths(asset_path(folder, path) for path in audio.get("songTracks", []))
        self.drum_tracks.set_paths(asset_path(folder, path) for path in audio.get("drumTracks", []))
        preview = asset_path(folder, audio.get("songPreview", ""))
        self.preview_timestamp_var.set("")
        self.preview_file_var.set(preview)
        self.preview_mode_var.set("file" if preview else "none")

    def _build_preview_controls(self):
        preview = ttk.LabelFrame(self, text="Preview", padding=8)
        preview.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        preview.columnconfigure(4, weight=1)

        ttk.Radiobutton(preview, text="None", variable=self.preview_mode_var, value="none").grid(
            row=0, column=0, sticky="w", padx=(0, 12)
        )
        ttk.Radiobutton(
            preview, text="Timestamp", variable=self.preview_mode_var, value="timestamp"
        ).grid(row=0, column=1, sticky="w", padx=(0, 4))
        self.preview_timestamp_entry = ttk.Entry(
            preview,
            width=12,
            textvariable=self.preview_timestamp_var,
            validate="key",
            validatecommand=(self.register(self._valid_timestamp), "%P"),
        )
        self.preview_timestamp_entry.grid(row=0, column=2, sticky="ew", padx=(0, 12))

        ttk.Radiobutton(preview, text="File", variable=self.preview_mode_var, value="file").grid(
            row=0, column=3, sticky="w", padx=(0, 4)
        )
        self.preview_file_entry = ttk.Entry(
            preview, width=1, textvariable=self.preview_file_var, state="readonly"
        )
        self.preview_file_entry.grid(row=0, column=4, sticky="ew", padx=(0, 6))
        self.preview_browse_button = ttk.Button(
            preview, text="Browse...", command=self._choose_preview_file
        )
        self.preview_browse_button.grid(row=0, column=5)

        self.preview_mode_var.trace_add("write", self._update_preview_controls)
        self._update_preview_controls()

    @staticmethod
    def _valid_timestamp(value):
        return all(character in "0123456789:." for character in value)

    def _update_preview_controls(self, *_args):
        mode = self.preview_mode_var.get()
        timestamp_state = "!disabled" if mode == "timestamp" else "disabled"
        file_state = "!disabled" if mode == "file" else "disabled"
        self.preview_timestamp_entry.state([timestamp_state])
        self.preview_file_entry.state([file_state])
        self.preview_browse_button.state([file_state])

    def _choose_preview_file(self):
        path = _select_audio_file(self, "Select Preview Audio")
        if path:
            self.preview_file_var.set(path)
