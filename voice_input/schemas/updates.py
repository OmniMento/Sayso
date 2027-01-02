"""Verified release information used by the updater."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ReleaseAsset:
    version: str
    filename: str
    digest: str
    size: int


@dataclass(frozen=True)
class Release(ReleaseAsset):
    feed: bytes
    signature: bytes | None
