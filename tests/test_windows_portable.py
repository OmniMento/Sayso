from contextlib import nullcontext
import sys
from types import SimpleNamespace

from voice_input import __main__ as cli
from voice_input import desktop_instance
from voice_input.windows import portable as windows_portable


def test_portable_desktop_creates_config_and_preserves_user_edits(tmp_path, monkeypatch):
    loaded = []
    config_paths = []
    registrations = []
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(desktop_instance, "desktop_instance", lambda: nullcontext(True))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "argv", ["Sayso.exe"])
    def run_desktop(config, *, config_path, update_config):
        assert config_path == update_config
        loaded.append(config)
        config_paths.append(update_config)

    monkeypatch.setitem(sys.modules, "voice_input.desktop", SimpleNamespace(
        run_desktop=run_desktop, show_config_error=lambda *_: None,
    ))
    monkeypatch.setattr(windows_portable, "register_autostart", lambda: registrations.append(True))

    assert cli.main() == 0
    config = tmp_path / "Sayso" / "config.toml"
    assert loaded[-1].asr.model == "large-v3-turbo"
    assert config_paths[-1] == config
    assert not loaded[-1].cleanup.enabled
    assert '# endpoint = ' in config.read_text(encoding="utf-8")

    customized = '[asr]\nmodel = "small"\n[cleanup]\nenabled = false\n'
    config.write_text(customized, encoding="utf-8")
    assert cli.main() == 0
    assert loaded[-1].asr.model == "small"
    assert config.read_text(encoding="utf-8") == customized

    override = tmp_path / "override.toml"
    override.write_text(customized.replace("small", "base"), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["Sayso.exe", "--config", str(override)])
    assert cli.main() == 0
    assert loaded[-1].asr.model == "base"
    assert config_paths[-1] == override
    assert config.read_text(encoding="utf-8") == customized
    assert len(registrations) == 3


def test_autostart_registers_once_updates_moves_and_respects_removal(monkeypatch):
    run = windows_portable.RUN_KEY
    state = windows_portable.SAYSO_KEY
    approved = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
    values = {}
    writes = []

    def query_value(key, name):
        try:
            return values[key, name], 1
        except KeyError:
            raise FileNotFoundError(name) from None

    def set_value(key, name, _reserved, _kind, data):
        writes.append((key, name))
        values[key, name] = data

    monkeypatch.setitem(sys.modules, "winreg", SimpleNamespace(
        HKEY_CURRENT_USER=1, KEY_QUERY_VALUE=1, KEY_SET_VALUE=2, REG_SZ=1,
        CreateKeyEx=lambda _root, path, *_: nullcontext(path),
        QueryValueEx=query_value, SetValueEx=set_value,
    ))
    monkeypatch.setattr(sys, "executable", r"C:\Portable Apps\Sayso\Sayso.exe")
    windows_portable.register_autostart()
    assert values[run, "Sayso"] == r'"C:\Portable Apps\Sayso\Sayso.exe"'
    assert values[state, "StartupCommand"] == values[run, "Sayso"]

    values[approved, "Sayso"] = b"disabled"
    writes.clear()
    windows_portable.register_autostart()
    assert writes == []

    monkeypatch.setattr(sys, "executable", r"D:\Moved\Sayso.exe")
    windows_portable.register_autostart()
    assert values[run, "Sayso"] == r'"D:\Moved\Sayso.exe"'
    assert values[approved, "Sayso"] == b"disabled"

    del values[run, "Sayso"]
    monkeypatch.setattr(sys, "executable", r"E:\Moved\Sayso.exe")
    windows_portable.register_autostart()
    assert (run, "Sayso") not in values
