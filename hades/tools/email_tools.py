"""Email: open the inbox, compose a pre-filled draft, send it (after a yes), contacts.

Drafts open in Gmail, Outlook on the web, or the default Windows mail app (email.provider).
HADES never sends anything without asking first."""
from __future__ import annotations

import re
import time
from urllib.parse import quote

from . import ToolError, tool
from .web import open_url

EMAIL_RX = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


PROVIDERS = ["gmail", "yahoo", "outlook", "hotmail", "icloud", "proton", "protonmail", "live", "rediffmail"]
# How speech recognition tends to spell the common ones.
MISHEARD_DOMAINS = {"genium": "gmail", "gmale": "gmail", "jmail": "gmail", "gemail": "gmail", "jeemail": "gmail",
                    "geemail": "gmail", "g-mail": "gmail", "gmial": "gmail", "gamil": "gmail", "gimail": "gmail",
                    "email": "gmail", "yahu": "yahoo", "out look": "outlook", "hot mail": "hotmail",
                    "i cloud": "icloud"}


def fix_domain(address: str) -> str:
    """'arjun@genium.com' -> 'arjun@gmail.com'. Leaves other domains (work, college) alone."""
    local, _, domain = address.partition("@")
    if not domain or "." not in domain:
        return address
    stem, _, tld = domain.partition(".")
    if stem in MISHEARD_DOMAINS:
        stem = MISHEARD_DOMAINS[stem]
    elif stem not in PROVIDERS and tld == "com":
        import difflib

        close = difflib.get_close_matches(stem, PROVIDERS, n=1, cutoff=0.75)
        stem = close[0] if close else stem
    return f"{local}@{stem}.{tld}"


def spoken_email(text: str) -> str | None:
    """'rahul dot sharma at gmail dot com' -> 'rahul.sharma@gmail.com'."""
    t = (text or "").strip().lower().rstrip(".")
    t = re.sub(r"(?<=\d),\s*(?=\d)", "", t)  # "2, 0, 2, 4" -> "2024"
    if EMAIL_RX.fullmatch(t):
        return fix_domain(t)
    if "@" not in t and not re.search(r"\s(?:at|at the rate(?: of)?)\s", t):
        return None
    t = re.sub(r"\s*\b(?:at the rate(?: of)?|at)\b\s*", "@", t, count=1)
    t = re.sub(r"\s*\b(?:dot|period|point)\b\s*", ".", t)
    t = re.sub(r"\s*\bunderscore\b\s*", "_", t)
    t = re.sub(r"\s*\b(?:dash|hyphen)\b\s*", "-", t)
    t = t.replace(" ", "").replace(",", "")
    return fix_domain(t) if EMAIL_RX.fullmatch(t) else None


def resolve_recipients(ctx, to: str) -> list[tuple[str, str]]:
    """'Rahul and priya@x.com' -> [('rahul', 'rahul@...'), ('priya@x.com', 'priya@x.com')]."""
    out, missing = [], []
    whole = spoken_email(to or "")
    if whole and not re.search(r"\band\b|;", to or ""):  # one address, even with commas between its digits
        return [(whole, whole)]
    for part in re.split(r"\s*(?:,|;|\band\b)\s*", to or ""):
        part = part.strip()
        if not part:
            continue
        addr = spoken_email(part)
        if addr:
            out.append((addr, addr))
            continue
        hit = ctx.memory.find_contact(part)
        if hit:
            out.append(hit)
            continue
        fact = ctx.memory.recall(f"{part} email") or ctx.memory.recall(f"{part}'s email")
        if fact and EMAIL_RX.fullmatch(fact[1].strip().lower()):
            out.append((part, fact[1].strip().lower()))
            continue
        missing.append(part)
    if missing:
        who = " and ".join(missing)
        raise ToolError(f"I don't have an email address for {who}. Say, save {missing[0]}'s email as, "
                        "and then the address.")
    return out


PLACEHOLDER = re.compile(r"\s*\[[^\]\n]{0,40}\]")


def clean_body(body: str, names: list[str] | None = None) -> str:
    """Remove the [Recipient's Name] / [Your Name] placeholders small models like to write."""
    who = (names or [None])[0]
    greet = f"Hi {who.split()[0].title()}," if who and "@" not in who else "Hello,"
    lines = []
    for line in (body or "").replace("\\n", "\n").split("\n"):
        if PLACEHOLDER.search(line):
            if re.match(r"\s*(?:dear|hi|hello|hey)\b", line, re.I):
                line = greet
            else:
                line = PLACEHOLDER.sub("", line).rstrip(" ,")
                if not line.strip():
                    continue
        lines.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _compose_url(provider: str, account: int, to: str, subject: str, body: str) -> str:
    q = lambda s: quote(s or "", safe="")  # noqa: E731
    if provider == "outlook":
        return f"https://outlook.live.com/mail/0/deeplink/compose?to={q(to)}&subject={q(subject)}&body={q(body)}"
    if provider in ("outlook work", "office365", "office"):
        return f"https://outlook.office.com/mail/deeplink/compose?to={q(to)}&subject={q(subject)}&body={q(body)}"
    if provider == "default":
        return f"mailto:{q(to).replace('%40', '@').replace('%2C', ',')}?subject={q(subject)}&body={q(body)}"
    return (f"https://mail.google.com/mail/u/{account}/?view=cm&fs=1&tf=1"
            f"&to={q(to)}&su={q(subject)}&body={q(body)}")


