"""Write a development manifest for an explicitly chosen Windows x64 helper."""

import argparse
import hashlib
import json
from pathlib import Path
import runpy


def main() -> None:
    tools_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--helper", type=Path, default=tools_dir / "target" / "release" / "sayso-tinyasr.exe")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--assets-dir", type=Path, help="Use locally supplied copies of the pinned .gz files")
    args = parser.parse_args()

    helper = args.helper.resolve(strict=True)
    with helper.open("rb") as file:
        sha256 = hashlib.file_digest(file, "sha256").hexdigest()
    manifest_file = tools_dir.parents[1] / "voice_input" / "tinyasr_manifest.py"
    manifest = runpy.run_path(str(manifest_file))["MANIFEST"]
    manifest["helpers"]["windows-x86_64"] = {
        "path": str(helper),
        "sha256": sha256,
        "size": helper.stat().st_size,
    }
    if args.assets_dir is not None:
        assets = [(f"{model}.tzf.gz", entry) for model, entry in manifest["models"].items()]
        assets.append(("silero_vad.onnx.gz", manifest["vad"]))
        for filename, entry in assets:
            entry.pop("url")
            entry["path"] = str((args.assets_dir / filename).resolve(strict=True))
    args.output.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Windows x64 helper SHA-256: {sha256}")


if __name__ == "__main__":
    main()
