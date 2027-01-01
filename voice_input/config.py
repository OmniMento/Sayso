"""Read and validate the TOML settings before starting the application."""

from dataclasses import dataclass, field
from ipaddress import ip_address
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import tomllib

import httpx


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Shortcut:
    modifiers: frozenset[str]
    letter: str

    @classmethod
    def parse(cls, text: str) -> "Shortcut":
        *modifiers, letter = (part.strip().lower() for part in text.split("+"))
        if (
            not modifiers
            or len(modifiers) != len(set(modifiers))
            or not set(modifiers) <= {"ctrl", "alt", "shift", "cmd"}
            or not re.fullmatch(r"[a-z]", letter)
        ):
            raise ConfigError("Use a shortcut such as Alt+Y: Ctrl, Alt, Shift or Cmd "
                              "modifier(s) followed by one A–Z letter.")
        return cls(frozenset(modifiers), letter)


@dataclass(frozen=True)
class Hotkeys:
    start: Shortcut
    stop: Shortcut
    abort: Shortcut
    enabled: bool


@dataclass(frozen=True)
class Audio:
    device: int | str | None
    max_duration_seconds: float


@dataclass(frozen=True)
class WhisperCliConfig:
    argv: tuple[str, ...]
    cwd: Path
    timeout_seconds: float
    transcript_file: Path | None  # None means stdout.


@dataclass(frozen=True)
class WhisperCppConfig:
    model: str
    language: str
    cache_dir: Path | None = None
    timeout_seconds: float = 180


@dataclass(frozen=True)
class TinyAsrConfig:
    model: str
    language: str
    timeout_seconds: float


AsrConfig = WhisperCppConfig | WhisperCliConfig | TinyAsrConfig
TINYASR_LANGUAGES = {"en-ru-uk": ("en", "ru", "uk")}


@dataclass(frozen=True)
class Cleanup:
    enabled: bool
    model: str
    endpoint: httpx.URL
    auth_mode: str
    auth_env: str
    timeout_seconds: float
    temperature: float
    system_prompt: str
    user_prefix: str
    auth_key: str | None = field(default=None, repr=False)

    def auth_headers(self) -> dict[str, str]:
        if self.auth_mode == "none":
            return {}
        token = self.auth_key or os.environ.get(self.auth_env, "")
        if not token or not all(33 <= ord(char) <= 126 for char in token):
            if self.auth_key:
                raise ConfigError("[cleanup].auth_key must be a valid API credential.")
            raise ConfigError(f"Set {self.auth_env} to a valid API credential.")
        if self.auth_mode == "bearer":
            return {"Authorization": f"Bearer {token}"}
        return {"api-key": token}


@dataclass(frozen=True)
class Config:
    hotkeys: Hotkeys
    audio: Audio
    asr: AsrConfig
    cleanup: Cleanup
    auto_update: bool = False


class Section:
    def __init__(self, document: dict, name: str):
        self.name = name
        self.values = document.get(name, {})
        if not isinstance(self.values, dict):
            raise ConfigError(f"[{name}] must be a table.")
        self.used: set[str] = set()

    def get(self, key, types, default=None):
        self.used.add(key)
        value = self.values.get(key, default)
        if type(value) not in types or (isinstance(value, str) and "\0" in value):
            raise ConfigError(f"Missing or invalid [{self.name}].{key}.")
        return value

    def number(self, key: str, default: float, minimum: float, maximum: float) -> float:
        value = self.get(key, (int, float), default)
        if not minimum <= value <= maximum:
            raise ConfigError(f"[{self.name}].{key} must be between {minimum} and {maximum}.")
        return float(value)

    def choice(self, key: str, default: str | None, *allowed: str) -> str:
        value = self.get(key, (str,), default)
        if value not in allowed:
            raise ConfigError(f"[{self.name}].{key} must be one of: {', '.join(allowed)}.")
        return value

    def check_keys(self) -> None:
        unknown = self.values.keys() - self.used
        if unknown:
            keys = ", ".join(sorted(unknown))
            raise ConfigError(f"Unknown setting(s) in [{self.name}]: {keys}.")


