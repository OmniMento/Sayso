import asyncio
from collections import deque
from pathlib import Path
from queue import SimpleQueue
from threading import Event
from types import SimpleNamespace

import httpx
import pytest

from voice_input.adapters import ModelSetupProgress, ModelSetupStage, OpenAICleanup, WorkError
from voice_input.config import Hotkeys, Shortcut, load_config
from voice_input.hotkeys import KeyPresses
from voice_input.workflow import Controller, Finished, Hotkey, Pipeline, Progress, State


class View:
    def __init__(self):
        self.history = []
        self.review = None
        self.cleanup_failed = False
        self.setup_progress = []

    def status(self, state, message):
        self.history.append((state, message))

    def open_review(self, text, *, cleanup_failed=False):
        assert self.review is None
        self.review = text
        self.cleanup_failed = cleanup_failed

    def close_review(self):
        self.review = None

    def model_setup(self, progress):
        self.setup_progress.append(progress)


class Cleaner:
    def __init__(self, result):
        self.result = result
        self.inputs = []

    async def clean(self, transcript):
        self.inputs.append(transcript)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def app():
    controllers = []

    def create(record, transcribe, cleaner=None):
        events = SimpleQueue()
        view = View()
        controller = Controller(view, Pipeline(record, transcribe, cleaner, events))
        controllers.append(controller)
        return controller, view, events

    yield create

    for controller in controllers:
        controller.shutdown()


def until(controller, events, state):
    while controller.state is not state:
        controller.handle(events.get(timeout=3))


def test_recording_prepares_on_first_request_and_starts_automatically(app):
    controller, view, events = app(lambda *_: True, lambda *_: "Ready to dictate.")
    calls = []
    controller.prepare(SimpleNamespace(display_name="Test ASR", prepare=lambda _report_setup, _cancel: calls.append(True)))
    assert controller.state is State.IDLE and calls == []
    controller.handle(Hotkey.TOGGLE)
    assert controller.state is State.LOADING
    until(controller, events, State.REVIEW)
    assert calls == [True]
    assert view.review == "Ready to dictate."


def test_preparation_failure_returns_to_idle_and_can_retry(app):
    attempts = []
    def prepare(_, _cancel):
        attempts.append(True)
        if len(attempts) == 1:
            raise WorkError("Setup failed.")
    controller, view, events = app(lambda *_: True, lambda *_: "Done.")
    controller.prepare(SimpleNamespace(display_name="Test ASR", prepare=prepare))
    controller.toggle()
    until(controller, events, State.IDLE)
    assert view.history[-1] == (State.IDLE, "Setup failed.")
    controller.toggle()
    until(controller, events, State.REVIEW)
    assert len(attempts) == 2 and view.review == "Done."


def test_abort_during_setup_never_starts_recording(app):
    started, release = Event(), Event()
    recorded = []

    def prepare(_report, cancel):
        started.set()
        assert release.wait(3)
        assert cancel.is_set()

    controller, _, events = app(lambda *_: recorded.append(True), lambda *_: "")
    controller.prepare(SimpleNamespace(display_name="Test ASR", prepare=prepare))
    controller.toggle()
    assert started.wait(3)
    try:
        controller.abort()
        assert controller.state is State.IDLE
    finally:
        release.set()
    controller.executor.submit(lambda: None).result(timeout=3)
    while not events.empty():
        controller.handle(events.get_nowait())
    assert controller.state is State.IDLE and recorded == []


def test_aborted_setup_events_do_not_affect_next_attempt(app):
    first_started, first_release = Event(), Event()
    second_started, second_release = Event(), Event()
    attempts = []
    progress = ModelSetupProgress(ModelSetupStage.DOWNLOADING, 1, 2)

    def prepare(report, _cancel):
        attempts.append(True)
        if len(attempts) == 1:
            first_started.set()
            assert first_release.wait(3)
            report(progress)
            raise WorkError("Stale error")
        second_started.set()
        assert second_release.wait(3)

    controller, view, events = app(lambda *_: True, lambda *_: "Done.")
    controller.prepare(SimpleNamespace(display_name="Test ASR", prepare=prepare))
    controller.toggle()
    assert first_started.wait(3)
    controller.abort()
    controller.toggle()
    try:
        first_release.set()
        assert second_started.wait(3)
        controller.handle(events.get(timeout=3))
        controller.handle(events.get(timeout=3))
        assert controller.state is State.LOADING
        assert view.setup_progress == []
    finally:
        first_release.set()
        second_release.set()
    until(controller, events, State.REVIEW)
    assert view.review == "Done."


