"""Tk adapter for the self-contained highway and playback clock."""

import logging
import tkinter as tk
from pathlib import Path
from time import perf_counter
from tkinter import ttk

from PIL import ImageTk

from .audio import Playback
from .highway import BACKGROUND, Highway, LOOKAHEAD
from .timeline import Timeline


def _timestamp(seconds):
    minutes, seconds = divmod(round(abs(seconds), 1), 60)
    return f"{int(minutes)}:{seconds:04.1f}"


class ChartPreviewTab(ttk.Frame):
    def __init__(self, parent, source, *, show_fps=False):
        super().__init__(parent)
        self.source = source
        self.timeline = self.road = self.player = None
        self._timer = self._resize_timer = None
        self._photo = None
        self._gl = None
        self._gl_failed = False
        self._resume = False
        self.position = None
        self.paths = []
        self.muted = tk.BooleanVar(self)
        self.volume = tk.DoubleVar(self, value=100)
        self.volume_text = tk.StringVar(self, value="100%")
        self.volume.trace_add("write", self._update_volume)
        self.cursor = tk.DoubleVar(self)

        self.canvas = tk.Canvas(self, width=1, height=1, bg=BACKGROUND, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.screen = self.canvas.create_image(0, 0)
        self.message = self.canvas.create_text(0, 0, fill="#d7d4df", justify="center")
        self._fps_label = None
        if show_fps:
            self._fps_label = tk.Label(
                self.canvas, text="0 FPS", fg="#00ff00", bg=BACKGROUND, font="TkFixedFont"
            )
            self._fps_label.place(x=6, y=4)
            self._fps_label.bind("<Button-1>", self._toggle)

        controls = ttk.Frame(self, padding=(5, 4))
        controls.pack(fill="x")
        self.play = ttk.Button(controls, text="Play", width=7, command=self._toggle)
        self.play.pack(side="left")
        self.restart = ttk.Button(controls, text="Restart", width=8, command=self._restart)
        self.restart.pack(side="left", padx=(4, 0))
        self.mute = ttk.Checkbutton(controls, text="Mute", variable=self.muted, command=self._update_volume)
        self.mute.pack(side="right")
        self.clock = ttk.Label(controls, width=19, anchor="center")
        self.clock.pack(side="right")
        self.seek = ttk.Scale(controls, variable=self.cursor, command=self._seek)
        self.seek.pack(side="left", fill="x", expand=True, padx=(8, 3))
        self.seek.bind("<Button-1>", self._begin_drag)
        self.seek.bind("<B1-Motion>", self._drag)
        self.seek.bind("<ButtonRelease-1>", self._end_drag)
        self.canvas.bind("<Button-1>", self._toggle)
        self.canvas.bind("<space>", self._toggle)
        self.canvas.bind("<Home>", self._restart)
        self.canvas.bind("<Left>", lambda _: self._seek(self.position - .25) if self.timeline else None)
        self.canvas.bind("<Right>", lambda _: self._seek(self.position + .25) if self.timeline else None)
        self.canvas.bind("<Configure>", self._resize)
        self.bind("<Map>", self._enter)
        self.bind("<Unmap>", self._pause)
        self.bind("<Destroy>", self._pause)

    def reset(self):
        self._pause()
        if self._gl:
            self._gl.destroy()
            self._gl = None
        self.position = None
        self.muted.set(False)
        self.timeline = self.road = self._photo = None
        self.paths = []

    def _enter(self, _event):
        # Snapshot the current inputs on each visit, including unsaved drumkit edits.
        self.road = self.timeline = None
        self._resume = False
        message = ""
        try:
            chart, paths = self.source()
            self.timeline = Timeline(chart)
            self.paths = [path for path in paths if Path(path).is_file()]
        except (ValueError, TypeError, OverflowError, OSError) as error:
            message = str(error)
        self.canvas.itemconfigure(self.message, text=message)
        for control in (self.play, self.restart, self.seek):
            control.state(["!disabled" if self.timeline else "disabled"])
        self.mute.state(["!disabled" if self.timeline and self.paths else "disabled"])
        self.mute.configure(text="Mute" if self.timeline and self.paths else "No audio")
        if self.timeline:
            first = self.timeline.times[0] if self.timeline.times else 1
            self.minimum = -.85 if first < .2 else 0
            self.seek.configure(from_=self.minimum, to=self.timeline.duration)
            if self.position is None:
                # Show the first group of notes even when the song has a long intro.
                self.position = first - .2 if first > LOOKAHEAD else self.minimum
            self.position = min(self.timeline.duration, max(self.minimum, self.position))
        else:
            if self._gl:
                self._gl.place_forget()
            self.canvas.itemconfigure(self.screen, image="")
            self.clock.configure(text="")
            self.cursor.set(0)
        self._resize()

    def _resize(self, _event=None):
        self.width, self.height = self.canvas.winfo_width(), self.canvas.winfo_height()
        for item in (self.screen, self.message):
            self.canvas.coords(item, self.width // 2, self.height // 2)
        self.canvas.itemconfigure(self.message, width=max(1, self.width - 30))
        if self._resize_timer:
            self.after_cancel(self._resize_timer)
        self._resize_timer = self.after(35, self._layout)

    def _layout(self):
        self._resize_timer = None
        if self.timeline and self.width > 1 and self.height > 1:
            self.road = Highway(self.timeline, self.width, self.height)
            self._photo = None
            if not self._gl_failed:
                try:
                    if self._gl is None:
                        from .opengl import GLHighway
                        self._gl = GLHighway(self.canvas, self._fallback)
                        self._gl.bind("<Button-1>", self._toggle)
                        if self._fps_label is not None:
                            self._fps_label.lift()
                    self._gl.road = self.road
                    self._gl.place(relwidth=1, relheight=1)
                except Exception as error:
                    self._fallback(str(error))
                    return
            self._draw()

    def _fallback(self, reason):
        logging.getLogger(__name__).warning("Using software preview because OpenGL failed (%s)", reason)
        self._gl_failed = True
        if self._gl:
            self._gl.destroy()
            self._gl = None
        if self.road:
            self._draw()

    def _draw(self):
        self.cursor.set(self.position)
        elapsed = ("-" if self.position < 0 else "") + _timestamp(self.position)
        self.clock.configure(text=f"{elapsed} / {_timestamp(self.timeline.duration)}")
        if not self.road:
            return
        if self._gl:
            self._gl.position = self.position
            if not self._gl.render():
                return
        else:
            frame = self.road.frame(self.position)
            if self._photo is None:
                self._photo = ImageTk.PhotoImage(frame, master=self.canvas)
                self.canvas.itemconfigure(self.screen, image=self._photo)
            else:
                self._photo.paste(frame)

        if self._fps_label is not None and self.player:
            self._fps_frames += 1
            now = perf_counter()
            elapsed = now - self._fps_start
            if elapsed >= 0.5:
                self._fps_label.configure(text=f"{self._fps_frames / elapsed:.0f} FPS")
                self._fps_start = now
                self._fps_frames = 0

    def _toggle(self, _event=None):
        if not self.timeline:
            return
        self.canvas.focus_set()
        if self.player:
            self._pause()
        else:
            self._start()

    def _start(self):
        if self.position >= self.timeline.duration:
            self.position = self.minimum
        self.player = Playback(self.paths, self.position, volume=self._gain())
        if self._fps_label is not None:
            self._fps_start = perf_counter()
            self._fps_frames = 0
        self.play.configure(text="Pause")
        self._tick()

    def _tick(self):
        self._timer = None
        begin = perf_counter()
        self.position = min(self.timeline.duration, self.player.position)
        if self.player.error and self.paths:
            self.mute.configure(text="Audio unavailable")
            self.mute.state(["disabled"])
            self.paths = []
        self._draw()
        if self.position >= self.timeline.duration:
            self._pause()
        else:
            fps = 120 if self._gl else 60
            delay = max(1, round(1000 * (1 / fps - (perf_counter() - begin))))
            self._timer = self.after(delay, self._tick)

    def _pause(self, _event=None):
        if self._timer:
            self.after_cancel(self._timer)
            self._timer = None
        if self.player:
            self.player.stop()
            self.player = None
            if self.play.winfo_exists():
                self.play.configure(text="Play")
            if self._fps_label is not None and self._fps_label.winfo_exists():
                self._fps_label.configure(text="0 FPS")

    def _gain(self):
        return 0.0 if self.muted.get() else round(self.volume.get()) / 100

    def _update_volume(self, *_args):
        self.volume_text.set(f"{self.volume.get():.0f}%")
        if self.player:
            self.player.volume = self._gain()

    def _restart(self, _event=None):
        if self.timeline:
            self._pause()
            self.position = self.minimum
            self._start()
            self.canvas.focus_set()

    def _seek(self, value):
        if not self.timeline:
            return
        resume = self.player is not None
        self._pause()
        self.position = min(self.timeline.duration, max(self.minimum, float(value)))
        self._draw()
        if resume and self.position < self.timeline.duration:
            self._start()

    def _begin_drag(self, event):
        self._resume = self.player is not None
        self._pause()
        return self._drag(event)

    def _drag(self, event):
        if self.timeline:
            left = self.seek.coords(self.minimum)[0]
            right = self.seek.coords(self.timeline.duration)[0]
            fraction = (event.x - left) / max(1, right - left)
            self._seek(self.minimum + fraction * (self.timeline.duration - self.minimum))
        return "break"

    def _end_drag(self, event):
        self._drag(event)
        if self._resume and self.position < self.timeline.duration:
            self._start()
        self._resume = False
        self.canvas.focus_set()
        return "break"
