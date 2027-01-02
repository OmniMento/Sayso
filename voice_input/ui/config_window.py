"""Sectioned editor for the current Sayso configuration."""

import sys
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable

from ..asr_assets.manifest import MANIFEST
from ..asr_assets.whisper import MODELS
from ..config import ConfigError, TINYASR_LANGUAGES
from ..config_editor import CLEANUP_CONNECTION, ConfigDocument, FIELDS
from ..schemas.config import CLEANUP_ENDPOINTS
from .art import (
    AMBER, BACKGROUND, BORDER, FONT, LAVENDER, MINT, MUTED, PANEL, TEXT, CanvasButton, brand, scroll_track,
)

if sys.platform == "win32":
    from ..windows.focus import activate_window


SECTIONS = ("asr", "cleanup", "hotkeys", "audio", "updates")
MODELS_BY_PROVIDER = {
    "whisper_cpp": tuple(MODELS),
    "tinyasr": tuple(name for name in MANIFEST.models if name in TINYASR_LANGUAGES),
    "faster_whisper": tuple(MODELS),
}
CHOICES = {
    "provider": ("whisper_cpp", "tinyasr"),
    "cleanup_provider": tuple(CLEANUP_ENDPOINTS),
    "auth": ("none", "bearer", "api-key"),
    "source": ("stdout", "file"),
}


def configure_combobox_style(window: tk.Toplevel) -> None:
    style = ttk.Style(window)
    for name, original in (("Sayso.field", "Combobox.field"), ("Sayso.downarrow", "Combobox.downarrow")):
        if name not in style.element_names():
            style.element_create(name, "from", "clam", original)
    style.layout("Sayso.TCombobox", [
        ("Sayso.field", {"sticky": "nswe", "children": [
            ("Sayso.downarrow", {"side": "right", "sticky": "ns"}),
            ("Combobox.padding", {"sticky": "nswe", "children": [
                ("Combobox.textarea", {"sticky": "nswe"}),
            ]}),
        ]}),
    ])
    style.configure(
        "Sayso.TCombobox", fieldbackground=PANEL, background=PANEL, foreground=TEXT, arrowcolor=LAVENDER,
        bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER, padding=(8, 5), font=(FONT, -14),
    )
    style.map(
        "Sayso.TCombobox", fieldbackground=[("readonly", PANEL)], foreground=[("readonly", TEXT)],
        selectbackground=[("readonly", PANEL)], selectforeground=[("readonly", TEXT)],
    )


class SectionTab(CanvasButton):
    def __init__(self, parent, text: str, command: Callable[[], None]):
        self.selected = False
        self.indicator = None
        super().__init__(parent, text, command, width=120)
        self.indicator = self.canvas.create_line(14, 38, 106, 38, width=3)
        self.canvas.bind("<Configure>", self._resize)
        self._paint()

    def _resize(self, event) -> None:
        self.canvas.coords(self.caption, event.width / 2, 20)
        self.canvas.coords(self.indicator, 14, 38, event.width - 14, 38)

    def _paint(self):
        self.canvas.itemconfigure(self.body, fill=BACKGROUND, outline=BACKGROUND)
        ink = MINT if self.selected else LAVENDER if self.focused else TEXT if self.hover else MUTED
        self.canvas.itemconfigure(self.caption, fill=ink)
        if self.indicator is not None:
            self.canvas.itemconfigure(self.indicator, fill=MINT if self.selected else BACKGROUND)


