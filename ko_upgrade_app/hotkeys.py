"""
Global kisayol tuslari. Windows'ta uygulamanin kisayollari yakalanir ve OYUNA ILETILMEZ
(ornek: F9 oyunda kamerayi degistirmesin, F8 skill sayfasini degistirmesin).
"""

from __future__ import annotations

import sys
from typing import Callable

IS_WIN = sys.platform == "win32"

VK = {f"f{i}": 0x6F + i for i in range(1, 13)}
VK.update({"pause": 0x13, "scroll_lock": 0x91, "insert": 0x2D, "delete": 0x2E, "home": 0x24,
           "end": 0x23, "page_up": 0x21, "page_down": 0x22})


class Hotkeys:
    """handler(tus_adi) yalnizca 'keys' kumesindeki tuslar icin cagrilir (pynput thread'inde)."""

    def __init__(self, handler: Callable[[str], None]):
        self.handler = handler
        self.keys: set[str] = set()
        self.listener = None

    def set_keys(self, names) -> None:
        self.keys = {n.lower() for n in names if n}

    def start(self) -> None:
        from pynput import keyboard

        if IS_WIN:
            def win32_event_filter(msg, data):
                name = next((n for n in self.keys if VK.get(n) == data.vkCode), None)
                if name is None or (data.flags & 0x10):  # bizim tus degil / yapay (injected) tus
                    return True
                if msg in (0x0100, 0x0104):  # WM_KEYDOWN / WM_SYSKEYDOWN
                    self.handler(name)
                self.listener.suppress_event()

            self.listener = keyboard.Listener(win32_event_filter=win32_event_filter)
        else:
            def on_press(key):
                name = getattr(key, "name", None)
                if name in self.keys:
                    self.handler(name)

            self.listener = keyboard.Listener(on_press=on_press)
        self.listener.daemon = True
        self.listener.start()

    def stop(self) -> None:
        if self.listener:
            self.listener.stop()