def cleanup_endpoint(value: str, allow_remote: bool) -> httpx.URL:
    authority = value.partition("://")[2].split("/", 1)[0].split("?", 1)[0]
    try:
        url = httpx.URL(value)
    except (httpx.InvalidURL, ValueError):
        raise ConfigError("[cleanup].endpoint must be a full HTTP(S) URL.") from None
    if (
        not authority or not url.host or url.scheme not in {"http", "https"}
        or "@" in authority or url.userinfo or "#" in value
        or any(char.isspace() or ord(char) < 32 for char in value)
    ):
        raise ConfigError("[cleanup].endpoint must be a full HTTP(S) URL without credentials "
                          "or a fragment.")
    try:
        loopback = ip_address(url.host).is_loopback
    except ValueError:
        loopback = url.host == "localhost"
    if not (loopback or allow_remote):
        raise ConfigError("Non-loopback [cleanup].endpoint requires allow_remote = true.")
    return url


def load_asr(section: Section, base: Path) -> AsrConfig:
    from .whisper_assets import MODELS

    default = (
        "whisper_cli" if "argv" in section.values else
        "faster_whisper" if {"device", "idle_timeout_seconds"} & section.values.keys() else
        "whisper_cpp"
    )
    provider = section.choice("provider", default, "whisper_cpp", "whisper_cli", "tinyasr", "faster_whisper")
    if provider == "tinyasr":
        model = section.choice("model", None, *TINYASR_LANGUAGES)
        language = section.choice("language", None, *TINYASR_LANGUAGES[model])
        return TinyAsrConfig(model, language, section.number("timeout_seconds", 180, 0.1, 3600))

    selected_model = section.values.get("model")
    if isinstance(selected_model, str) and selected_model in TINYASR_LANGUAGES:
        raise ConfigError(f"[asr].model = {selected_model!r} is a TinyASR pack. "
                          f"Choose provider = 'tinyasr' or use a model compatible with {provider!r}.")

    if provider in ("whisper_cpp", "faster_whisper"):
        model = section.choice("model", "large-v3-turbo", *MODELS)
        language = section.get("language", (str,), "auto")
        if language != "auto" and not re.fullmatch(r"[a-z]{2,3}", language):
            raise ConfigError("[asr].language must be 'auto' or a Whisper language code.")
        cache_dir = section.get("cache_dir", (str, type(None)))
        if cache_dir is not None and not cache_dir.strip():
            raise ConfigError("[asr].cache_dir must be a directory path.")
        if provider == "faster_whisper":
            # Accept compatible old configs without rewriting the user's file.
            if section.choice("device", "cpu", "cpu", "cuda") != "cpu":
                raise ConfigError("The bundled whisper.cpp build is CPU-only. Set [asr].device "
                                  "to 'cpu', or switch to 'whisper_cpp' and remove device and "
                                  "idle_timeout_seconds.")
            section.number("idle_timeout_seconds", 600, 0, 86400)
        return WhisperCppConfig(
            model, language, base / cache_dir if cache_dir is not None else None,
            section.number("timeout_seconds", 180, 0.1, 3600),
        )

    argv = section.get("argv", (list,))
    if (
        not argv or not all(isinstance(arg, str) and "\0" not in arg for arg in argv)
        or not argv[0].strip() or not any("{audio}" in arg for arg in argv[1:])
        or (os.name == "nt" and Path(argv[0]).suffix.lower() in {".bat", ".cmd"})
    ):
        raise ConfigError("[asr].argv needs an executable (no batch files) and an argument "
                          "containing {audio}.")
    source = section.choice("transcript_source", "stdout", "stdout", "file")
    filename = section.get("transcript_file", (str,), "")
    transcript_file = Path(filename)
    if source == "file" and (
        transcript_file == Path(".") or transcript_file.anchor
        or ".." in transcript_file.parts or transcript_file == Path("audio.wav")
        or ":" in filename
    ):
        raise ConfigError("[asr].transcript_file must name a file inside the job directory.")
    if source == "stdout" and "transcript_file" in section.values:
        raise ConfigError("Set [asr].transcript_file only in file mode.")
    return WhisperCliConfig(tuple(argv), base, section.number("timeout_seconds", 180, 0.1, 3600),
                            transcript_file if source == "file" else None)


