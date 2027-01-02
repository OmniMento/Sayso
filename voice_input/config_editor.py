"""Edit the current TOML file without losing comments or unrelated settings."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile
import tomllib

import tomlkit

from .config import ConfigError, parse_config
from .schemas.config import CLEANUP_ENDPOINTS
from .schemas.config_editor import Field


FIELDS = (
    Field("updates", "automatic", "Automatic updates", "bool", False),
    Field("hotkeys", "enabled", "Enable global shortcuts", "bool", True),
    Field("hotkeys", "start", "Start", default="Alt+Y"),
    Field("hotkeys", "stop", "Stop", default="Alt+Y"),
    Field("hotkeys", "abort", "Abort", default="Ctrl+Y"),
    Field("hotkeys", "toggle", "Legacy toggle shortcut", optional=True),
    Field("audio", "device", "Device name or index", "device", optional=True),
    Field("audio", "max_duration_seconds", "Maximum duration (seconds)", "number", "120"),
    Field("asr", "provider", "Provider", "provider", "whisper_cpp"),
    Field("asr", "model", "Model", "model", "large-v3-turbo"),
    Field("asr", "language", "Language", default="auto"),
    Field("asr", "cache_dir", "Model cache directory", optional=True),
    Field("asr", "timeout_seconds", "Timeout (seconds)", "number", "180"),
    Field("asr", "argv", "CLI arguments (TOML array)", "array", optional=True),
    Field("asr", "transcript_source", "CLI transcript source", "source", "stdout"),
    Field("asr", "transcript_file", "CLI transcript file", optional=True),
    Field("asr", "device", "Legacy device", default="cpu"),
    Field("asr", "idle_timeout_seconds", "Legacy idle timeout (seconds)", "number", "600"),
    Field("cleanup", "enabled", "Enable cleanup", "bool", True),
    Field("cleanup", "provider", "Provider", "cleanup_provider", "openai"),
    Field("cleanup", "model", "Model ID"),
    Field("cleanup", "endpoint", "Endpoint (full URL)", default=CLEANUP_ENDPOINTS["openai"]),
    Field("cleanup", "auth_mode", "Authentication", "auth", "none"),
    Field("cleanup", "auth_env", "API key environment variable", optional=True),
    Field("cleanup", "auth_key", "API key (stored in config)", "secret", optional=True),
    Field("cleanup", "allow_remote", "Allow remote endpoint", "bool", False),
    Field("cleanup", "timeout_seconds", "Timeout (seconds)", "number", "30"),
    Field("cleanup", "temperature", "Temperature", "number", "0"),
    Field("cleanup", "system_prompt", "System prompt", "multiline", optional=True),
    Field("cleanup", "system_prompt_file", "System prompt file", optional=True),
    Field("cleanup", "user_prefix", "User prefix", "multiline", optional=True),
)
FIELD_BY_NAME = {(field.section, field.key): field for field in FIELDS}
ASR_SPECIFIC = {
    "model", "language", "cache_dir", "argv", "transcript_source", "transcript_file",
    "device", "idle_timeout_seconds",
}
CLEANUP_CONNECTION = {"model", "endpoint", "auth_mode", "auth_env", "auth_key", "allow_remote"}


def _provider(asr: dict) -> str:
    return asr.get("provider", (
        "whisper_cli" if "argv" in asr else
        "faster_whisper" if {"device", "idle_timeout_seconds"} & asr.keys() else
        "whisper_cpp"
    ))


def _display(field: Field, value):
    if field.kind == "bool":
        if type(value) is not bool:
            raise ConfigError(f"[{field.section}].{field.key} must be true or false.")
        return value
    if field.kind == "array" and isinstance(value, list):
        return json.dumps(value, ensure_ascii=False)
    if value is None:
        return ""
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise ConfigError(f"Invalid [{field.section}].{field.key}; repair it in the TOML file.")
    return str(value)


def _value(field: Field, value):
    if field.kind == "bool":
        return value
    if field.kind == "number":
        try:
            return int(value) if value.strip().lstrip("+-").isdigit() else float(value)
        except ValueError:
            raise ConfigError(f"[{field.section}].{field.key} must be a number.") from None
    if field.kind == "device":
        try:
            return int(value) if value.strip().lstrip("+-").isdigit() else value
        except ValueError:
            raise ConfigError("[audio].device must be a device name or nonnegative index.") from None
    if field.kind == "array":
        try:
            result = tomllib.loads(f"value = {value}")["value"]
        except (tomllib.TOMLDecodeError, KeyError):
            raise ConfigError(f"[{field.section}].{field.key} must be a TOML array.") from None
        return result
    return value


class ConfigDocument:
    def __init__(self, path: Path):
        try:
            self.base = path.absolute().parent
            self.path = path.resolve(strict=True)
            self.original = self.path.read_bytes()
            document = tomlkit.parse(self.original.decode("utf-8")).unwrap()
        except (OSError, UnicodeError, ValueError) as exc:
            raise ConfigError(f"Cannot open config {path} ({type(exc).__name__}). "
                              "Check that it contains valid UTF-8 TOML.") from None
        self.values = self._values(document)

    @staticmethod
    def _values(document: dict) -> dict[tuple[str, str], str | bool]:
        for section in {field.section for field in FIELDS}:
            if not isinstance(document.get(section, {}), dict):
                raise ConfigError(f"[{section}] must be a table. Repair the TOML file first.")
        asr = document.get("asr", {})
        hotkeys = document.get("hotkeys", {})
        provider = _provider(asr)
        cleanup_provider = document.get("cleanup", {}).get("provider", "openai")
        if not isinstance(cleanup_provider, str):
            cleanup_provider = "openai"
        values = {}
        for field in FIELDS:
            default = field.default
            if field.section == "asr" and field.key == "provider":
                default = provider
            elif field.section == "asr" and field.key == "model" and provider not in ("whisper_cpp", "faster_whisper"):
                default = ""
            elif field.section == "asr" and field.key == "language" and provider == "tinyasr":
                default = ""
            elif field.section == "hotkeys" and field.key in ("start", "stop"):
                default = hotkeys.get("toggle", default)
            elif field.section == "cleanup" and field.key == "endpoint":
                default = CLEANUP_ENDPOINTS.get(cleanup_provider, CLEANUP_ENDPOINTS["openai"])
            value = document.get(field.section, {}).get(field.key, default)
            values[(field.section, field.key)] = _display(field, value)
        return values

    def save(self, values: dict[tuple[str, str], str | bool]) -> None:
        document = tomlkit.parse(self.original.decode("utf-8"))
        old_provider = self.values[("asr", "provider")]
        new_provider = values[("asr", "provider")]
        switching = new_provider != old_provider
        cleanup_switching = values[("cleanup", "provider")] != self.values[("cleanup", "provider")]
        if switching:
            if new_provider not in ("whisper_cpp", "tinyasr"):
                raise ConfigError("Choose a supported ASR provider.")
            asr = document.setdefault("asr", tomlkit.table())
            for key in ASR_SPECIFIC:
                asr.pop(key, None)

        for name, field in FIELD_BY_NAME.items():
            value = values[name]
            if switching and name == ("asr", "cache_dir") and new_provider != "whisper_cpp":
                continue
            if (
                value == self.values[name]
                and not (switching and name in {
                    ("asr", "provider"), ("asr", "model"), ("asr", "language"), ("asr", "cache_dir"),
                })
                and not (cleanup_switching and field.section == "cleanup" and field.key in CLEANUP_CONNECTION)
            ):
                continue
            if switching and field.section == "asr" and field.key in ASR_SPECIFIC - {
                "model", "language", "cache_dir",
            }:
                continue
            section = document.setdefault(field.section, tomlkit.table())
            if field.optional and value == "":
                section.pop(field.key, None)
            else:
                section[field.key] = _value(field, value)

        result = tomlkit.dumps(document).encode("utf-8")
        parse_config(tomllib.loads(result.decode("utf-8")), self.base)
        temporary = None
        try:
            with NamedTemporaryFile(dir=self.path.parent, delete=False) as file:
                temporary = Path(file.name)
                file.write(result)
            if self.path.read_bytes() != self.original:
                raise OSError("The config changed since this window was opened. Reopen it before saving.")
            temporary.replace(self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        self.original = result
        self.values = self._values(tomlkit.parse(result.decode("utf-8")).unwrap())
