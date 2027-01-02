"""Run the desktop application, or clean a UTF-8 transcript from stdin."""

import argparse
import asyncio
from pathlib import Path
import subprocess
import sys

from .adapters import OpenAICleanup, WorkError
from .config import ConfigError, load_config


def windows_message(message: str, icon: int) -> None:
    import ctypes

    ctypes.windll.user32.MessageBoxW(None, message, "Sayso", icon)


def launch_desktop(config_path: Path | None, *, portable: bool) -> bool:
    from .desktop_instance import desktop_instance

    valid = True
    with desktop_instance() as acquired:
        if not acquired:
            return True
        default_config = Path("config.toml")
        if portable:
            from .windows_portable import create_default_config, register_autostart, user_config_path

            default_config = user_config_path()
            create_default_config(default_config)
        settings_path = (config_path if config_path is not None else default_config).absolute()
        try:
            from .desktop import run_desktop, show_config_error
        except ImportError:
            raise WorkError("Tkinter is unavailable. Install Python with Tk support.") from None
        try:
            config = load_config(settings_path)
        except ConfigError as exc:
            restart = show_config_error(settings_path, str(exc))
            valid = False
        else:
            if portable:
                try:
                    register_autostart()
                except OSError as exc:
                    windows_message(f"Could not register Sayso to start at sign-in.\n\n{exc}", 0x30)
            restart = run_desktop(config, config_path=settings_path, update_config=settings_path if portable else None)

    if restart:
        argv = [sys.executable]
        if not getattr(sys, "frozen", False):
            argv.append(str(Path(__file__).resolve().parent.parent / "launch_voice_input.pyw"))
        argv.extend(("--config", str(settings_path)))
        try:
            subprocess.Popen(argv)
        except OSError as exc:
            raise WorkError("Could not restart Sayso. Start it again manually.") from exc
        return True
    return valid


def main() -> int:
    portable = sys.platform == "win32" and getattr(sys, "frozen", False)
    parser = argparse.ArgumentParser(description="Sayso desktop dictation or UTF-8 transcript cleanup.")
    parser.add_argument("--config", type=Path, help="Override the default TOML config path")
    parser.add_argument("command", choices=("desktop", "cleanup"), nargs="?", default="desktop")
    args = parser.parse_args()
    portable_desktop = portable and args.command == "desktop"
    try:
        if args.command == "cleanup":
            config = load_config(args.config if args.config is not None else Path("config.toml"))
            transcript = sys.stdin.buffer.read().decode("utf-8")
            if config.cleanup.enabled:
                transcript = asyncio.run(OpenAICleanup(config.cleanup).clean(transcript))
            sys.stdout.buffer.write(transcript.encode("utf-8"))
        elif not launch_desktop(args.config, portable=portable_desktop):
            return 1
    except (ConfigError, WorkError) as exc:
        if portable_desktop:
            windows_message(str(exc), 0x10)
        else:
            print(f"Sayso: {exc}", file=sys.stderr)
        return 1
    except UnicodeError:
        print("Sayso: cleanup stdin and stdout must use UTF-8.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
