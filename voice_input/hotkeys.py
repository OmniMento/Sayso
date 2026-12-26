"""Non-suppressing global hotkeys; pynput is only imported in desktop mode."""

import os
from queue import SimpleQueue
import sys

from .config import Hotkeys
from .workflow import Hotkey


MODIFIERS = {"alt", "alt_gr", "ctrl", "shift", "cmd"}


class KeyPresses:
    def __init__(self, settings: Hotkeys):
        self.shortcuts = {
            (settings.start.modifiers, settings.start.letter): Hotkey.START,
            (settings.stop.modifiers, settings.stop.letter): Hotkey.STOP,
            (settings.abort.modifiers, settings.abort.letter): Hotkey.ABORT,
        }
        if settings.start == settings.stop:
            self.shortcuts[settings.start.modifiers, settings.start.letter] = Hotkey.TOGGLE
        self.down: dict[object, str] = {}

    def press(self, physical_key: object, name: str) -> Hotkey | None:
        if physical_key in self.down:
            return None
        self.down[physical_key] = name
        modifiers = frozenset(self.down.values()) & MODIFIERS
        return self.shortcuts.get((modifiers, name))

    def release(self, physical_key: object) -> None:
        self.down.pop(physical_key, None)


def start_listener(settings: Hotkeys, events: SimpleQueue):
    from pynput import keyboard

    presses = KeyPresses(settings)

    def dispatch(identity, name, pressed):
        if not pressed:
            presses.release(identity)
            return
        action = presses.press(identity, name)
        if action is not None:
            events.put(action)

    def modifier(key):
        if isinstance(key, keyboard.Key):
            return key.name.removesuffix("_l").removesuffix("_r")
        return ""

    if keyboard.Listener.__module__.endswith("._xorg"):
        from Xlib import X

        class X11Listener(keyboard.Listener):
            release_event = None

            def _handle_message(self, display, event, injected):
                if injected:
                    return
                # X11 can report auto-repeat as a release/press pair with the
                # same hardware keycode and timestamp, even across batches.
                if self.release_event is not None:
                    detail, timestamp = self.release_event
                    self.release_event = None
                    if event.type == X.KeyPress and (event.detail, event.time) == (detail, timestamp):
                        return
                    dispatch(detail, "", False)
                if event.type == X.KeyRelease:
                    self.release_event = (event.detail, event.time)
                elif event.type == X.KeyPress:
                    key = self._event_to_key(display, event)
                    symbol = display.keycode_to_keysym(event.detail, 0) or 0
                    letter = chr(symbol).lower() if 65 <= symbol <= 90 or 97 <= symbol <= 122 else ""
                    dispatch(event.detail, modifier(key) or letter, True)

        listener = X11Listener(suppress=False)
    else:
        mac_letters = {}
        if sys.platform == "darwin":
            # Option can change the produced character (e.g. Option+Y -> ¥).
            from pynput._util.darwin import get_unicode_to_keycode_map

            mac_letters = {vk: char for char, vk in get_unicode_to_keycode_map().items()
                           if len(char) == 1 and "a" <= char <= "z"}

        def key_event(key, pressed, injected):
            if key is None or injected:
                return
            if isinstance(key, keyboard.Key):
                dispatch(key, modifier(key), pressed)
                return
            vk = key.vk
            if sys.platform == "win32" and vk is not None and 65 <= vk <= 90:
                letter = chr(vk).lower()
            else:
                letter = mac_letters.get(vk, (key.char or "").lower())
            dispatch(vk if vk is not None else letter, letter, pressed)

        def on_press(key, injected):
            key_event(key, True, injected)

        def on_release(key, injected):
            key_event(key, False, injected)

        listener = keyboard.Listener(on_press=on_press, on_release=on_release, suppress=False)
    listener.start()
    return listener


def on_wayland() -> bool:
    return sys.platform.startswith("linux") and bool(
        os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE") == "wayland"
    )
