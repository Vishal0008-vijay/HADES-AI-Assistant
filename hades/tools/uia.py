"""Click things by name in the window in front, through Windows UI Automation.

Works with most Windows apps and with web pages in Chrome and Edge, which expose
their buttons and links to accessibility tools."""
from __future__ import annotations

import logging
import re
import time

from . import ToolError, tool

log = logging.getLogger(__name__)

CLICKABLE = {"ButtonControl", "HyperlinkControl", "MenuItemControl", "TabItemControl", "ListItemControl",
             "CheckBoxControl", "RadioButtonControl", "TreeItemControl", "SplitButtonControl",
             "ComboBoxControl", "EditControl", "DataItemControl"}


FIELDS = {"EditControl", "ComboBoxControl", "SpinnerControl"}


def _score(label: str, target: str) -> float:
    label = (label or "").strip().lower()
    if not label:
        return 0.0
    if label == target:
        return 3.0
    if label.startswith(target):
        return 2.0
    if len(target) >= 3 and target in label:
        return 1.0
    return 0.0


def _find(root, target: str, seconds: float = 4.0, only: set[str] | None = None, use_help: bool = False):
    """The best on-screen control whose name matches target. only = allowed control types;
    use_help also matches the help text (where browsers put a field's placeholder)."""
    import uiautomation as auto

    best, best_score = None, 0.0
    deadline = time.monotonic() + seconds
    for c, _depth in auto.WalkControl(root, includeTop=False, maxDepth=50):
        if time.monotonic() > deadline:
            break
        try:
            kind = c.ControlTypeName
            if only is not None and kind not in only:
                continue
            score = _score(c.Name, target)
            if use_help and score < 3:
                score = max(score, _score(c.HelpText, target) - 0.1, _score(c.AutomationId, target) - 0.2)
            if not score or c.IsOffscreen:
                continue
            if kind in CLICKABLE:
                score += 0.5
            if score > best_score:
                best, best_score = c, score
                if score >= 3.5:  # exact name on a clickable element
                    break
        except Exception:
            continue
    return best


def page_document(win, seconds: float = 2.0, strict: bool = False):
    """The web page inside a browser window (its accessibility Document), or None.
    Browsers have other documents (toolbars, side panels, pop-ups): prefer the one named like
    the window title, which is the page title, then (unless strict) any named document."""
    import uiautomation as auto

    title = (win.Name or "").lower()
    named = None
    deadline = time.monotonic() + seconds
    try:
        for c, _depth in auto.WalkControl(win, includeTop=False, maxDepth=16):
            if time.monotonic() > deadline:
                break
            if c.ControlTypeName != "DocumentControl":
                continue
            name = (c.Name or "").strip().lower()
            if name and title.startswith(name):
                return c
            if name and named is None:
                named = c
    except Exception:
        log.debug("looking for the page failed", exc_info=True)
    return None if strict else named


def clean_target(name: str) -> str:
    t = (name or "").lower().strip(" .'\"")
    for suffix in (" button", " link", " field", " box", " input", " bar", " tab"):
        t = t.removesuffix(suffix)
    return t.removeprefix("the ").strip()


# Buttons that can't be taken back: ask first, since the name may have been misheard.
FINAL = re.compile(r"(?:the )?(?:send|delete|buy|pay|purchase|place (?:your )?order|confirm (?:order|payment))\b", re.I)


def _is_final(ctx, name: str) -> bool:
    return bool(FINAL.match(name.strip(" .'\"")))


@tool("click_on", "Click a button, link, tab, menu item or field by the text shown on it, in the window "
      "in front, e.g. 'Compose', 'Send', 'File', 'Sign in'.", {"name": "the visible text"},
      risky=_is_final, confirm=lambda ctx, name: f"Should I click {name}?")
def click_on(ctx, name: str):
    import uiautomation as auto

    from .. import browser

    target = name.lower().strip(" .'\"")
    target = target.removesuffix(" button").removesuffix(" link").removeprefix("the ").strip()
    pw = browser.active(ctx.cfg)
    if pw is not None:  # the HADES-controlled browser is in front: let Playwright click
        try:
            pw.click(target)
            return None
        except browser.BrowserError as e:
            raise ToolError(str(e))
    with auto.UIAutomationInitializerInThread():
        win = auto.GetForegroundControl()
        if not win:
            raise ToolError("I can't tell which window is in front.")
        # Pages may still be loading, and browsers build their accessibility tree on the
        # first request, so keep looking for a few seconds.
        deadline = time.monotonic() + 8
        hit = _find(win, target)
        while hit is None and time.monotonic() < deadline:
            time.sleep(0.8)
            win = auto.GetForegroundControl() or win
            hit = _find(win, target, seconds=3)
        if hit is None:
            raise ToolError(f"I couldn't find {name} in this window.")
        log.info("clicking %s %r", hit.ControlTypeName, hit.Name)
        try:
            hit.GetInvokePattern().Invoke() if hit.ControlTypeName == "ButtonControl" else hit.Click(simulateMove=False)
        except Exception:
            hit.Click(simulateMove=False)
    return None
