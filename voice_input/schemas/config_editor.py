"""Descriptions of the fields shown in the config editor."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Field:
    section: str
    key: str
    label: str
    kind: str = "text"
    default: str | bool = ""
    optional: bool = False
