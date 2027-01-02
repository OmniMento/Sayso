"""Sayso windows and main-thread event dispatch."""

from concurrent.futures import Future
from functools import partial
import logging
from math import sqrt
from pathlib import Path
from queue import Empty, SimpleQueue
import sqlite3
import sys
from threading import Event, Thread
import tkinter as tk
from tkinter import messagebox
from typing import Callable, TypeVar

from .adapters import (
    ModelSetupProgress, ModelSetupStage, OpenAICleanup, PreparableAsr, WorkError,
    make_asr_adapter, record_wav,
)
from .config import Config, ConfigError, Hotkeys, Shortcut, save_auto_update
from .config_editor import ConfigDocument
from .ui.config_window import ConfigWindow
from .ui.art import (
    AMBER, ASSETS, BACKGROUND, BORDER, FONT, LAVENDER, LIGHT_ON_VIOLET, MINT, MUTED, PANEL, TEXT,
    CanvasButton, ProgressTrack, brand, label, ripple, rounded, scroll_track, surface,
)
from .history import TranscriptHistory, history_path
from .ui.history_window import HistoryWindow
from .hotkeys import on_wayland, start_listener
from .version import version_label
from .workflow import Controller, EventQueue, Pipeline, Prepared, State

if sys.platform == "win32":
    import pywintypes

    from .windows.focus import activate_window, center_window, foreground_window, monitor_work_area, restore_window
    from .windows.tray import WindowsTray

    if getattr(sys, "frozen", False):
        from .windows import updates as windows_updates
        from .windows.portable import user_config_path


class RecordingBorder:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.edges: list[tk.Toplevel] = []

    def show(self) -> None:
        if self.edges:
            return
        width = self.root.winfo_screenwidth()
        height = self.root.winfo_screenheight()
        thickness = 5
        for geometry in (
            f"{width}x{thickness}+0+0",
            f"{width}x{thickness}+0-0",
            f"{thickness}x{height}+0+0",
            f"{thickness}x{height}-0+0",
        ):
            edge = tk.Toplevel(self.root, background="#a775ff", takefocus=False)
            edge.overrideredirect(True)
            edge.attributes("-topmost", True)
            edge.geometry(geometry)
            self.edges.append(edge)

    def hide(self) -> None:
        for edge in self.edges:
            edge.destroy()
        self.edges.clear()


class TaskPanel:
    """Shared layout for transcription, setup, and update progress."""

    def __init__(self, window, section, title, detail):
        self.frame = surface(window)
        self.frame.pack(fill="both", expand=True, pady=(0, 16))
        brand(self.frame, section)
        self.card = surface(self.frame, width=440, height=135)
        self.card.pack(padx=24)
        self.message = label(self.card, 20, 16, title, size=20, bold=True, width=400)
        self.detail = label(self.card, 20, 50, detail, color=MUTED, width=400)
        track_y = max(90, self.card.bbox(self.detail)[3] + 12)
        self.card.configure(height=track_y + 45)
        background = rounded(self.card, 1, 1, 439, track_y + 44, 17, fill=PANEL, outline=BORDER)
        self.card.tag_lower(background)
        self.amount = label(self.card, 420, track_y + 24, "", anchor="e", color=LAVENDER, size=12)
        self.progress = ProgressTrack(self.card, width=400)
        self.card.create_window(20, track_y, anchor="nw", window=self.progress.canvas)

    def close(self):
        self.progress.stop()
        self.frame.destroy()

    def update_download(self, received: int, total: int | None, *, unit: str = "GB") -> None:
        self.progress.set_fraction(received / total if total else None)
        scale = 1e6 if unit == "MB" else 1e9
        expected = f"{total / scale:.2f} {unit}" if total else "—"
        self.card.itemconfigure(self.amount, text=f"{received / scale:.2f} {unit} / {expected}")


UpdateResult = TypeVar("UpdateResult")


def run_update_job(operation: Callable[[], UpdateResult], fallback: UpdateResult) -> Future[UpdateResult]:
    result: Future[UpdateResult] = Future()

    def work() -> None:
        try:
            result.set_result(operation())
        except Exception:
            logging.getLogger(__name__).warning("Update job failed unexpectedly.")
            result.set_result(fallback)

    Thread(target=work, daemon=True, name="sayso-update").start()
    return result


