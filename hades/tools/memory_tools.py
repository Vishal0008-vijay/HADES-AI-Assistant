"""Remember, recall and forget things about the user (only when asked)."""
from __future__ import annotations

from . import ToolError, tool


@tool("remember", "Save a fact or preference the user asked you to remember.",
      {"key": "short name, e.g. 'favorite song'", "value": "the value"})
def remember(ctx, key: str, value: str):
    ctx.memory.remember(key, value)
    return "Got it. I'll remember that."


@tool("recall", "Say a remembered fact; empty key lists everything remembered.", {"key": "optional"})
def recall(ctx, key: str = ""):
    if key and any(w in key.lower() for w in ("frequent", "usual commands", "history")):
        top = ctx.memory.frequent()
        if not top:
            return "I haven't logged any commands. Turn on log history in the config if you want me to."
        return "You most often ask me to " + ", ".join(c for c, _ in top) + "."
    if not key:
        facts = ctx.memory.facts()
        if not facts:
            return "You haven't asked me to remember anything yet."
        return "I remember: " + "; ".join(f"your {k} is {v}" for k, v in facts.items()) + "."
    hit = ctx.memory.recall(key)
    if not hit:
        raise ToolError(f"I don't know your {key} yet.")
    return f"Your {hit[0]} is {hit[1]}."


@tool("forget", "Forget a remembered fact.", {"key": "which fact"})
def forget(ctx, key: str):
    if not ctx.memory.forget(key):
        raise ToolError(f"I didn't have anything saved about {key}.")
    return "Forgotten."
