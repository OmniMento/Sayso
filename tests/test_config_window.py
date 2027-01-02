import tkinter as tk
from types import SimpleNamespace

import pytest

from voice_input.config import load_config
from voice_input.config_editor import ConfigDocument
from voice_input.desktop import DesktopView
from voice_input.schemas.workflow import State
from voice_input.schemas.config import CLEANUP_ENDPOINTS
from voice_input.ui.config_window import ConfigWindow, MODELS_BY_PROVIDER


@pytest.fixture(scope="module")
def tk_root():
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display unavailable")
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def config_window(tmp_path, monkeypatch, tk_root):
    path = tmp_path / "config.toml"
    path.write_text(
        '[asr]\nprovider = "whisper_cpp"\nmodel = "small"\nlanguage = "auto"\ncache_dir = "models"\n'
        '[cleanup]\nenabled = false\n',
        encoding="utf-8",
    )
    monkeypatch.setattr("voice_input.ui.config_window.messagebox.showerror",
                        lambda *_args, **_kwargs: pytest.fail("Config save failed"))
    monkeypatch.setattr("voice_input.ui.config_window.brand", lambda *_args: None)
    monkeypatch.setattr("voice_input.ui.config_window.activate_window", lambda _: None, raising=False)
    restarts = []
    window = ConfigWindow(tk_root, ConfigDocument(path), lambda: None, lambda: restarts.append(True) or True)
    try:
        yield window, path, restarts
    finally:
        window.window.destroy()


def test_dropdowns_switch_provider_and_save(config_window):
    window, path, restarts = config_window
    window.show()
    window.window.update_idletasks()
    assert window.window.winfo_ismapped() and not window.window.master.winfo_ismapped()
    provider = window.editors[("asr", "provider")]
    model = window.editors[("asr", "model")]
    assert str(provider.cget("state")) == str(model.cget("state")) == "readonly"
    assert tuple(provider.cget("values")) == ("whisper_cpp", "tinyasr")
    assert tuple(model.cget("values")) == MODELS_BY_PROVIDER["whisper_cpp"]
    assert window.editors[("asr", "cache_dir")].grid_info()

    window.variables[("asr", "provider")].set("tinyasr")
    window._change_provider()
    assert tuple(model.cget("values")) == MODELS_BY_PROVIDER["tinyasr"]
    assert window.variables[("asr", "model")].get() == "en-ru-uk"
    assert window.variables[("asr", "language")].get() == "en"
    assert not window.editors[("asr", "cache_dir")].grid_info()
    window.save()
    assert load_config(path).asr.model == "en-ru-uk"
    assert window.confirm_discard()
    assert restarts == [True]


def test_tinyasr_model_selection_updates_supported_languages(config_window):
    window, path, restarts = config_window
    window.variables[("asr", "provider")].set("tinyasr")
    window._change_provider()
    model = window.editors[("asr", "model")]
    assert "fr-de" in model.cget("values")
    assert "en-es-it-pt" in model.cget("values")
    window.variables[("asr", "model")].set("fr-de")
    window._change_model()
    assert window.variables[("asr", "language")].get() == "fr"
    assert "fr, de" in window.rows[("asr", "language")][0].cget("text")
    window.variables[("asr", "language")].set("de")
    window.save()
    asr = load_config(path).asr
    assert (asr.model, asr.language) == ("fr-de", "de")
    assert restarts == [True]


def test_cleanup_provider_presets_keep_separate_connection_drafts(config_window):
    window, path, restarts = config_window
    provider = window.editors[("cleanup", "provider")]
    assert str(provider.cget("state")) == "readonly"
    assert tuple(provider.cget("values")) == tuple(CLEANUP_ENDPOINTS)
    window.variables[("cleanup", "model")].set("old-model")
    window.variables[("cleanup", "auth_mode")].set("bearer")
    window.variables[("cleanup", "auth_key")].set("test-placeholder")
    window.variables[("cleanup", "allow_remote")].set(True)

    window.variables[("cleanup", "provider")].set("ollama")
    window._change_cleanup_provider()
    assert window.variables[("cleanup", "endpoint")].get() == CLEANUP_ENDPOINTS["ollama"]
    assert window.variables[("cleanup", "model")].get() == ""
    assert window.variables[("cleanup", "auth_mode")].get() == "none"
    assert window.variables[("cleanup", "auth_key")].get() == ""
    assert not window.variables[("cleanup", "allow_remote")].get()
    window.variables[("cleanup", "endpoint")].set("http://localhost:4567/v1/chat/completions")
    window.variables[("cleanup", "model")].set("local-model")

    window.variables[("cleanup", "provider")].set("openai")
    window._change_cleanup_provider()
    assert window.variables[("cleanup", "model")].get() == "old-model"
    assert window.variables[("cleanup", "auth_key")].get() == "test-placeholder"
    window.variables[("cleanup", "provider")].set("ollama")
    window._change_cleanup_provider()
    assert window.variables[("cleanup", "endpoint")].get() == "http://localhost:4567/v1/chat/completions"
    window.save()
    cleanup = load_config(path).cleanup
    assert (cleanup.model, str(cleanup.endpoint)) == ("local-model", "http://localhost:4567/v1/chat/completions")
    assert cleanup.auth_mode == "none" and cleanup.auth_key is None
    assert restarts == [True]