def test_shutdown_cancels_setup(app):
    started = Event()
    cancelled = Event()

    def prepare(_report, cancel):
        started.set()
        if cancel.wait(3):
            cancelled.set()

    controller, _, events = app(lambda *_: pytest.fail("Unexpected recording"), lambda *_: "")
    controller.prepare(SimpleNamespace(display_name="Test ASR", prepare=prepare))
    controller.toggle()
    assert started.wait(3)
    controller.shutdown()
    assert cancelled.is_set() and events.empty()


def test_manual_stop_and_review_states(app):
    paths = []

    def record(path, stop, cancel):
        paths.append(path)
        path.write_bytes(b"fake audio")
        assert stop.wait(3)
        return True

    def asr(path, cancel):
        assert path.read_bytes() == b"fake audio"
        return "Raw text."

    cleaner = Cleaner(" First line.\n\nSecond line.\n")
    controller, view, events = app(record, asr, cleaner)
    controller.handle(Hotkey.ABORT)
    assert controller.state is State.IDLE
    controller.handle(Hotkey.TOGGLE)
    assert controller.state is State.RECORDING
    controller.handle(Hotkey.TOGGLE)
    assert controller.state is State.TRANSCRIBING
    controller.handle(Hotkey.TOGGLE)
    assert controller.state is State.TRANSCRIBING
    until(controller, events, State.CLEANING)
    controller.handle(Hotkey.TOGGLE)
    assert controller.state is State.CLEANING
    until(controller, events, State.REVIEW)
    controller.handle(Hotkey.ABORT)
    controller.handle(Hotkey.TOGGLE)
    assert controller.state is State.REVIEW
    assert cleaner.inputs == ["Raw text."]
    assert view.review == " First line.\n\nSecond line.\n"
    assert not paths[0].parent.exists()
    controller.dismiss()
    assert controller.state is State.IDLE
    assert view.review is None


def test_recording_limit_processes_raw_text(app):
    # The recorder returns captured audio without waiting for Stop at its limit.
    controller, view, events = app(lambda *_: True, lambda *_: "Raw\ntext\n")
    controller.toggle()
    until(controller, events, State.REVIEW)
    assert view.review == "Raw\ntext\n"
    assert [state for state, _ in view.history] == [
        State.IDLE, State.RECORDING, State.TRANSCRIBING, State.REVIEW,
    ]


@pytest.mark.parametrize("result", ["", " \n"])
def test_empty_cleanup_returns_to_idle(app, result):
    controller, view, events = app(lambda *_: True, lambda *_: "Raw text", Cleaner(result))
    controller.toggle()
    until(controller, events, State.IDLE)
    assert view.history[-1] == (State.IDLE, "No text to review.")
    assert view.review is None


@pytest.mark.parametrize("connection_refused", [True, False])
def test_cleanup_failure_reviews_raw_text_and_retries_next_job(app, connection_refused):
    config_path = Path(__file__).resolve().parents[1] / "config.example.toml"
    attempts = 0

    def request(request):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            if connection_refused:
                raise httpx.ConnectError("Connection refused", request=request)
            return httpx.Response(503)
        return httpx.Response(200, json={"choices": [{"message": {"content": "Edited text."}}]})

    cleaner = OpenAICleanup(load_config(config_path).cleanup, httpx.MockTransport(request))
    controller, view, events = app(lambda *_: True, lambda *_: "Raw text", cleaner)
    controller.toggle()
    until(controller, events, State.REVIEW)
    assert view.review == "Raw text" and view.cleanup_failed

    controller.dismiss()
    controller.toggle()
    until(controller, events, State.REVIEW)
    assert view.review == "Edited text." and not view.cleanup_failed


def test_abort_recording_discards_audio(app):
    recorded = SimpleQueue()

    def record(path, stop, cancel):
        path.write_bytes(b"audio to discard")
        recorded.put(path)
        assert stop.wait(3)
        assert cancel.is_set()
        return True  # Simulate a recorder returning audio concurrently with abort.

    def unexpected_asr(*_):
        pytest.fail("Aborted audio reached Whisper")

    controller, view, events = app(record, unexpected_asr)
    controller.toggle()
    path = recorded.get(timeout=3)
    future = controller.future
    controller.abort()
    future.result(timeout=3)
    assert controller.state is State.IDLE
    assert view.review is None and events.empty()
    assert not path.parent.exists()


