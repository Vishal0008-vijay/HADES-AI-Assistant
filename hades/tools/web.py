"""Websites, Google and YouTube."""
from __future__ import annotations

import logging
import os
import re
import subprocess
from urllib.parse import quote_plus

from . import ToolError, tool

log = logging.getLogger(__name__)

SITES = {
    "youtube": "https://www.youtube.com", "google": "https://www.google.com",
    "gmail": "https://mail.google.com", "g-man": "https://mail.google.com",  # how Whisper mishears Gmail
    "google drive": "https://drive.google.com",
    "drive": "https://drive.google.com", "google maps": "https://maps.google.com",
    "maps": "https://maps.google.com", "google news": "https://news.google.com",
    "github": "https://github.com", "wikipedia": "https://www.wikipedia.org",
    "stack overflow": "https://stackoverflow.com", "stackoverflow": "https://stackoverflow.com",
    "reddit": "https://www.reddit.com", "linkedin": "https://www.linkedin.com",
    "twitter": "https://x.com", "instagram": "https://www.instagram.com",
    "facebook": "https://www.facebook.com", "whatsapp": "https://web.whatsapp.com",
    "whatsapp web": "https://web.whatsapp.com", "netflix": "https://www.netflix.com",
    "amazon": "https://www.amazon.com", "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai", "spotify web": "https://open.spotify.com",
}
BROWSER_EXES = {"chrome": "chrome.exe", "google chrome": "chrome.exe", "edge": "msedge.exe",
                "microsoft edge": "msedge.exe", "firefox": "firefox.exe", "brave": "brave.exe"}
DOMAIN = re.compile(r"(?:https?://)?(?:www\.)?[\w-]+(?:\.[\w-]+)+(?:/\S*)?", re.I)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def _key(name: str) -> str:
    n = (name or "").lower().strip(" .!?")
    n = n.removeprefix("the ")
    return n.removesuffix(" website").removesuffix(" site").removesuffix(".com").strip()


def is_site(name: str) -> bool:
    return _key(name) in SITES or bool(DOMAIN.fullmatch((name or "").strip(" .!?").replace(" dot ", ".")))


def site_url(name: str) -> str:
    k = _key(name)
    if k in SITES:
        return SITES[k]
    raw = (name or "").strip(" .!?").replace(" dot ", ".")
    if DOMAIN.fullmatch(raw):
        return raw if raw.startswith("http") else "https://" + raw
    # Unknown name ("flipkart", "my college website"): DuckDuckGo's "\" jumps to the top result.
    return "https://duckduckgo.com/?q=" + quote_plus("\\" + _key(name))


def _browser_exe(browser: str) -> str | None:
    import winreg

    exe = BROWSER_EXES.get(browser.lower().strip())
    if not exe:
        return None
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}") as k:
                return winreg.QueryValue(k, None)
        except OSError:
            continue
    return None


def open_url(ctx, url: str, browser: str | None = None) -> None:
    from .. import browser as hades_browser

    if hades_browser.enabled(ctx.cfg) and not browser and url.startswith(("http://", "https://")):
        try:
            hades_browser.get(ctx.cfg).open(url)
            return
        except Exception as e:  # never leave the user with nothing: fall back to the normal browser
            log.warning("Playwright browser failed (%s), using the normal browser", e)
    b = browser or ctx.cfg["web"]["browser"]
    if b and b != "default":
        exe = _browser_exe(b)
        if exe:
            subprocess.Popen([exe, url])
            return
        log.warning("browser %r not found, using the default", b)
    os.startfile(url)


@tool("open_website", "Open a website by name or address, e.g. YouTube, Gmail, github.com.",
      {"site": "site name or URL", "browser": "optional: chrome, edge, firefox"})
def open_website(ctx, site: str, browser: str | None = None):
    open_url(ctx, site_url(site), browser)
    return None


@tool("google_search", "Search Google.", {"query": "search terms", "browser": "optional"})
def google_search(ctx, query: str, browser: str | None = None):
    open_url(ctx, "https://www.google.com/search?q=" + quote_plus(ctx.memory.resolve(query)), browser)
    return None


@tool("youtube_search", "Show YouTube search results.", {"query": "search terms", "browser": "optional"})
def youtube_search(ctx, query: str, browser: str | None = None):
    open_url(ctx, "https://www.youtube.com/results?search_query=" + quote_plus(ctx.memory.resolve(query)), browser)
    return None


SITE_SEARCH = {
    "flipkart": "https://www.flipkart.com/search?q={q}", "amazon": "https://www.amazon.com/s?k={q}",
    "youtube": "https://www.youtube.com/results?search_query={q}", "google": "https://www.google.com/search?q={q}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={q}", "github": "https://github.com/search?q={q}",
    "stack overflow": "https://stackoverflow.com/search?q={q}", "stackoverflow": "https://stackoverflow.com/search?q={q}",
    "reddit": "https://www.reddit.com/search/?q={q}", "maps": "https://www.google.com/maps/search/{q}",
    "google maps": "https://www.google.com/maps/search/{q}", "gmail": "https://mail.google.com/mail/u/0/#search/{q}",
    "linkedin": "https://www.linkedin.com/search/results/all/?keywords={q}", "twitter": "https://x.com/search?q={q}",
    "x": "https://x.com/search?q={q}", "netflix": "https://www.netflix.com/search?q={q}",
    "spotify": "https://open.spotify.com/search/{q}", "google images": "https://www.google.com/search?tbm=isch&q={q}",
    "images": "https://www.google.com/search?tbm=isch&q={q}", "news": "https://news.google.com/search?q={q}",
    "google news": "https://news.google.com/search?q={q}",
}


@tool("search_site", "Search inside a website, e.g. Flipkart, Amazon, Wikipedia, GitHub, Google Maps.",
      {"site": "site name", "query": "what to search for", "browser": "optional"})
def search_site(ctx, site: str, query: str, browser: str | None = None):
    q = ctx.memory.resolve(query)
    template = SITE_SEARCH.get(_key(site))
    if template:
        open_url(ctx, template.format(q=quote_plus(q)), browser)
    else:  # unknown site: let Google search within it
        open_url(ctx, "https://www.google.com/search?q=" + quote_plus(f"{q} {_key(site)}"), browser)
    return None


def first_video_id(query: str) -> str | None:
    import requests

    r = requests.get("https://www.youtube.com/results", params={"search_query": query},
                     headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"},
                     cookies={"CONSENT": "YES+1"}, timeout=8)
    m = re.search(r'"videoRenderer":\{"videoId":"([\w-]{11})"', r.text) or \
        re.search(r'"videoId":"([\w-]{11})"', r.text)
    return m.group(1) if m else None


@tool("youtube_play", "Play a song or video on YouTube (opens the top result).",
      {"query": "what to play", "browser": "optional"})
def youtube_play(ctx, query: str, browser: str | None = None):
    q = ctx.memory.resolve(query)
    if re.search(r"\bmy\s+favou?rite\b", q, re.I):
        raise ToolError("I don't know your favourite yet. Say, remember that my favourite song is, and the song.")
    try:
        vid = first_video_id(q)
    except Exception:
        log.exception("YouTube lookup failed")
        vid = None
    if vid:
        open_url(ctx, f"https://www.youtube.com/watch?v={vid}", browser)
        return f"Playing {q}."
    open_url(ctx, "https://www.youtube.com/results?search_query=" + quote_plus(q), browser)
    return f"I couldn't pick a video, so here are the results for {q}."
