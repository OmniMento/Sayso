from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from voice_input import desktop_instance as instance


ROOT = Path(__file__).resolve().parents[1]
CHILD_SETUP = (
    "import sys\n"
    "from voice_input import desktop_instance as instance\n"
    "instance.WINDOWS_MUTEX_NAME = sys.argv.pop(1)\n"
)


def test_second_desktop_exits_and_guard_is_released_on_process_exit(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    mutex_name = rf"Local\Sayso.Test.{uuid4()}"
    monkeypatch.setattr(instance, "WINDOWS_MUTEX_NAME", mutex_name)

    with instance.desktop_instance() as acquired:
        assert acquired
        result = subprocess.run(
            [sys.executable, "-c", CHILD_SETUP + "from voice_input.__main__ import main\n"
             "raise SystemExit(main())\n", mutex_name, "--config", str(tmp_path / "missing.toml")],
            cwd=ROOT, capture_output=True, text=True, timeout=10,
        )
        assert result.returncode == 0, result.stderr
        assert not result.stderr
        assert not (tmp_path / "missing.toml").exists()

    result = subprocess.run(
        [sys.executable, "-c", CHILD_SETUP +
         "import os\n"
         "with instance.desktop_instance() as acquired:\n"
         "    os._exit(0 if acquired else 1)\n", mutex_name],
        cwd=ROOT, capture_output=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    with instance.desktop_instance() as acquired:
        assert acquired