def test_shutdown_waits_for_recorder_and_removes_temporary_files(app):
    paths = SimpleQueue()

    def record(path, stop, cancel):
        path.touch()
        paths.put(path)
        assert stop.wait(3)
        assert cancel.is_set()
        return True

    def unexpected_asr(*_):
        pytest.fail("Closing the app must discard the recording")

    controller, view, events = app(record, unexpected_asr)
    controller.toggle()
    path = paths.get(timeout=3)
    future = controller.future
    controller.shutdown()
    future.result(timeout=0)
    assert not path.parent.exists()
    assert events.empty() and view.review is None


def test_abort_transcribing_and_ignore_stale_events_after_new_job(app):
    paths = SimpleQueue()
    recordings = deque([True, False])
    cleaner = Cleaner("Must not run")

    def record(path, stop, cancel):
        if recordings.popleft():
            return True
        assert stop.wait(3)
        return False

    def transcribe(path, cancel):
        paths.put(path)
        assert cancel.wait(3)
        raise WorkError("Late error")

    controller, view, events = app(record, transcribe, cleaner)
    controller.toggle()
    old_job, old_future = controller.job, controller.future
    until(controller, events, State.TRANSCRIBING)
    old_path = paths.get(timeout=3)
    controller.abort()
    assert controller.state is State.IDLE
    controller.toggle()
    assert controller.job.id != old_job.id
    old_future.result(timeout=3)
    assert not old_path.parent.exists()
    controller.handle(events.get(timeout=3))  # Actual stale error.
    controller.handle(Progress(old_job.id, State.CLEANING))
    controller.handle(Finished(old_job.id, text="Late result"))
    assert controller.state is State.RECORDING
    assert cleaner.inputs == []
    assert view.history[-1] == (State.RECORDING, "Recording…")
    assert view.review is None


def test_abort_cleanup_cancels_in_flight_http(app):
    started, cancelled = Event(), Event()
    config_path = Path(__file__).resolve().parents[1] / "config.example.toml"

    async def request(_):
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    cleaner = OpenAICleanup(load_config(config_path).cleanup, httpx.MockTransport(request))
    controller, view, events = app(lambda *_: True, lambda *_: "Raw", cleaner)
    controller.toggle()
    until(controller, events, State.CLEANING)
    assert started.wait(3)
    future = controller.future
    controller.abort()
    assert controller.state is State.IDLE
    future.result(timeout=3)
    assert cancelled.is_set()
    assert events.empty() and view.review is None


def test_hotkeys_use_physical_press_edges():
    toggle = Shortcut.parse("Alt+Y")
    keys = KeyPresses(Hotkeys(toggle, toggle, Shortcut.parse("Ctrl+Y"), True))
    assert keys.press("left-alt", "alt") is None
    assert keys.press("right-alt", "alt") is None
    keys.release("left-alt")
    assert keys.press("key-y", "y") is Hotkey.TOGGLE
    assert keys.press("key-y", "y") is None
    keys.release("right-alt")
    keys.press("ctrl", "ctrl")
    assert keys.press("key-y", "y") is None  # Changing modifiers does not release Y.
    keys.release("key-y")
    assert keys.press("key-y", "y") is Hotkey.ABORT
    assert keys.press("key-y", "y") is None


def test_configured_hotkeys_start_stop_and_abort(app, tmp_path):
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        '[hotkeys]\nstart = "Alt+R"\nstop = "Alt+S"\nabort = "Ctrl+Q"\n'
        '[cleanup]\nenabled = false\n',
        encoding="utf-8",
    )
    presses = KeyPresses(load_config(config_path).hotkeys)
    controller, view, events = app(lambda _, stop, cancel: stop.wait(3), lambda *_: "Finished.")

    def press(modifier, letter):
        assert presses.press(modifier, modifier) is None
        action = presses.press(letter, letter)
        assert action is not None
        controller.handle(action)
        presses.release(letter)
        presses.release(modifier)

    press("alt", "s")
    assert controller.state is State.IDLE
    press("alt", "r")
    assert controller.state is State.RECORDING
    press("alt", "r")
    assert controller.state is State.RECORDING
    press("ctrl", "q")
    assert controller.state is State.IDLE
    press("alt", "r")
    press("alt", "s")
    assert controller.state is State.TRANSCRIBING
    until(controller, events, State.REVIEW)
    assert view.review == "Finished."