class ConfigWindow:
    def __init__(
        self, root: tk.Tk, document: ConfigDocument, close: Callable[[], None], restart: Callable[[], bool],
    ):
        self.document = document
        self.close = close
        self.restart = restart
        self.window = tk.Toplevel(root, background=BACKGROUND)
        self.window.withdraw()
        self.window.title("Sayso — Config")
        self.window.geometry("760x700")
        self.window.minsize(560, 400)
        self.window.protocol("WM_DELETE_WINDOW", self.request_close)
        self.window.bind("<Escape>", lambda _event: self.request_close())
        self.variables = {}
        self.editors = {}
        self.rows = {}
        self.provider = document.values[("asr", "provider")]
        self.drafts = {}
        self.cleanup_provider = document.values[("cleanup", "provider")]
        self.cleanup_drafts = {}
        configure_combobox_style(self.window)

        brand(self.window, "CONFIGURATION")
        actions = tk.Frame(self.window, background=BACKGROUND)
        actions.pack(side="bottom", fill="x", padx=24, pady=(10, 18))
        self.notice = tk.Label(
            actions, text="Saving automatically restarts Sayso.", background=BACKGROUND,
            foreground=MUTED, font=(FONT, -13), anchor="w",
        )
        self.notice.pack(fill="x", pady=(0, 8))
        buttons = tk.Frame(actions, background=BACKGROUND)
        buttons.pack(fill="x")
        CanvasButton(buttons, "Save & restart", self.save, width=148, primary=True).canvas.pack(side="left")
        CanvasButton(buttons, "Close", self.request_close, width=100).canvas.pack(side="left", padx=(8, 0))

        tabs = tk.Frame(self.window, background=BACKGROUND)
        tabs.pack(fill="x", padx=24)
        content = tk.Frame(self.window, background=BACKGROUND)
        content.pack(fill="both", expand=True, padx=24)
        self.tabs = {}
        self.pages = {}
        for section in SECTIONS:
            title = "ASR" if section == "asr" else section.title()
            tab = SectionTab(tabs, title, lambda name=section: self.select_section(name))
            tab.canvas.pack(side="left", fill="x", expand=True)
            self.tabs[section] = tab
            page = tk.Frame(content, background=BACKGROUND)
            self.pages[section] = page
            self._page(page, section)
        self.select_section("asr")
        self._update_asr()

    def select_section(self, section: str) -> None:
        for name, page in self.pages.items():
            page.pack_forget()
            tab = self.tabs[name]
            tab.selected = name == section
            tab._paint()
        self.pages[section].pack(fill="both", expand=True)

    def _page(self, page, section: str) -> None:
        canvas = tk.Canvas(page, background=BACKGROUND, highlightthickness=0, borderwidth=0)
        scrollbar = scroll_track(page, canvas, auto_hide=True)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        content = tk.Frame(canvas, background=BACKGROUND)
        content.columnconfigure(1, weight=1)
        area = canvas.create_window(0, 0, anchor="nw", window=content)

        def update_region(_event=None):
            bounds = canvas.bbox(area)
            if bounds is not None:
                # Tk otherwise allows a short region to shift inside a taller viewport.
                canvas.configure(scrollregion=(
                    0, 0, max(bounds[2], canvas.winfo_width()), max(bounds[3], canvas.winfo_height()),
                ))

        def resize(event):
            canvas.itemconfigure(area, width=event.width)
            update_region()

        content.bind("<Configure>", update_region)
        canvas.bind("<Configure>", resize)

        if section == "asr":
            hint = "Switching providers removes settings specific to the previous provider."
        elif section == "cleanup":
            hint = ("Enter a model ID from your server and its full endpoint URL. "
                    "Remote endpoints require opt-in; direct API keys are stored in the config. "
                    "Use either a system prompt or a prompt file.")
        elif section == "hotkeys":
            hint = "The legacy toggle is a fallback when Start or Stop is omitted."
        elif section == "audio":
            hint = "Leave the device blank to use the system default."
        else:
            hint = "Updates apply to installed Windows builds."
        description = tk.Label(
            content, text=hint, background=BACKGROUND, foreground=MUTED, font=(FONT, -13),
            anchor="w", justify="left", wraplength=650,
        )
        description.grid(row=0, column=0, columnspan=2, sticky="ew", padx=12, pady=(14, 12))
        for row, field in enumerate((field for field in FIELDS if field.section == section), 1):
            name = (field.section, field.key)
            label = tk.Label(
                content, text=field.label, background=BACKGROUND, foreground=TEXT,
                font=(FONT, -14), anchor="w",
            )
            label.grid(row=row, column=0, sticky="nw", padx=(12, 18), pady=8)
            value = self.document.values[name]
            if field.kind == "bool":
                variable = tk.BooleanVar(self.window, value)
                editor = tk.Checkbutton(
                    content, variable=variable, background=BACKGROUND, activebackground=BACKGROUND,
                    selectcolor=PANEL, foreground=TEXT, highlightthickness=0,
                )
            elif field.kind == "multiline":
                editor = tk.Text(
                    content, height=4, wrap="word", background=PANEL, foreground=TEXT,
                    insertbackground=TEXT, font=(FONT, -14), relief="flat",
                    highlightthickness=1, highlightbackground=BORDER, highlightcolor=LAVENDER,
                )
                editor.insert("1.0", value)
            else:
                variable = tk.StringVar(self.window, value)
                if field.kind in (*CHOICES, "model"):
                    editor = ttk.Combobox(
                        content, textvariable=variable, state="readonly",
                        values=CHOICES.get(field.kind, ()), style="Sayso.TCombobox",
                    )
                else:
                    editor = tk.Entry(
                        content, textvariable=variable, background=PANEL, foreground=TEXT,
                        insertbackground=TEXT, font=(FONT, -14), relief="flat",
                        highlightthickness=1, highlightbackground=BORDER, highlightcolor=LAVENDER,
                        show="*" if field.kind == "secret" else "",
                    )
            if field.kind != "multiline":
                self.variables[name] = variable
            editor.grid(row=row, column=1, sticky="ew", padx=(0, 12), pady=5, ipady=3)
            self.editors[name] = editor
            self.rows[name] = (label, editor)
            for widget in (label, editor):
                widget.bind("<MouseWheel>", lambda event, target=canvas: self._scroll(target, event), add="+")
        content.bind("<MouseWheel>", lambda event: self._scroll(canvas, event), add="+")
        canvas.bind("<MouseWheel>", lambda event: self._scroll(canvas, event), add="+")
        if section == "asr":
            self.editors[("asr", "provider")].bind("<<ComboboxSelected>>", self._change_provider)
            self.editors[("asr", "model")].bind("<<ComboboxSelected>>", self._change_model)
        elif section == "cleanup":
            self.editors[("cleanup", "provider")].bind("<<ComboboxSelected>>", self._change_cleanup_provider)

    @staticmethod
    def _scroll(canvas, event):
        canvas.yview_scroll(-int(event.delta / 120), "units")

    def _change_provider(self, _event=None) -> None:
        model = self.variables[("asr", "model")]
        language = self.variables[("asr", "language")]
        self.drafts[self.provider] = (model.get(), language.get())
        self.provider = self.variables[("asr", "provider")].get()
        defaults = ("en-ru-uk", "en") if self.provider == "tinyasr" else ("large-v3-turbo", "auto")
        model.set(self.drafts.get(self.provider, defaults)[0])
        language.set(self.drafts.get(self.provider, defaults)[1])
        self._update_asr()

    def _change_model(self, _event=None) -> None:
        if self.provider == "tinyasr":
            languages = TINYASR_LANGUAGES.get(self.variables[("asr", "model")].get(), ())
            language = self.variables[("asr", "language")]
            if languages and language.get() not in languages:
                language.set(languages[0])
            self._update_asr()

    def _change_cleanup_provider(self, _event=None) -> None:
        self.cleanup_drafts[self.cleanup_provider] = {
            key: self.variables[("cleanup", key)].get() for key in CLEANUP_CONNECTION
        }
        self.cleanup_provider = self.variables[("cleanup", "provider")].get()
        defaults = {
            "model": "", "endpoint": CLEANUP_ENDPOINTS[self.cleanup_provider],
            "auth_mode": "none", "auth_env": "", "auth_key": "", "allow_remote": False,
        }
        for key, value in self.cleanup_drafts.get(self.cleanup_provider, defaults).items():
            self.variables[("cleanup", key)].set(value)

    def _update_asr(self) -> None:
        self.editors[("asr", "model")].configure(values=MODELS_BY_PROVIDER.get(self.provider, ()))
        languages = TINYASR_LANGUAGES.get(self.variables[("asr", "model")].get(), ())
        self.rows[("asr", "language")][0].configure(
            text=f"Language ({', '.join(languages)})" if self.provider == "tinyasr" and languages else "Language",
        )
        visible = {
            "model": self.provider != "whisper_cli",
            "language": self.provider != "whisper_cli",
            "cache_dir": self.provider in ("whisper_cpp", "faster_whisper"),
            "argv": self.provider == "whisper_cli",
            "transcript_source": self.provider == "whisper_cli",
            "transcript_file": self.provider == "whisper_cli",
            "device": self.provider == "faster_whisper",
            "idle_timeout_seconds": self.provider == "faster_whisper",
        }
        for key, show in visible.items():
            for widget in self.rows[("asr", key)]:
                widget.grid() if show else widget.grid_remove()

    def values(self) -> dict:
        values = {name: variable.get() for name, variable in self.variables.items()}
        for name, editor in self.editors.items():
            if name not in values:
                values[name] = editor.get("1.0", "end-1c")
        return values

    def confirm_discard(self) -> bool:
        return self.values() == self.document.values or messagebox.askyesno(
            "Discard changes?", "Discard the unsaved config changes?", parent=self.window, default=messagebox.NO,
        )

    def request_close(self) -> None:
        if self.confirm_discard():
            self.close()

    def save(self) -> None:
        try:
            self.document.save(self.values())
        except (ConfigError, OSError) as exc:
            self.notice.configure(text="Not saved.", foreground=AMBER)
            messagebox.showerror("Config not saved", str(exc), parent=self.window)
        else:
            for name, value in self.document.values.items():
                if name in self.variables:
                    self.variables[name].set(value)
                elif self.editors[name].get("1.0", "end-1c") != value:
                    self.editors[name].delete("1.0", "end")
                    self.editors[name].insert("1.0", value)
            self._update_asr()
            self.notice.configure(text="Saved. Restarting Sayso…", foreground=MINT)
            if not self.restart():
                self.notice.configure(text="Saved; restart canceled. Changes apply after restarting.", foreground=AMBER)

    def show(self) -> None:
        self.window.deiconify()
        self.window.lift()
        if sys.platform == "win32":
            activate_window(self.window.winfo_id())
