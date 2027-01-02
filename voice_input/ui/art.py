"""Custom-drawn Sayso surfaces and controls."""

from pathlib import Path
import sys
import tkinter as tk
from typing import Callable


ASSETS = Path(__file__).resolve().parents[2] / "assets"
BACKGROUND = "#130d22"
PANEL = "#201634"
BORDER = "#403057"
TEXT = "#faf6ff"
MUTED = "#c4b6d8"
LAVENDER = "#c8a7ff"
MINT = "#acf4e7"
AMBER = "#ffcf91"
LIGHT_ON_VIOLET = "#efdefe"
FONT = "Segoe UI" if sys.platform == "win32" else "Helvetica"


def surface(parent, *, width=0, height=0, background=BACKGROUND, **options):
    return tk.Canvas(parent, width=width, height=height, background=background,
                     highlightthickness=0, borderwidth=0, **options)


def rounded(canvas, x0, y0, x1, y1, radius, **options):
    return canvas.create_polygon(
        x0, y0 + radius, x0, y0, x0 + radius, y0, x1 - radius, y0,
        x1, y0, x1, y0 + radius, x1, y1 - radius, x1, y1,
        x1 - radius, y1, x0 + radius, y1, x0, y1, x0, y1 - radius,
        smooth=True, splinesteps=16, **options,
    )


def label(canvas, x, y, text, *, size=14, color=TEXT, bold=False, anchor="nw", **options):
    return canvas.create_text(
        x, y, text=text, fill=color, anchor=anchor,
        font=(FONT, -size, "bold" if bold else "normal"), **options,
    )


def brand(parent, section):
    header = surface(parent, height=48)
    header.logo = tk.PhotoImage(master=header, file=str(ASSETS / "sayso.png")).subsample(12)
    header.create_image(0, 3, image=header.logo, anchor="nw")
    label(header, 54, 2, "Sayso", size=23, bold=True)
    label(header, 55, 30, section, size=10, color=LAVENDER, bold=True)
    header.pack(fill="x", padx=24, pady=(18, 12))


def ripple(canvas, x, y, color=MINT):
    for radius in (55, 43, 31):
        canvas.create_oval(x - radius, y - radius, x + radius, y + radius,
                           outline="#9b71dc")
    for offset, height in zip(range(-20, 21, 8), (10, 22, 36, 24, 16, 9)):
        canvas.create_line(x + offset, y - height / 2, x + offset, y + height / 2,
                           fill=color, width=4, capstyle="round", tags="signal")
    canvas.create_oval(x + 39, y - 42, x + 47, y - 34, fill=color, outline="", tags="signal")


class CanvasButton:
    """A drawn button with pointer capture and standard keyboard traversal."""

    def __init__(self, parent, text, command: Callable[[], None], *, width=108, primary=False):
        self.canvas = surface(parent, width=width, height=42, takefocus=True, cursor="hand2")
        self.command = command
        self.primary = primary
        self.enabled = True
        self.hover = self.focused = self.armed = False
        self.body = rounded(self.canvas, 2, 2, width - 2, 40, 11)
        self.caption = label(self.canvas, width / 2, 21, text, anchor="center", bold=True)
        self.canvas.bind("<Enter>", lambda _: self._set("hover", True))
        self.canvas.bind("<Leave>", lambda _: self._set("hover", False))
        self.canvas.bind("<FocusIn>", lambda _: self._set("focused", True))
        self.canvas.bind("<FocusOut>", lambda _: self._set("focused", False))
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        for key in ("space", "Return"):
            self.canvas.bind(f"<KeyRelease-{key}>", self._activate)
        self._paint()

    def configure(self, *, enabled=True, text=None):
        self.enabled = enabled
        if not enabled:
            self.armed = False
        self.canvas.configure(takefocus=enabled, cursor="hand2" if enabled else "")
        if text is not None:
            self.canvas.itemconfigure(self.caption, text=text)
        self._paint()

    def _set(self, attribute, value):
        setattr(self, attribute, value)
        self._paint()

    def _press(self, _event):
        if self.enabled:
            self.canvas.focus_set()
            self._set("armed", True)

    def _release(self, event):
        armed = self.armed
        self._set("armed", False)
        if armed and 0 <= event.x < self.canvas.winfo_width() and 0 <= event.y < self.canvas.winfo_height():
            self._activate(event)

    def _activate(self, _event):
        if self.enabled:
            self.command()
        return "break"

    def _paint(self):
        if not self.enabled:
            fill, ink = PANEL, "#a394b9"
        elif self.primary:
            fill, ink = ("#80d8ca" if self.armed and self.hover else
                         "#d5fff6" if self.hover else MINT), BACKGROUND
        else:
            fill, ink = ("#37224e" if self.armed and self.hover else
                         "#382954" if self.hover else PANEL), TEXT
        self.canvas.itemconfigure(self.body, fill=fill, outline=LAVENDER if self.focused else BORDER,
                                  width=2 if self.focused else 1)
        self.canvas.itemconfigure(self.caption, fill=ink)


