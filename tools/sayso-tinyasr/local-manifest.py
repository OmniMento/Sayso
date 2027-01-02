"""Write a development manifest for an explicitly chosen Windows x64 helper."""

import argparse
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import sys


def main() -> None:
    tools_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--helper", type=Path, default=tools_dir / "target" / "release" / "sayso-tinyasr.exe")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--assets-dir", type=Path, help="Use available local copies of pinned .gz files")
    args = parser.parse_args()

    helper = args.helper.resolve(strict=True)
    with helper.open("rb") as file:
        sha256 = hashlib.file_digest(file, "sha256").hexdigest()
    sys.path.insert(0, str(tools_dir.parents[1]))
    from voice_input.asr_assets.manifest import MANIFEST

    manifest = asdict(MANIFEST)
    manifest["helpers"]["windows-x86_64"] = {
        "path": str(helper),
        "sha256": sha256,
        "size": helper.stat().st_size,
    }
    if args.assets_dir is not None:
        if not args.assets_dir.is_dir():
            parser.error("--assets-dir must be an existing directory")
        assets = [(f"{model}.tzf.gz", entry) for model, entry in manifest["models"].items()]
        assets.append(("silero_vad.onnx.gz", manifest["vad"]))
        for filename, entry in assets:
            local = args.assets_dir / filename
            if local.is_file():
                entry.pop("url")
                entry["path"] = str(local.resolve(strict=True))
    args.output.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Windows x64 helper SHA-256: {sha256}")


if __name__ == "__main__":
    main()
