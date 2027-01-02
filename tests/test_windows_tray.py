import sys
from types import SimpleNamespace

import pytest

from voice_input.config import WhisperCliConfig


@pytest.mark.skipif(sys.platform != "win32", reason="Windows notification area")
def test_native_tray_menu(monkeypatch):
    from voice_input.windows import tray

    entries = []
    append_menu = tray.gui.AppendMenu

    def append(menu, flags, item_id, label):
        entries.append((item_id, label))
        append_menu(menu, flags, item_id, label)

    def track(menu, *_):
        return 0

    monkeypatch.setattr(tray.gui, "AppendMenu", append)
    monkeypatch.setattr(tray.gui, "SetForegroundWindow", lambda _: None)
    monkeypatch.setattr(tray.gui, "GetCursorPos", lambda: (0, 0))
    monkeypatch.setattr(tray.gui, "TrackPopupMenu", track)
    monkeypatch.setattr(tray.gui, "PostMessage", lambda *_: None)
    assert tray.WindowsTray._show_menu(SimpleNamespace(), 0) == 0
    assert (tray.MENU_HISTORY, "History") in entries
    assert (tray.MENU_CONFIG, "Open config") in entries
    assert entries.index((tray.MENU_CONFIG, "Open config")) == entries.index((tray.MENU_HISTORY, "History")) + 1
    assert (tray.MENU_RESTART, "Restart Sayso") in entries


@pytest.mark.skipif(sys.platform != "win32", reason="Windows notification area")
def test_restart_tray_command_dispatches_restart():
    from voice_input.windows import tray as windows_tray

    calls = []
    tray = SimpleNamespace(command=windows_tray.MENU_RESTART, restart=lambda: calls.append("restart"))
    windows_tray.WindowsTray.dispatch(tray)
    assert calls == ["restart"] and tray.command == 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows notification area")
@pytest.mark.parametrize("tray_status", ["registered", "unregistered", "error"])
@pytest.mark.parametrize("action", ["quit", "restart"])
def test_main_window_close_and_tray_actions(monkeypatch, tmp_path, tray_status, action):
    from voice_input import desktop
    from voice_input.windows import tray as windows_tray

    icon_registered = tray_status == "registered"

    class Root:
        withdrawn = False
        quit_called = False
        destroyed = False
        show_count = 0

        def withdraw(self):
            self.withdrawn = True

        def deiconify(self):
            self.withdrawn = False
            self.show_count += 1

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
            assert self.withdrawn is icon_registered
            assert self.show_count == (0 if icon_registered else 1)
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
                self.tray.next_command = windows_tray.MENU_CONFIG
                self.tray._on_tray_message(0, 0, 0, windows_tray.win.WM_RBUTTONUP)
                self.drain()
                assert config_opened == [True]
                assert self.withdrawn
                self.tray._on_tray_message(0, 0, 0, windows_tray.win.WM_LBUTTONUP)
                self.drain()
                assert not self.withdrawn
                self.tray.next_command = (
                    windows_tray.MENU_RESTART if action == "restart" else windows_tray.MENU_QUIT
                )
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
        def __init__(self, root, _icon, open_history, open_config, restart, quit):
            if tray_status == "error":
                raise OSError("Tray unavailable")
            root.tray = self
            self.root = root
            self.command = 0
            self.icon_registered = icon_registered
            self.open_history = open_history
            self.open_config = open_config
            self.restart = restart
            self.quit = quit

        def _show_menu(self, _window):
            return self.next_command

        def close(self):
            pass

    root = Root()
    history_opened = []
    config_opened = []
    controller = SimpleNamespace(shutdown=lambda: None)
    view = SimpleNamespace(
        controller=controller, set_shortcuts=lambda *_: None, open_history=lambda: history_opened.append(True),
        open_config=lambda: config_opened.append(True), quit=root.quit,
        restart_requested=False,
    )

    def restart():
        view.restart_requested = True
        root.quit()

    view.restart = restart
    monkeypatch.setattr(desktop.tk, "Tk", lambda: root)
    monkeypatch.setattr(desktop, "DesktopView", lambda *a, **kw: view)
    monkeypatch.setattr(desktop, "WindowsTray", Tray)
    monkeypatch.setattr(windows_tray, "activate_window", lambda _: None)
    restarted = desktop.run_desktop(SimpleNamespace(
        audio=None, asr=WhisperCliConfig(("whisper", "{audio}"), tmp_path, 180, None),
        cleanup=SimpleNamespace(enabled=False),
        hotkeys=SimpleNamespace(enabled=False),
    ), config_path=tmp_path / "config.toml")
    assert restarted is (icon_registered and action == "restart")
    assert root.destroyed