@tool("compose_email", "Open a new email draft for the user to review. 'to' can be contact names, email "
      "addresses, or several joined with 'and'. Write the subject and body yourself if the user asks you to.",
      {"to": "recipients", "subject": "optional", "body": "optional message text"})
def compose_email(ctx, to: str = "", subject: str = "", body: str = ""):
    cfg = ctx.cfg["email"]
    people = resolve_recipients(ctx, to) if to else []
    addresses = ",".join(a for _, a in people)
    body = clean_body(body, [n for n, _ in people])
    open_url(ctx, _compose_url(cfg["provider"].lower(), int(cfg["gmail_account"]), addresses, subject, body))
    ctx.state["draft"] = {"to": [n for n, _ in people], "subject": subject, "at": time.time()}
    names = " and ".join(n.title() if "@" not in n else n for n, _ in people)
    msg = f"Here's a draft to {names}." if names else "Here's a new email."
    return msg + (" Check it, then say send it." if body else " Tell me what to type, or type it yourself.")


# How each part of a draft is labelled in Gmail and Outlook on the web.
DRAFT_FIELDS = {"subject": ["subject", "add a subject", "subject line"],
                "body": ["message body", "message", "body"]}


def _draft_part(part: str) -> str:
    p = (part or "").lower()
    return "subject" if "subj" in p else "body"


@tool("edit_draft", "Write into the email draft that is open: its subject (replaced) or its message body "
      "(text is added at the top, above any signature). Write the text yourself if the user asks you to.",
      {"part": "subject or body", "text": "what to write"})
def edit_draft(ctx, part: str, text: str):
    from .. import browser

    which = _draft_part(part)
    draft = ctx.state.get("draft") or {}
    text = clean_body(text, draft.get("to")) if which == "body" else (text or "").strip()
    if not text:
        raise ToolError(f"What should the {which} say?")
    pw = browser.active(ctx.cfg)
    if pw is not None:
        for label in DRAFT_FIELDS[which]:
            try:
                pw.fill(label, text, replace=which == "subject")
                break
            except browser.BrowserError:
                continue
        else:
            raise ToolError("I can't find an email draft in front. Say compose a mail first.")
    else:
        from .pages import uia_fill_any

        if not uia_fill_any(DRAFT_FIELDS[which], text, replace=which == "subject"):
            raise ToolError("I can't find an email draft in front. Say compose a mail first.")
    d = ctx.state.setdefault("draft", {})
    d[which] = text
    return None


def _send_q(ctx) -> str:
    d = ctx.state.get("draft") or {}
    who = " and ".join(n.title() if "@" not in n else n for n in d.get("to", []))
    return f"Send the email{' to ' + who if who else ''}?"


@tool("send_email", "Send the email draft that is open in front of the user.", risky=True, confirm=_send_q)
def send_email(ctx):
    import pyautogui

    from .screen import active_window_title

    title = active_window_title().lower()
    if not any(w in title for w in ("gmail", "outlook", "mail", "compose", "message")):
        raise ToolError("I can't see an email window in front. Click on the draft first, then say send it.")
    pyautogui.hotkey("ctrl", "enter")
    ctx.state.pop("draft", None)
    return "Sent."


@tool("open_email", "Open the user's email inbox.")
def open_email(ctx):
    p = ctx.cfg["email"]["provider"].lower()
    if p == "default":
        from .apps import open_app

        try:
            return open_app(ctx, "outlook")
        except ToolError:
            return open_app(ctx, "mail")
    url = {"outlook": "https://outlook.live.com/mail/", "outlook work": "https://outlook.office.com/mail/",
           "office365": "https://outlook.office.com/mail/", "office": "https://outlook.office.com/mail/"}.get(
        p, f"https://mail.google.com/mail/u/{int(ctx.cfg['email']['gmail_account'])}/#inbox")
    open_url(ctx, url)
    return None


@tool("switch_email_account", "Switch to another signed-in Gmail account and open its inbox.",
      {"number": "optional: 1 = first account, 2 = second"})
def switch_email_account(ctx, number: int | None = None):
    cfg = ctx.cfg["email"]
    if cfg["provider"].lower() != "gmail":
        raise ToolError("I can only switch between Gmail accounts.")
    if number is None:
        account = 0 if int(cfg["gmail_account"]) else 1
    else:
        account = max(0, int(number) - 1)
    cfg["gmail_account"] = account  # until HADES restarts; config.toml sets the default
    open_email(ctx)
    return f"Opening Gmail account {account + 1}."


@tool("save_contact", "Save someone's email address so the user can email them by name.",
      {"name": "person's name", "email": "their email address"})
def save_contact(ctx, name: str, email: str):
    addr = spoken_email(email)
    if not addr:
        raise ToolError(f"{email} doesn't sound like an email address. Try saying it like rahul at gmail dot com.")
    n = ctx.memory.add_contact(name, addr)
    return f"Saved {n.title()} as {addr}."


@tool("list_contacts", "Say which contacts are saved.")
def list_contacts(ctx):
    people = ctx.memory.contacts()
    if not people:
        return "You haven't saved any contacts yet."
    return "Your contacts are " + ", ".join(n.title() for n in people) + "."


@tool("remove_contact", "Delete a saved contact.", {"name": "person's name"})
def remove_contact(ctx, name: str):
    if not ctx.memory.remove_contact(name):
        raise ToolError(f"I don't have a contact called {name}.")
    return f"Removed {name}."
