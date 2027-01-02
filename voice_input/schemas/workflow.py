"""Internal dictation states and events."""

from dataclasses import dataclass, field
from enum import Enum, auto
from queue import SimpleQueue
from threading import Event
from uuid import UUID, uuid4


class ModelSetupStage(Enum):
    DOWNLOADING = auto()
    LOADING = auto()


@dataclass(frozen=True)
class ModelSetupProgress:
    stage: ModelSetupStage
    downloaded_bytes: int = 0
    total_bytes: int | None = None
    asset_name: str | None = None


class State(Enum):
    CONFIG_ERROR = auto()
    LOADING = auto()
    IDLE = auto()
    RECORDING = auto()
    TRANSCRIBING = auto()
    CLEANING = auto()
    REVIEW = auto()


class Hotkey(Enum):
    TOGGLE = auto()
    START = auto()
    STOP = auto()
    ABORT = auto()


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
