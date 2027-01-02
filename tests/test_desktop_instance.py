from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from voice_input import __main__ as cli, desktop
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


def test_restart_releases_real_guard_before_starting_replacement(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    mutex_name = rf"Local\Sayso.Test.{uuid4()}"
    monkeypatch.setattr(instance, "WINDOWS_MUTEX_NAME", mutex_name)
    config = tmp_path / "config.toml"
    config.write_text('[asr]\nmodel = "base"\n[cleanup]\nenabled = false\n', encoding="utf-8")

    def restart(settings, **_kwargs):
        assert settings.asr.model == "base"
        config.write_text('[asr]\nmodel = "small"\n[cleanup]\nenabled = false\n', encoding="utf-8")
        return True

    monkeypatch.setattr(desktop, "run_desktop", restart)
    popen = subprocess.Popen

    def start_replacement(argv):
        assert argv[-2:] == ["--config", str(config)]
        child = popen(
            [sys.executable, "-c", CHILD_SETUP +
             "from voice_input import __main__ as cli, desktop\n"
             "def check(settings, **kwargs):\n"
             "    assert settings.asr.model == 'small'\n"
             "    assert str(kwargs['config_path']) == sys.argv[-1]\n"
             "    print('loaded')\n"
             "desktop.run_desktop = check\n"
             "raise SystemExit(cli.main())\n", mutex_name, "--config", str(config)],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        stdout, stderr = child.communicate(timeout=10)
        assert child.returncode == 0, stderr
        assert stdout.strip() == b"loaded"
        return child

    monkeypatch.setattr(cli.subprocess, "Popen", start_replacement)
    assert cli.launch_desktop(config, portable=False)
