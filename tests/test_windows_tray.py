import sys
from types import SimpleNamespace

import pytest

from voice_input.adapters import FasterWhisperAdapter, ModelStatus
from voice_input.config import FasterWhisperConfig, WhisperCliConfig


@pytest.mark.skipif(sys.platform != "win32", reason="Windows notification area")
@pytest.mark.parametrize(("status", "description", "greyed_out"), [
    (ModelStatus.NOT_LOADED, "not loaded", True),
    (ModelStatus.LOADED, "loaded", False),
    (ModelStatus.UNLOADED, "unloaded to free memory", True),
])
def test_native_tray_menu_shows_current_model_status(monkeypatch, status, description, greyed_out):
    from voice_input import windows_tray as tray

    entries = []
    append_menu = tray.gui.AppendMenu

    def append(menu, flags, item_id, label):
        entries.append((item_id, label))
        append_menu(menu, flags, item_id, label)

    def track(menu, *_):
        flags = tray.gui.GetMenuState(menu, tray.MENU_MODEL, tray.win.MF_BYCOMMAND)
        assert bool(flags & tray.win.MF_GRAYED) == greyed_out
        return 0

    monkeypatch.setattr(tray.gui, "AppendMenu", append)
    monkeypatch.setattr(tray.gui, "SetForegroundWindow", lambda _: None)
    monkeypatch.setattr(tray.gui, "GetCursorPos", lambda: (0, 0))
    monkeypatch.setattr(tray.gui, "TrackPopupMenu", track)
    monkeypatch.setattr(tray.gui, "PostMessage", lambda *_: None)
    whisper = FasterWhisperAdapter(FasterWhisperConfig("large-v3-turbo", "cpu", None))
    whisper.model_status = status

    assert tray.WindowsTray._show_menu(SimpleNamespace(model=whisper), 0) == 0
    assert (tray.MENU_HISTORY, "History") in entries
    assert (tray.MENU_MODEL, f"Faster Whisper: large-v3-turbo ({description})") in entries


@pytest.mark.skipif(sys.platform != "win32", reason="Windows notification area")
@pytest.mark.parametrize("icon_registered", [True, False])
def test_main_window_close_and_tray_quit(monkeypatch, tmp_path, icon_registered):
    from voice_input import desktop, windows_tray

    class Root:
        withdrawn = False
        quit_called = False
        destroyed = False

        def withdraw(self):
            self.withdrawn = True

        def deiconify(self):
            self.withdrawn = False

        def quit(self):
            self.quit_called = True

        def destroy(self):
            self.destroyed = True

        def protocol(self, name, callback):
            assert name == "WM_DELETE_WINDOW"
            self.close_window = callback

        def after(self, _delay, callback):
            self.drain = callback

        def mainloop(self):
            if icon_registered:
                self.tray._on_tray_message(0, 0, 0, windows_tray.win.WM_LBUTTONUP)
                self.drain()
            assert not self.withdrawn
            self.close_window()
            assert self.withdrawn is icon_registered
            assert self.quit_called is not icon_registered
            if icon_registered:
                self.tray.next_command = windows_tray.MENU_HISTORY
                self.tray._on_tray_message(0, 0, 0, windows_tray.win.WM_RBUTTONUP)
                self.drain()
                assert history_opened == [True]
                assert self.withdrawn
                self.tray._on_tray_message(0, 0, 0, windows_tray.win.WM_LBUTTONUP)
                self.drain()
                assert not self.withdrawn
                self.tray.next_command = windows_tray.MENU_QUIT
                self.tray._on_tray_message(0, 0, 0, windows_tray.win.WM_RBUTTONUP)
                self.drain()
            assert self.quit_called

        def iconbitmap(self, *_args, **_kwargs):
            pass

        def lift(self):
            pass

        def winfo_id(self):
            return 1

    class Tray(windows_tray.WindowsTray):
        def __init__(self, root, _icon, model, open_history):
            assert model is None
            root.tray = self
            self.root = root
            self.command = 0
            self.icon_registered = icon_registered
            self.open_history = open_history

        def _show_menu(self, _window):
            return self.next_command

        def close(self):
            pass

    root = Root()
    history_opened = []
    controller = SimpleNamespace(shutdown=lambda: None)
    monkeypatch.setattr(desktop.tk, "Tk", lambda: root)
    monkeypatch.setattr(desktop, "DesktopView", lambda *a, **kw: SimpleNamespace(
        controller=controller, set_shortcuts=lambda *_: None, open_history=lambda: history_opened.append(True),
    ))
    monkeypatch.setattr(desktop, "WindowsTray", Tray)
    monkeypatch.setattr(windows_tray, "activate_window", lambda _: None)
    desktop.run_desktop(SimpleNamespace(
        audio=None, asr=WhisperCliConfig(("whisper", "{audio}"), tmp_path, 180, None),
        cleanup=SimpleNamespace(enabled=False),
        hotkeys=SimpleNamespace(enabled=False),
    ))
    assert root.destroyed
