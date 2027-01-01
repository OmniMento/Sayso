"""Collect license and notice files for the locked TinyASR helper dependencies."""

import json
from pathlib import Path
import re
import shutil
import subprocess


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "tools" / "sayso-tinyasr" / "Cargo.toml"
OUTPUT = ROOT / "build" / "tinyasr-licenses"


def main() -> None:
    result = subprocess.run(
        ["cargo", "metadata", "--locked", "--format-version", "1", "--manifest-path", str(MANIFEST)],
        check=True, stdout=subprocess.PIPE,
    )
    for package in json.loads(result.stdout)["packages"]:
        if package["source"] is None:
            continue
        name, version = package["name"], package["version"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name) or not re.fullmatch(r"[A-Za-z0-9.+_-]+", version):
            raise ValueError("Invalid Cargo package name or version.")
        source = Path(package["manifest_path"]).parent
        files = [
            path for path in source.iterdir()
            if path.is_file() and re.match(r"^(license|copying|notice)([._-].*)?$", path.name, re.I)
        ]
        if not files:
            raise ValueError(f"No license file found for {name} {version}.")
        destination = OUTPUT / f"{name}-{version}"
        destination.mkdir(parents=True, exist_ok=True)
        for path in files:
            shutil.copyfile(path, destination / path.name)


if __name__ == "__main__":
    main()
