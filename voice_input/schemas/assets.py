"""Trusted asset descriptions used by the speech-model downloaders."""

from dataclasses import dataclass
from pathlib import Path

import httpx


@dataclass(frozen=True)
class ModelPin:
    size: int
    sha256: str


@dataclass(frozen=True)
class DownloadPin:
    url: str
    sha256: str
    size: int


@dataclass(frozen=True)
class TinyManifest:
    version: int
    helpers: dict[str, DownloadPin]
    models: dict[str, DownloadPin]
    vad: DownloadPin


@dataclass(frozen=True)
class Asset:
    filename: str
    sha256: str
    size: int
    source: Path | httpx.URL


@dataclass(frozen=True)
class TinyAssetSet:
    directory: Path
    development: bool
    helper: Asset
    model: Asset
    vad: Asset
