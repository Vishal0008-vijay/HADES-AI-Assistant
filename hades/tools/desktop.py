"""Keyboard, mouse, screenshots, volume and system status."""
from __future__ import annotations

import ctypes
import datetime as dt
import re
import subprocess
import time
from pathlib import Path

from . import ToolError, tool

KEY_WORDS = {
    "control": "ctrl", "ctl": "ctrl", "windows": "win", "window": "win", "escape": "esc",
    "return": "enter", "spacebar": "space", "page up": "pageup", "page down": "pagedown",
    "delete": "delete", "backspace": "backspace", "caps lock": "capslock", "print screen": "printscreen",
    "arrow up": "up", "arrow down": "down", "arrow left": "left", "arrow right": "right",
    "up arrow": "up", "down arrow": "down", "left arrow": "left", "right arrow": "right",
    "option": "alt", "command": "win",
}


def parse_keys(spoken: str) -> list[str]:
    s = spoken.lower().strip(" .!?")
    for phrase, key in sorted(KEY_WORDS.items(), key=lambda kv: -len(kv[0])):
        s = re.sub(rf"\b{phrase}\b", key, s)
    parts = [p for p in re.split(r"\s*(?:\+|\bplus\b|\band\b|\s)\s*", s) if p and p not in ("key", "keys", "the")]
    return parts


@tool("press_keys", "Press a key or shortcut, e.g. 'enter', 'ctrl+s', 'alt+tab', 'win+d'.",
      {"keys": "keys joined with +"})
def press_keys(ctx, keys: str):
    import pyautogui

    parts = parse_keys(keys)
    bad = [k for k in parts if k not in pyautogui.KEYBOARD_KEYS]
    if not parts or bad:
        raise ToolError(f"I don't know the key {' '.join(bad) or keys}.")
    pyautogui.hotkey(*parts)
    return None


CASE_WORD = r"(?:caps|capital|uppercase|small|lowercase)"


def spelled(text: str) -> str | None:
    """'caps H small e 4' -> 'He4'. None if the text isn't being spelled out."""
    tokens = [t.strip(".!?") for t in re.split(r"[\s,]+", text) if t.strip(".!?")]
    is_case = [bool(re.fullmatch(CASE_WORD, t, re.I)) for t in tokens]
    marks = sum(c and i + 1 < len(tokens) and len(tokens[i + 1]) == 1 for i, c in enumerate(is_case))
    letters_only = len(tokens) > 1 and all(c or len(t) == 1 for t, c in zip(tokens, is_case))
    if marks < 2 and not (marks and letters_only):
        return None
    out, prev_word, i = "", False, 0
    while i < len(tokens):
        t = tokens[i]
        if is_case[i] and i + 1 < len(tokens) and len(tokens[i + 1]) == 1:
            ch = tokens[i + 1]
            t = ch.lower() if t.lower() in ("small", "lowercase") else ch.upper()
            i += 1
        word = len(t) > 1
        out += (" " if out and (word or prev_word) else "") + t
        prev_word = word
        i += 1
    return out


def dictated_email(text: str) -> str | None:
    """An address said on its own ('2 vv 3 0 1 3 at gmail dot com'), but not a sentence containing 'at'."""
    from .email_tools import spoken_email

    if "@" in text:
        return None
    local = re.split(r"\s+at\s+", text.strip().lower(), maxsplit=1)[0]
    for chunk in re.split(r"\s+(?:dot|period|point|underscore|dash|hyphen)\s+", local):
        tokens = chunk.split()
        words = [t for t in tokens if not t.isdigit()]
        if len(words) > 1 and any(len(t) > 1 for t in words):
            return None
    return spoken_email(text)


def spoken_text(text: str) -> str:
    """What to type for something the user said: joins spelled letters and email addresses."""
    return dictated_email(text) or spelled(text) or text


def _foreground() -> int:
    import win32gui

    return win32gui.GetForegroundWindow()


@tool("type_text", "Type text into the active window.", {"text": "text to type"})
def type_text(ctx, text: str):
    import pyautogui

    time.sleep(0.3)
    ctx.state["typed"] = (_foreground(), len(text))  # so "erase that" knows how much to remove
    if text.isascii():
        pyautogui.write(text, interval=0.01)
    else:  # pyautogui can't type non-ASCII; paste it instead
        import pyperclip

        pyperclip.copy(text)
        pyautogui.hotkey("ctrl", "v")
    return None


FILE_WINDOWS = {"CabinetWClass", "ExploreWClass", "Progman", "WorkerW"}


@tool("erase_text", "Erase text in the active window: 'last' = what HADES just typed, 'all' = the whole field.",
      {"what": "last or all"}, risky=lambda ctx, what="last": what.lower() == "all",
      confirm=lambda ctx, what="last": "Should I erase everything in this field?")
