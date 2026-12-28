"""Open, close and switch between applications."""
from __future__ import annotations

import difflib
import json
import logging
import os
import subprocess

from . import ToolError, tool

log = logging.getLogger(__name__)
NO_WINDOW = 0x08000000

# Windows tools that are always on PATH.
BUILTIN = {
    "notepad": "notepad.exe", "file explorer": "explorer.exe", "explorer": "explorer.exe",
    "files": "explorer.exe", "this pc": "explorer.exe", "calculator": "calc.exe", "calc": "calc.exe",
    "paint": "mspaint.exe", "command prompt": "cmd.exe", "cmd": "cmd.exe",
    "powershell": "powershell.exe", "terminal": "wt.exe", "windows terminal": "wt.exe",
    "task manager": "taskmgr.exe", "control panel": "control.exe", "settings": "ms-settings:",
    "windows settings": "ms-settings:", "snipping tool": "ms-screenclip:",
}
# Spoken name -> Start menu name.
ALIASES = {
    "chrome": "Google Chrome", "vs code": "Visual Studio Code", "vscode": "Visual Studio Code",
    "code": "Visual Studio Code", "edge": "Microsoft Edge", "word": "Word", "excel": "Excel",
    "powerpoint": "PowerPoint", "teams": "Microsoft Teams", "store": "Microsoft Store",
}
# Spoken name -> process name, for closing and switching.
PROCESSES = {
    "chrome": "chrome.exe", "google chrome": "chrome.exe", "vs code": "code.exe", "vscode": "code.exe",
    "visual studio code": "code.exe", "code": "code.exe", "edge": "msedge.exe",
    "microsoft edge": "msedge.exe", "notepad": "notepad.exe", "file explorer": "explorer.exe",
    "explorer": "explorer.exe", "word": "winword.exe", "excel": "excel.exe",
    "powerpoint": "powerpnt.exe", "spotify": "spotify.exe", "firefox": "firefox.exe",
    "brave": "brave.exe", "terminal": "windowsterminal.exe", "task manager": "taskmgr.exe",
    "paint": "mspaint.exe", "discord": "discord.exe", "vlc": "vlc.exe",
}
# Never send WM_CLOSE to the desktop or taskbar.
SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


def norm(name: str) -> str:
    n = (name or "").lower().strip(" .!?")
    for prefix in ("the ", "my ", "a "):
        n = n.removeprefix(prefix)
    for suffix in (" app", " application", " program", " window"):
        n = n.removesuffix(suffix)
    return n.strip()


_start_apps: list[dict] = []


def start_apps() -> list[dict]:
    """Every app in the Start menu, Store apps included (cached)."""
    global _start_apps
    if not _start_apps:
        cmd = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
               "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress")
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True,
                                 text=True, encoding="utf-8", timeout=30, creationflags=NO_WINDOW).stdout
            data = json.loads(out or "[]")
            _start_apps = [data] if isinstance(data, dict) else data
        except Exception:
            log.exception("could not list Start menu apps")
    return _start_apps


def find_start_app(name: str) -> dict | None:
    target = ALIASES.get(name, name).lower()
    apps = start_apps()
    names = [a["Name"].lower() for a in apps]
    for test in (lambda n: n == target, lambda n: n.startswith(target), lambda n: target in n):
        hits = [a for a, n in zip(apps, names) if test(n)]
        if hits:
            return min(hits, key=lambda a: len(a["Name"]))
    close = difflib.get_close_matches(target, names, n=1, cutoff=0.7)
    return apps[names.index(close[0])] if close else None


@tool("open_app", "Open an application, e.g. Chrome, VS Code, Notepad, File Explorer, Spotify.",
      {"name": "app name"})
def open_app(ctx, name: str):
    n = norm(name)
    if n in BUILTIN:
        os.startfile(BUILTIN[n])
        return None
    app = find_start_app(n)
    if app:
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app['AppID']}"])
        return None
    try:
        os.startfile(n if n.endswith(".exe") else n.replace(" ", "") + ".exe")
        return None
    except OSError:
        pass
    # No such app: it's probably a website ("open flipkart").
    from .web import open_url, site_url

    open_url(ctx, site_url(name))
    return f"There's no {name} app, so I opened the website."


def windows() -> list[tuple[int, str, str]]:
    """Visible top-level windows as (hwnd, title, process name)."""
    import psutil
    import win32con
    import win32gui
    import win32process

    found = []

    def cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd) or win32gui.GetWindow(hwnd, win32con.GW_OWNER):
            return True
        title = win32gui.GetWindowText(hwnd)
        if not title or win32gui.GetClassName(hwnd) in SHELL_CLASSES:
            return True
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        try:
            exe = psutil.Process(pid).name().lower()
        except psutil.Error:
            exe = ""
        found.append((hwnd, title, exe))
        return True

    win32gui.EnumWindows(cb, None)
    return found


def matching_windows(name: str):
    n = norm(name)
    proc = PROCESSES.get(n)
    return [w for w in windows() if (proc and w[2] == proc) or n in w[1].lower()]


@tool("close_app", "Close an application's windows (the app may ask to save unsaved work).",
      {"name": "app name"})
def close_app(ctx, name: str):
    import win32con
    import win32gui

    wins = matching_windows(name)
    if not wins:
        raise ToolError(f"{name} doesn't seem to be open.")
    for hwnd, _, _ in wins:
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
    return None


@tool("focus_app", "Switch to an open application's window; opens it if it isn't running.",
      {"name": "app name"})
def focus_app(ctx, name: str):
    import win32con
    import win32gui
    import win32com.client

    wins = matching_windows(name)
    if not wins:
        open_app(ctx, name)
        return f"{name} wasn't open, so I opened it."
    hwnd = wins[0][0]
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    win32com.client.Dispatch("WScript.Shell").SendKeys("%")  # lets us take the foreground
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        raise ToolError(f"Windows wouldn't let me switch to {name}.")
    return None