def test_custom_cleanup_requires_explicit_remote_permission(config_window, monkeypatch):
    window, path, restarts = config_window
    original = path.read_bytes()
    errors = []
    monkeypatch.setattr("voice_input.ui.config_window.messagebox.showerror",
                        lambda *args, **_: errors.append(args))
    window.variables[("cleanup", "provider")].set("custom")
    window._change_cleanup_provider()
    window.variables[("cleanup", "enabled")].set(True)
    window.variables[("cleanup", "model")].set("my-model")
    window.variables[("cleanup", "endpoint")].set("https://cleanup.example.test/chat")
    window.editors[("cleanup", "system_prompt")].insert("1.0", "Clean the transcript.")
    window.save()
    assert errors and "allow_remote" in errors[0][1]
    assert path.read_bytes() == original and not restarts

    window.variables[("cleanup", "allow_remote")].set(True)
    window.save()
    cleanup = load_config(path).cleanup
    assert cleanup.enabled and str(cleanup.endpoint) == "https://cleanup.example.test/chat"
    assert restarts == [True]


def test_save_error_does_not_restart_or_change_file(config_window, monkeypatch):
    window, path, restarts = config_window
    original = path.read_bytes()
    errors = []
    monkeypatch.setattr("voice_input.ui.config_window.messagebox.showerror",
                        lambda *args, **_: errors.append(args))
    window.variables[("audio", "max_duration_seconds")].set("not a number")
    window.save()
    assert errors and restarts == []
    assert path.read_bytes() == original


def test_external_config_change_prevents_save_and_restart(config_window, monkeypatch):
    window, path, restarts = config_window
    external = path.read_text(encoding="utf-8") + "# Edited elsewhere\n"
    path.write_text(external, encoding="utf-8")
    errors = []
    monkeypatch.setattr("voice_input.ui.config_window.messagebox.showerror",
                        lambda *args, **_: errors.append(args))
    window.variables[("audio", "max_duration_seconds")].set("90")
    window.save()
    assert errors and restarts == []
    assert path.read_text(encoding="utf-8") == external


def test_declined_restart_leaves_saved_settings_and_explains_the_delay(config_window):
    window, path, restarts = config_window
    window.restart = lambda: False
    window.variables[("audio", "max_duration_seconds")].set("90")
    window.save()
    assert load_config(path).audio.max_duration_seconds == 90
    assert restarts == []
    assert "canceled" in window.notice.cget("text").lower()
    assert window.confirm_discard()


def test_section_tabs_switch_without_losing_edits(config_window):
    window, _, _ = config_window
    window.show()
    window.variables[("asr", "language")].set("en")
    window.tabs["cleanup"]._activate(None)
    window.window.update_idletasks()
    assert window.pages["cleanup"].winfo_ismapped()
    assert not window.pages["asr"].winfo_ismapped()
    window.tabs["asr"]._activate(None)
    window.window.update_idletasks()
    assert window.pages["asr"].winfo_ismapped()
    assert window.variables[("asr", "language")].get() == "en"


def test_scrollbar_only_appears_when_section_overflows(config_window):
    window, _, _ = config_window
    window.show()
    window.window.update_idletasks()
    _, asr_scrollbar = window.pages["asr"].winfo_children()
    assert not asr_scrollbar.winfo_ismapped()

    window.select_section("cleanup")
    window.window.update_idletasks()
    canvas, scrollbar = window.pages["cleanup"].winfo_children()
    assert scrollbar.winfo_ismapped()
    canvas.yview_moveto(1)
    window.window.update_idletasks()
    assert canvas.yview()[0] > 0 and canvas.yview()[1] == 1

    window.window.geometry("760x1800")
    window.window.update()
    assert not scrollbar.winfo_ismapped()
    window.window.geometry("760x400")
    window.window.update()
    assert scrollbar.winfo_ismapped()