def erase_text(ctx, what: str = "last"):
    import pyautogui
    import win32gui

    hwnd = _foreground()
    if win32gui.GetClassName(hwnd) in FILE_WINDOWS:  # Delete would remove files here
        raise ToolError("A folder is in front, so I won't erase anything. Click in the text first.")
    if what.lower() == "all":
        pyautogui.hotkey("ctrl", "a")
        pyautogui.press("delete")
        return None
    window, count = ctx.state.pop("typed", (None, 0))
    if not count or window != hwnd:
        raise ToolError("I haven't just typed anything here. Say erase everything to clear the whole field.")
    pyautogui.press("backspace", presses=count, interval=0.005)
    return None


@tool("mouse_click", "Click the mouse, at x,y screen pixels or where it is now.",
      {"x": "optional int", "y": "optional int", "button": "left/right/middle", "clicks": "1 or 2"})
def mouse_click(ctx, x: int | None = None, y: int | None = None, button: str = "left", clicks: int = 1):
    import pyautogui

    pyautogui.click(x=None if x is None else int(x), y=None if y is None else int(y),
                    button=button, clicks=int(clicks), interval=0.1)
    return None


@tool("move_mouse", "Move the mouse to x,y screen pixels.", {"x": "int", "y": "int"})
def move_mouse(ctx, x: int, y: int):
    import pyautogui

    pyautogui.moveTo(int(x), int(y), duration=0.2)
    return None


@tool("scroll", "Scroll the active window.", {"direction": "up or down", "amount": "optional 1-20"})
def scroll(ctx, direction: str = "down", amount: int = 5):
    import pyautogui

    sign = 1 if direction.lower().startswith("u") else -1
    pyautogui.scroll(sign * int(amount) * 120)
    return None


def screenshot_dir(ctx) -> Path:
    from .files import known_folder

    d = ctx.cfg["paths"]["screenshots"]
    path = Path(d).expanduser() if d else (known_folder("pictures") or Path.home() / "Pictures") / "HADES"
    path.mkdir(parents=True, exist_ok=True)
    return path


@tool("screenshot", "Take a screenshot of all screens and save it in Pictures\\HADES.")
def screenshot(ctx):
    from PIL import ImageGrab

    path = screenshot_dir(ctx) / f"screenshot_{dt.datetime.now():%Y-%m-%d_%H-%M-%S}.png"
    ImageGrab.grab(all_screens=True).save(path)
    ctx.state["last_path"] = str(path)
    return f"Screenshot saved in your Pictures folder, under {path.parent.name}."


@tool("volume", "Change the volume.", {"action": "up, down or mute", "steps": "optional, 1 step = 2%"})
def volume(ctx, action: str, steps: int = 5):
    import pyautogui

    a = action.lower()
    if "mute" in a:
        pyautogui.press("volumemute")
    else:
        pyautogui.press("volumeup" if "up" in a else "volumedown", presses=int(steps), interval=0.02)
    return None


@tool("lock_screen", "Lock the computer.")
def lock_screen(ctx):
    ctypes.windll.user32.LockWorkStation()
    return None


def _power_question(ctx, action: str) -> str:
    return f"Do you want me to {action.lower()} the computer?"


@tool("power", "Shut down, restart or sleep the computer.", {"action": "shutdown, restart or sleep"},
      risky=True, confirm=_power_question)
def power(ctx, action: str):
    a = action.lower().replace(" ", "")
    if a in ("shutdown", "turnoff", "poweroff"):
        subprocess.run(["shutdown", "/s", "/t", "5"])
        return "Shutting down in five seconds."
    if a in ("restart", "reboot"):
        subprocess.run(["shutdown", "/r", "/t", "5"])
        return "Restarting in five seconds."
    if a == "sleep":
        ctypes.windll.powrprof.SetSuspendState(0, 1, 0)
        return None
    raise ToolError(f"I can't {action} the computer.")


@tool("system_status", "Tell the time, date or battery level.", {"what": "time, date or battery"})
def system_status(ctx, what: str = "time"):
    now = dt.datetime.now()
    w = what.lower()
    if "date" in w or "day" in w:
        return f"Today is {now:%A, %d %B %Y}."
    if "batt" in w:
        import psutil

        b = psutil.sensors_battery()
        if b is None:
            return "I can't find a battery."
        state = "charging" if b.power_plugged else "on battery"
        return f"Battery is at {round(b.percent)} percent, {state}."
    return f"It's {now:%I:%M %p}".replace(" 0", " ") + "."


@tool("wait", "Pause between steps.", {"seconds": "1-30"})
def wait(ctx, seconds: float = 2):
    time.sleep(max(0.0, min(30.0, float(seconds))))
    return None