class ProgressTrack:
    def __init__(self, parent, width):
        self.canvas = surface(parent, width=width, height=10, background=PANEL)
        self.width = width
        self.position = 0
        self.task = None
        self.fraction = None
        rounded(self.canvas, 0, 0, width, 10, 5, fill=BORDER)
        self.canvas.bind("<Map>", self._schedule)
        self.canvas.bind("<Unmap>", self.stop)
        self._paint()

    def set_fraction(self, fraction: float | None):
        self.fraction = fraction
        self.stop()
        self._paint()
        if self.canvas.winfo_ismapped():
            self._schedule()

    def _schedule(self, _event=None):
        if self.fraction is None and self.task is None:
            self.task = self.canvas.after(35, self._tick)

    def _tick(self):
        self.task = None
        self.position = (self.position + 4) % (2 * (self.width - 68))
        self._paint()
        self._schedule()

    def _paint(self):
        self.canvas.delete("progress")
        if self.fraction is None:
            travel = self.width - 68
            x0 = travel - abs(travel - self.position)
            x1 = x0 + 68
        else:
            x0, x1 = 0, self.width * max(0, min(1, self.fraction))
        if x1 > x0:
            rounded(self.canvas, x0, 0, x1, 10, min(5, (x1 - x0) / 2), fill=MINT, tags="progress")

    def stop(self, _event=None):
        if self.task is not None:
            self.canvas.after_cancel(self.task)
            self.task = None


def scroll_track(parent, editor, *, auto_hide=False):
    track = surface(parent, width=12, background=PANEL, cursor="hand2")
    first, last = 0.0, 1.0
    grab_offset = 0.0

    def paint(_event=None):
        height = track.winfo_height()
        track.delete("all")
        rounded(track, 2, 0, 10, height, min(4, height / 2), fill=BORDER)
        top, bottom = first * height, last * height
        if 0 < bottom - top < height:
            rounded(track, 2, top, 10, bottom, min(4, (bottom - top) / 2), fill=LAVENDER)

    def update(start, end):
        nonlocal first, last
        first, last = float(start), float(end)
        paint()
        if auto_hide and editor.winfo_manager() == "pack":
            if first <= 0 and last >= 1:
                track.pack_forget()
            elif not track.winfo_manager():
                track.pack(side="right", fill="y", before=editor)

    def drag(event):
        editor.yview_moveto(event.y / track.winfo_height() - grab_offset)

    def press(event):
        nonlocal grab_offset
        fraction = event.y / track.winfo_height()
        grab_offset = fraction - first if first <= fraction <= last else (last - first) / 2
        drag(event)

    editor.configure(yscrollcommand=update)
    track.bind("<Configure>", paint)
    track.bind("<ButtonPress-1>", press)
    track.bind("<B1-Motion>", drag)
    return track
