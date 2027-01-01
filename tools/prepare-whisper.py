"""Download and unpack the pinned whisper.cpp Windows CPU runtime for builds."""

import hashlib
from pathlib import Path
import ssl
from tempfile import NamedTemporaryFile
from zipfile import ZipFile

import httpx
import truststore


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "build" / "whisper-bin-b5907.zip"
OUTPUT = ROOT / "build" / "whisper-b5907"
URL = "https://github.com/ggml-org/whisper.cpp/releases/download/b5907/whisper-bin-x64.zip"
SIZE = 9168428
SHA256 = "ecca07b277d943e9b9f4712856a144b857271a6b333104e511e1988e80db582b"
FILES = (
    "whisper-cli.exe", "whisper.dll", "ggml.dll", "ggml-base.dll",
    *(f"ggml-cpu-{cpu}.dll" for cpu in (
        "x64", "sse42", "sandybridge", "haswell", "skylakex", "cannonlake",
        "cascadelake", "icelake", "alderlake",
    )),
)


def verified(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size != SIZE:
        return False
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest() == SHA256


def main() -> None:
    ARCHIVE.parent.mkdir(parents=True, exist_ok=True)
    if ARCHIVE.exists() and not verified(ARCHIVE):
        raise ValueError(f"Invalid cached whisper.cpp archive: {ARCHIVE}; remove it and retry.")
    if not ARCHIVE.exists():
        def check_request(request: httpx.Request) -> None:
            if request.url.scheme != "https" or request.url.userinfo:
                raise ValueError("whisper.cpp archive redirects must use HTTPS without credentials.")

        temporary = None
        try:
            with NamedTemporaryFile(dir=ARCHIVE.parent, suffix=".part", delete=False) as file:
                temporary = Path(file.name)
                with httpx.Client(
                    timeout=30, follow_redirects=True, verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
                    event_hooks={"request": [check_request]},
                ) as client, client.stream("GET", URL, headers={"Accept-Encoding": "identity"}) as response:
                    response.raise_for_status()
                    received = 0
                    for chunk in response.iter_raw(1024 * 1024):
                        received += len(chunk)
                        if received > SIZE:
                            raise ValueError("whisper.cpp archive exceeds the pinned size.")
                        file.write(chunk)
            if not verified(temporary):
                raise ValueError("whisper.cpp archive failed SHA-256 verification.")
            temporary.replace(ARCHIVE)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    OUTPUT.mkdir(parents=True, exist_ok=True)
    with ZipFile(ARCHIVE) as archive:
        for name in FILES:
            (OUTPUT / name).write_bytes(archive.read(f"Release/{name}"))
    (OUTPUT / "LICENSE.txt").write_bytes((ROOT / "tools" / "whisper-license.txt").read_bytes())


if __name__ == "__main__":
    main()
