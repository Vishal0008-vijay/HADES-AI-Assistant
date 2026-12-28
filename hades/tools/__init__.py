"""Tool registry. Each tool is a function (ctx, **args) -> str | None.
Return a short sentence to speak, None to stay quiet, or raise ToolError."""
from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import Any, Callable


class ToolError(Exception):
    """A failure worth telling the user about (the message is spoken)."""


@dataclass
class Tool:
    name: str
    func: Callable[..., str | None]
    description: str
    params: dict[str, str]
    risky: bool | Callable[..., bool] = False  # or a function (ctx, **args) -> bool
    confirm: Callable[..., str] | None = None  # builds the yes/no question for risky tools

    def needs_confirm(self, ctx, args: dict) -> bool:
        return self.risky(ctx, **args) if callable(self.risky) else self.risky


REGISTRY: dict[str, Tool] = {}


def tool(name: str, description: str, params: dict[str, str] | None = None,
         risky: bool | Callable[..., bool] = False, confirm: Callable[..., str] | None = None):
    def deco(func):
        REGISTRY[name] = Tool(name, func, description, params or {}, risky, confirm)
        return func
    return deco


@dataclass
class ToolContext:
    cfg: dict
    memory: Any
    brain: Any = None
    state: dict = field(default_factory=dict)  # last results, last file, ...


def load_all() -> None:
    from . import apps, desktop, email_tools, files, memory_tools, pages, screen, uia, web  # noqa: F401  (registers tools)


def describe_tools() -> str:
    lines = []
    for t in REGISTRY.values():
        params = ", ".join(f"{k}: {v}" for k, v in t.params.items())
        lines.append(f"- {t.name}({params}): {t.description}")
    return "\n".join(lines)


def clean_args(t: Tool, args: dict | None) -> dict:
    accepted = list(inspect.signature(t.func).parameters)[1:]
    return {k: v for k, v in (args or {}).items() if k in accepted and v not in (None, "")}
