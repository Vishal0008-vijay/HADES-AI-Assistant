"""The plan HADES builds for one request: what to say and which tools to run."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Action:
    tool: str
    args: dict = field(default_factory=dict)


@dataclass
class Plan:
    say: str = ""
    actions: list[Action] = field(default_factory=list)
    meta: str = ""          # "exit", "sleep", "cancel", "dictate" or "correct": assistant-level commands
    source: str = ""        # "rules" or "llm"
    detail: dict = field(default_factory=dict)  # for "correct": {"wrong": ..., "right": ...}


WEB_TOOLS = {"google_search", "youtube_play", "youtube_search", "open_website", "search_site",
             "compose_email", "open_email"}
OPENERS = {"open_app", "open_website", "open_email", "compose_email", "focus_app", "open_path"}
NEEDS_LOADED = {"click_on", "type_text", "press_keys", "fill_field", "read_page"}
GENERIC_BROWSERS = {"browser", "web browser", "the browser", "internet"}
BROWSERS = {"chrome", "google chrome", "edge", "microsoft edge", "firefox", "brave"} | GENERIC_BROWSERS


def _site_key(name: str) -> str:
    n = (name or "").lower().strip()
    for prefix in ("https://", "http://", "www."):
        n = n.removeprefix(prefix)
    return n.split("/")[0].removesuffix(".com")


def refine(plan: Plan) -> Plan:
    """Drop redundant steps: web tools open the browser themselves, so
    "open Chrome and search X" should not open an extra empty window."""
    acts = plan.actions
    out: list[Action] = []
    for i, a in enumerate(acts):
        nxt = acts[i + 1] if i + 1 < len(acts) else None
        if nxt and nxt.tool == "google_search" and a.tool in ("open_app", "open_website"):
            from .tools.web import SITE_SEARCH, is_site

            site = str(a.args.get("name") or a.args.get("site") or "")
            key = _site_key(site)
            if key not in BROWSERS and key != "google" and (key in SITE_SEARCH or is_site(site)):
                # "open flipkart and search for headphones" -> search inside Flipkart
                acts[i + 1] = Action("search_site", {"site": site, "query": nxt.args.get("query", ""),
                                                     **({"browser": nxt.args["browser"]} if "browser" in nxt.args else {})})
                continue
        if nxt and nxt.tool in WEB_TOOLS:
            if a.tool == "open_app":
                name = str(a.args.get("name", "")).lower().strip()
                if name in BROWSERS:
                    if name not in GENERIC_BROWSERS:
                        nxt.args.setdefault("browser", name)
                    continue
            if a.tool == "open_website":
                key = _site_key(str(a.args.get("site", "")))
                if key == "youtube" and nxt.tool.startswith("youtube"):
                    continue
                if key == "google" and nxt.tool == "google_search":
                    continue
                if nxt.tool == "search_site" and _site_key(str(nxt.args.get("site", ""))) == key:
                    continue
                if key in ("gmail", "outlook", "mail") and nxt.tool in ("compose_email", "open_email"):
                    continue
        # "open gmail, switch to gmail": the window just opened is already in front
        if a.tool == "focus_app" and out and out[-1].tool in OPENERS:
            continue
        # give a window or page time to appear before clicking or typing in it
        if a.tool in NEEDS_LOADED and out and out[-1].tool in OPENERS:
            out.append(Action("wait", {"seconds": 4 if out[-1].tool != "open_app" else 2}))
        out.append(a)
    plan.actions = out
    return plan
