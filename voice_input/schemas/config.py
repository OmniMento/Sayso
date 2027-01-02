"""Validated settings used internally by Sayso."""

from dataclasses import dataclass, field
import os
from pathlib import Path
import re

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
    transcript_file: Path | None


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
TINYASR_LANGUAGES = {
    "en-ru-uk": ("en", "ru", "uk"),
    "en-es-it-pt": ("en", "es", "it", "pt"),
    "fr-de": ("fr", "de"),
    "pl-cs-sk": ("pl", "cs", "sk"),
    "nl-sv-no-da-is-af": ("nl", "sv", "no", "da", "is", "af"),
    "hu-fi-et": ("hu", "fi", "et"),
    "ro-sq": ("ro", "sq"),
}

# All cleanup providers use the OpenAI-compatible chat-completions protocol.
# "openai" is the legacy generic provider and retains its original default.
CLEANUP_ENDPOINTS = {
    "openai": "http://127.0.0.1:1234/v1/chat/completions",
    "lm_studio": "http://127.0.0.1:1234/v1/chat/completions",
    "ollama": "http://127.0.0.1:11434/v1/chat/completions",
    "llama_cpp": "http://127.0.0.1:8080/v1/chat/completions",
    "vllm": "http://127.0.0.1:8000/v1/chat/completions",
    "custom": "http://127.0.0.1:1234/v1/chat/completions",
}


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
