"""A browser HADES fully controls, through Playwright (web.engine = "playwright").

It drives the Edge (or Chrome) already installed, so nothing extra is downloaded, with
its own profile in data\\browser: sign in to a site once there and it stays signed in.
HADES can then click, fill forms and read pages reliably, even parts that are scrolled
out of view. Playwright's sync API must stay on one thread, so every call runs on a
dedicated worker thread."""
from __future__ import annotations

import logging
import queue
import re
import threading
from pathlib import Path
from typing import Any, Callable

from .config import DATA_DIR

log = logging.getLogger(__name__)

PROFILE = DATA_DIR / "browser"
CLICK_ROLES = ("button", "link", "tab", "menuitem", "checkbox", "radio", "option", "switch", "treeitem")
FIELD_ROLES = ("textbox", "searchbox", "combobox", "spinbutton")  # textbox also covers rich editors (email bodies)


class BrowserError(Exception):
    """Worth telling the user (the message is spoken)."""


def available() -> bool:
    try:
        import playwright  # noqa: F401
        return True
    except ImportError:
        return False


def enabled(cfg: dict) -> bool:
    return str(cfg.get("web", {}).get("engine", "system")).lower() == "playwright" and available()


class _Worker:
    def __init__(self) -> None:
        self._q: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None

    def call(self, fn: Callable[..., Any], *args, timeout: float = 90) -> Any:
        if threading.current_thread() is self._thread:
            return fn(*args)
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._loop, name="hades-browser", daemon=True)
            self._thread.start()
        done = threading.Event()
        box: dict = {}
        self._q.put((fn, args, box, done))
        if not done.wait(timeout):
            raise BrowserError("The browser is taking too long to respond.")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def _loop(self) -> None:
        while True:
            fn, args, box, done = self._q.get()
            try:
                box["value"] = fn(*args)
            except Exception as e:
                box["error"] = e
            finally:
                done.set()


class Browser:
    def __init__(self, channel: str = "msedge", headless: bool = False, profile: Path = PROFILE):
        self.channel, self.headless, self.profile = channel, headless, Path(profile)
        self._worker = _Worker()
        self._pw = None
        self._ctx = None

    # -- lifecycle (worker thread) ------------------------------------------------
    def _context(self):
        if self._ctx is not None:
            try:
                _ = self._ctx.pages  # raises if the browser was closed
                return self._ctx
            except Exception:
                self._ctx = None
        if self._pw is None:
            from playwright.sync_api import sync_playwright

            self._pw = sync_playwright().start()
        self.profile.mkdir(parents=True, exist_ok=True)
        try:
            self._ctx = self._pw.chromium.launch_persistent_context(
                str(self.profile), channel=self.channel or None, headless=self.headless,
                no_viewport=True, args=["--start-maximized"])
        except Exception as e:
            log.exception("Playwright could not start %s", self.channel)
            raise BrowserError(f"I couldn't start the {self.channel or 'Playwright'} browser. "
                               "Is it installed, and is it closed elsewhere with this profile?") from e
        self._ctx.on("close", lambda *_: setattr(self, "_ctx", None))
        log.info("Playwright browser started (%s, profile %s)", self.channel, self.profile)
        return self._ctx

    def _page(self):
        ctx = self._context()
        pages = [p for p in ctx.pages if not p.is_closed()]
        if not pages:
            return ctx.new_page()
        title = _foreground_title()
        for p in reversed(pages):  # the tab whose title is on the window in front
            try:
                t = p.title()
            except Exception:
                continue
            if t and title.startswith(t):
                return p
        return pages[-1]

    # -- public API (any thread) -----------------------------------------------------
    def open(self, url: str, new_tab: bool = True) -> str:
        def run():
            ctx = self._context()
            blank = [p for p in ctx.pages if p.url in ("about:blank", "edge://newtab/", "chrome://newtab/")]
            page = blank[0] if blank else (ctx.new_page() if new_tab or not ctx.pages else self._page())
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.bring_to_front()
            _focus_profile_window(self.profile)
            return page.title()
        return self._worker.call(run)

    def click(self, name: str) -> str:
        def run():
            page = self._page()
            loc = _find_clickable(page, name)
            if loc is None:
                raise BrowserError(f"I couldn't find {name} on this page.")
            loc.scroll_into_view_if_needed(timeout=3000)
            loc.click(timeout=6000)
            return name
        return self._worker.call(run)

    def fill(self, field: str, text: str, replace: bool = True) -> str:
        """Type into a field. replace=False adds the text at the start instead (an email body
        keeps its signature)."""
        def run():
            page = self._page()
            loc = _find_field(page, field)
            if loc is None:
                raise BrowserError(f"I couldn't find a {field} box on this page.")
            if (loc.get_attribute("type") or "").lower() == "password":
                raise BrowserError("I won't type passwords. Let the browser fill in your saved password.")
            loc.scroll_into_view_if_needed(timeout=3000)
            if replace:
                loc.fill(text, timeout=6000)
            else:
                loc.click(timeout=6000)
                page.keyboard.press("Control+Home")
                page.keyboard.insert_text(text if text.endswith("\n") else text + "\n")
            return field
        return self._worker.call(run)

    def read(self, limit: int = 15000) -> tuple[str, str, str]:
        """(title, url, visible text of the page)."""
        def run():
            page = self._page()
            try:
                text = page.locator("body").inner_text(timeout=5000)
            except Exception:
                text = ""
            return page.title(), page.url, re.sub(r"\n{3,}", "\n\n", text).strip()[:limit]
        return self._worker.call(run)

    def is_front(self) -> bool:
        """Is one of this browser's windows the window in front?"""
        return _is_profile_window(_foreground_pid(), self.profile)

    def close(self) -> None:
        def run():
            if self._ctx is not None:
                self._ctx.close()
            if self._pw is not None:
                self._pw.stop()
            self._ctx = self._pw = None
        try:
            self._worker.call(run, timeout=15)
        except Exception:
            log.debug("closing the browser failed", exc_info=True)


