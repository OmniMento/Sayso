from concurrent.futures import Future
from contextlib import nullcontext
from queue import SimpleQueue
from threading import Event
from types import SimpleNamespace

import pytest

from voice_input import __main__ as cli, desktop, desktop_instance
from voice_input.adapters import ModelSetupProgress, ModelSetupStage, WorkError
from voice_input.history import TranscriptHistory
from voice_input.workflow import Finished, Hotkey, Pipeline, Progress, State


class Widget:
    """Headless Tk boundary for the real DesktopView and DictationWindow."""

    def __init__(self, parent=None, **options):
        self.options = options
        self.children = []
        self.bindings = {}
        self.protocols = {}
        self.destroyed = False
        self.text = ""
        self.selection = ()
        if parent is not None:
            parent.children.append(self)

    def pack(self, **_):
        self.packed = True

    def pack_forget(self):
        self.packed = False

    def configure(self, **options):
        self.options.update(options)

    def title(self, _):
        pass

    def geometry(self, value):
        self.bounds = value

    def winfo_screenwidth(self):
        return 1920

    def winfo_screenheight(self):
        return 1080

    def winfo_width(self):
        return 680

    def winfo_height(self):
        return 420

    def overrideredirect(self, enabled):
        self.borderless = enabled

    def attributes(self, name, value):
        self.options[name] = value

    def minsize(self, *_):
        pass

    def resizable(self, *_):
        pass

    def withdraw(self):
        pass

    def protocol(self, name, handler):
        self.protocols[name] = handler

    def bind(self, name, handler, add=None):
        self.bindings[name] = handler

    def unbind(self, name):
        self.bindings.pop(name, None)

    def winfo_ismapped(self):
        return True

    def after_idle(self, callback, *args):
        callback(*args)

    def update_idletasks(self):
        pass

    def after(self, _delay, callback):
        return callback

    def after_cancel(self, _task):
        pass

    def focus_force(self):
        self.focused = True

    def insert(self, index, text):
        assert index == "1.0"
        self.text = text

    def get(self, start, end):
        if (start, end) == self.selection and end != "end-1c":
            return self.text[int(start.split(".")[1]):int(end.split(".")[1])]
        assert (start, end) == ("1.0", "end-1c")
        return self.text

    def tag_ranges(self, tag):
        assert tag == "sel"
        return self.selection

    def tag_remove(self, tag, start, end):
        assert (tag, start, end) == ("sel", "1.0", "end")
        self.selection = ()

    def tag_add(self, tag, start, end):
        assert tag == "sel"
        self.selection = (start, end)

    def destroy(self):
        self.destroyed = True

    def invoke_button(self, text):
        for child in self.children:
            if child.destroyed:
                continue
            if "<KeyRelease-Return>" in child.bindings and any(
                item.get("text") == text for item in child.items.values()
            ):
                child.bindings["<KeyRelease-Return>"](None)
                return True
            if child.invoke_button(text):
                return True
        return False


class Root(Widget):
    clipboard = "Preexisting clipboard contents"
    clipboard_writes = 0

    def clipboard_clear(self):
        self.clipboard = ""
        self.clipboard_writes += 1

    def clipboard_append(self, text):
        self.clipboard += text


class Canvas(Widget):
    def __init__(self, parent, **options):
        super().__init__(parent, **options)
        self.items = {}
        self.next_item = 0

    def create_item(self, *_coords, **options):
        self.next_item += 1
        self.items[self.next_item] = options
        return self.next_item

    create_text = create_polygon = create_oval = create_line = create_image = create_item

    def create_window(self, *_coords, window, **_options):
        window.bindings["<Map>"](None)

    def bbox(self, _item):
        return (0, 0, 100, 60)

    def tag_lower(self, _item):
        pass

    def itemconfigure(self, item, **options):
        if isinstance(item, str):
            for properties in self.items.values():
                if properties.get("tags") == item:
                    properties.update(options)
        else:
            self.items[item].update(options)

    def delete(self, tag):
        self.items = {item: props for item, props in self.items.items() if props.get("tags") != tag}


