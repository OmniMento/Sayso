from contextlib import contextmanager, nullcontext
from io import BytesIO
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from voice_input import __main__ as cli, adapters
from voice_input.config import ConfigError, TinyAsrConfig, cleanup_endpoint, load_config, save_auto_update


ROOT = Path(__file__).resolve().parents[1]
ASR = '[asr]\nargv = ["whisper", "{audio}"]\n'


@pytest.mark.parametrize("portable", [False, True])
@pytest.mark.parametrize("invalid", [False, True])
def test_restart_relaunches_with_updated_config_after_releasing_guard(tmp_path, monkeypatch, portable, invalid):
    from voice_input import desktop, desktop_instance
    from voice_input.windows import portable as windows_portable

    config = tmp_path / "custom config.toml"
    config.write_text(
        "invalid =" if invalid else '[asr]\nmodel = "base"\n[cleanup]\nenabled = false\n', encoding="utf-8",
    )
    guard = []
    calls = []

    @contextmanager
    def instance():
        guard.append("acquired")
        yield True
        guard.append("released")

    def fix_config():
        config.write_text('[asr]\nmodel = "small"\n[cleanup]\nenabled = false\n', encoding="utf-8")
        return True

    def restart(configured, *, config_path, update_config):
        assert not invalid and configured.asr.model == "base"
        assert config_path == config and update_config == (config if portable else None)
        return fix_config()

    def config_error(path, _error):
        assert invalid and path == config
        return fix_config()

    def launch(argv):
        assert guard == ["acquired", "released"]
        assert load_config(config).asr.model == "small"
        calls.append(argv)

    monkeypatch.setattr(desktop_instance, "desktop_instance", instance)
    monkeypatch.setattr(desktop, "run_desktop", restart)
    monkeypatch.setattr(desktop, "show_config_error", config_error)
    monkeypatch.setattr(windows_portable, "user_config_path", lambda: tmp_path / "default.toml")
    monkeypatch.setattr(windows_portable, "create_default_config", lambda _: None)
    monkeypatch.setattr(windows_portable, "register_autostart", lambda: None)
    monkeypatch.setattr(sys, "frozen", portable, raising=False)
    monkeypatch.setattr(cli.subprocess, "Popen", launch)

    assert cli.launch_desktop(config, portable=portable)
    expected = [sys.executable]
    if not portable:
        expected.append(str(ROOT / "launch_voice_input.pyw"))
    assert calls == [expected + ["--config", str(config)]]


def test_restart_reports_process_launch_failure(tmp_path, monkeypatch):
    from voice_input import desktop, desktop_instance

    config = tmp_path / "config.toml"
    config.write_text('[cleanup]\nenabled = false\n', encoding="utf-8")
    monkeypatch.setattr(desktop_instance, "desktop_instance", lambda: nullcontext(True))
    monkeypatch.setattr(desktop, "run_desktop", lambda *a, **kw: True)
    def fail(_argv):
        raise OSError("failed")
    monkeypatch.setattr(cli.subprocess, "Popen", fail)
    with pytest.raises(adapters.WorkError, match="Could not restart Sayso"):
        cli.launch_desktop(config, portable=False)


@pytest.mark.parametrize(("section", "adapter_type"), [
    ("", adapters.WhisperCppAdapter),
    ('[asr]\nprovider = "whisper_cpp"\n', adapters.WhisperCppAdapter),
    ('[asr]\nprovider = "faster_whisper"\n', adapters.WhisperCppAdapter),
    ('[asr]\ndevice = "cpu"\nidle_timeout_seconds = 600\n', adapters.WhisperCppAdapter),
    (ASR, adapters.WhisperCliAdapter),
    (ASR + 'provider = "whisper_cli"\n', adapters.WhisperCliAdapter),
    ('[asr]\nprovider = "tinyasr"\nmodel = "en-ru-uk"\nlanguage = "uk"\n', adapters.TinyAsrAdapter),
])
def test_provider_selection_is_lazy(tmp_path, monkeypatch, section, adapter_type):
    for module in ("faster_whisper", "huggingface_hub"):
        monkeypatch.setitem(sys.modules, module, None)
    monkeypatch.setenv("SAYSO_TINYASR_MANIFEST", str(tmp_path / "missing.json"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))
    path = tmp_path / "config.toml"
    path.write_text(section + "\n[cleanup]\nenabled = false\n", encoding="utf-8")
    assert isinstance(adapters.make_asr_adapter(load_config(path).asr), adapter_type)
    assert not (tmp_path / "cache").exists()


