import math
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from rlrr_import import load_instruments


def _decimal(value, places=4):
    text = f"{value:.{places}f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _readonly(parent, text, width):
    field = ttk.Entry(parent, width=width, takefocus=False)
    field.insert(0, text)
    field.state(["readonly"])
    return field


class _NumberEntry(ttk.Entry):
    def __init__(self, parent, value, width, on_change, *, integer=False, maximum=None):
        super().__init__(parent, width=width)
        self._integer = integer
        self._maximum = maximum
        self._on_change = on_change
        self._saved = str(value) if integer else _decimal(value)
        self.insert(0, self._saved)
        self.configure(validate="key", validatecommand=(self.register(self._valid), "%P"))
        self.bind("<FocusOut>", self._commit)
        # The next tab can read the kit before Tk delivers FocusOut.
        self.bind("<Unmap>", self._commit)
        self.bind("<Return>", self._commit)
        self.bind("<Escape>", self._restore)

    def _valid(self, text):
        if not text or (text == "-" and self._maximum is None):
            return True
        if not self._integer and (text == "." or (text == "-." and self._maximum is None)):
            return True
        try:
            if any(c not in "-0123456789." for c in text):
                return False
            value = int(text) if self._integer else float(text)
            return math.isfinite(value) and (self._maximum is None or 0 <= value <= self._maximum)
        except (ValueError, OverflowError):
            return False

    def _commit(self, _event):
        text = self.get()
        if text == self._saved:
            return
        if text not in ("", "-", ".", "-."):
            value = int(text) if self._integer else float(text)
            self._on_change(value)
            self._saved = str(value) if self._integer else text
        self._restore()

    def _restore(self, _event=None):
        self.delete(0, tk.END)
        self.insert(0, self._saved)


class _InstrumentRow(ttk.Frame):
    def __init__(self, parent, piece, move, reveal):
        super().__init__(parent)
        self.piece = piece
        self._reveal = reveal
        self.columnconfigure((1, 2), weight=1, uniform="names")
        self.toggle = ttk.Button(self, text="▶", width=2, command=self._toggle_details)
        self.toggle.grid(row=0, column=0, padx=(0, 4))
        for column, key in enumerate(("class", "overrideData"), start=1):
            _readonly(self, piece[key], 1).grid(row=0, column=column, sticky="ew", padx=(0, 4))

        self.fields = ttk.Frame(self)
        self.fields.grid(row=0, column=3, sticky="w")
        self._field("ID", int(piece["name"].rsplit("_", 1)[1]), 4, self._set_id, integer=True)
        self._field("Pitch", piece["pitchMultiplier"], 7, self._set_pitch)
        self._field("Vol", piece["volumeMultiplier"], 7, self._set_volume, maximum=1)
        if "defaultKickVelocityScalar" in piece:
            self._field(
                "Kick Vel", round(piece["defaultKickVelocityScalar"] * 127), 4,
                self._set_velocity, integer=True, maximum=127
            )

        self.up = ttk.Button(self, text="▲", width=2, command=lambda: move(self, -1))
        self.down = ttk.Button(self, text="▼", width=2, command=lambda: move(self, 1))
        self.up.grid(row=0, column=4, padx=(4, 2))
        self.down.grid(row=0, column=5)
        self.details = ttk.Frame(self)
        self.details.grid(row=2, column=0, columnspan=6, sticky="ew", pady=(3, 0))
        self.details.grid_remove()
        ttk.Separator(self).grid(row=3, column=0, columnspan=6, sticky="ew", pady=3)

    def _field(self, label, value, width, setter, **options):
        ttk.Label(self.fields, text=label).pack(side="left", padx=(5, 3))
        _NumberEntry(self.fields, value, width, setter, **options).pack(side="left")

    def _set_id(self, value):
        self.piece["name"] = f"{self.piece['class']}_{value}"

    def _set_pitch(self, value):
        self.piece["pitchMultiplier"] = value

    def _set_volume(self, value):
        self.piece["volumeMultiplier"] = value

    def _set_velocity(self, value):
        self.piece["defaultKickVelocityScalar"] = value / 127

    def fit_fields(self, width):
        self.columnconfigure(3, minsize=width)
        if not width:
            self.fields.grid(row=1, column=0, columnspan=6, pady=(3, 0))
        else:
            self.fields.grid(row=0, column=3, columnspan=1, pady=0)

    def _toggle_details(self):
        if self.details.winfo_manager():
            self.details.grid_remove()
            self.toggle.configure(text="▶")
            return
        if not self.details.winfo_children():
            for key in ("location", "scale"):
                group = ttk.Frame(self.details)
                ttk.Label(group, text=key.title()).pack(side="left", padx=(0, 4))
                for value in self.piece[key]:
                    _readonly(group, _decimal(value, 2), 7).pack(side="left", padx=(0, 3))
            self._build_notes()
            self.details.bind("<Configure>", self._wrap_details)
        self.details.grid()
        self.toggle.configure(text="▼")
        self._reveal(self)

    def _build_notes(self):
        # Keep the two read-only coordinate groups when rebuilding the MIDI fields.
        for child in self.details.winfo_children()[2:]:
            child.destroy()
        notes = self.piece["midiNotes"]
        for index, note in enumerate(notes):
            group = ttk.Frame(self.details)
            if index == 0:
                ttk.Label(group, text="MIDI IDs").pack(side="left", padx=(0, 4))
            entry = _NumberEntry(
                group, note, 4, lambda value, i=index: self._set_note(i, value),
                integer=True, maximum=127
            )
            entry.pack(side="left")
            ttk.Button(
                group, text="−", width=2, command=lambda i=index: self._remove_note(i),
                state="disabled" if len(notes) == 1 else "normal"
            ).pack(side="left", padx=(2, 0))
        ttk.Button(self.details, text="+", width=2, command=self._add_note)
        self.after_idle(self._wrap_details)
        return entry

    def _set_note(self, index, value):
        self.piece["midiNotes"][index] = value

    def _add_note(self):
        self.piece["midiNotes"].append(0)
        entry = self._build_notes()
        entry.focus_set()
        entry.selection_range(0, tk.END)
        self._reveal(entry)

    def _remove_note(self, index):
        notes = self.piece["midiNotes"]
        if len(notes) > 1:
            notes.pop(index)
            self._build_notes()

    def _wrap_details(self, _event=None):
        width = self.details.winfo_width()
        row = x = 0
        for group in self.details.winfo_children():
            if x and x + group.winfo_reqwidth() > width:
                row += 1
                x = 0
            group.grid(row=row, column=0, sticky="w", padx=(x, 0), pady=(0, 2))
            x += group.winfo_reqwidth() + 6


