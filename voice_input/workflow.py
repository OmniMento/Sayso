"""GUI-thread state machine and the single background job worker."""

import asyncio
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path
from queue import SimpleQueue
from tempfile import TemporaryDirectory
from threading import Event
from typing import Callable, Protocol
from uuid import UUID, uuid4

from .adapters import (
    Cancelled, ModelSetupProgress, PreparableAsr, TextCleanup, WorkError, check_cancelled,
    clean_until_cancelled,
)
from .config import ConfigError


class State(Enum):
    CONFIG_ERROR = auto()
    LOADING = auto()
    IDLE = auto()
    RECORDING = auto()
    TRANSCRIBING = auto()
    CLEANING = auto()
    REVIEW = auto()


PROCESSING_MESSAGES = {
    State.TRANSCRIBING: "Transcribing audio to text…",
    State.CLEANING: "Cleaning up the text…",
}


class Hotkey(Enum):
    TOGGLE = auto()
    START = auto()
    STOP = auto()
    ABORT = auto()


class View(Protocol):
    def status(self, state: State, message: str) -> None: ...
    def model_setup(self, progress: ModelSetupProgress) -> None: ...
    def open_review(self, text: str, *, cleanup_failed: bool = False) -> None: ...
    def close_review(self) -> None: ...


@dataclass
class Job:
    id: UUID = field(default_factory=uuid4)
    stop: Event = field(default_factory=Event)
    cancel: Event = field(default_factory=Event)


@dataclass(frozen=True)
class Progress:
    job_id: UUID
    state: State


@dataclass(frozen=True)
class Finished:
    job_id: UUID
    text: str = ""
    error: str | None = None
    cleanup_failed: bool = False


@dataclass(frozen=True)
class Prepared:
    job_id: UUID
    error: str | None = None


@dataclass(frozen=True)
class SetupProgress:
    job_id: UUID
    progress: ModelSetupProgress


EventQueue = SimpleQueue[Progress | Finished | Prepared | Hotkey | SetupProgress]


class Pipeline:
    def __init__(
        self,
        record: Callable[[Path, Event, Event], bool],
        transcribe: Callable[[Path, Event], str],
        cleaner: TextCleanup | None,
        events: EventQueue,
    ):
        self.record = record
        self.transcribe = transcribe
        self.cleaner = cleaner
        self.events = events

    def run(self, job: Job) -> None:
        try:
            check_cancelled(job.cancel)
            result = ""
            cleanup_failed = False
            with TemporaryDirectory(prefix="voice-input-") as directory:
                audio = Path(directory) / "audio.wav"
                captured = self.record(audio, job.stop, job.cancel)
                check_cancelled(job.cancel)
                if captured:
                    self.events.put(Progress(job.id, State.TRANSCRIBING))
                    result = self.transcribe(audio, job.cancel)
                    check_cancelled(job.cancel)
                    if self.cleaner is not None:
                        self.events.put(Progress(job.id, State.CLEANING))
                        try:
                            result = asyncio.run(
                                clean_until_cancelled(self.cleaner, result, job.cancel)
                            )
                        except (WorkError, ConfigError):
                            cleanup_failed = True
            check_cancelled(job.cancel)
            self.events.put(Finished(job.id, text=result, cleanup_failed=cleanup_failed))
        except Cancelled:
            return
        except (WorkError, ConfigError) as exc:
            self.events.put(Finished(job.id, error=str(exc)))
        except Exception as exc:
            # Third-party exceptions can include request bodies or transcript text.
            self.events.put(Finished(job.id, error=f"Dictation failed ({type(exc).__name__})."))


