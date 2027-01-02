"""Per-user configuration and sign-in registration for the portable Windows build."""

import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

from ..config import ConfigError


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
SAYSO_KEY = r"Software\Sayso"


def user_config_path() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data or not Path(local_app_data).is_absolute():
        raise ConfigError("Cannot find the Windows Local AppData folder.")
    return Path(local_app_data) / "Sayso" / "config.toml"


def create_default_config(path: Path) -> None:
    if path.exists():
        return
    template = Path(__file__).resolve().parents[2] / "windows" / "config.example.toml"
    try:
        contents = template.read_bytes()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(dir=path.parent, delete=False) as file:
                temporary = Path(file.name)
                file.write(contents)
            # On Windows rename fails if another launch has already created the config.
            temporary.rename(path)
        except FileExistsError:
            pass
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    except OSError as exc:
        raise ConfigError(f"Cannot create the Sayso config at {path}: {exc.strerror}") from exc


def register_autostart() -> None:
    import winreg

    command = f'"{sys.executable}"'
    access = winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, SAYSO_KEY, 0, access) as state:
        try:
            previous, _ = winreg.QueryValueEx(state, "StartupCommand")
        except FileNotFoundError:
            previous = None
        if previous == command:
            return

        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, access) as run:
            try:
                current, _ = winreg.QueryValueEx(run, "Sayso")
            except FileNotFoundError:
                current = None
            # Update our own entry after a move. Preserve manual entries and removals.
            if current != previous and current != command:
                return
            if len(command) > 260:
                raise OSError("The app path is too long for a Windows sign-in entry.")
            if current != command:
                winreg.SetValueEx(run, "Sayso", 0, winreg.REG_SZ, command)
            # Record completion separately from the Run entry and leave StartupApproved to Windows.
            winreg.SetValueEx(state, "StartupCommand", 0, winreg.REG_SZ, command)


def unregister_autostart(_version: str) -> None:
    import winreg

    access = winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, access) as run:
            current, _ = winreg.QueryValueEx(run, "Sayso")
            command = f'"{sys.executable}"'
            if current != command:
                return
            winreg.DeleteValue(run, "Sayso")
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, SAYSO_KEY, 0, access) as state:
            previous, _ = winreg.QueryValueEx(state, "StartupCommand")
            if previous == command:
                winreg.DeleteValue(state, "StartupCommand")
    except FileNotFoundError:
        pass