@pytest.mark.parametrize(("section", "error"), [
    ('provider = "unknown"\n', "provider"),
    ('provider = "whisper_cpp"\nargv = ["whisper", "{audio}"]\n', "Unknown setting"),
    ('provider = "whisper_cpp"\nmodel = "../model"\n', "model"),
    ('provider = "faster_whisper"\ndevice = "cuda"\n', "CPU-only"),
    ('provider = "whisper_cli"\nargv = ["whisper", "{audio}"]\nlanguage = "en"\n', "Unknown setting"),
    ('provider = "tinyasr"\nmodel = "en-ru-uk"\n', "language"),
    ('provider = "tinyasr"\nmodel = "en-ru-uk"\nlanguage = "auto"\n', "language"),
    ('provider = "tinyasr"\nmodel = "en-ru-uk"\nlanguage = "de"\n', "language"),
    ('provider = "tinyasr"\nmodel = "fr-de"\nlanguage = "en"\n', "language"),
    ('provider = "whisper_cpp"\nmodel = "fr-de"\n', "TinyASR pack"),
    ('provider = "tinyasr"\nmodel = "unknown"\nlanguage = "en"\n', "model"),
    ('provider = "tinyasr"\nmodel = "en-ru-uk"\nlanguage = "en"\ndevice = "cpu"\n', "Unknown setting"),
])
def test_invalid_asr_settings(tmp_path, section, error):
    path = tmp_path / "config.toml"
    path.write_text(f"[asr]\n{section}\n[cleanup]\nenabled = false\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=error):
        load_config(path)


@pytest.mark.parametrize(("model", "language"), [
    ("en-es-it-pt", "en"), ("en-es-it-pt", "es"), ("en-es-it-pt", "it"), ("en-es-it-pt", "pt"),
    ("fr-de", "fr"), ("fr-de", "de"),
    ("pl-cs-sk", "pl"), ("pl-cs-sk", "cs"), ("pl-cs-sk", "sk"),
    ("nl-sv-no-da-is-af", "nl"), ("nl-sv-no-da-is-af", "sv"), ("nl-sv-no-da-is-af", "no"),
    ("nl-sv-no-da-is-af", "da"), ("nl-sv-no-da-is-af", "is"), ("nl-sv-no-da-is-af", "af"),
    ("hu-fi-et", "hu"), ("hu-fi-et", "fi"), ("hu-fi-et", "et"),
    ("ro-sq", "ro"), ("ro-sq", "sq"),
])
def test_new_tinyasr_packs_accept_their_languages(tmp_path, model, language):
    path = tmp_path / "config.toml"
    path.write_text(f'[asr]\nprovider = "tinyasr"\nmodel = "{model}"\nlanguage = "{language}"\n'
                    '[cleanup]\nenabled = false\n', encoding="utf-8")
    asr = load_config(path).asr
    assert isinstance(asr, TinyAsrConfig)
    assert (asr.model, asr.language) == (model, language)


def test_cleanup_does_not_initialize_tinyasr(monkeypatch, tmp_path):
    monkeypatch.setenv("SAYSO_TINYASR_MANIFEST", str(tmp_path / "missing.json"))
    monkeypatch.setattr(adapters, "make_asr_adapter", lambda _: pytest.fail("Cleanup created ASR"))
    monkeypatch.setitem(sys.modules, "voice_input.desktop", None)
    monkeypatch.setattr(sys, "argv", [
        "voice_input", "cleanup", "--config", str(ROOT / "config.tinyasr.example.toml"),
    ])
    raw = "Привіт, світе!".encode()
    output = BytesIO()
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=BytesIO(raw)))
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(buffer=output))
    assert cli.main() == 0
    assert output.getvalue() == raw


@pytest.mark.parametrize("url", [
    "https://example.com/cleanup",
    "http://127.0.0.1.evil.example/cleanup",
    "http://127.1/cleanup",
    "http://localhost@evil.example/cleanup",
    "http://evil.example@localhost/cleanup",
])
def test_config_rejects_remote_or_url_credentials(url):
    with pytest.raises(ConfigError):
        cleanup_endpoint(url, False)


def test_opt_in_and_ipv6_loopback():
    assert cleanup_endpoint("http://[::1]:1234/v1/chat/completions", False).host == "::1"
    url = "https://test.openai.azure.com/openai/deployments/test/chat/completions?api-version=2024-10-21"
    assert cleanup_endpoint(url, True).query == b"api-version=2024-10-21"