@pytest.fixture
def desktop_app(monkeypatch, tmp_path):
    if desktop.sys.platform == "win32":
        monkeypatch.setattr(Widget, "winfo_id", lambda self: 1, raising=False)
        monkeypatch.setattr(desktop, "activate_window", lambda _: None)
        monkeypatch.setattr(desktop, "foreground_window", lambda: None)
        monkeypatch.setattr(desktop, "monitor_work_area", lambda _: None)
    monkeypatch.setattr(desktop.tk, "Toplevel", Widget)
    monkeypatch.setattr(desktop.tk, "Canvas", Canvas)
    monkeypatch.setattr(desktop.tk, "Text", Widget)
    monkeypatch.setattr(desktop.tk, "PhotoImage", lambda **_: SimpleNamespace(subsample=lambda _: None))
    root = Root()
    events = SimpleQueue()

    def record(path, stop, cancel):
        return stop.wait(3)

    pipeline = Pipeline(record, lambda *_: "First line.\r\n\r\nSecond line.\r\n", None, events)
    history = TranscriptHistory(tmp_path / "history.sqlite3")
    view = desktop.DesktopView(
        root, pipeline, history, config_path=tmp_path / "config.toml",
        setup_display=("Test ASR", "custom/model"),
    )
    try:
        yield view, events
    finally:
        view.controller.shutdown()


def test_open_config_uses_current_launch_path(desktop_app, monkeypatch):
    view, _ = desktop_app
    view.config_path.write_text('[cleanup]\nenabled = false\n', encoding="utf-8")
    opened = []
    shown = []

    def create_window(root, document, close, restart):
        opened.append((root, document.path, close, restart))
        return SimpleNamespace(show=lambda: shown.append(True), window=SimpleNamespace(destroy=lambda: None))

    monkeypatch.setattr(desktop, "ConfigWindow", create_window)
    assert view.root.invoke_button("Open config")
    assert view.root.invoke_button("Open config")
    assert len(opened) == 1 and opened[0][:2] == (view.root, view.config_path.resolve())
    assert opened[0][3] == view.restart
    assert shown == [True, True]
    opened[0][2]()
    assert view.config_window is None
    assert view.controller.state is State.IDLE


@pytest.mark.parametrize("action", ["restart", "quit"])
def test_restart_and_quit_protect_unsaved_config(desktop_app, monkeypatch, action):
    view, _ = desktop_app
    calls = []
    monkeypatch.setattr(view.root, "quit", lambda: calls.append("quit"), raising=False)
    view.config_window = SimpleNamespace(confirm_discard=lambda: False)
    getattr(view, action)()
    assert not calls and not view.restart_requested
    view.config_window.confirm_discard = lambda: True
    getattr(view, action)()
    assert calls == ["quit"]


def test_restart_button_requests_restart_when_idle(desktop_app, monkeypatch):
    view, _ = desktop_app
    quit_calls = []
    monkeypatch.setattr(view.root, "quit", lambda: quit_calls.append(True), raising=False)
    monkeypatch.setattr(desktop.messagebox, "askyesno", lambda *a, **kw: pytest.fail("Idle restart prompted"))
    assert view.root.invoke_button("Restart")
    assert view.restart_requested and quit_calls == [True]


@pytest.mark.parametrize("state", [State.LOADING, State.RECORDING, State.TRANSCRIBING, State.CLEANING, State.REVIEW])
def test_restart_protects_in_progress_dictation(desktop_app, monkeypatch, state):
    view, _ = desktop_app
    view.controller.state = state
    quit_calls = []
    prompts = []
    monkeypatch.setattr(view.root, "quit", lambda: quit_calls.append(True), raising=False)
    monkeypatch.setattr(desktop.messagebox, "askyesno", lambda *a, **kw: prompts.append((a, kw)) or False)
    assert view.root.invoke_button("Restart")
    assert not view.restart_requested and not quit_calls
    assert "discard" in prompts[0][0][1] and prompts[0][1]["parent"] is view.root
    monkeypatch.setattr(desktop.messagebox, "askyesno", lambda *a, **kw: True)
    assert view.root.invoke_button("Restart")
    assert view.restart_requested and quit_calls == [True]


