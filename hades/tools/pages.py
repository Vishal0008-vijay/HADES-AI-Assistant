"""Read the page or document in front, and fill in form fields by their label.

Works in your normal browser (Chrome, Edge, Brave and most Windows apps) through Windows
UI Automation, and in the HADES-controlled browser through Playwright when web.engine is
"playwright"."""
from __future__ import annotations

import logging
import re
import time

from . import ToolError, tool

log = logging.getLogger(__name__)

PAGE_LIMIT = 15000          # characters of page text given to the AI
ALOUD_LIMIT = 1200          # characters read aloud when there's no AI brain or the user said "read it"
READ_ALOUD = re.compile(r"^\s*(?:please )?read(?: me)?(?: (?:it|this|that|the (?:page|article|text|email|document)|"
                        r"this (?:page|article|email|document)))?(?: out| aloud| out loud)?(?: to me)?\s*$", re.I)
BROWSERS = ("chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe", "vivaldi.exe")


def _is_browser(win) -> bool:
    try:
        import psutil

        return psutil.Process(win.ProcessId).name().lower() in BROWSERS
    except Exception:
        return False


def _uia_text(limit: int = PAGE_LIMIT, win=None) -> tuple[str, str]:
    """(window title, text) of the window in front (or win), through UI Automation."""
    import uiautomation as auto

    from .uia import page_document

    with auto.UIAutomationInitializerInThread():
        win = win or auto.GetForegroundControl()
        if not win:
            raise ToolError("I can't tell which window is in front.")
        title = win.Name or ""
        doc = page_document(win)
        if doc is None and _is_browser(win):  # browsers build the page's tree on first request
            deadline = time.monotonic() + 4
            while doc is None and time.monotonic() < deadline:
                time.sleep(0.4)
                doc = page_document(win, seconds=1.5)
        root = doc or win
        text = ""
        try:  # documents and editors expose their whole text at once
            tp = root.GetPattern(auto.PatternId.TextPattern)
            text = tp.DocumentRange.GetText(limit) if tp else ""
        except Exception:
            text = ""
        if not (text or "").strip():
            try:
                vp = root.GetPattern(auto.PatternId.ValuePattern)
                text = (vp.Value or "")[:limit] if vp else ""
            except Exception:
                text = ""
        if not text.strip():  # otherwise collect the visible labels and text
            parts, seen, size = [], set(), 0
            deadline = time.monotonic() + 4
            for c, _ in auto.WalkControl(root, includeTop=False, maxDepth=40):
                if time.monotonic() > deadline or size > limit:
                    break
                try:
                    if c.ControlTypeName not in ("TextControl", "HyperlinkControl", "ListItemControl",
                                                 "HeaderControl", "DataItemControl", "EditControl"):
                        continue
                    n = (c.Name or "").strip()
                    if n and n not in seen and not c.IsOffscreen:
                        seen.add(n)
                        parts.append(n)
                        size += len(n) + 1
                except Exception:
                    continue
            text = "\n".join(parts)
    text = re.sub(r"[ \t]*\ufffc[ \t]*", " ", text or "")  # placeholders browsers put where controls are
    text = re.sub(r"\n[ \t]+\n", "\n\n", text)
    return title, re.sub(r"\n{3,}", "\n\n", text).strip()[:limit]


def page_text(ctx) -> tuple[str, str]:
    from .. import browser

    pw = browser.active(ctx.cfg)
    if pw is not None:
        title, url, text = pw.read(PAGE_LIMIT)
        return title or url, text
    return _uia_text()


def readable(text: str, limit: int = ALOUD_LIMIT) -> str:
    """The prose of a page, without menu items and buttons: lines of at least five words."""
    lines = [ln.strip() for ln in text.splitlines()]
    prose = [ln for ln in lines if len(ln.split()) >= 5] or [ln for ln in lines if ln]
    out = ""
    for ln in prose:
        if len(out) + len(ln) > limit:
            if not out:
                out = ln[:limit].rsplit(" ", 1)[0] + "..."
            break
        out += (" " if out else "") + ln
    return out


def _app_title(title: str) -> str:
    for sep in (" - ", " — ", " | "):
        if sep in title:
            return title.rsplit(sep, 1)[0].strip()
    return title


@tool("read_page", "Read, summarize or answer a question about the web page, email or document in the "
      "window in front.", {"question": "what the user wants, e.g. 'summarize this page', 'what's the price'"})