@pytest.mark.parametrize(("provider", "port"), [
    ("openai", 1234), ("lm_studio", 1234), ("ollama", 11434),
    ("llama_cpp", 8080), ("vllm", 8000), ("custom", 1234),
])
def test_cleanup_provider_default_and_endpoint_override(tmp_path, provider, port):
    path = tmp_path / "config.toml"
    prefix = f'[cleanup]\nprovider = "{provider}"\nmodel = "test"\nsystem_prompt = "Clean."\n'
    path.write_text(prefix, encoding="utf-8")
    assert str(load_config(path).cleanup.endpoint) == f"http://127.0.0.1:{port}/v1/chat/completions"
    path.write_text(prefix + 'endpoint = "http://localhost:4321/prefix/chat/completions?version=1"\n',
                    encoding="utf-8")
    assert str(load_config(path).cleanup.endpoint) == "http://localhost:4321/prefix/chat/completions?version=1"


@pytest.mark.parametrize("provider", ["lm_studio", "ollama", "llama_cpp", "vllm", "custom"])
def test_cleanup_provider_never_bypasses_remote_opt_in(tmp_path, provider):
    path = tmp_path / "config.toml"
    prefix = (f'[cleanup]\nprovider = "{provider}"\nmodel = "test"\nsystem_prompt = "Clean."\n'
              'endpoint = "http://192.168.1.20:1234/v1/chat/completions"\n')
    path.write_text(prefix, encoding="utf-8")
    with pytest.raises(ConfigError, match="allow_remote"):
        load_config(path)
    path.write_text(prefix + "allow_remote = true\n", encoding="utf-8")
    assert load_config(path).cleanup.endpoint.host == "192.168.1.20"


def test_unknown_cleanup_provider_is_rejected(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[cleanup]\nenabled = false\nprovider = "unknown"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="provider"):
        load_config(path)


@pytest.mark.parametrize(("mode", "header", "prefix"), [
    ("bearer", "Authorization", "Bearer "),
    ("api-key", "api-key", ""),
])
def test_cleanup_config_accepts_direct_credentials(tmp_path, mode, header, prefix):
    path = tmp_path / "config.toml"
    path.write_text(
        f'[cleanup]\nmodel = "test"\nsystem_prompt = "Test"\nauth_mode = "{mode}"\n'
        'auth_key = "test-placeholder"\n',
        encoding="utf-8",
    )
    config = load_config(path)
    assert config.cleanup.auth_headers() == {header: f"{prefix}test-placeholder"}
    assert "test-placeholder" not in repr(config)


@pytest.mark.parametrize(("auth_env", "auth_key", "expected"), [
    ("TEST_API_KEY", "direct-placeholder", "direct-placeholder"),
    ("", "direct-placeholder", "direct-placeholder"),
    ("TEST_API_KEY", "", "env-placeholder"),
])
def test_cleanup_config_credential_precedence(tmp_path, monkeypatch, auth_env, auth_key, expected):
    monkeypatch.setenv("TEST_API_KEY", "env-placeholder")
    path = tmp_path / "config.toml"
    path.write_text(
        '[cleanup]\nmodel = "test"\nsystem_prompt = "Test"\nauth_mode = "bearer"\n'
        f'auth_env = "{auth_env}"\nauth_key = "{auth_key}"\n',
        encoding="utf-8",
    )
    assert load_config(path).cleanup.auth_headers() == {"Authorization": f"Bearer {expected}"}


