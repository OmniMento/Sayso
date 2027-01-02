import pytest

from voice_input.config import ConfigError, TinyAsrConfig, WhisperCppConfig, load_config
from voice_input.config_editor import ConfigDocument


def test_edit_preserves_comments_optional_fields_and_current_path(tmp_path):
    path = tmp_path / "custom.toml"
    original = (
        '# Keep this header\n[asr]\nprovider = "whisper_cpp"\nmodel = "small" # model comment\n'
        'cache_dir = "models"\n[cleanup]\nenabled = false\n'
        'system_prompt = """\nKeep this prompt.\n"""\n'
    )
    path.write_text(original, encoding="utf-8")
    document = ConfigDocument(path)
    values = document.values.copy()
    values[("asr", "model")] = "base.en"
    values[("audio", "max_duration_seconds")] = "45.5"
    document.save(values)
    result = path.read_text(encoding="utf-8")
    assert '# Keep this header' in result and 'model = "base.en" # model comment' in result
    assert 'system_prompt = """\nKeep this prompt.\n"""' in result
    assert 'cache_dir = "models"' in result
    config = load_config(path)
    assert config.asr.model == "base.en" and config.audio.max_duration_seconds == 45.5


@pytest.mark.parametrize("old_provider", ["whisper_cpp", "whisper_cli", "faster_whisper"])
def test_switch_provider_removes_only_incompatible_asr_settings(tmp_path, old_provider):
    path = tmp_path / "config.toml"
    specific = {
        "whisper_cpp": 'model = "small"\nlanguage = "auto"\ncache_dir = "models"\n',
        "whisper_cli": 'argv = ["whisper", "{audio}"]\ntranscript_source = "stdout"\n',
        "faster_whisper": 'model = "small"\nlanguage = "en"\ndevice = "cpu"\nidle_timeout_seconds = 30\n',
    }[old_provider]
    path.write_text(
        f'[asr]\nprovider = "{old_provider}"\n{specific}timeout_seconds = 90\n'
        '[cleanup]\nenabled = false # preserve\n',
        encoding="utf-8",
    )
    document = ConfigDocument(path)
    values = document.values.copy()
    values.update({("asr", "provider"): "tinyasr", ("asr", "model"): "en-ru-uk", ("asr", "language"): "en"})
    document.save(values)
    config = load_config(path)
    assert isinstance(config.asr, TinyAsrConfig)
    assert (config.asr.model, config.asr.language, config.asr.timeout_seconds) == ("en-ru-uk", "en", 90)
    result = path.read_text(encoding="utf-8")
    for key in ("argv =", "cache_dir =", "device =", "idle_timeout_seconds =", "transcript_source ="):
        assert key not in result
    assert "enabled = false # preserve" in result


def test_switch_to_whisper_keeps_cache_when_set(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[asr]\nprovider = "tinyasr"\nmodel = "en-ru-uk"\nlanguage = "uk"\n'
        '[cleanup]\nenabled = false\n',
        encoding="utf-8",
    )
    document = ConfigDocument(path)
    values = document.values.copy()
    values.update({
        ("asr", "provider"): "whisper_cpp", ("asr", "model"): "large-v3-turbo",
        ("asr", "language"): "auto", ("asr", "cache_dir"): "models",
    })
    document.save(values)
    config = load_config(path)
    assert isinstance(config.asr, WhisperCppConfig) and config.asr.cache_dir == tmp_path / "models"


def test_legacy_config_is_preserved_without_switching(tmp_path):
    path = tmp_path / "config.toml"
    source = '[asr]\nargv = ["whisper", "{audio}"]\n[cleanup]\nenabled = false\n'
    path.write_text(source, encoding="utf-8")
    document = ConfigDocument(path)
    assert document.values[("asr", "provider")] == "whisper_cli"
    values = document.values.copy()
    values[("hotkeys", "abort")] = "Ctrl+K"
    document.save(values)
    assert 'argv = ["whisper", "{audio}"]' in path.read_text(encoding="utf-8")
    assert load_config(path).hotkeys.abort.letter == "k"


