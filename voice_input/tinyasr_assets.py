"""Fetch and verify the selected TinyASR artifacts in a per-user cache."""

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import ssl
from stat import S_ISREG
import sys
from tempfile import NamedTemporaryFile
from time import monotonic
from typing import Callable, Iterator

import httpx
import truststore

from .tinyasr_manifest import MANIFEST


MANIFEST_ENV = "SAYSO_TINYASR_MANIFEST"
BLOCK_SIZE = 1024 * 1024
MAX_ASSET_SIZE = 128 * BLOCK_SIZE
AssetReporter = Callable[[str, int, int], None]


class AssetError(ValueError):
    pass


def bundled_helper() -> Path:
    if getattr(sys, "frozen", False):
        return Path(__file__).resolve().parents[1] / "tinyasr" / "sayso-tinyasr.exe"
    return Path(__file__).resolve().parents[1] / "tools" / "sayso-tinyasr" / "target" / "release" / "sayso-tinyasr.exe"


def helper_platform() -> str:
    machine = platform.machine().lower()
    if sys.platform == "win32" and machine in ("amd64", "x86_64"):
        return "windows-x86_64"
    raise AssetError(f"TinyASR is unsupported on {sys.platform}/{machine}. "
                     "This experiment supports Windows x64.")


def validate_url(url: httpx.URL, development: bool) -> None:
    loopback = url.host in ("127.0.0.1", "::1", "localhost")
    if (
        not url.host or url.userinfo or url.fragment
        or not (url.scheme == "https" or (development and loopback and url.scheme == "http"))
    ):
        raise AssetError("TinyASR asset URLs must use HTTPS (or loopback HTTP for development).")


@dataclass(frozen=True)
class Asset:
    filename: str
    sha256: str
    size: int
    source: Path | httpx.URL

    @classmethod
    def parse(cls, filename: str, entry: dict, development: bool) -> "Asset":
        if not isinstance(entry, dict) or set(entry) - {"size", "sha256", "path", "url"}:
            raise AssetError(f"Invalid TinyASR manifest entry for {filename}.")
        size, sha256 = entry.get("size"), entry.get("sha256")
        if (
            type(size) is not int or not 0 < size <= MAX_ASSET_SIZE
            or not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", sha256)
        ):
            raise AssetError(f"Invalid TinyASR size or SHA-256 for {filename}.")
        try:
            if development and "path" in entry and "url" not in entry:
                source = Path(entry["path"])
                if source.is_absolute() and "\0" not in str(source):
                    return cls(filename, sha256, size, source)
            elif "url" in entry and "path" not in entry:
                if isinstance(entry["url"], str):
                    url = httpx.URL(entry["url"])
                    validate_url(url, development)
                    return cls(filename, sha256, size, url)
        except (TypeError, httpx.InvalidURL):
            pass
        raise AssetError(f"Invalid TinyASR source for {filename}.")