def test_restart_confirmation_uses_open_config_window(desktop_app, monkeypatch):
    view, _ = desktop_app
    view.controller.state = State.REVIEW
    config_window = SimpleNamespace(window=object(), confirm_discard=lambda: True)
    view.config_window = config_window
    prompts = []
    monkeypatch.setattr(desktop.messagebox, "askyesno", lambda *a, **kw: prompts.append(kw) or False)
    assert view.restart() is False
    assert prompts[0]["parent"] is config_window.window
    assert not view.restart_requested


def test_restart_available_after_config_error(desktop_app, tmp_path, monkeypatch):
    valid_view, _ = desktop_app
    root = Root()
    monkeypatch.setattr(desktop, "create_main_window", lambda: root)
    monkeypatch.setattr(root, "deiconify", lambda: None, raising=False)
    monkeypatch.setattr(root, "quit", lambda: None, raising=False)
    monkeypatch.setattr(root, "mainloop", lambda: root.invoke_button("Restart"), raising=False)
    monkeypatch.setattr(desktop, "DesktopView", type(valid_view))
    assert desktop.show_config_error(tmp_path / "config.toml", "Invalid config.")
    assert root.destroyed


@pytest.mark.parametrize("times_out", [False, True])
def test_restart_cancels_and_finishes_update_download_before_returning(tmp_path, monkeypatch, times_out):
    root = Root()
    calls = []
    cancel = Event()
    def finish_download(*, timeout):
        assert timeout == 15
        calls.append(("download", cancel.is_set()))
        if times_out:
            raise TimeoutError()

    download = SimpleNamespace(result=finish_download)
    updates = SimpleNamespace(cancel=cancel, download=download)
    controller = SimpleNamespace(shutdown=lambda: calls.append(("shutdown", cancel.is_set())))
    view = SimpleNamespace(
        controller=controller, restart_requested=True, set_shortcuts=lambda *_: None,
        open_history=lambda: None, open_config=lambda: None, restart=lambda: None, quit=lambda: None,
    )
    monkeypatch.setattr(desktop, "create_main_window", lambda: root)
    monkeypatch.setattr(desktop, "DesktopView", lambda *a, **kw: view)
    monkeypatch.setattr(desktop, "UpdateControls", lambda *a, **kw: updates)
    monkeypatch.setattr(desktop, "user_config_path", lambda: tmp_path / "default.toml", raising=False)
    monkeypatch.setattr(desktop, "windows_updates", SimpleNamespace(
        installed_version=lambda _: "1.0.0", apply_staged=lambda *a, **kw: False,
    ), raising=False)
    monkeypatch.setattr(root, "deiconify", lambda: None, raising=False)
    monkeypatch.setattr(root, "mainloop", lambda: None, raising=False)
    if desktop.sys.platform == "win32":
        monkeypatch.setattr(desktop, "WindowsTray", lambda *a: SimpleNamespace(
            icon_registered=True, close=lambda: None,
        ))
    config = SimpleNamespace(
        audio=None, asr=None,
        cleanup=SimpleNamespace(enabled=False), hotkeys=SimpleNamespace(enabled=False), auto_update=False,
    )
    monkeypatch.setattr(desktop, "make_asr_adapter", lambda _: SimpleNamespace(transcribe=lambda *a: ""))
    if times_out:
        with pytest.raises(WorkError, match="Could not stop the update"):
            desktop.run_desktop(config, config_path=tmp_path / "config.toml", update_config=tmp_path / "config.toml")
    else:
        assert desktop.run_desktop(
            config, config_path=tmp_path / "config.toml", update_config=tmp_path / "config.toml",
        )
    assert calls == [("shutdown", True), ("download", True)] and root.destroyed