class Controller:
    """Call only on the GUI thread. Workers may post events but cannot publish UI."""

    def __init__(self, view: View, pipeline: Pipeline):
        self.view = view
        self.pipeline = pipeline
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dictation")
        self.state = State.IDLE
        self.job: Job | None = None
        self.future: Future[None] | None = None
        self.preparable: PreparableAsr | None = None
        self.preparation: Job | None = None
        self._set_state(State.IDLE, "Ready.")

    def _set_state(self, state: State, message: str) -> None:
        self.state = state
        self.view.status(state, message)

    def prepare(self, adapter: PreparableAsr) -> None:
        self.preparable = adapter

    def _start_preparation(self, adapter: PreparableAsr) -> None:
        self.preparation = Job()
        self._set_state(State.LOADING, f"Preparing {adapter.display_name}…")
        self.future = self.executor.submit(self._prepare_adapter, adapter, self.preparation)

    def _prepare_adapter(self, adapter: PreparableAsr, job: Job) -> None:
        try:
            adapter.prepare(lambda progress: self.pipeline.events.put(SetupProgress(job.id, progress)), job.cancel)
            check_cancelled(job.cancel)
        except Cancelled:
            return
        except WorkError as exc:
            self.pipeline.events.put(Prepared(job.id, error=str(exc)))
        except Exception as exc:
            self.pipeline.events.put(Prepared(
                job.id,
                error=f"Could not prepare {adapter.display_name} ({type(exc).__name__}).",
            ))
        else:
            self.pipeline.events.put(Prepared(job.id))

    def toggle(self) -> None:
        if self.state is State.IDLE:
            if self.preparable is not None:
                self._start_preparation(self.preparable)
            else:
                self._start_recording()
        elif self.state is State.RECORDING:
            self.job.stop.set()
            self._set_state(State.TRANSCRIBING, PROCESSING_MESSAGES[State.TRANSCRIBING])

    def _start_recording(self) -> None:
        self.job = Job()
        self._set_state(State.RECORDING, "Recording…")
        self.future = self.executor.submit(self.pipeline.run, self.job)

    def _cancel_job(self) -> None:
        if self.job is not None:
            self.job.cancel.set()
            self.job.stop.set()
            self.future.cancel()
            self.job = self.future = None

    def abort(self) -> None:
        if self.preparation is not None:
            self.preparation.cancel.set()
            self.preparation = None
            if self.future is not None:
                self.future.cancel()
                self.future = None
            self._set_state(State.IDLE, "Aborted.")
        elif self.job is not None:
            self._cancel_job()
            self._set_state(State.IDLE, "Aborted.")

    def dismiss(self) -> None:
        if self.state is State.REVIEW:
            self.view.close_review()
            self._set_state(State.IDLE, "Ready.")

    def handle(self, event: Progress | Finished | Prepared | Hotkey | SetupProgress) -> None:
        if isinstance(event, SetupProgress):
            if self.preparation is not None and event.job_id == self.preparation.id:
                self.view.model_setup(event.progress)
            return
        if isinstance(event, Prepared):
            if self.preparation is not None and event.job_id == self.preparation.id:
                self.preparation = None
                self.future = None
                if event.error:
                    self._set_state(State.IDLE, event.error)
                else:
                    self._start_recording()
            return
        if isinstance(event, Hotkey):
            if event is Hotkey.ABORT:
                self.abort()
            elif (
                event is Hotkey.TOGGLE
                or (event is Hotkey.START and self.state is State.IDLE)
                or (event is Hotkey.STOP and self.state is State.RECORDING)
            ):
                self.toggle()
            return
        if self.job is None or event.job_id != self.job.id:
            return
        if isinstance(event, Progress):
            self._set_state(event.state, PROCESSING_MESSAGES[event.state])
            return

        self.job = self.future = None
        if event.error:
            self._set_state(State.IDLE, event.error)
        elif not event.text.strip():
            self._set_state(State.IDLE, "No text to review.")
        else:
            self._set_state(State.REVIEW, "Review ready.")
            self.view.open_review(event.text, cleanup_failed=event.cleanup_failed)

    def shutdown(self) -> None:
        if self.preparation is not None:
            self.preparation.cancel.set()
        self._cancel_job()
        self.executor.shutdown(wait=True, cancel_futures=True)
