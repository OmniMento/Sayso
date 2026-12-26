"""Sign the Velopack feed after checking that it describes the built package."""

from hashlib import file_digest
import os
from pathlib import Path
import sys

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from voice_input.windows_updates import FEED, SIGNATURE, release_asset


def sign_release(folder: Path, expected_version: str) -> None:
    key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(os.environ["UPDATE_SIGNING_KEY"]))
    feed = (folder / FEED).read_bytes()
    signature = key.sign(feed)
    version, filename, digest, size = release_asset(feed, signature)
    package = folder / filename
    with package.open("rb") as stream:
        if (
            version != expected_version or package.stat().st_size != size
            or file_digest(stream, "sha256").hexdigest() != digest
        ):
            raise ValueError("The generated package does not match the release feed")
    (folder / SIGNATURE).write_bytes(signature)


if __name__ == "__main__":
    sign_release(Path(sys.argv[1]), sys.argv[2])