def test_short_sections_do_not_move_when_mouse_wheel_is_scrolled(config_window):
    window, _, _ = config_window
    window.show()
    for section in ("asr", "hotkeys", "audio", "updates"):
        window.select_section(section)
        window.window.update()
        canvas, scrollbar = window.pages[section].winfo_children()
        assert canvas.bbox("all")[3] < canvas.winfo_height()
        assert not scrollbar.winfo_ismapped()
        content = canvas.winfo_children()[0]
        initial_y = content.winfo_rooty()
        for delta in (120, 120, -120, -120):
            canvas.event_generate("<MouseWheel>", delta=delta)
            window.window.update()
            assert canvas.canvasy(0) == 0
            assert content.winfo_rooty() == initial_y


def test_resizing_scrolled_content_keeps_viewport_aligned(config_window):
    window, _, _ = config_window
    window.show()
    window.select_section("cleanup")
    window.window.update()
    canvas, scrollbar = window.pages["cleanup"].winfo_children()
    canvas.yview_moveto(1)
    window.window.update()
    assert canvas.canvasy(0) > 0 and scrollbar.winfo_ismapped()

    window.window.geometry("760x1800")
    window.window.update()
    assert not scrollbar.winfo_ismapped()
    assert canvas.canvasy(0) == 0
    canvas.event_generate("<MouseWheel>", delta=120)
    window.window.update()
    assert canvas.canvasy(0) == 0

    window.window.geometry("760x400")
    window.window.update()
    assert scrollbar.winfo_ismapped()
    canvas.event_generate("<MouseWheel>", delta=-120)
    window.window.update()
    assert canvas.canvasy(0) > 0


def test_overflowing_content_scrolls_with_wheel_and_scrollbar(config_window):
    window, _, _ = config_window
    window.show()
    window.select_section("cleanup")
    window.window.update()
    canvas, scrollbar = window.pages["cleanup"].winfo_children()
    assert scrollbar.winfo_ismapped()

    window.editors[("cleanup", "model")].event_generate("<MouseWheel>", delta=-120)
    window.window.update()
    assert canvas.canvasy(0) > 0
    assert scrollbar.winfo_ismapped()

    scrollbar.event_generate("<ButtonPress-1>", x=6, y=scrollbar.winfo_height() - 1)
    window.window.update()
    assert canvas.yview()[1] == 1
    scrollbar.event_generate("<ButtonPress-1>", x=6, y=1)
    window.window.update()
    assert canvas.yview()[0] == 0


def test_scrollbar_tracks_provider_specific_fields(config_window):
    window, _, _ = config_window
    window.window.minsize(1, 1)
    window.show()
    window.window.update()
    canvas, scrollbar = window.pages["asr"].winfo_children()
    whisper_height = canvas.bbox("all")[3]

    window.variables[("asr", "provider")].set("tinyasr")
    window._change_provider()
    window.window.update()
    tiny_height = canvas.bbox("all")[3]
    assert tiny_height < whisper_height

    chrome = window.window.winfo_height() - canvas.winfo_height()
    window.window.geometry(f"760x{chrome + (tiny_height + whisper_height) // 2}")
    window.window.update()
    assert not scrollbar.winfo_ismapped()

    window.variables[("asr", "provider")].set("whisper_cpp")
    window._change_provider()
    window.window.update()
    assert scrollbar.winfo_ismapped()
    window.variables[("asr", "provider")].set("tinyasr")
    window._change_provider()
    window.window.update()
    assert not scrollbar.winfo_ismapped()


def test_save_restart_protects_current_dictation(config_window, monkeypatch):
    window, path, _ = config_window
    view = SimpleNamespace(
        controller=SimpleNamespace(state=State.REVIEW), root=window.window.master,
        config_window=window, restart_requested=False,
    )
    window.restart = lambda: DesktopView.restart(view)
    quit_calls = []
    prompts = []
    monkeypatch.setattr(view.root, "quit", lambda: quit_calls.append(True))
    monkeypatch.setattr("voice_input.desktop.messagebox.askyesno",
                        lambda *_args, **kwargs: prompts.append(kwargs) or False)
    window.variables[("audio", "max_duration_seconds")].set("90")
    window.save()
    assert load_config(path).audio.max_duration_seconds == 90
    assert not view.restart_requested and not quit_calls
    assert prompts[0]["parent"] is window.window
    assert "canceled" in window.notice.cget("text").lower()

    monkeypatch.setattr("voice_input.desktop.messagebox.askyesno", lambda *_args, **_kwargs: True)
    window.save()
    assert view.restart_requested and quit_calls == [True]
