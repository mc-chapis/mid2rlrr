import sys
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from functools import partial
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageOps, ImageTk

from audio_tab import AudioTab
from chart_preview.tab import ChartPreviewTab
from drumkit_tab import DrumkitTab
from midi_export import save_midi
from midi_tab import MidiTab
from rlrr_export import (
    PREVIEW_NAME, build_chart, check_new_folder, parse_timestamp, save_chart,
    save_folder, song_folder_name, suggested_filename
)
from rlrr_import import asset_path, load_chart


APP_TITLE = "mid2rlrr 0.2"
ALBUM_ART_BUTTON_SIZE = 112
ALBUM_ART_PREVIEW_SIZE = ALBUM_ART_BUTTON_SIZE - 12
TITLE_WARNING = (
    "WARNING: The song title has been changed. After closing the program, please rename the "
    "file and its parent folder accordingly, or use Export folder to generate a correctly named one."
)


class MetadataTab(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent, padding=12)

        self.title_var = tk.StringVar(self, value="")
        self.artist_var = tk.StringVar(self, value="")
        self.album_var = tk.StringVar(self, value="")
        self.creator_var = tk.StringVar(self, value="")
        self.genre_var = tk.StringVar(self, value="")
        self.complexity_var = tk.StringVar(self, value="0")
        self.album_art_path = None
        self._album_art_preview = None

        self.columnconfigure((1, 4), weight=1, uniform="metadata_entries")
        self.columnconfigure(2, minsize=20)
        self.rowconfigure(3, weight=1)
        self._build_fields()
        self._build_description_area()

    def _build_fields(self):
        field_rows = (
            (("Title", self.title_var), ("Artist", self.artist_var)),
            (("Album", self.album_var), ("Creator", self.creator_var)),
            (("Genre", self.genre_var), ("Complexity", self.complexity_var)),
        )
        for row, field_pair in enumerate(field_rows):
            for column, (label, variable) in zip((0, 3), field_pair):
                ttk.Label(self, text=label).grid(
                    row=row, column=column, sticky="w", padx=(0, 8), pady=(0, 8)
                )
                if variable is self.complexity_var:
                    self.complexity_input = ttk.Combobox(
                        self,
                        textvariable=variable,
                        values=tuple(range(6)),
                        state="readonly",
                        width=1,
                    )
                    field = self.complexity_input
                else:
                    field = ttk.Entry(self, textvariable=variable, width=1)
                field.grid(row=row, column=column + 1, sticky="ew", pady=(0, 8))

    def _build_description_area(self):
        ttk.Label(self, text="Description").grid(
            row=3, column=0, sticky="nw", padx=(0, 8), pady=(3, 0)
        )
        description_area = ttk.Frame(self)
        description_area.grid(row=3, column=1, columnspan=4, sticky="nsew")
        description_area.columnconfigure(0, weight=1)
        description_area.rowconfigure(0, weight=1)

        self.description_text = tk.Text(
            description_area,
            width=1,
            height=1,
            wrap="word",
            font="TkDefaultFont",
            padx=3,
            pady=3,
        )
        self.description_text.grid(row=0, column=0, sticky="nsew")

        album_art_controls = ttk.Frame(description_area)
        album_art_controls.grid(row=0, column=1, sticky="n", padx=(8, 0))
        art_button_slot = ttk.Frame(
            album_art_controls, width=ALBUM_ART_BUTTON_SIZE, height=ALBUM_ART_BUTTON_SIZE
        )
        art_button_slot.pack()
        art_button_slot.pack_propagate(False)
        self.album_art_button = ttk.Button(
            art_button_slot, text="Album art", command=self._choose_album_art
        )
        self.album_art_button.pack(fill="both", expand=True)
        self.clear_album_art_button = ttk.Button(
            album_art_controls, text="Clear", command=self._clear_album_art, state="disabled"
        )
        self.clear_album_art_button.pack(fill="x", pady=(6, 0))

    def load_settings(self, metadata, folder):
        self.title_var.set(metadata.get("title", ""))
        self.artist_var.set(metadata.get("artist", ""))
        self.album_var.set(metadata.get("albumName", ""))
        self.creator_var.set(metadata.get("creator", ""))
        self.genre_var.set(", ".join(metadata.get("genres", [])))
        self.complexity_var.set(str(int(metadata.get("complexity", 0))))
        self.description_text.delete("1.0", tk.END)
        self.description_text.insert("1.0", metadata.get("description", ""))
        self.description_text.yview_moveto(0)
        self._clear_album_art()
        path = asset_path(folder, metadata.get("coverImagePath", ""))
        if path:
            self._set_album_art(path, from_chart=True)

    def _choose_album_art(self):
        path = filedialog.askopenfilename(
            parent=self,
            title="Select Album Art",
            filetypes=[("PNG and JPEG images", ("*.png", "*.jpg", "*.jpeg"))],
        )
        if path:
            self._set_album_art(path)

    def _set_album_art(self, path, *, from_chart=False):
        try:
            with Image.open(path, formats=("PNG", "JPEG")) as source:
                thumbnail = ImageOps.exif_transpose(source).convert("RGBA")
                thumbnail.thumbnail(
                    (ALBUM_ART_PREVIEW_SIZE, ALBUM_ART_PREVIEW_SIZE), Image.Resampling.LANCZOS
                )
                preview = ImageTk.PhotoImage(thumbnail, master=self)
        except (OSError, ValueError, Image.DecompressionBombError):
            if from_chart:
                # Keep the reference even if the image isn't available locally.
                self.album_art_path = path
                self.album_art_button.configure(text=Path(path).name)
                self.clear_album_art_button.state(["!disabled"])
                return
            messagebox.showerror(
                "Album Art",
                "The selected file could not be opened as a PNG or JPEG image.",
                parent=self,
            )
            return

        self.album_art_button.configure(image=preview, text="")
        self._album_art_preview = preview
        self.album_art_path = path
        self.clear_album_art_button.state(["!disabled"])

    def _clear_album_art(self):
        self.album_art_button.configure(image="", text="Album art")
        self._album_art_preview = None
        self.album_art_path = None
        self.clear_album_art_button.state(["disabled"])