def test_cleanup_switch_persists_effective_connection_settings(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[cleanup]\nenabled = false\nprovider = "openai"\n'
                    'auth_mode = "bearer"\nauth_key = "test-placeholder"\n',
                    encoding="utf-8")
    document = ConfigDocument(path)
    values = document.values.copy()
    values.update({
        ("cleanup", "provider"): "ollama",
        # Explicitly choosing the old URL must not be replaced by the new provider's default.
        ("cleanup", "endpoint"): "http://127.0.0.1:1234/v1/chat/completions",
        ("cleanup", "auth_mode"): "none",
        ("cleanup", "auth_key"): "",
    })
    document.save(values)
    cleanup = load_config(path).cleanup
    assert str(cleanup.endpoint) == "http://127.0.0.1:1234/v1/chat/completions"
    assert cleanup.auth_mode == "none" and cleanup.auth_key is None
    assert "test-placeholder" not in path.read_text(encoding="utf-8")


def test_cleanup_editor_displays_provider_default_without_rewriting(tmp_path):
    path = tmp_path / "config.toml"
    source = '[cleanup]\nenabled = false\nprovider = "ollama"\n'
    path.write_text(source, encoding="utf-8")
    document = ConfigDocument(path)
    assert document.values[("cleanup", "endpoint")] == "http://127.0.0.1:11434/v1/chat/completions"
    document.save(document.values.copy())
    assert path.read_text(encoding="utf-8") == source


def test_validation_and_external_edit_never_overwrite_the_config(tmp_path):
    path = tmp_path / "config.toml"
    source = '[asr]\nprovider = "whisper_cpp"\n[cleanup]\nenabled = false\n'
    path.write_text(source, encoding="utf-8")
    document = ConfigDocument(path)
    values = document.values.copy()
    values[("asr", "model")] = "unknown"
    with pytest.raises(ConfigError, match="model"):
        document.save(values)
    assert path.read_text(encoding="utf-8") == source
    values[("asr", "model")] = "small"
    external = source + "# changed elsewhere\n"
    path.write_text(external, encoding="utf-8")
    with pytest.raises(OSError, match="changed"):
        document.save(values)
    assert path.read_text(encoding="utf-8") == external
    assert not list(tmp_path.glob("*.tmp"))


def test_edit_can_repair_semantically_invalid_config(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[asr]\nprovider = "whisper_cpp"\nmodel = "en-ru-uk"\n'
                    '[cleanup]\nenabled = false\n', encoding="utf-8")
    document = ConfigDocument(path)
    values = document.values.copy()
    values[("asr", "model")] = "small"
    document.save(values)
    assert load_config(path).asr.model == "small"


def test_legacy_toggle_effective_shortcuts_refresh_after_save(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[hotkeys]\ntoggle = "Alt+K"\n[cleanup]\nenabled = false\n', encoding="utf-8")
    document = ConfigDocument(path)
    assert document.values[("hotkeys", "start")] == "Alt+K"
    values = document.values.copy()
    values[("hotkeys", "toggle")] = "Alt+M"
    document.save(values)
    assert document.values[("hotkeys", "start")] == document.values[("hotkeys", "stop")] == "Alt+M"
    assert load_config(path).hotkeys.start.letter == "m"


def test_oversized_device_index_is_reported_without_overwriting(tmp_path):
    path = tmp_path / "config.toml"
    source = '[cleanup]\nenabled = false\n'
    path.write_text(source, encoding="utf-8")
    document = ConfigDocument(path)
    values = document.values.copy()
    values[("audio", "device")] = "9" * 5000
    with pytest.raises(ConfigError, match="device"):
        document.save(values)
    assert path.read_text(encoding="utf-8") == source


def test_symlink_config_uses_launch_directory_for_relative_prompt(tmp_path):
    actual = tmp_path / "actual"
    actual.mkdir()
    path = actual / "config.toml"
    path.write_text('[cleanup]\nenabled = true\nmodel = "test"\nsystem_prompt_file = "prompt.txt"\n',
                    encoding="utf-8")
    (tmp_path / "prompt.txt").write_text("Clean this.", encoding="utf-8")
    link = tmp_path / "config.toml"
    try:
        link.symlink_to(path)
    except OSError:
        pytest.skip("Creating symlinks is unavailable")
    document = ConfigDocument(link)
    values = document.values.copy()
    values[("audio", "max_duration_seconds")] = "90"
    document.save(values)
    assert link.is_symlink()
    assert load_config(link).audio.max_duration_seconds == 90