def test_incompatible_asr_opens_main_window_without_starting_recording(desktop_app, tmp_path, monkeypatch):
    valid_view, _ = desktop_app
    root = Root()
    config = tmp_path / "bad config.toml"
    config.write_text(
        '[asr]\nprovider = "whisper_cpp"\nmodel = "en-ru-uk"\n[cleanup]\nenabled = false\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(desktop_instance, "desktop_instance", lambda: nullcontext(True))
    monkeypatch.setattr(desktop, "create_main_window", lambda: root)
    monkeypatch.setattr(desktop, "make_asr_adapter", lambda *_: pytest.fail("Invalid config initialized ASR"))
    monkeypatch.setattr(desktop, "start_listener", lambda *_: pytest.fail("Invalid config started hotkeys"))
    monkeypatch.setattr(desktop.sys, "argv", ["voice_input", "--config", str(config)])
    opened = []
    monkeypatch.setattr(desktop, "ConfigWindow", lambda _root, document, _close, _restart: SimpleNamespace(
        show=lambda: opened.append(document.path),
    ))
    views = []

    def create_view(root, pipeline, history, **kwargs):
        view = type(valid_view)(root, pipeline, history, **kwargs)
        views.append(view)
        return view

    def mainloop():
        view, = views
        assert view.controller is None
        assert not view.toggle_button.enabled and not view.abort_button.enabled
        message = view.status_panel.items[view.message]["text"]
        assert "en-ru-uk" in message and "is a TinyASR pack" in message
        assert view.root.invoke_button("Open config")

    monkeypatch.setattr(desktop, "DesktopView", create_view)
    monkeypatch.setattr(root, "mainloop", mainloop, raising=False)
    monkeypatch.setattr(root, "quit", lambda: None, raising=False)
    monkeypatch.setattr(root, "deiconify", lambda: None, raising=False)
    assert cli.main() == 1
    assert opened == [config.resolve()] and root.destroyed


@pytest.fixture
def review_app(desktop_app):
    view, events = desktop_app
    assert view.root.invoke_button("Record")
    assert view.root.invoke_button("Stop")
    dialog = view.dictation
    task = dialog.task
    assert task.card.items[task.message]["text"] == "Transcribing audio to text…"
    assert task.progress.task is not None
    while view.controller.state is not State.REVIEW:
        view.controller.handle(events.get(timeout=3))
    assert view.dictation is dialog
    assert task.progress.task is None
    assert dialog.text.text == "First line.\n\nSecond line.\n"
    assert not dialog.text.options["exportselection"]
    assert view.root.clipboard_writes == 0
    return view


@pytest.mark.parametrize("failed", [False, True])
def test_model_setup_shows_current_stage_and_closes(desktop_app, failed):
    view, events = desktop_app

    def load(report_setup, _cancel):
        report_setup(ModelSetupProgress(ModelSetupStage.DOWNLOADING))
        report_setup(ModelSetupProgress(ModelSetupStage.DOWNLOADING, 650_000_000, 1_620_000_000))
        if failed:
            raise WorkError("Download failed.")
        report_setup(ModelSetupProgress(ModelSetupStage.LOADING))

    view.controller.prepare(SimpleNamespace(display_name="Test ASR", prepare=load))
    assert view.setup is None
    view.controller.toggle()
    assert not view.recording_border.edges and view.abort_button.enabled
    view.controller.handle(events.get(timeout=3))
    setup = view.setup
    task = setup.task
    assert task.card.items[task.detail]["text"] == "custom/model"
    assert task.card.items[task.message]["text"] == "Downloading Test ASR model…"
    assert task.progress.task is not None
    setup.window.protocols["WM_DELETE_WINDOW"]()
    assert not setup.window.destroyed
    view.controller.handle(events.get(timeout=3))
    assert task.progress.task is None
    assert task.progress.fraction == pytest.approx(650 / 1620)
    assert task.card.items[task.amount]["text"] == "0.65 GB / 1.62 GB"
    if not failed:
        view.controller.handle(events.get(timeout=3))
        assert task.card.items[task.message]["text"] == "Loading Test ASR model…"
        assert task.progress.task is not None
    view.controller.handle(events.get(timeout=3))
    assert view.setup is None and setup.window.destroyed
    assert task.progress.task is None
    assert view.status_panel.items[view.message]["text"] == ("Download failed." if failed else "Recording…")


@pytest.mark.parametrize("automatic", [False, True])
def test_update_controls_distinguish_manual_and_automatic_updates(desktop_app, tmp_path, monkeypatch, automatic):
    view, _ = desktop_app
    for widget in ("Frame", "Checkbutton", "Label"):
        monkeypatch.setattr(desktop.tk, widget, Widget)
    monkeypatch.setattr(desktop.tk, "BooleanVar", lambda _root, value: SimpleNamespace(get=lambda: value))
    release = SimpleNamespace(version="0.2.0", size=150_000_000)
    calls = []

    def do_check(_installed):
        calls.append("check")
        return release

    def do_download(_folder, _release, _cancel, report):
        calls.append("download")
        if report is not None:
            report(75_000_000)
        return True

    def do_apply(_folder, _installed, **options):
        assert options == {"automatic": False, "version_to_apply": "0.2.0"}
        calls.append("restart")
        return True

    def run_job(operation, _fallback):
        future = Future()
        future.set_result(operation())
        return future

    monkeypatch.setattr(desktop, "windows_updates", SimpleNamespace(
        check_update=do_check, stage_update=do_download, apply_staged=do_apply,
    ), raising=False)
    monkeypatch.setattr(desktop, "run_update_job", run_job)
    updates = desktop.UpdateControls(view.root, tmp_path / "config.toml", tmp_path, "0.1.0", automatic)
    if not automatic:
        assert not calls
        view.root.bindings["<Map>"](SimpleNamespace(widget=view.root))
    assert not updates.poll(idle=False)
    if automatic:
        assert not updates.offer.canvas.packed and updates.window is None
        assert not updates.poll(idle=True)
        assert calls == ["check", "download"]
    else:
        assert calls == ["check"] and updates.offer.canvas.packed
        assert view.root.invoke_button("Update to 0.2.0")
        assert not updates.poll(idle=False)
        assert updates.task.progress.fraction == 0.5
        assert "Waiting for dictation" in updates.task.card.items[updates.task.detail]["text"]
        assert updates.poll(idle=True)
        assert calls == ["check", "download", "restart"]


@pytest.mark.parametrize("end", [Hotkey.TOGGLE, Hotkey.ABORT, State.TRANSCRIBING])
def test_recording_border_disappears_before_review(desktop_app, end):
    view, _ = desktop_app
    assert not view.recording_border.edges
    view.controller.handle(Hotkey.TOGGLE)
    edges = list(view.recording_border.edges)
    assert [edge.bounds for edge in edges] == [
        "1920x5+0+0", "1920x5+0-0", "5x1080+0+0", "5x1080-0+0",
    ]
    assert all(edge.borderless and edge.options["-topmost"] for edge in edges)
    if end is State.TRANSCRIBING:
        view.controller.handle(Progress(view.controller.job.id, end))
    else:
        view.controller.handle(end)
    assert not view.recording_border.edges
    assert all(edge.destroyed for edge in edges)
    assert (view.dictation is None) == (end is Hotkey.ABORT)


def test_processing_changes_stage_and_shows_fallback_in_same_window(desktop_app):
    view, events = desktop_app

    class FailingCleanup:
        async def clean(self, text):
            raise WorkError("Cleanup unavailable.")

    view.controller.pipeline.cleaner = FailingCleanup()
    view.controller.toggle()
    view.controller.toggle()
    dialog = view.dictation
    window = dialog.window
    task = dialog.task

    view.controller.handle(events.get(timeout=3))
    assert task.card.items[task.message]["text"] == "Transcribing audio to text…"
    view.controller.handle(events.get(timeout=3))
    assert task.card.items[task.message]["text"] == "Cleaning up the text…"
    assert task.progress.task is not None
    view.controller.handle(events.get(timeout=3))
    assert view.dictation.window is window
    assert task.frame.destroyed and task.progress.task is None
    assert dialog.text.text == "First line.\n\nSecond line.\n"
    assert any(
        item.get("text") == "Cleanup unavailable · Showing the original transcript"
        and item.get("fill") == desktop.AMBER
        for child in window.children if isinstance(child, Canvas)
        for item in child.items.values()
    )
    assert window.invoke_button("Close")


@pytest.mark.skipif(desktop.sys.platform != "win32", reason="Windows monitor placement")
def test_processing_and_review_use_monitor_from_stop_time(desktop_app, monkeypatch):
    view, events = desktop_app
    area = object()
    lookups = []
    placements = []

    def work_area(window):
        lookups.append(window)
        return area

    monkeypatch.setattr(desktop, "foreground_window", lambda: 42)
    monkeypatch.setattr(desktop, "monitor_work_area", work_area)
    monkeypatch.setattr(desktop, "center_window", lambda widget, bounds: placements.append((widget, bounds)))
    assert view.root.invoke_button("Record")
    assert view.root.invoke_button("Stop")
    dialog = view.dictation
    while view.controller.state is not State.REVIEW:
        view.controller.handle(events.get(timeout=3))

    assert lookups == [42]
    assert placements == [(dialog.window.winfo_id(), area)] * 2
    assert view.dictation is dialog


@pytest.mark.parametrize("finish", ["abort", "empty", "error"])
def test_processing_closes_without_review(desktop_app, finish):
    view, _ = desktop_app
    view.controller.toggle()
    view.controller.toggle()
    dialog = view.dictation
    task = dialog.task
    if finish == "abort":
        assert dialog.window.invoke_button("Abort")
    else:
        error = "Dictation failed." if finish == "error" else None
        view.controller.handle(Finished(view.controller.job.id, error=error))
    assert dialog.window.destroyed and task.progress.task is None
    assert view.dictation is None and view.controller.state is State.IDLE


def test_copy_writes_current_edit_and_keeps_review_open(review_app):
    review = review_app.dictation
    root = review_app.root
    review.text.insert("1.0", "Edited.\nWith a trailing newline.\n")
    assert review.window.invoke_button("Copy to clipboard")
    assert root.clipboard == "Edited.\nWith a trailing newline.\n"
    assert root.clipboard_writes == 1
    assert review.actions.items[review.notice]["text"] == "Copied"
    assert review_app.controller.state is State.REVIEW and not review.window.destroyed
    assert review.window.invoke_button("Close")
    assert root.clipboard_writes == 1


def test_copy_shortcut_copies_selection_and_preserves_it_after_close(review_app):
    review = review_app.dictation
    root = review_app.root
    copy = review.text.bindings["<<Copy>>"]
    assert copy(None) == "break"
    assert root.clipboard_writes == 0
    review.text.selection = ("1.0", "1.5")
    assert copy(None) == "break"
    assert review.window.invoke_button("Close")
    assert root.clipboard == "First"


def test_review_focus_select_all_copy_and_escape(review_app):
    review = review_app.dictation
    assert review.text.focused
    assert review.text.bindings["<Control-a>"](None) == "break"
    assert review.text.bindings["<<Copy>>"](None) == "break"
    review.window.bindings["<Escape>"](None)
    assert review_app.dictation is None
    assert review_app.root.clipboard == "First line.\n\nSecond line.\n"


@pytest.mark.parametrize("dismiss", ["button", "escape", "window manager"])
def test_close_without_copy_does_not_touch_clipboard(review_app, dismiss):
    review = review_app.dictation
    if dismiss == "button":
        assert review.window.invoke_button("Close")
    elif dismiss == "escape":
        review.window.bindings["<Escape>"](None)
    else:
        review.window.protocols["WM_DELETE_WINDOW"]()
    assert review.window.destroyed and review_app.dictation is None
    assert review_app.controller.state is State.IDLE
    assert review_app.root.clipboard == "Preexisting clipboard contents"
    assert review_app.root.clipboard_writes == 0


def test_completed_dictation_is_saved_without_copying(review_app):
    [entry] = review_app.history.entries()
    assert review_app.history.text(entry.id) == "First line.\r\n\r\nSecond line.\r\n"
    assert review_app.root.clipboard_writes == 0