class Mid2RlrrApp(tk.Tk):
    def __init__(self, *, show_fps=False):
        super().__init__()
        self.title(APP_TITLE)
        with Image.open(Path(__file__).parent / "assets" / "icon.png") as icon:
            self.iconphoto(True, *(
                ImageTk.PhotoImage(icon.resize((size, size), Image.Resampling.LANCZOS), master=self)
                for size in (256, 64, 48, 32, 16)
            ))
        self.chart_path = None
        self.opened_chart = None
        self._saved_tracks = []
        self._exporting = False
        self._export_pool = ThreadPoolExecutor(max_workers=1)
        self.geometry("696x331")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        self._build_menu()
        self._build_tabs(show_fps)
        self._build_footer()
        self.update_idletasks()
        self.minsize(max(500, self.winfo_reqwidth()), max(300, self.winfo_reqheight()))

    def _build_menu(self):
        self.menu_bar = tk.Menu(self, tearoff=False)
        self.file_menu = tk.Menu(self.menu_bar, tearoff=False)
        self.file_menu.add_command(label="New", command=self._new)
        self.file_menu.add_command(label="Open", command=self._open)
        self.file_menu.add_separator()
        self.file_menu.add_command(label="Export MIDI", state="disabled", command=self._export_midi)
        self.file_menu.add_separator()
        self.file_menu.add_command(label="Exit", command=self.destroy)
        self.menu_bar.add_cascade(label="File", menu=self.file_menu)
        self.configure(menu=self.menu_bar)

    def _new(self):
        self._load_project(None, None)

    def _open(self):
        path = filedialog.askopenfilename(
            parent=self, title="Open", filetypes=[("Paradiddle charts", "*.rlrr")]
        )
        if not path:
            return
        try:
            chart = load_chart(path)
        except (OSError, ValueError, OverflowError, RecursionError) as error:
            messagebox.showerror(
                "Open", "Could not open the selected chart.", detail=str(error), parent=self
            )
            return
        self._load_project(Path(path), chart)

    def _load_project(self, path, chart):
        self.chart_preview_tab.reset()
        data = chart or {}
        folder = path.parent if path else None
        self.metadata_tab.load_settings(data.get("recordingMetadata", {}), folder)
        self.audio_tab.load_settings(data.get("audioFileData", {}), folder)
        self.drumkit_tab.set_instruments(deepcopy(data.get("instruments", [])))
        self.midi_tab.load_settings(data.get("highwaySettings", {}), path.name if path else "")
        self.notebook.select(self.metadata_tab)
        tracks = self.audio_tab.song_tracks.paths + self.audio_tab.drum_tracks.paths
        self._set_active_chart(path, chart, tracks)

    def _set_active_chart(self, path, chart, tracks):
        """Set the Update target without reloading the tabs or unloading the MIDI."""
        self.chart_path = path
        self.opened_chart = chart
        self._saved_tracks = tracks
        self.title(f"{APP_TITLE} - {path.name}" if path else APP_TITLE)
        self.update_rlrr_button.state(["!disabled" if path else "disabled"])
        self._update_export_midi()

    def _build_tabs(self, show_fps):
        self.notebook = ttk.Notebook(self)
        self.notebook.grid(row=0, column=0, sticky="nsew", padx=12, pady=(12, 8))

        self.metadata_tab = MetadataTab(self.notebook)
        self.audio_tab = AudioTab(self.notebook)
        self.drumkit_tab = DrumkitTab(self.notebook)
        self.midi_tab = MidiTab(self.notebook, self.drumkit_tab)
        self.midi_tab.midi_path_var.trace_add("write", self._update_export_midi)
        self.chart_preview_tab = ChartPreviewTab(self.notebook, self._preview_source, show_fps=show_fps)

        self.notebook.add(self.metadata_tab, text="Metadata")
        self.notebook.add(self.audio_tab, text="Audio")
        self.notebook.add(self.drumkit_tab, text="Drumkit")
        self.notebook.add(self.midi_tab, text="MIDI")
        self.notebook.add(self.chart_preview_tab, text="Chart Preview")
        self.notebook.enable_traversal()

    def _build_chart(self):
        return build_chart(
            self.metadata_tab, self.audio_tab, self.drumkit_tab, self.midi_tab,
            self.opened_chart, authoring_tool=APP_TITLE
        )

    def _preview_source(self):
        if self.opened_chart is None and self.midi_tab.midi_file is None:
            raise ValueError("Open a .rlrr chart or load a drumkit and MIDI track to preview.")
        audio = self.audio_tab
        chart, _ = self._build_chart()
        return chart, audio.song_tracks.paths + audio.drum_tracks.paths

    def _build_footer(self):
        footer = ttk.Frame(self)
        footer.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 12))
        footer.columnconfigure(0, weight=1)

        self.import_drumkit_button = ttk.Button(
            footer, text="Import Drumkit", command=self.drumkit_tab.choose_drumkit
        )
        self.import_drumkit_button.grid(row=0, column=0, sticky="w")
        preview = self.chart_preview_tab
        self.preview_volume = ttk.Frame(footer)
        self.preview_volume.grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Label(self.preview_volume, text="Volume").pack(side="left")
        ttk.Label(self.preview_volume, textvariable=preview.volume_text, width=5, anchor="e").pack(side="right")
        self.volume_slider = ttk.Scale(
            self.preview_volume, from_=0, to=100, length=140, variable=preview.volume
        )
        self.volume_slider.pack(side="left", fill="x", expand=True, padx=(6, 0))
        self.notebook.bind("<<NotebookTabChanged>>", self._update_footer)
        self._update_footer()

        self.export_folder_button = ttk.Button(
            footer, text="Export folder", width=12, command=lambda: self._export(folder=True)
        )
        self.export_folder_button.grid(row=0, column=1, padx=(0, 8))

        self.export_rlrr_button = ttk.Button(
            footer, text="Export .rlrr", width=12, command=self._export
        )
        self.export_rlrr_button.grid(row=0, column=2, padx=(0, 8))

        self.update_rlrr_button = ttk.Button(
            footer, text="Update .rlrr", width=12, state="disabled",
            command=lambda: self._export(update=True)
        )
        self.update_rlrr_button.grid(row=0, column=3)

    def _update_footer(self, _event=None):
        selected = self.notebook.select()
        for tab, control in ((self.drumkit_tab, self.import_drumkit_button),
                             (self.chart_preview_tab, self.preview_volume)):
            if selected == str(tab):
                control.grid()
            else:
                control.grid_remove()

    def _can_export_midi(self):
        return self.chart_path is not None and self.midi_tab.midi_file is None and not self._exporting

    def _update_export_midi(self, *_args):
        state = "normal" if self._can_export_midi() else "disabled"
        self.file_menu.entryconfigure("Export MIDI", state=state)

    def _export_midi(self):
        if not self._can_export_midi():
            return
        path = filedialog.asksaveasfilename(
            parent=self, title="Export MIDI", initialdir=str(self.chart_path.parent),
            initialfile=self.chart_path.with_suffix(".mid").name, defaultextension=".mid",
            filetypes=[("MIDI files", ("*.mid", "*.midi"))]
        )
        if not path:
            return
        try:
            save_midi(path, self.opened_chart, self.drumkit_tab.instruments, self.chart_path.stem)
        except (OSError, ValueError, OverflowError) as error:
            messagebox.showerror("Export MIDI", str(error), parent=self)

    def _set_exporting(self, busy):
        self._exporting = busy
        self._update_export_midi()
        for item in ("New", "Open"):
            self.file_menu.entryconfigure(item, state="disabled" if busy else "normal")
        for button in (self.export_folder_button, self.export_rlrr_button):
            button.state(["disabled" if busy else "!disabled"])
        self.update_rlrr_button.state(["disabled" if busy or self.chart_path is None else "!disabled"])

    def _export(self, *, folder=False, update=False):
        button = self.export_folder_button if folder else self.export_rlrr_button
        if update:
            if self.chart_path is None:
                return
            button = self.update_rlrr_button
        label = button.cget("text")
        audio = self.audio_tab
        paths = audio.song_tracks.paths + audio.drum_tracks.paths
        mode = audio.preview_mode_var.get()
        try:
            chart, warnings = self._build_chart()
            title = chart["recordingMetadata"]["title"]
            filename = suggested_filename(title, self.midi_tab.difficulty_var.get())
            save = save_chart
            if update:
                destination = self.chart_path
            elif folder:
                parent = filedialog.askdirectory(parent=self, title=label, mustexist=True)
                if not parent:
                    return
                destination = Path(parent) / song_folder_name(title) / filename
                check_new_folder(destination.parent)
                assets = []
                if self.metadata_tab.album_art_path:
                    assets.append(self.metadata_tab.album_art_path)
                if mode == "file":
                    assets.append(audio.preview_file_var.get())
                if self.chart_path:
                    assets.extend(
                        asset_path(self.chart_path.parent, name)
                        for name in chart["audioFileData"]["spectrogramTracks"] if name
                    )
                save = partial(save_folder, assets=assets)
            else:
                path = filedialog.asksaveasfilename(
                    parent=self, title=label, initialfile=filename,
                    defaultextension=".rlrr", filetypes=[("Paradiddle charts", "*.rlrr")]
                )
                if not path:
                    return
                destination = Path(path)
                if destination.suffix.lower() != ".rlrr":
                    raise ValueError("Choose a filename ending in .rlrr.")

            preview_start = None
            if mode == "timestamp":
                preview = destination.with_name(PREVIEW_NAME)
                if folder or not preview.exists() or messagebox.askyesno(
                    label, f"{PREVIEW_NAME} already exists. Overwrite it?",
                    detail="Choose No to save the chart with the existing preview.", parent=self
                ):
                    preview_start = parse_timestamp(audio.preview_timestamp_var.get())
                    if not paths:
                        raise ValueError("Add a song or drum track to generate a preview.")
        except (OSError, ValueError) as error:
            messagebox.showerror(label, str(error), parent=self)
            return

        # Metadata edits can reuse the saved duration even when the audio is offline.
        reuse_length = (
            self.opened_chart is not None and paths == self._saved_tracks
            and "length" in self.opened_chart["recordingMetadata"]
            and not folder and preview_start is None
        )
        self._set_exporting(True)
        button.configure(text="Exporting...")
        job = self._export_pool.submit(
            save, destination, chart, [] if reuse_length else paths, preview_start
        )

        def check_result():
            if job.done():
                self._finish_export(job, warnings, button, label, destination, chart, paths)
            else:
                self.after(80, check_result)

        self.after(80, check_result)

    def _finish_export(self, job, warnings, button, label, destination, chart, paths):
        button.configure(text=label)
        self._set_exporting(False)
        try:
            job.result()
        except (OSError, ValueError) as error:
            messagebox.showerror(label, str(error), parent=self)
            return
        # The first export starts editing the saved chart. Later exports can be copies.
        if self.chart_path is None or destination == self.chart_path:
            previous = self.opened_chart
            self._set_active_chart(destination, chart, paths)
            if button is self.update_rlrr_button:
                if chart["recordingMetadata"]["title"] != previous["recordingMetadata"].get("title", ""):
                    messagebox.showwarning(label, TITLE_WARNING, parent=self)
        if warnings:
            messagebox.showwarning(
                label, "Chart saved with MIDI mapping warnings.",
                detail="\n".join(warnings), parent=self
            )


if __name__ == "__main__":
    Mid2RlrrApp(show_fps="--fps" in sys.argv[1:]).mainloop()
