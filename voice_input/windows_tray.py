"""Windows notification-area icon, handled by Tk's main-thread message loop."""

import logging
from pathlib import Path
import tkinter as tk
from typing import Callable

import pywintypes
import win32api
import win32con as win
import win32gui as gui

from .adapters import IdleUnloadAsr, ModelStatus
from .version import version_label
from .windows_focus import activate_window


LOGGER = logging.getLogger(__name__)
MENU_OPEN = 1
MENU_QUIT = 2
MENU_MODEL = 3
MENU_HISTORY = 4
TRAY_MESSAGE = win.WM_APP + 1


class WindowsTray:
    def __init__(self, root: tk.Tk, icon: Path, model: IdleUnloadAsr | None, open_history: Callable[[], None]):
        self.root = root
        self.model = model
        self.open_history = open_history
        self.window = 0
        self.icon = 0
        self.icon_registered = False
        self.atom = 0
        self.command = 0
        self.instance = win32api.GetModuleHandle(None)
        self.window_class = "SaysoTrayWindow"
        try:
            window_class = gui.WNDCLASS()
            window_class.hInstance = self.instance
            window_class.lpszClassName = self.window_class
            window_class.lpfnWndProc = {
                TRAY_MESSAGE: self._on_tray_message,
                gui.RegisterWindowMessage("TaskbarCreated"): self._add_icon,
            }
            self.atom = gui.RegisterClass(window_class)
            self.icon = gui.LoadImage(
                0, str(icon), win.IMAGE_ICON, 0, 0, win.LR_LOADFROMFILE | win.LR_DEFAULTSIZE,
            )
            self.window = gui.CreateWindowEx(
                0, self.window_class, "Sayso", win.WS_POPUP, 0, 0, 0, 0, 0, 0, self.instance, None,
            )
        except (OSError, pywintypes.error):
            self.close()
            raise
        self._add_icon(self.window)

    def _add_icon(self, window: int, *_: int) -> int:
        try:
            gui.Shell_NotifyIcon(gui.NIM_ADD, (
                window, 0, gui.NIF_ICON | gui.NIF_MESSAGE | gui.NIF_TIP,
                TRAY_MESSAGE, self.icon, "Sayso",
            ))
        except pywintypes.error:
            # Explorer may not be ready at sign-in. TaskbarCreated will retry.
            self.icon_registered = False
            LOGGER.warning("Could not add the Sayso tray icon.", exc_info=True)
            self.command = MENU_OPEN
        else:
            self.icon_registered = True
        return 0

    def dispatch(self) -> None:
        # A native window procedure may run while Tk is dispatching Windows messages.
        # Process its requests from the normal Tk event callback.
        command, self.command = self.command, 0
        if command in (MENU_OPEN, MENU_MODEL):
            self.root.deiconify()
            self.root.lift()
            activate_window(self.root.winfo_id())
        elif command == MENU_QUIT:
            self.root.quit()
        elif command == MENU_HISTORY:
            self.open_history()

    def _on_tray_message(self, window: int, _message: int, _icon_id: int, event: int) -> int:
        if event == win.WM_LBUTTONUP:
            self.command = MENU_OPEN
        elif event == win.WM_RBUTTONUP:
            self.command = self._show_menu(window)
        return 0

    def _show_menu(self, window: int) -> int:
        menu = gui.CreatePopupMenu()
        try:
            gui.AppendMenu(menu, win.MF_STRING, MENU_OPEN, f"Open Sayso — {version_label()}")
            gui.AppendMenu(menu, win.MF_STRING, MENU_HISTORY, "History")
            if self.model is not None:
                status = self.model.model_status
                description = {
                    ModelStatus.NOT_LOADED: "not loaded",
                    ModelStatus.LOADED: "loaded",
                    ModelStatus.UNLOADED: "unloaded to free memory",
                }[status]
                label = f"{self.model.display_name}: {self.model.model_name} ({description})"
                flags = win.MF_STRING if status is ModelStatus.LOADED else win.MF_GRAYED
                gui.AppendMenu(menu, flags, MENU_MODEL, label)
            gui.AppendMenu(menu, win.MF_SEPARATOR, 0, "")
            gui.AppendMenu(menu, win.MF_STRING, MENU_QUIT, "Quit Sayso")

            # Its owner must be in the foreground so the menu dismisses on click-away.
            try:
                gui.SetForegroundWindow(window)
            except pywintypes.error:
                LOGGER.debug("Could not foreground the Sayso tray menu.", exc_info=True)
            x, y = gui.GetCursorPos()
            command = gui.TrackPopupMenu(
                menu, win.TPM_RIGHTBUTTON | win.TPM_RETURNCMD | win.TPM_NONOTIFY,
                x, y, 0, window, None,
            )
            gui.PostMessage(window, win.WM_NULL, 0, 0)
            return command
        finally:
            gui.DestroyMenu(menu)

    def close(self) -> None:
        self.icon_registered = False
        if self.window:
            try:
                gui.Shell_NotifyIcon(gui.NIM_DELETE, (self.window, 0))
            except pywintypes.error:
                pass  # Explorer may already have removed the icon.
            gui.DestroyWindow(self.window)
            self.window = 0
        if self.icon:
            gui.DestroyIcon(self.icon)
            self.icon = 0
        if self.atom:
            gui.UnregisterClass(self.window_class, self.instance)
            self.atom = 0
