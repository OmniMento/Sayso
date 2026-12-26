"""Stage GitHub releases and hand checked packages to Velopack."""

from dataclasses import dataclass
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import sys
from threading import Event
from time import monotonic
from typing import Callable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
import httpx
import velopack

APP_ID = "OmniMento.Sayso"
RELEASES = "https://github.com/OmniMento/Sayso/releases"
FEED = "releases.win.json"
SIGNATURE = FEED + ".sig"
PUBLIC_KEY = bytes.fromhex("74b2987bba042f37b08e15603e30fedd7650d1480ec33506f26e8eac5b9c24a7")
VERSION = r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
MAX_PACKAGE = 2 * 1024**3
# Switch this on when releases ship an Ed25519 signature. Never fall back if required.
REQUIRE_SIGNED_FEED = False
DOWNLOAD_HOSTS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
UPDATE_ERRORS = (httpx.HTTPError, InvalidSignature, OSError, RuntimeError, ValueError)


@dataclass(frozen=True)
class Release:
    version: str
    filename: str
    digest: str
    size: int
    feed: bytes
    signature: bytes | None


def check_download_origin(request: httpx.Request) -> None:
    url = request.url
    if url.scheme != "https" or url.host not in DOWNLOAD_HOSTS or url.port not in (None, 443) or url.userinfo:
        raise httpx.RequestError("Unexpected update download origin", request=request)


def release_client() -> httpx.Client:
    return httpx.Client(
        follow_redirects=True, max_redirects=5, timeout=10, trust_env=False,
        headers={"Accept-Encoding": "identity"},
        event_hooks={"request": [check_download_origin]},
    )


def read_metadata(client: httpx.Client, url: str, limit: int) -> bytes:
    deadline = monotonic() + 15
    with client.stream("GET", url) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_bytes():
            data.extend(chunk)
            if len(data) > limit or monotonic() > deadline:
                raise ValueError("Release metadata exceeded its limits")
    return bytes(data)


def release_asset(feed: bytes, signature: bytes) -> tuple[str, str, str, int]:
    Ed25519PublicKey.from_public_bytes(PUBLIC_KEY).verify(signature, feed)
    return parse_asset(feed)


def parse_asset(feed: bytes) -> tuple[str, str, str, int]:
    try:
        asset, = json.loads(feed)["Assets"]
        version, filename, digest, size = (
            asset["Version"], asset["FileName"], asset["SHA256"], asset["Size"],
        )
        if (
            not re.fullmatch(VERSION, version, flags=re.ASCII)
            or asset["PackageId"] != APP_ID or asset["Type"] != "Full"
            or filename != f"{APP_ID}-{version}-full.nupkg"
            or not re.fullmatch(r"[a-fA-F0-9]{64}", digest)
            or type(size) is not int or not 0 < size <= MAX_PACKAGE
        ):
            raise ValueError("Unexpected release asset")
    except (KeyError, TypeError) as exc:
        raise ValueError("Invalid release feed") from exc
    return version, filename, digest.lower(), size


def version_parts(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def installed_version(folder: Path) -> str | None:
    try:
        manager = velopack.UpdateManager(str(folder))
        if manager.get_app_id() == APP_ID:
            version = manager.get_current_version()
            if re.fullmatch(VERSION, version, flags=re.ASCII):
                return version
    except UPDATE_ERRORS:
        pass
    return None


def check_update(installed: str) -> Release | None:
    try:
        with release_client() as client:
            url = f"{RELEASES}/latest/download"
            feed = read_metadata(client, f"{url}/{FEED}", 65536)
            signature = read_metadata(client, f"{url}/{SIGNATURE}", 64) if REQUIRE_SIGNED_FEED else None
            asset = release_asset(feed, signature) if signature is not None else parse_asset(feed)
            if version_parts(asset[0]) > version_parts(installed):
                return Release(*asset, feed, signature)
    except UPDATE_ERRORS:
        # A missing or inaccessible feed must not interfere with dictation.
        pass
    return None


def stage_update(
    folder: Path, release: Release, cancel: Event, report: Callable[[int], None] | None,
) -> bool:
    if cancel.is_set():
        return False
    try:
        with release_client() as client:
            folder.mkdir(parents=True, exist_ok=True)
            partial = folder / "download.part"
            try:
                received = 0
                checksum = sha256()
                deadline = monotonic() + 900
                with client.stream("GET", f"{RELEASES}/download/v{release.version}/{release.filename}") as response:
                    response.raise_for_status()
                    with partial.open("wb") as output:
                        for chunk in response.iter_bytes(1024 * 1024):
                            if cancel.is_set():
                                return False
                            received += len(chunk)
                            if received > release.size or monotonic() > deadline:
                                raise ValueError("Update download exceeded its limits")
                            checksum.update(chunk)
                            output.write(chunk)
                            if report is not None:
                                report(received)
                if cancel.is_set():
                    return False
                if received != release.size or checksum.hexdigest() != release.digest:
                    raise ValueError("Update package did not match the release feed")
                partial.replace(folder / release.filename)
                if release.signature is not None:
                    (folder / SIGNATURE).write_bytes(release.signature)
                partial.write_bytes(release.feed)
                partial.replace(folder / FEED)
                return True
            finally:
                partial.unlink(missing_ok=True)
    except UPDATE_ERRORS:
        return False


def remove_staged(folder: Path, package: Path) -> None:
    (folder / FEED).unlink(missing_ok=True)
    (folder / SIGNATURE).unlink(missing_ok=True)
    package.unlink(missing_ok=True)


def apply_staged(folder: Path, installed: str, *, automatic: bool, version_to_apply: str | None = None) -> bool:
    """Schedule a restart only after rechecking the local package and update policy."""
    try:
        feed = (folder / FEED).read_bytes()
        version, filename, digest, size = (
            release_asset(feed, (folder / SIGNATURE).read_bytes()) if REQUIRE_SIGNED_FEED else parse_asset(feed)
        )
        package = folder / filename
        if version_parts(version) <= version_parts(installed):
            remove_staged(folder, package)
            return False
        if not (automatic or version == version_to_apply) or package.stat().st_size != size:
            return False
        with package.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != digest:
                return False
        manager = velopack.UpdateManager(str(folder))
        update = manager.check_for_updates()
        if update is None or update.TargetFullRelease.Version != version:
            return False
        manager.download_updates(update)
        # Velopack has its own copy. Consume the staged update so a failed restart
        # cannot repeatedly exit Sayso on launch.
        remove_staged(folder, package)
        manager.wait_exit_then_apply_updates(update, silent=True, restart_args=sys.argv[1:])
        return True
    except UPDATE_ERRORS:
        # An unusable staged update must never prevent dictation from starting.
        return False