def load_config(path: Path) -> Config:
    try:
        with path.open("rb") as file:
            document = tomllib.load(file)
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"Cannot read config {path} ({type(exc).__name__}). "
                          "Check that it exists and contains valid UTF-8 TOML.") from None
    if document.keys() - {"hotkeys", "audio", "asr", "cleanup", "updates"}:
        raise ConfigError("Unknown top-level config setting(s).")
    base = path.absolute().parent

    keys = Section(document, "hotkeys")
    toggle = keys.get("toggle", (str,), "Alt+Y")
    hotkeys = Hotkeys(
        Shortcut.parse(keys.get("start", (str,), toggle)),
        Shortcut.parse(keys.get("stop", (str,), toggle)),
        Shortcut.parse(keys.get("abort", (str,), "Ctrl+Y")),
        keys.get("enabled", (bool,), True),
    )
    if hotkeys.abort in (hotkeys.start, hotkeys.stop):
        raise ConfigError("The Abort shortcut must differ from Start and Stop.")

    sound = Section(document, "audio")
    device = sound.get("device", (str, int, type(None)))
    if (isinstance(device, int) and device < 0) or device == "":
        raise ConfigError("[audio].device must be a device name or nonnegative index.")
    audio = Audio(device, sound.number("max_duration_seconds", 120, 0.1, 3600))

    asr_section = Section(document, "asr")
    asr = load_asr(asr_section, base)

    text = Section(document, "cleanup")
    text.choice("provider", "openai", "openai")
    enabled = text.get("enabled", (bool,), True)
    model = text.get("model", (str,), "")
    prompt = text.get("system_prompt", (str,), "")
    prompt_file = text.get("system_prompt_file", (str,), "")
    if {"system_prompt", "system_prompt_file"} <= text.values.keys():
        raise ConfigError("Use either [cleanup].system_prompt or system_prompt_file.")
    if "system_prompt_file" in text.values:
        try:
            prompt = (base / prompt_file).read_bytes().decode("utf-8")
        except (OSError, UnicodeError):
            raise ConfigError("Cannot read [cleanup].system_prompt_file as UTF-8.") from None
    if enabled and (not model.strip() or not prompt.strip()):
        raise ConfigError("Enabled cleanup requires a model name and a nonempty system prompt.")
    auth = text.choice("auth_mode", "none", "none", "bearer", "api-key")
    auth_env = text.get("auth_env", (str,), "")
    auth_key = text.get("auth_key", (str, type(None)))
    if auth != "none" and not auth_key and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", auth_env):
        raise ConfigError("Set [cleanup].auth_env to an environment variable name or set auth_key.")
    cleanup = Cleanup(
        enabled, model,
        cleanup_endpoint(
            text.get("endpoint", (str,), "http://127.0.0.1:1234/v1/chat/completions"),
            text.get("allow_remote", (bool,), False),
        ),
        auth, auth_env, text.number("timeout_seconds", 30, 0.1, 3600),
        text.number("temperature", 0, 0, 2), prompt, text.get("user_prefix", (str,), ""),
        auth_key=auth_key,
    )
    if enabled:
        cleanup.auth_headers()
    updates = Section(document, "updates")
    auto_update = updates.get("automatic", (bool,), False)
    for section in (keys, sound, asr_section, text, updates):
        section.check_keys()
    return Config(hotkeys, audio, asr, cleanup, auto_update)


def save_auto_update(path: Path, enabled: bool) -> None:
    # Preserve comments, multiline strings, and settings edited outside Sayso.
    import tomlkit

    path = path.resolve(strict=True)
    original = path.read_bytes()
    document = tomlkit.parse(original.decode("utf-8"))
    updates = document.setdefault("updates", tomlkit.table())
    if not isinstance(updates, dict):
        raise ConfigError("[updates] must be a table.")
    updates["automatic"] = enabled
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            file.write(tomlkit.dumps(document).encode("utf-8"))
        if path.read_bytes() != original:
            raise OSError("The config changed while saving.")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