@dataclass(frozen=True)
class TinyAsrAssets:
    directory: Path
    development: bool
    helper: Asset
    model: Asset
    vad: Asset

    @classmethod
    def for_model(cls, model: str) -> "TinyAsrAssets":
        target = helper_platform()
        override = os.environ.get(MANIFEST_ENV)
        manifest = MANIFEST
        if override:
            try:
                manifest = json.loads(Path(override).read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                raise AssetError(f"Cannot read {MANIFEST_ENV} as a local JSON manifest.") from None
        if (
            not isinstance(manifest, dict) or set(manifest) != {"version", "helpers", "models", "vad"}
            or type(manifest["version"]) is not int or manifest["version"] != 1
            or not all(isinstance(manifest[key], dict) for key in ("helpers", "models", "vad"))
        ):
            raise AssetError("Invalid TinyASR v1 asset manifest.")
        if override and target not in manifest["helpers"]:
            raise AssetError(f"TinyASR manifest has no helper for {target}.")
        if model not in manifest["models"]:
            raise AssetError(f"TinyASR manifest has no model pack for {model}.")
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        directory = (local / "Sayso" / "cache" / "tinyasr" / f"v{manifest['version']}").absolute()
        development = bool(override)
        if override:
            helper = Asset.parse("sayso-tinyasr.exe", manifest["helpers"][target], True)
        else:
            source = bundled_helper()
            try:
                size = source.stat().st_size
                if not 0 < size <= MAX_ASSET_SIZE:
                    raise OSError("Invalid helper size")
                with source.open("rb") as file:
                    digest = hashlib.file_digest(file, "sha256").hexdigest()
            except OSError:
                raise AssetError("TinyASR helper is missing from the app. Rebuild or reinstall Sayso.") from None
            helper = Asset("sayso-tinyasr.exe", digest, size, source)
        return cls(
            directory, development,
            helper,
            Asset.parse(f"{model}.tzf.gz", manifest["models"][model], development),
            Asset.parse("silero_vad.onnx.gz", manifest["vad"], development),
        )

    @contextmanager
    def _chunks(self, asset: Asset) -> Iterator[Iterator[bytes]]:
        if isinstance(asset.source, Path):
            try:
                file = asset.source.open("rb")
            except FileNotFoundError:
                raise AssetError(f"TinyASR local artifact is missing: {asset.filename}.") from None
            with file:
                yield iter(lambda: file.read(BLOCK_SIZE), b"")
            return

        def check_request(request: httpx.Request) -> None:
            validate_url(request.url, self.development)

        try:
            with httpx.Client(
                timeout=20, follow_redirects=True, trust_env=asset.source.scheme == "https",
                verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
                event_hooks={"request": [check_request]},
            ) as client, client.stream("GET", asset.source, headers={"Accept-Encoding": "identity"}) as response:
                if response.status_code in (404, 410):
                    raise AssetError(f"TinyASR artifact is missing: {asset.filename} (HTTP {response.status_code}).")
                response.raise_for_status()
                yield response.iter_raw(BLOCK_SIZE)
        except httpx.HTTPStatusError as exc:
            raise AssetError(f"TinyASR download failed for {asset.filename} "
                             f"(HTTP {exc.response.status_code}).") from None
        except httpx.HTTPError:
            raise AssetError(f"No verified cached TinyASR {asset.filename}; download failed or was "
                             "interrupted. Check your connection and retry setup online.") from None

    def _fetch(self, asset: Asset, report: AssetReporter, check_cancel: Callable[[], None]) -> Path:
        path = self.directory / asset.sha256 / asset.filename
        staging = None
        try:
            check_cancel()
            if _verified(path, asset):
                return path
            path.parent.mkdir(parents=True, exist_ok=True)
            report(asset.filename, 0, asset.size)
            deadline = monotonic() + 300
            digest = hashlib.sha256()
            received = 0
            with NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False) as file:
                staging = Path(file.name)
                with self._chunks(asset) as chunks:
                    for chunk in chunks:
                        check_cancel()
                        if monotonic() >= deadline:
                            raise AssetError(f"TinyASR download timed out for {asset.filename}.")
                        received += len(chunk)
                        if received > asset.size:
                            raise AssetError(f"TinyASR download is larger than expected: {asset.filename}.")
                        file.write(chunk)
                        digest.update(chunk)
                        report(asset.filename, received, asset.size)
            if received != asset.size:
                raise AssetError(f"TinyASR download is incomplete: {asset.filename}.")
            if digest.hexdigest() != asset.sha256:
                raise AssetError(f"TinyASR SHA-256 checksum mismatch: {asset.filename}.")
            check_cancel()
            try:
                staging.replace(path)
            except PermissionError:
                # Another process may already be using the same verified entry.
                if not _verified(path, asset):
                    raise
            return path
        except OSError:
            raise AssetError(f"Cannot read or write TinyASR {asset.filename}. "
                             "Check cache permissions and free disk space.") from None
        finally:
            if staging is not None:
                staging.unlink(missing_ok=True)

    def resolve(self, report: AssetReporter, check_cancel: Callable[[], None]) -> tuple[Path, Path, Path]:
        return (
            self._fetch(self.helper, report, check_cancel) if self.development else self.helper.source,
            self._fetch(self.model, report, check_cancel),
            self._fetch(self.vad, report, check_cancel),
        )


def _verified(path: Path, asset: Asset) -> bool:
    try:
        info = path.lstat()
        if not S_ISREG(info.st_mode) or info.st_size != asset.size:
            return False
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest() == asset.sha256
    except FileNotFoundError:
        return False