def read_page(ctx, question: str = "Summarize this page."):
    title, text = page_text(ctx)
    name = _app_title(title) or "this window"
    if not text:
        raise ToolError(f"I can't read any text in {name}.")
    log.info("read %d characters from %r", len(text), title)
    brain = ctx.brain
    if READ_ALOUD.match(question or "") or brain is None or not brain.available():
        excerpt = readable(text)
        more = " That's the start." if len(excerpt) < len(text) * 0.8 else ""
        if brain is None or not brain.available():
            more += " Start my AI brain for summaries."
        return f"{excerpt}{more}"
    try:
        return brain.ask(question or "Summarize this page.", f"Window: {title}\n\n{text}")
    except Exception as e:
        log.exception("answering about the page failed")
        raise ToolError(f"I read the page but couldn't think it through: {e}")


def find_field(win, field: str, seconds: float = 6.0):
    """The text box labelled field in a window, looking inside the web page first so "search"
    doesn't mean the browser's address bar."""
    import uiautomation as auto

    from .uia import FIELDS, _find, clean_target, page_document

    target = clean_target(field)
    doc = page_document(win, strict=True)
    hit = None
    deadline = time.monotonic() + seconds
    while hit is None and time.monotonic() < deadline:
        for root in ([doc] if doc else []) + [win]:
            hit = _find(root, target, seconds=2.5, only=FIELDS, use_help=True)
            if hit is not None:
                break
        if hit is None:
            time.sleep(0.6)
            doc = doc or page_document(win, seconds=1.0, strict=True)  # browsers build the page's tree on request
    if hit is None and target in ("search", "search bar", "search box") and doc is not None:
        hit = next((c for c, _ in auto.WalkControl(doc, maxDepth=40)
                    if c.ControlTypeName in FIELDS and not c.IsOffscreen), None)
    return hit


def _type(text: str) -> None:
    import pyautogui

    if text.isascii() and len(text) < 400:
        pyautogui.write(text, interval=0.01)
    else:  # pyautogui can't type non-ASCII; paste it instead
        import pyperclip

        pyperclip.copy(text)
        pyautogui.hotkey("ctrl", "v")


def uia_fill_any(labels: list[str], text: str, replace: bool = True, seconds: float = 6.0) -> bool:
    """Fill the first field found among labels. replace=False adds the text at the start
    (for an email body, so the signature stays). False if none of the fields is there."""
    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        win = auto.GetForegroundControl()
        if not win:
            raise ToolError("I can't tell which window is in front.")
        hit = None
        for i, label in enumerate(labels):
            hit = find_field(win, label, seconds=seconds if i == 0 else 1.5)
            if hit is not None:
                break
        if hit is None:
            return False
        _focus_field(hit)
    _put_text(text, replace)
    return True


def _put_text(text: str, replace: bool) -> None:
    import pyautogui

    time.sleep(0.15)
    if replace:
        pyautogui.hotkey("ctrl", "a")
    else:
        pyautogui.hotkey("ctrl", "home")
        text = text if text.endswith("\n") else text + "\n"
    _type(text)


def _focus_field(hit) -> None:
    """Click into a field, refusing password boxes."""
    try:
        is_password = bool(hit.IsPassword)
    except Exception:
        is_password = False
    if is_password:
        raise ToolError("I won't type passwords. Let the browser fill in your saved password.")
    log.info("filling %s %r", hit.ControlTypeName, hit.Name)
    try:
        hit.SetFocus()
    except Exception:
        pass
    hit.Click(simulateMove=False)


def _uia_fill(field: str, text: str) -> None:
    if not uia_fill_any([field], text, replace=True):
        raise ToolError(f"I couldn't find a {field} box here.")


@tool("fill_field", "Type text into a form field or box chosen by its label or placeholder, replacing what's "
      "there, e.g. field 'email', 'search', 'first name'.", {"field": "the field's label", "text": "what to type"})
def fill_field(ctx, field: str, text: str):
    from .. import browser
    from .desktop import _foreground

    text = text.replace("\\n", "\n")
    pw = browser.active(ctx.cfg)
    if pw is not None:
        try:
            pw.fill(field, text)
        except browser.BrowserError as e:
            raise ToolError(str(e))
        return None
    _uia_fill(field, text)
    ctx.state["typed"] = (_foreground(), len(text))  # "erase that" removes it again
    return None
