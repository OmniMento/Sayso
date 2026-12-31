import asyncio
from collections import deque
from pathlib import Path
from queue import SimpleQueue
from threading import Event
from types import SimpleNamespace

import httpx
import pytest

from voice_input.adapters import OpenAICleanup, WorkError
from voice_input.config import Hotkeys, Shortcut, load_config
from voice_input.hotkeys import KeyPresses
from voice_input.workflow import Controller, Finished, Hotkey, Pipeline, Progress, State


class View:
    def __init__(self):
        self.history = []
        self.review = None
        self.cleanup_failed = False

    def status(self, state, message):
        self.history.append((state, message))

    def open_review(self, text, *, cleanup_failed=False):
        assert self.review is None
        self.review = text
        self.cleanup_failed = cleanup_failed

    def close_review(self):
        self.review = None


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


def test_recording_waits_for_model_preload(app):
    controller, view, events = app(lambda *_: True, lambda *_: "Ready to dictate.")
    controller.prepare(SimpleNamespace(display_name="Test ASR", prepare=lambda _report_setup: None))
    controller.handle(Hotkey.TOGGLE)
    assert controller.state is State.LOADING
    until(controller, events, State.IDLE)
    controller.handle(Hotkey.TOGGLE)
    until(controller, events, State.REVIEW)
    assert view.review == "Ready to dictate."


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
