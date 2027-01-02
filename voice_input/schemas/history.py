"""Records shown in the transcript history."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class HistoryEntry:
    id: int
    created_at: datetime
    preview: str