class DrumkitTab(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent, padding=8)
        self.rows = []
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.empty = ttk.Label(self, text="Import a drumkit (.rlrr) to edit its instruments.")
        self.empty.grid(row=0, column=0)

        self.canvas = tk.Canvas(
            self, width=1, height=1, highlightthickness=0,
            background=ttk.Style(self).lookup("TFrame", "background")
        )
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.list_frame = ttk.Frame(self.canvas)
        self.list_frame.columnconfigure(0, weight=1)
        self.window = self.canvas.create_window(0, 0, anchor="nw", window=self.list_frame)
        self.list_frame.bind("<Configure>", self._resize_list)
        # Tk unmaps the list instead of resizing it if shorter rows put it above the viewport.
        self.list_frame.bind("<Unmap>", self._resize_list)
        self.canvas.bind("<Configure>", self._resize_list)
        top = self.winfo_toplevel()
        top.bind("<MouseWheel>", self._scroll, add="+")
        top.bind("<FocusIn>", self._show_focused, add="+")

    @property
    def instruments(self):
        return [row.piece for row in self.rows]

    def choose_drumkit(self):
        path = filedialog.askopenfilename(
            parent=self, title="Import Drumkit", filetypes=[("Paradiddle files", "*.rlrr")]
        )
        if not path:
            return
        try:
            if Path(path).suffix.lower() != ".rlrr":
                raise ValueError("Choose a .rlrr file.")
            instruments = load_instruments(path)
        except (OSError, ValueError, OverflowError, RecursionError) as error:
            messagebox.showerror(
                "Import Drumkit", "Could not import the selected drumkit.",
                detail=str(error), parent=self
            )
            return

        self.set_instruments(instruments)

    def set_instruments(self, instruments):
        for row in self.rows:
            row.destroy()
        if not instruments:
            self.rows = []
            self.canvas.grid_remove()
            self.scrollbar.grid_remove()
            self.empty.grid()
            return
        self.empty.grid_remove()
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.rows = [
            _InstrumentRow(self.list_frame, piece, self._move, self._reveal)
            for piece in instruments
        ]
        self._layout_rows()
        self.after_idle(self._fit_fields)
        self.canvas.yview_moveto(0)

    def _layout_rows(self):
        for index, row in enumerate(self.rows):
            row.grid(row=index, column=0, sticky="ew")
            row.up.state(["disabled" if index == 0 else "!disabled"])
            row.down.state(["disabled" if index == len(self.rows) - 1 else "!disabled"])

    def _move(self, row, offset):
        index = self.rows.index(row)
        target = index + offset
        if 0 <= target < len(self.rows):
            self.rows[index], self.rows[target] = self.rows[target], self.rows[index]
            self._layout_rows()
            self._reveal(row)

    def _fit_fields(self):
        if not self.rows:
            return
        # Align all columns, including rows with the extra kick velocity field.
        width = max(row.fields.winfo_reqwidth() for row in self.rows)
        if self.canvas.winfo_width() < width + 3 * self.rows[0].up.winfo_reqwidth() + 180:
            width = 0
        for row in self.rows:
            row.fit_fields(width)

    def _resize_list(self, event):
        if not self.rows:
            return
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if event.widget == self.canvas:
            self.canvas.itemconfigure(self.window, width=width)
            self._fit_fields()
        content = self.list_frame.winfo_reqheight()
        self.canvas.configure(scrollregion=(0, 0, width, content))
        if content > height:
            self.scrollbar.grid(row=0, column=1, sticky="ns", padx=(4, 0))
        else:
            self.scrollbar.grid_remove()

    def _scroll(self, event):
        if str(event.widget).startswith(str(self) + ".") and self.scrollbar.winfo_ismapped():
            self.canvas.yview_scroll(-int(event.delta / 120), "units")

    def _show_focused(self, event):
        if str(event.widget).startswith(str(self.list_frame) + "."):
            self._reveal(event.widget)

    def _reveal(self, widget):
        self.update_idletasks()
        if not widget.winfo_exists() or not self.scrollbar.winfo_ismapped():
            return
        top = widget.winfo_rooty() - self.canvas.winfo_rooty()
        bottom = top + widget.winfo_height()
        height = self.canvas.winfo_height()
        if top < 0 or bottom > height:
            delta = top if top < 0 or widget.winfo_height() > height else bottom - height
            self.canvas.yview_moveto((self.canvas.canvasy(0) + delta) / self.list_frame.winfo_height())
