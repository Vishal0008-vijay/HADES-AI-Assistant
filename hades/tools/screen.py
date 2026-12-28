"""Screen understanding with a local vision model."""
from __future__ import annotations

import base64
import io
import logging

from . import ToolError, tool

log = logging.getLogger(__name__)


def active_window_title() -> str:
    try:
        import win32gui

        return win32gui.GetWindowText(win32gui.GetForegroundWindow())
    except Exception:
        return ""


@tool("describe_screen", "Look at the screen and answer a question about it, or describe it.",
      {"question": "what the user wants to know"})
def describe_screen(ctx, question: str = "What is on my screen?"):
    from PIL import ImageGrab

    title = active_window_title()
    if ctx.brain is None:
        raise ToolError("I need my AI brain to understand the screen. Start Ollama first."
                        + (f" The active window is {title}." if title else ""))
    img = ImageGrab.grab()  # primary screen
    img.thumbnail((1344, 1344))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG")
    prompt = (
        "This is a screenshot of the user's Windows laptop screen"
        + (f"; the active window is titled '{title}'" if title else "")
        + f". The user asked: \"{question}\". Answer in two to four short spoken sentences, "
        "no markdown, no lists. Focus on what matters to the question."
    )
    try:
        return ctx.brain.vision(prompt, base64.b64encode(buf.getvalue()).decode())
    except Exception as e:
        log.exception("vision failed")
        raise ToolError(f"I couldn't analyse the screen: {e}")
