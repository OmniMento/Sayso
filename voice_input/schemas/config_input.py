"""Types accepted from a user-supplied TOML configuration."""

from pydantic import BaseModel, ConfigDict, Field


class ConfigSectionInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class HotkeysInput(ConfigSectionInput):
    enabled: bool | None = None
    toggle: str | None = None
    start: str | None = None
    stop: str | None = None
    abort: str | None = None


class AudioInput(ConfigSectionInput):
    device: int | str | None = None
    max_duration_seconds: int | float | None = None


class AsrInput(ConfigSectionInput):
    provider: str | None = None
    model: str | None = None
    language: str | None = None
    cache_dir: str | None = None
    timeout_seconds: int | float | None = None
    device: str | None = None
    idle_timeout_seconds: int | float | None = None
    argv: list[str] | None = None
    transcript_source: str | None = None
    transcript_file: str | None = None


class CleanupInput(ConfigSectionInput):
    enabled: bool | None = None
    provider: str | None = None
    model: str | None = None
    endpoint: str | None = None
    auth_mode: str | None = None
    auth_env: str | None = None
    auth_key: str | None = Field(default=None, repr=False)
    allow_remote: bool | None = None
    timeout_seconds: int | float | None = None
    temperature: int | float | None = None
    system_prompt: str | None = None
    system_prompt_file: str | None = None
    user_prefix: str | None = None


class UpdatesInput(ConfigSectionInput):
    automatic: bool | None = None


class ConfigInput(ConfigSectionInput):
    hotkeys: HotkeysInput | None = None
    audio: AudioInput | None = None
    asr: AsrInput | None = None
    cleanup: CleanupInput | None = None
    updates: UpdatesInput | None = None
