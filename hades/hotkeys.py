"""System-wide hotkeys through Win32 RegisterHotKey (no extra packages, no keyboard hooks).

    hk = Hotkeys()
    hk.add("ctrl+alt+h", on_talk)
    hk.start()   # callbacks run on their own short-lived threads
    hk.stop()
"""
from __future__ import annotations

import ctypes
import logging
import threading
from ctypes import wintypes
from typing import Callable

log = logging.getLogger(__name__)

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
MODIFIERS = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT,
             "win": MOD_WIN, "windows": MOD_WIN}
NAMED_KEYS = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "backspace": 0x08,
              "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
              "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "pause": 0x13,
              "`": 0xC0, "backtick": 0xC0, ";": 0xBA, "/": 0xBF, ".": 0xBE, ",": 0xBC}


def parse_hotkey(spec: str) -> tuple[int, int]:
    """'ctrl+alt+h' -> (modifiers, virtual-key code). Raises ValueError if it can't be used."""
    parts = [p.strip().lower() for p in (spec or "").replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ValueError("empty hotkey")
    mods = 0
    for p in parts[:-1]:
        if p not in MODIFIERS:
            raise ValueError(f"unknown modifier {p!r} in {spec!r}")
        mods |= MODIFIERS[p]
    key = parts[-1]
    if key in MODIFIERS:
        raise ValueError(f"{spec!r} has no key after the modifiers")
    if len(key) == 1 and key.isalnum():
        vk = ord(key.upper())
    elif key in NAMED_KEYS:
        vk = NAMED_KEYS[key]
    elif key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        vk = 0x70 + int(key[1:]) - 1
    else:
        raise ValueError(f"unknown key {key!r} in {spec!r}")
    if not mods and not (0x70 <= vk <= 0x87 or vk == 0x13):
        raise ValueError(f"{spec!r} needs ctrl, alt, shift or win, or it would block normal typing")
    return mods, vk


class Hotkeys:
    def __init__(self) -> None:
        self._wanted: list[tuple[str, Callable[[], None]]] = []
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self.registered: list[str] = []
        self.failed: list[str] = []

    def add(self, spec: str, callback: Callable[[], None]) -> None:
        if spec:
            self._wanted.append((spec, callback))

    def start(self) -> None:
        if not self._wanted or self._thread is not None:
            return
        ready = threading.Event()
        self._thread = threading.Thread(target=self._loop, args=(ready,), name="hades-hotkeys", daemon=True)
        self._thread.start()
        ready.wait(2)

    def stop(self) -> None:
        if self._thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)

    def _loop(self, ready: threading.Event) -> None:
        user32 = ctypes.windll.user32
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        callbacks: dict[int, Callable[[], None]] = {}
        for n, (spec, cb) in enumerate(self._wanted, start=1):
            try:
                mods, vk = parse_hotkey(spec)
            except ValueError as e:
                log.warning("hotkey ignored: %s", e)
                self.failed.append(spec)
                continue
            if user32.RegisterHotKey(None, n, mods | MOD_NOREPEAT, vk):
                callbacks[n] = cb
                self.registered.append(spec)
            else:  # another program already owns it
                log.warning("hotkey %s is taken by another program; pick another in config.toml", spec)
                self.failed.append(spec)
        if self.registered:
            log.info("hotkeys: %s", ", ".join(self.registered))
        ready.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam in callbacks:
                    threading.Thread(target=self._run, args=(callbacks[msg.wParam],), daemon=True).start()
        finally:
            for n in callbacks:
                user32.UnregisterHotKey(None, n)

    @staticmethod
    def _run(cb: Callable[[], None]) -> None:
        try:
            cb()
        except Exception:
            log.exception("hotkey action failed")
