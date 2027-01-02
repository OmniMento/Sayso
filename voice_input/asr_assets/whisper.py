"""Pinned whisper.cpp model downloads and bundled Windows executable."""

import hashlib
import os
from pathlib import Path
import platform
import ssl
from stat import S_ISREG
import sys
from tempfile import NamedTemporaryFile
from typing import Callable

import httpx
import truststore

from ..schemas.assets import DownloadPin, ModelPin


REVISION = "5359861c739e955e79d9a303bcbc70fb988958b1"
# Sizes and SHA-256 values from ggerganov/whisper.cpp's Hugging Face LFS metadata.
MODELS = {
    "tiny": ModelPin(77691713, "be07e048e1e599ad46341c8d2a135645097a538221678b7acdd1b1919c6e1b21"),
    "tiny.en": ModelPin(77704715, "921e4cf8686fdd993dcd081a5da5b6c365bfde1162e72b08d75ac75289920b1f"),
    "base": ModelPin(147951465, "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe"),
    "base.en": ModelPin(147964211, "a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002"),
    "small": ModelPin(487601967, "1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b"),
    "small.en": ModelPin(487614201, "c6138d6d58ecc8322097e0f987c32f1be8bb0a18532a3f88f734d1bbf9c41e5d"),
    "medium": ModelPin(1533763059, "6c14d5adee5f86394037b4e4e8b59f1673b6cee10e3cf0b11bbdbee79c156208"),
    "large-v3-turbo": ModelPin(1624555275, "1fc70f774d38eb169993ac391eea357ef47c88757ef72ee5943879b7e8e2bc69"),
    "large-v3-turbo-q5_0": ModelPin(574041195, "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2"),
    "large-v3": ModelPin(3095033483, "64d182b440b98d5203c4f9bd541544d84c605196c4f7b845dfa11fb23594d1e2"),
}
BLOCK_SIZE = 1024 * 1024
VAD_FILENAME = "ggml-silero-v5.1.2.bin"
VAD = DownloadPin(
    "https://huggingface.co/ggml-org/whisper-vad/resolve/"
    "9ffd54a1e1ee413ddf265af9913beaf518d1639b/ggml-silero-v5.1.2.bin",
    "29940d98d42b91fbd05ce489f3ecf7c72f0a42f027e4875919a28fb4c04ea2cf",
    885098,
)


class WhisperAssetError(ValueError):
    pass


def bundled_executable() -> Path:
    if sys.platform != "win32" or platform.machine().lower() not in ("amd64", "x86_64"):
        raise WhisperAssetError("Bundled whisper.cpp supports Windows x64. "
                                "Use whisper_cli with your own executable on this platform.")
    root = Path(__file__).resolve().parents[2]
    folder = root / "whisper" if getattr(sys, "frozen", False) else root / "build" / "whisper-b5907"
    path = folder / "whisper-cli.exe"
    if not path.is_file():
        raise WhisperAssetError("Bundled whisper.cpp is missing. Run the Windows build or reinstall Sayso.")
    return path


def _verified(path: Path, size: int, expected: str) -> bool:
    try:
        info = path.lstat()
        if not S_ISREG(info.st_mode) or info.st_size != size:
            return False
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest() == expected
    except FileNotFoundError:
        return False


def resolve_model(
    model: str, cache_dir: Path | None, report: Callable[[str, int, int], None],
    check_cancel: Callable[[], None],
) -> Path:
    pin = MODELS[model]
    filename = f"ggml-{model}.bin"
    url = f"https://huggingface.co/ggerganov/whisper.cpp/resolve/{REVISION}/{filename}"
    return _resolve_asset(filename, pin.size, pin.sha256, url, cache_dir, report, check_cancel)


def resolve_vad(
    cache_dir: Path | None, report: Callable[[str, int, int], None],
    check_cancel: Callable[[], None],
) -> Path:
    return _resolve_asset(VAD_FILENAME, VAD.size, VAD.sha256, VAD.url, cache_dir, report, check_cancel)


def _resolve_asset(
    filename: str, size: int, expected: str, url: str, cache_dir: Path | None,
    report: Callable[[str, int, int], None], check_cancel: Callable[[], None],
) -> Path:
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    directory = cache_dir or local / "Sayso" / "cache" / "whisper"
    path = directory.absolute() / expected / filename
    staging = None
    try:
        check_cancel()
        if _verified(path, size, expected):
            return path
        path.parent.mkdir(parents=True, exist_ok=True)
        report(filename, 0, size)

        def check_request(request: httpx.Request) -> None:
            if request.url.scheme != "https" or request.url.userinfo:
                raise WhisperAssetError("Whisper model redirects must use HTTPS without credentials.")

        digest = hashlib.sha256()
        received = 0
        with NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False) as file:
            staging = Path(file.name)
            with httpx.Client(
                timeout=20, follow_redirects=True, verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
                event_hooks={"request": [check_request]},
            ) as client, client.stream("GET", url, headers={"Accept-Encoding": "identity"}) as response:
                response.raise_for_status()
                for chunk in response.iter_raw(BLOCK_SIZE):
                    check_cancel()
                    received += len(chunk)
                    if received > size:
                        raise WhisperAssetError("Whisper model download is larger than expected.")
                    file.write(chunk)
                    digest.update(chunk)
                    report(filename, received, size)
        if received != size or digest.hexdigest() != expected:
            raise WhisperAssetError("Whisper model download is incomplete or failed SHA-256 verification.")
        check_cancel()
        try:
            staging.replace(path)
        except PermissionError:
            if not _verified(path, size, expected):
                raise
        return path
    except httpx.HTTPError:
        raise WhisperAssetError("Cannot download the Whisper model. Check your connection and retry.") from None
    except OSError:
        raise WhisperAssetError("Cannot read or write the Whisper model cache. "
                                "Check permissions and free disk space.") from None
    finally:
        if staging is not None:
            staging.unlink(missing_ok=True)