class UpdateControls:
    def __init__(self, root: tk.Tk, config_path: Path, folder: Path, installed: str, automatic: bool):
        self.root = root
        self.config_path = config_path
        self.folder = folder
        self.installed = installed
        self.automatic = automatic
        self.checked = tk.BooleanVar(root, automatic)
        self.release: windows_updates.Release | None = None
        self.check: Future[windows_updates.Release | None] | None = None
        self.download: Future[bool] | None = None
        self.cancel = Event()
        self.progress: SimpleQueue[int] = SimpleQueue()
        self.window: tk.Toplevel | None = None
        self.ready = False

        row = tk.Frame(root, background=BACKGROUND)
        row.pack(fill="x", padx=24, pady=(0, 12))
        tk.Checkbutton(
            row, text="Automatically update Sayso", variable=self.checked, command=self.save,
            background=BACKGROUND, foreground=TEXT, activebackground=BACKGROUND,
            activeforeground=TEXT, selectcolor=PANEL, font=(FONT, -13),
        ).pack(side="left")
        self.offer = CanvasButton(row, "Update", self.start_download, width=158, primary=True)
        self.notice = tk.Label(root, background=BACKGROUND, foreground=AMBER, font=(FONT, -13))
        root.bind("<Map>", self.on_open, add="+")
        if automatic:
            self.start_check()

    def show_error(self, message: str) -> None:
        self.notice.configure(text=message)
        self.notice.pack(fill="x", padx=24, pady=(0, 12))

    def save(self) -> None:
        automatic = self.checked.get()
        try:
            save_auto_update(self.config_path, automatic)
        except (OSError, ValueError):
            self.checked.set(self.automatic)
            self.show_error("Could not save the update preference.")
            return
        self.automatic = automatic
        self.notice.pack_forget()
        if automatic:
            if self.release is None:
                self.start_check()
            elif self.download is None and not self.ready:
                self.start_download()
        elif self.download is not None and self.window is None:
            self.cancel.set()
        self.show_offer()

    def on_open(self, event: tk.Event) -> None:
        if event.widget is self.root and self.release is None:
            self.start_check()

    def start_check(self) -> None:
        if self.check is None:
            self.check = run_update_job(lambda: windows_updates.check_update(self.installed), None)

    def show_offer(self) -> None:
        if self.release is not None and not self.automatic and self.download is None and self.window is None:
            self.offer.configure(text=f"Update to {self.release.version}")
            self.offer.canvas.pack(side="right")
        else:
            self.offer.canvas.pack_forget()

    def start_download(self) -> None:
        if self.release is None or self.download is not None:
            return
        self.notice.pack_forget()
        self.ready = False
        release = self.release
        if not self.automatic:
            self.window = tk.Toplevel(self.root, background=BACKGROUND)
            self.window.title("Sayso — Update")
            self.window.resizable(False, False)
            self.window.protocol("WM_DELETE_WINDOW", self.window.withdraw)
            self.window.bind("<Escape>", lambda _event: self.window.withdraw())
            self.task = TaskPanel(self.window, "APPLICATION UPDATE", "Downloading Sayso…", f"Version {release.version}")
            self.task.update_download(0, release.size, unit="MB")
        self.cancel.clear()
        report = self.progress.put if self.window is not None else None
        self.download = run_update_job(
            lambda: windows_updates.stage_update(self.folder, release, self.cancel, report), False,
        )
        self.show_offer()

    def poll(self, idle: bool) -> bool:
        if self.check is not None and self.check.done():
            self.release, self.check = self.check.result(), None
            if self.automatic and self.release is not None:
                self.start_download()
            self.show_offer()

        received = None
        while not self.progress.empty():
            received = self.progress.get_nowait()
        if received is not None and self.window is not None:
            self.task.update_download(received, self.release.size, unit="MB")

        if self.download is not None and self.download.done():
            staged, self.download = self.download.result(), None
            if self.window is None:
                if self.cancel.is_set() and self.automatic:
                    self.start_download()
                else:
                    self.ready = staged
            elif staged:
                self.ready = True
                if not idle:
                    self.task.card.itemconfigure(self.task.message, text="Update ready")
                    self.task.card.itemconfigure(self.task.detail, text="Waiting for dictation to finish before restarting.")
            else:
                self.finish_manual("Could not download the update. Try again.")
            self.show_offer()

        if idle and self.ready and self.window is not None:
            self.ready = False
            self.task.card.itemconfigure(self.task.message, text="Installing Sayso…")
            self.task.card.itemconfigure(self.task.detail, text="Sayso will restart when the update is ready.")
            self.window.update_idletasks()
            if windows_updates.apply_staged(
                self.folder, self.installed, automatic=False, version_to_apply=self.release.version,
            ):
                self.finish_manual()
                return True
            self.finish_manual("Could not install the update. Try again.")
        return False

    def finish_manual(self, message: str = "") -> None:
        self.task.close()
        self.window.destroy()
        self.window = None
        if message and not self.automatic:
            self.show_error(message)
        self.show_offer()


