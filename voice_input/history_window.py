"""Browse, copy, and delete previously completed dictations."""

import logging
import sqlite3
import sys
import tkinter as tk
from tkinter import messagebox
from typing import Callable

from .desktop_art import (
    AMBER, BACKGROUND, BORDER, FONT, LAVENDER, MINT, MUTED, PANEL, TEXT,
    CanvasButton, brand, scroll_track,
)
from .history import HistoryEntry, TranscriptHistory

if sys.platform == "win32":
    from .windows_focus import activate_window


class HistoryWindow:
    def __init__(self, root: tk.Tk, history: TranscriptHistory, close: Callable[[], None]):
        self.root = root
        self.history = history
        self.entries: list[HistoryEntry] = []
        self.window = tk.Toplevel(root, background=BACKGROUND)
        self.window.title("Sayso — History")
        self.window.geometry("740x520")
        self.window.minsize(440, 350)
        self.window.protocol("WM_DELETE_WINDOW", close)
        self.window.bind("<Escape>", lambda _event: close())
        brand(self.window, "DICTATION HISTORY")

        actions = tk.Frame(self.window, background=BACKGROUND)
        actions.pack(side="bottom", fill="x", padx=24, pady=(12, 18))
        self.notice = tk.Label(actions, background=BACKGROUND, foreground=MUTED, font=(FONT, -13))
        self.notice.pack(anchor="w", pady=(0, 4))
        self.copy_button = CanvasButton(actions, "Copy transcript", self.copy, width=150, primary=True)
        self.copy_button.canvas.pack(side="left")
        self.delete_button = CanvasButton(actions, "Delete", self.delete_selection, width=82)
        self.delete_button.configure(enabled=False)
        self.delete_button.canvas.pack(side="left", padx=(8, 0))
        CanvasButton(actions, "Close", close, width=82).canvas.pack(side="right")

        list_panel = tk.Frame(self.window, background=PANEL)
        list_panel.pack(fill="x", padx=24, pady=(0, 12))
        palette = dict(
            background=PANEL, foreground=TEXT, selectbackground="#7047a2", selectforeground=TEXT,
            exportselection=False, relief="flat", borderwidth=0, highlightthickness=1,
            highlightbackground=BORDER, highlightcolor=LAVENDER,
        )
        self.listbox = tk.Listbox(list_panel, height=6, font=(FONT, -14), **palette)
        scroll_track(list_panel, self.listbox).pack(side="right", fill="y", padx=(4, 8), pady=6)
        self.listbox.pack(side="left", fill="both", expand=True)
        self.listbox.bind("<<ListboxSelect>>", self.show_selection)

        transcript_panel = tk.Frame(self.window, background=PANEL)
        transcript_panel.pack(fill="both", expand=True, padx=24)
        self.text = tk.Text(
            transcript_panel, wrap="word", state="disabled", takefocus=True, padx=12, pady=8,
            inactiveselectbackground="#523773", font=(FONT, -16), **palette,
        )
        scroll_track(transcript_panel, self.text).pack(side="right", fill="y", padx=(4, 8), pady=6)
        self.text.pack(side="left", fill="both", expand=True)

    def show(self) -> None:
        self.refresh()
        self.window.deiconify()
        self.window.lift()
        self.listbox.focus_set()
        if sys.platform == "win32":
            activate_window(self.window.winfo_id())

    def refresh(self) -> None:
        selection = self.listbox.curselection()
        selected_id = self.entries[selection[0]].id if selection else None
        self.listbox.delete(0, "end")
        try:
            self.entries = self.history.entries()
        except (OSError, sqlite3.Error):
            logging.getLogger(__name__).warning("Could not load dictation history.", exc_info=True)
            self.entries = []
            self.set_text(None, "Could not load history.", AMBER)
            return

        if not self.entries:
            self.set_text(None, "No dictations saved yet.")
            return
        labels = [
            f"{entry.created_at.astimezone():%Y-%m-%d %H:%M:%S}   ·   {' '.join(entry.preview.split())}"
            for entry in self.entries
        ]
        self.listbox.insert("end", *labels)
        index = next((i for i, entry in enumerate(self.entries) if entry.id == selected_id), 0)
        self.listbox.selection_set(index)
        self.listbox.activate(index)
        self.listbox.see(index)
        self.show_selection()

    def show_selection(self, _event: tk.Event | None = None) -> None:
        selection = self.listbox.curselection()
        if not selection:
            self.set_text(None, "Select a transcript to view it.")
            return
        try:
            text = self.history.text(self.entries[selection[0]].id)
        except (OSError, sqlite3.Error):
            logging.getLogger(__name__).warning("Could not load the saved transcript.", exc_info=True)
            self.set_text(None, "Could not load the saved transcript.", AMBER)
            return
        self.set_text(text, "" if text is not None else "This transcript is no longer in history.")

    def set_text(self, text: str | None, message: str, color: str = MUTED) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        if text is not None:
            self.text.insert("1.0", text.replace("\r\n", "\n").replace("\r", "\n"))
        self.text.configure(state="disabled")
        self.copy_button.configure(enabled=text is not None)
        self.delete_button.configure(enabled=text is not None)
        self.notice.configure(text=message, foreground=color)

    def delete_selection(self) -> None:
        selection = self.listbox.curselection()
        if not selection:
            return
        entry = self.entries[selection[0]]
        if not messagebox.askyesno(
            "Delete transcript?", "Permanently delete the selected transcript from history?",
            parent=self.window, default=messagebox.NO,
        ):
            return
        try:
            deleted = self.history.delete(entry)
        except (OSError, sqlite3.Error):
            logging.getLogger(__name__).warning("Could not delete the saved transcript.", exc_info=True)
            messagebox.showerror("Delete transcript", "Could not delete the saved transcript.", parent=self.window)
            return
        self.refresh()
        if not deleted:
            messagebox.showinfo("Delete transcript", "This transcript is no longer in history.", parent=self.window)

    def copy(self) -> None:
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.text.get("1.0", "end-1c"))
        except tk.TclError:
            self.notice.configure(text="Clipboard unavailable", foreground=AMBER)
        else:
            self.notice.configure(text="Copied", foreground=MINT)