def _find_clickable(page, name: str):
    exact_rx = re.compile(rf"^\s*{re.escape(name)}\s*$", re.I)
    tries = [lambda r=r: page.get_by_role(r, name=exact_rx) for r in CLICK_ROLES]
    tries += [lambda r=r: page.get_by_role(r, name=re.compile(re.escape(name), re.I)) for r in CLICK_ROLES]
    tries += [lambda: page.get_by_text(exact_rx), lambda: page.get_by_title(re.compile(re.escape(name), re.I)),
              lambda: page.get_by_text(re.compile(re.escape(name), re.I))]
    return _first_visible(tries)


def _find_field(page, field: str):
    rx = re.compile(re.escape(field), re.I)
    tries = [lambda: page.get_by_label(rx), lambda: page.get_by_placeholder(rx)]
    tries += [lambda r=r: page.get_by_role(r, name=rx) for r in FIELD_ROLES]
    if re.fullmatch(r"(?:the )?(?:search|search bar|search box)", field, re.I):
        tries.append(lambda: page.locator("input[type=search], input[name=q], input[name*=search i]"))
    return _first_visible(tries)


def _first_visible(tries):
    for make in tries:
        try:
            loc = make()
            for i in range(min(loc.count(), 8)):
                item = loc.nth(i)
                if item.is_visible():
                    return item
        except Exception:
            continue
    return None


def _foreground_title() -> str:
    try:
        import win32gui

        return win32gui.GetWindowText(win32gui.GetForegroundWindow())
    except Exception:
        return ""


def _foreground_pid() -> int:
    try:
        import win32gui
        import win32process

        return win32process.GetWindowThreadProcessId(win32gui.GetForegroundWindow())[1]
    except Exception:
        return 0


def _is_profile_window(pid: int, profile: Path) -> bool:
    if not pid:
        return False
    try:
        import psutil

        cmd = " ".join(psutil.Process(pid).cmdline()).lower()
        return str(profile).lower() in cmd
    except Exception:
        return False


def _focus_profile_window(profile: Path) -> None:
    """Bring the Playwright browser window to the front (bring_to_front only switches tabs)."""
    try:
        import win32con
        import win32gui
        import win32process
        import win32com.client

        found = []

        def cb(hwnd, _):
            if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd):
                pid = win32process.GetWindowThreadProcessId(hwnd)[1]
                if _is_profile_window(pid, profile):
                    found.append(hwnd)
            return True

        win32gui.EnumWindows(cb, None)
        if found:
            if win32gui.IsIconic(found[0]):
                win32gui.ShowWindow(found[0], win32con.SW_RESTORE)
            win32com.client.Dispatch("WScript.Shell").SendKeys("%")
            win32gui.SetForegroundWindow(found[0])
    except Exception:
        log.debug("couldn't focus the browser window", exc_info=True)


_browser: Browser | None = None
_lock = threading.Lock()


def get(cfg: dict) -> Browser:
    global _browser
    with _lock:
        if _browser is None:
            _browser = Browser(channel=cfg.get("web", {}).get("playwright_channel", "msedge"))
        return _browser


def active(cfg: dict) -> Browser | None:
    """The Playwright browser, if it is enabled and its window is in front."""
    if not enabled(cfg) or _browser is None:
        return None
    return _browser if _browser.is_front() else None