class DictationWindow:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.previous_window = foreground_window() if sys.platform == "win32" else None
        self.work_area = monitor_work_area(self.previous_window) if sys.platform == "win32" else None
        self.window = tk.Toplevel(root, background=BACKGROUND)
        self.task: TaskPanel | None = None
        self.focus_task: str | None = None

    def show_progress(self, message: str, abort: Callable[[], None]) -> None:
        self.window.title("Sayso — Processing dictation")
        self.window.resizable(False, False)
        self.window.protocol("WM_DELETE_WINDOW", abort)
        self.window.bind("<Escape>", lambda _event: abort())
        self.task = TaskPanel(self.window, "VOICE TO TEXT", message, "Your transcript will open here when it’s ready.")
        abort_button = CanvasButton(self.task.frame, "Abort", abort)
        abort_button.canvas.pack(anchor="e", padx=24, pady=(12, 0))
        self.queue_focus(abort_button.canvas)

    def update_progress(self, message: str) -> None:
        if self.task is not None:
            self.task.card.itemconfigure(self.task.message, text=message)

    def clear_progress(self) -> None:
        if self.task is not None:
            self.task.close()
            self.task = None

    def show_review(
        self, result: str, dismiss: Callable[[], None], *,
        cleanup_failed: bool = False,
    ) -> None:
        self.clear_progress()
        self.window.title("Sayso — Review dictation (not cleaned up)" if cleanup_failed else "Sayso — Review dictation")
        self.window.resizable(True, True)
        self.window.geometry("700x480")
        self.window.minsize(430, 350)
        self.window.protocol("WM_DELETE_WINDOW", dismiss)
        self.window.bind("<Escape>", lambda _event: dismiss())
        brand(self.window, "DICTATION REVIEW")
        heading = surface(self.window, height=58)
        heading.pack(fill="x", padx=24, pady=(0, 8))
        label(heading, 0, 0, "Your transcript", size=24, bold=True)
        label(
            heading, 0, 34,
            "Cleanup unavailable · Showing the original transcript" if cleanup_failed
            else "Edit your text, then copy it wherever you need it.",
            color=AMBER if cleanup_failed else MUTED,
        )

        self.actions = surface(self.window, height=42)
        self.actions.pack(side="bottom", fill="x", padx=24, pady=(12, 18))
        CanvasButton(self.actions, "Copy to clipboard", self.copy, width=166, primary=True).canvas.pack(side="left")
        CanvasButton(self.actions, "Close", dismiss, width=82).canvas.pack(side="right")
        self.notice = label(self.actions, 178, 21, "", anchor="w", color=MINT, size=12)

        editor_panel = surface(self.window, background=PANEL, highlightbackground=BORDER,
                               highlightcolor=LAVENDER)
        editor_panel.configure(highlightthickness=1)
        editor_panel.pack(fill="both", expand=True, padx=24)
        # Keep Tk's editing engine (IME, undo, and selections), with a custom surface and scrollbar.
        self.text = tk.Text(
            editor_panel, wrap="word", undo=True, exportselection=False, relief="flat", borderwidth=0,
            highlightthickness=0, background=PANEL, foreground=TEXT, insertbackground=MINT,
            selectbackground="#7047a2", selectforeground=TEXT, inactiveselectbackground="#523773",
            font=(FONT, -16), spacing1=3, spacing3=3, tabs=("4c",),
        )
        scroll_track(editor_panel, self.text).pack(side="right", fill="y", padx=(4, 8), pady=10)
        self.text.pack(side="left", fill="both", expand=True, padx=(14, 0), pady=10)
        self.text.insert("1.0", result.replace("\r\n", "\n").replace("\r", "\n"))
        self.text.bind("<Control-a>", self.select_all)
        self.text.bind("<<SelectAll>>", self.select_all)
        self.text.bind("<<Copy>>", self.copy_selection)
        self.text.bind("<<Cut>>", lambda _event: "break")
        self.queue_focus(self.text)

    def queue_focus(self, widget: tk.Widget | None = None) -> None:
        self.cancel_focus()
        if self.window.winfo_ismapped():
            self.focus_task = self.window.after_idle(self.focus, widget)
        else:
            # Tk does not have the final window frame or size until it maps.
            def on_map(event: tk.Event) -> None:
                if event.widget is self.window:
                    self.window.unbind("<Map>")
                    self.focus_task = self.window.after_idle(self.focus, widget)

            self.window.bind("<Map>", on_map)

    def cancel_focus(self) -> None:
        self.window.unbind("<Map>")
        if self.focus_task is not None:
            self.window.after_cancel(self.focus_task)
            self.focus_task = None

    def focus(self, widget: tk.Widget | None) -> None:
        self.focus_task = None
        if sys.platform == "win32":
            window_id = self.window.winfo_id()
            if self.work_area is not None:
                center_window(window_id, self.work_area)
            activate_window(window_id)
        else:
            x = max(0, (self.window.winfo_screenwidth() - self.window.winfo_width()) // 2)
            y = max(0, (self.window.winfo_screenheight() - self.window.winfo_height()) // 2)
            self.window.geometry(f"+{x}+{y}")
        if widget is not None:
            widget.focus_force()

    def select_all(self, _event: tk.Event) -> str:
        self.text.tag_remove("sel", "1.0", "end")
        self.text.tag_add("sel", "1.0", "end-1c")
        return "break"

    def copy_selection(self, _event: tk.Event) -> str:
        selection = self.text.tag_ranges("sel")
        if selection:
            self.copy_text(self.text.get(*selection))
        return "break"

    def copy(self) -> None:
        self.copy_text(self.text.get("1.0", "end-1c"))

    def copy_text(self, text: str) -> None:
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        except tk.TclError:
            self.actions.itemconfigure(self.notice, text="Clipboard unavailable", fill=AMBER)
        else:
            self.actions.itemconfigure(self.notice, text="Copied", fill=MINT)

    def close(self) -> None:
        self.cancel_focus()
        self.clear_progress()
        if self.previous_window is not None:
            restore_window(self.window.winfo_id(), self.previous_window)
        self.window.destroy()


class ModelSetupWindow:
    def __init__(self, root: tk.Tk, engine_name: str, model_name: str):
        self.engine_name = engine_name
        self.window = tk.Toplevel(root, background=BACKGROUND)
        self.window.title(f"Sayso — {engine_name} setup")
        self.window.resizable(False, False)
        self.window.protocol("WM_DELETE_WINDOW", self.window.withdraw)
        self.window.bind("<Escape>", lambda _event: self.window.withdraw())
        self.task = TaskPanel(self.window, "LOCAL MODEL SETUP", f"Preparing {engine_name}…", model_name)

    def update(self, progress: ModelSetupProgress) -> None:
        if progress.stage is ModelSetupStage.LOADING:
            self.task.card.itemconfigure(self.task.message, text=f"Loading {self.engine_name} model…")
            self.task.card.itemconfigure(self.task.amount, text="")
            self.task.progress.set_fraction(None)
            return
        item = "assets" if progress.asset_name else "model"
        self.task.card.itemconfigure(self.task.message, text=f"Downloading {self.engine_name} {item}…")
        if progress.asset_name:
            self.task.card.itemconfigure(self.task.detail, text=progress.asset_name)
        self.task.update_download(
            progress.downloaded_bytes, progress.total_bytes, unit="MB" if progress.asset_name else "GB",
        )

    def close(self) -> None:
        self.task.close()
        self.window.destroy()


def recorder_banner(root):
    banner = surface(root, width=484, height=166)
    banner.pack(padx=24)
    # Inset the gradient at each end to follow the rounded card's silhouette.
    radius = 20
    for x in range(484):
        distance = max(radius - x, x - (483 - radius), 0)
        inset = radius - sqrt(radius ** 2 - distance ** 2)
        blend = x / 483
        red, green, blue = (round(start + (end - start) * blend)
                            for start, end in ((58, 94), (24, 38), (103, 161)))
        banner.create_line(x, inset, x, 166 - inset, fill=f"#{red:02x}{green:02x}{blue:02x}")
    rounded(banner, 1, 1, 483, 165, radius, fill="", outline="#9964d7")
    label(banner, 22, 22, "VOICE CAPTURE", size=11, color=MINT, bold=True)
    label(banner, 22, 43, "Say it out loud.", size=32, bold=True)
    label(banner, 23, 92, "Turn what you say into text you can\nedit, copy, and use anywhere.",
          color=LIGHT_ON_VIOLET)
    ripple(banner, 395, 83)
    return banner


def shortcut_text(shortcut: Shortcut) -> str:
    modifiers = [name.title() for name in ("ctrl", "alt", "shift", "cmd") if name in shortcut.modifiers]
    return "+".join([*modifiers, shortcut.letter.upper()])


class DesktopView:
    def __init__(
        self, root: tk.Tk, pipeline: Pipeline | None, history: TranscriptHistory, *,
        config_path: Path, setup_display: tuple[str, str] | None = None,
    ):
        self.root = root
        self.config_path = config_path
        self.setup_display = setup_display
        self.history = history
        self.history_window: HistoryWindow | None = None
        self.config_window: ConfigWindow | None = None
        self.dictation: DictationWindow | None = None
        self.setup: ModelSetupWindow | None = None
        self.restart_requested = False
        self.recording_border = RecordingBorder(root)
        root.title("Sayso")
        root.configure(background=BACKGROUND)
        root.resizable(False, False)
        brand(root, f"DICTATION STUDIO  ·  {version_label()}")
        self.banner = recorder_banner(root)
        self.status_panel = surface(root, width=484, height=86)
        self.status_panel.pack(padx=24, pady=(12, 2))
        self.status_dot = self.status_panel.create_oval(16, 18, 24, 26, outline="")
        self.status_title = label(self.status_panel, 34, 15, "", size=11, bold=True)
        self.message = label(self.status_panel, 16, 35, "", width=452)

        controls = surface(root, height=42)
        controls.pack(fill="x", padx=24, pady=(8, 12))
        self.toggle_button = CanvasButton(controls, "Record", self._toggle, width=150, primary=True)
        self.toggle_button.canvas.pack(side="left")
        self.abort_button = CanvasButton(controls, "Abort", self._abort, width=86)
        self.abort_button.canvas.pack(side="left", padx=(8, 0))
        CanvasButton(controls, "History", self.open_history, width=88).canvas.pack(side="right")

        settings = surface(root, height=42)
        settings.pack(fill="x", padx=24, pady=(0, 12))
        CanvasButton(settings, "Open config", self.open_config, width=116).canvas.pack(side="left")
        CanvasButton(settings, "Restart", self.restart, width=100).canvas.pack(side="left", padx=(8, 0))

        self.shortcuts = surface(root, height=64)
        self.shortcuts.pack(fill="x", padx=24, pady=(0, 6))
        self.shortcuts.create_line(0, 1, 484, 1, fill=BORDER)
        section = "GLOBAL SHORTCUTS" if pipeline is not None else "CONFIGURATION"
        label(self.shortcuts, 0, 12, section, size=10, color=LAVENDER, bold=True)
        self.hotkeys = label(self.shortcuts, 0, 31, "", color=MUTED, size=12, width=484)

        self.controller = Controller(self, pipeline) if pipeline is not None else None

    def _toggle(self):
        if self.controller is not None:
            self.controller.toggle()

    def _abort(self):
        if self.controller is not None:
            self.controller.abort()

    def restart(self) -> bool:
        if self.controller is not None and self.controller.state is not State.IDLE:
            if not messagebox.askyesno(
                "Restart Sayso", "Restarting will discard the current dictation and any review edits. Continue?",
                parent=self.config_window.window if self.config_window is not None else self.root,
            ):
                return False
        if self.config_window is not None and not self.config_window.confirm_discard():
            return False
        self.restart_requested = True
        self.root.quit()
        return True

    def quit(self) -> None:
        if self.config_window is None or self.config_window.confirm_discard():
            self.root.quit()

    def open_config(self) -> None:
        if self.config_window is None:
            try:
                document = ConfigDocument(self.config_path)
            except ConfigError as exc:
                messagebox.showerror("Config", f"{exc}\n\nRepair the file in a text editor.", parent=self.root)
                return
            self.config_window = ConfigWindow(self.root, document, self.close_config, self.restart)
        self.config_window.show()

    def close_config(self) -> None:
        if self.config_window is not None:
            self.config_window.window.destroy()
            self.config_window = None

    def open_history(self) -> None:
        if self.history_window is None:
            self.history_window = HistoryWindow(self.root, self.history, self.close_history)
        self.history_window.show()

    def close_history(self) -> None:
        if self.history_window is not None:
            self.history_window.window.destroy()
            self.history_window = None

    def set_shortcuts(self, message: str, hotkeys: Hotkeys | None = None):
        if hotkeys is not None:
            start = shortcut_text(hotkeys.start)
            stop = shortcut_text(hotkeys.stop)
            abort = shortcut_text(hotkeys.abort)
            record = f"Record / Stop  {start}" if start == stop else f"Record  {start}   ·   Stop  {stop}"
            message = f"{record}   ·   Abort  {abort}"
        self.shortcuts.itemconfigure(self.hotkeys, text=message)

    def status(self, state: State, message: str) -> None:
        if state is not State.LOADING and self.setup is not None:
            self.setup.close()
            self.setup = None
        if state is State.RECORDING:
            self.recording_border.show()
        else:
            self.recording_border.hide()
        if state in (State.TRANSCRIBING, State.CLEANING):
            if self.dictation is None:
                self.dictation = DictationWindow(self.root)
                self.dictation.show_progress(message, self._abort)
            else:
                self.dictation.update_progress(message)
        elif state is State.IDLE:
            self.close_review()
        title, accent = {
            State.CONFIG_ERROR: ("CONFIG ERROR", AMBER),
            State.IDLE: ("READY" if message == "Ready." else "STANDBY", MINT if message == "Ready." else LAVENDER),
            State.LOADING: ("MODEL SETUP", LAVENDER),
            State.RECORDING: ("LIVE", MINT),
            State.TRANSCRIBING: ("PROCESSING", LAVENDER),
            State.CLEANING: ("PROCESSING", LAVENDER),
            State.REVIEW: ("REVIEW", MINT),
        }[state]
        self.banner.itemconfigure("signal", fill=MINT if state in (State.IDLE, State.RECORDING) else LAVENDER)
        self.status_panel.itemconfigure(self.status_dot, fill=accent)
        self.status_panel.itemconfigure(self.status_title, text=title, fill=accent)
        self.status_panel.itemconfigure(self.message, text=message)
        height = max(86, self.status_panel.bbox(self.message)[3] + 14)
        self.status_panel.configure(height=height)
        self.status_panel.delete("status_card")
        background = rounded(self.status_panel, 1, 1, 483, height - 1, 14, fill=PANEL, outline=BORDER,
                             tags="status_card")
        self.status_panel.tag_lower(background)
        self.toggle_button.configure(
            text="Stop" if state is State.RECORDING else "Record",
            enabled=state in (State.IDLE, State.RECORDING),
        )
        self.abort_button.configure(
            enabled=state in (State.LOADING, State.RECORDING, State.TRANSCRIBING, State.CLEANING),
        )

    def model_setup(self, progress: ModelSetupProgress) -> None:
        if self.setup_display is None:
            return
        if self.setup is None:
            self.setup = ModelSetupWindow(self.root, *self.setup_display)
        self.setup.update(progress)

    def open_review(self, text: str, *, cleanup_failed: bool = False) -> None:
        assert self.controller is not None
        if self.dictation is None:
            self.dictation = DictationWindow(self.root)
        self.dictation.show_review(text, self.controller.dismiss, cleanup_failed=cleanup_failed)
        try:
            saved = self.history.save(text)
        except (OSError, sqlite3.Error, UnicodeError):
            logging.getLogger(__name__).warning("Could not save the transcript to history.")
            saved = False
        if not saved:
            self.dictation.actions.itemconfigure(self.dictation.notice, text="Not saved to history", fill=AMBER)
        elif self.history_window is not None:
            self.history_window.refresh()

    def close_review(self) -> None:
        if self.dictation is not None:
            self.dictation.close()
            self.dictation = None


def create_main_window() -> tk.Tk:
    try:
        root = tk.Tk()
    except tk.TclError:
        raise WorkError("Cannot open a Tk window. Run from a desktop session with a display.") from None
    root.withdraw()
    if sys.platform == "win32":
        icon = str(ASSETS / "sayso.ico")
        # Set the window icon first so Tk applies the default to the native window class.
        root.iconbitmap(icon)
        root.iconbitmap(default=icon)
    else:
        logo = tk.PhotoImage(file=str(ASSETS / "sayso.png"))
        root.iconphoto(True, logo.subsample(8))
    return root


def show_config_error(config_path: Path, error: str) -> bool:
    root = create_main_window()
    try:
        view = DesktopView(root, None, TranscriptHistory(history_path()), config_path=config_path)
        view.status(State.CONFIG_ERROR, error)
        view.set_shortcuts("Fix the config, then save or click Restart.")
        root.protocol("WM_DELETE_WINDOW", view.quit)
        root.deiconify()
        root.mainloop()
        return view.restart_requested
    finally:
        root.destroy()


def run_desktop(config: Config, *, config_path: Path, update_config: Path | None = None) -> bool:
    installed = None
    if update_config is not None:
        update_folder = user_config_path().parent / "updates"
        installed = windows_updates.installed_version(update_folder)
        if installed is not None and windows_updates.apply_staged(
            update_folder, installed, automatic=config.auto_update,
        ):
            return False

    adapter = make_asr_adapter(config.asr)
    preparable = adapter if isinstance(adapter, PreparableAsr) else None
    root = create_main_window()
    events: EventQueue = SimpleQueue()
    pipeline = Pipeline(
        partial(record_wav, config.audio),
        adapter.transcribe,
        OpenAICleanup(config.cleanup) if config.cleanup.enabled else None,
        events,
    )
    view = DesktopView(
        root, pipeline, TranscriptHistory(history_path()), config_path=config_path,
        setup_display=(preparable.display_name, preparable.model_name) if preparable is not None else None,
    )
    controller = view.controller
    assert controller is not None
    updates = (
        UpdateControls(root, update_config, update_folder, installed, config.auto_update)
        if update_config is not None and installed is not None else None
    )
    if preparable is not None:
        controller.prepare(preparable)

    listener = None
    if not config.hotkeys.enabled:
        hotkey_status = "Global shortcuts disabled."
    elif on_wayland():
        hotkey_status = "Global shortcuts unavailable on Wayland. Use the buttons."
    else:
        try:
            listener = start_listener(config.hotkeys, events)
            hotkey_status = "Global shortcuts enabled."
        except Exception:
            hotkey_status = "Global shortcuts unavailable. Use the buttons."
    view.set_shortcuts(hotkey_status, config.hotkeys if listener is not None else None)

    tray = None

    def close_main_window() -> None:
        if tray is not None and tray.icon_registered:
            root.withdraw()
        else:
            view.quit()

    root.protocol("WM_DELETE_WINDOW", close_main_window)

    def drain() -> None:
        nonlocal listener
        if tray is not None:
            tray.dispatch()
            if view.restart_requested:
                return
        if listener is not None and not listener.is_alive():
            view.set_shortcuts("Global shortcuts unavailable. Use the buttons.")
            root.deiconify()
            listener = None
        for _ in range(100):
            try:
                event = events.get_nowait()
            except Empty:
                break
            show_setup_error = (
                isinstance(event, Prepared) and event.error and controller.preparation is not None
                and event.job_id == controller.preparation.id
            )
            controller.handle(event)
            if show_setup_error:
                root.deiconify()
        if updates is not None and updates.poll(controller.state is State.IDLE):
            root.quit()
            return
        root.after(20, drain)

    try:
        if sys.platform == "win32":
            try:
                tray = WindowsTray(root, ASSETS / "sayso.ico", view.open_history, view.open_config,
                                   view.restart, view.quit)
            except (OSError, pywintypes.error):
                logging.getLogger(__name__).warning("Could not start the Sayso tray.", exc_info=True)
        if tray is None or not tray.icon_registered:
            root.deiconify()
        root.after(20, drain)
        root.mainloop()
    finally:
        if view.restart_requested and updates is not None:
            updates.cancel.set()
        try:
            controller.shutdown()
        finally:
            try:
                if listener is not None and listener.is_alive():
                    listener.stop()
                    listener.join(timeout=1)
            finally:
                try:
                    if tray is not None:
                        tray.close()
                finally:
                    try:
                        if view.restart_requested and updates is not None and updates.download is not None:
                            try:
                                updates.download.result(timeout=15)
                            except TimeoutError:
                                raise WorkError("Could not stop the update. Start Sayso again manually.") from None
                    finally:
                        root.destroy()
    return view.restart_requested