@pytest.mark.parametrize(("auth_key", "message"), [
    ("invalid placeholder", r"\[cleanup\]\.auth_key"),
    ("", "environment variable name or set auth_key"),
])
def test_cleanup_config_rejects_invalid_keys(tmp_path, auth_key, message):
    path = tmp_path / "config.toml"
    path.write_text(
        '[cleanup]\nmodel = "test"\nsystem_prompt = "Test"\nauth_mode = "bearer"\n'
        f'auth_key = "{auth_key}"\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match=message) as error:
        load_config(path)
    assert "placeholder" not in str(error.value)


def test_prompt_is_resolved_relative_to_config(tmp_path):
    prompt = "First line.\nDeuxième ligne.\n"
    (tmp_path / "instructions.txt").write_bytes(prompt.encode("utf-8"))
    config = tmp_path / "custom.toml"
    config.write_text(ASR + '\n[cleanup]\nmodel = "test"\nsystem_prompt_file = "instructions.txt"\n',
                      encoding="utf-8")
    assert load_config(config).cleanup.system_prompt == prompt


@pytest.mark.parametrize("model", ["", 'model = "small"\n'])
def test_model_selection_and_cache_path(tmp_path, model):
    config = tmp_path / "custom.toml"
    config.write_text(f'[asr]\n{model}cache_dir = "models"\n[cleanup]\nenabled = false\n',
                      encoding="utf-8")
    asr = load_config(config).asr
    assert asr.model == ("small" if model else "large-v3-turbo")
    assert asr.cache_dir == tmp_path / "models"
    assert asr.timeout_seconds == 180


@pytest.mark.parametrize("timeout", [1, 12.5])
def test_model_timeout_can_be_changed(tmp_path, timeout):
    config = tmp_path / "custom.toml"
    config.write_text(f"[asr]\ntimeout_seconds = {timeout}\n[cleanup]\nenabled = false\n",
                      encoding="utf-8")
    assert load_config(config).asr.timeout_seconds == timeout


@pytest.mark.parametrize(("extra", "error"), [
    ('[audio]\nmax_duration_seconds = inf\n', "max_duration_seconds"),
    ('[audio]\nmax_duration_seconds = true\n', "max_duration_seconds"),
    ('[asr]\ntimeout_seconds = -1\n', "timeout_seconds"),
    ('[hotkeys]\ntoggle = "Ctrl+Y"\n', "must differ"),
    ('[hotkeys]\nstop = "Ctrl+Y"\n', "must differ"),
    ('[hotkeys]\ntoggle = "Banana+Y"\n', "shortcut"),
    ('[asr]\nargv = ["whisper", "{audio}"]\ntranscript_source = "file"\n'
     'transcript_file = "../out.txt"\n', "transcript_file"),
    ('[cleanup]\nmodel = "test"\nsystem_prompt = "Use this."\n'
     'system_prompt_file = "this.txt"\n', "either"),
    ('[cleanup]\nenabled = false\n[updates]\nautomatic = "true"\n', "automatic"),
])
def test_invalid_config_is_reported(tmp_path, extra, error):
    config = tmp_path / "invalid.toml"
    config.write_text(("" if extra.startswith("[asr]") else ASR) + extra, encoding="utf-8")
    with pytest.raises(ConfigError, match=error):
        load_config(config)


def test_legacy_toggle_is_the_fallback_for_start_and_stop(tmp_path):
    path = tmp_path / "config.toml"
    source = '[cleanup]\nenabled = false\n[hotkeys]\ntoggle = "Alt+K"\n'
    path.write_text(source, encoding="utf-8")
    hotkeys = load_config(path).hotkeys
    assert hotkeys.start == hotkeys.stop and hotkeys.start.letter == "k"
    path.write_text(source + 'stop = "Alt+S"\n', encoding="utf-8")
    hotkeys = load_config(path).hotkeys
    assert (hotkeys.start.letter, hotkeys.stop.letter) == ("k", "s")


@pytest.mark.parametrize("settings", ["", '[updates]\nautomatic = false # keep this comment\n'])
def test_save_auto_update_preserves_other_settings(tmp_path, settings):
    path = tmp_path / "config.toml"
    original = '[cleanup]\nenabled = false\nsystem_prompt = """\n[updates]\nLeave this text alone.\n"""\n'
    path.write_bytes((original + settings).replace("\n", "\r\n").encode())
    assert not load_config(path).auto_update
    save_auto_update(path, True)
    assert load_config(path).auto_update
    assert path.read_text(encoding="utf-8").startswith(original)
    if settings:
        assert "automatic = true # keep this comment" in path.read_text(encoding="utf-8")
    save_auto_update(path, False)
    assert not load_config(path).auto_update


@pytest.mark.parametrize("enabled", [True, False])
def test_cleanup_cli_has_no_desktop_imports(tmp_path, monkeypatch, enabled):
    for module in ("tkinter", "pynput", "sounddevice", "voice_input.desktop"):
        monkeypatch.setitem(sys.modules, module, None)
    raw = "Un texte en français.\n\n"
    cleaned = "Texte en français.\n"
    output = BytesIO()
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=BytesIO(raw.encode("utf-8"))))
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(buffer=output))
    config = tmp_path / "cli.toml"
    config.write_text(
        ASR + f'\n[cleanup]\nenabled = {str(enabled).lower()}\nmodel = "test"\n'
        'system_prompt = "Clean up the user text."\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", ["voice_input", "cleanup", "--config", str(config)])

    class Cleaner:
        def __init__(self, settings):
            assert enabled
            assert settings.model == "test"

        async def clean(self, transcript):
            assert transcript == raw
            return cleaned

    monkeypatch.setattr(cli, "OpenAICleanup", Cleaner)
    assert cli.main() == 0
    assert output.getvalue().decode("utf-8") == (cleaned if enabled else raw)
