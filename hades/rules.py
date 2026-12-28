"""Instant rule-based understanding of common commands.

Used before the LLM (so "open VS Code" takes milliseconds, not seconds) and
instead of it when no LLM is running."""
from __future__ import annotations

import re

from .plan import Action, Plan, refine
from .tools.desktop import spelled, spoken_text
from .tools.web import is_site

FILLER_START = re.compile(
    r"^(?:(?:please|so|um|uh|okay|ok|now|hey|can you|could you|would you|will you|"
    r"i want you to|i'd like you to|i need you to|go ahead and|just)[\s,]+)+", re.I)
FILLER_END = re.compile(r"(?:[\s,]+(?:please|for me|right now|now|thanks|thank you))+$", re.I)
SPLIT = re.compile(r"\s*,?\s+(?:and then|and also|after that|then|and)\s+", re.I)

EXT = {"python": ".py", "py": ".py", "text": ".txt", "txt": ".txt", "html": ".html", "web": ".html",
       "javascript": ".js", "js": ".js", "typescript": ".ts", "css": ".css", "markdown": ".md",
       "json": ".json", "java": ".java", "c": ".c", "c++": ".cpp", "cpp": ".cpp", "csv": ".csv",
       "batch": ".bat", "powershell": ".ps1", "yaml": ".yaml", "sql": ".sql", "notebook": ".ipynb"}
KNOWN_FOLDERS = {"desktop", "documents", "my documents", "downloads", "pictures", "photos", "music",
                 "videos", "home"}
NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
                "eight": 8, "nine": 9, "ten": 10, "a bit": 3, "a lot": 15, "more": 5}

RULES: list[tuple[re.Pattern, callable]] = []


def rule(pattern: str):
    rx = re.compile(pattern, re.I)

    def deco(fn):
        RULES.append((rx, fn))
        return fn
    return deco


def act(tool: str, **args) -> Action:
    return Action(tool, {k: v for k, v in args.items() if v not in (None, "")})


def clean(text: str) -> str:
    t = re.sub(r"\s+", " ", text or "").strip(" .!?,")
    prev = None
    while prev != t:
        prev = t
        t = FILLER_END.sub("", FILLER_START.sub("", t)).strip(" .!?,")
    return t


def strip_article(s: str) -> str:
    return re.sub(r"^(?:the|my|a|an)\s+", "", s.strip(), flags=re.I)


# --- assistant control ------------------------------------------------------
@rule(r"(?:shut ?down|turn off|switch off|close|quit|exit|stop|kill) (?:yourself|hades)|hades (?:shut ?down|exit|quit)|exit|quit")
def _exit(m):
    return Plan(say="Shutting down. Goodbye.", meta="exit")


@rule(r"(?:good ?bye|bye|stop listening|go to sleep|that'?s all|that will be all|thanks|thank you)(?: hades)?")
def _sleep(m):
    return Plan(say="Okay. Call me if you need me.", meta="sleep")


@rule(r"(?:never ?mind|cancel|stop|nothing|forget it|no thanks|ignore that)")
def _cancel(m):
    return Plan(say="Okay.", meta="cancel")


@rule(r"(?:hello|hi|hey)(?: there)?|are you (?:there|awake|listening)|you there")
def _hello(m):
    return Plan(say="I'm here. What do you need?")


# --- screen, screenshots, status ---------------------------------------------
@rule(r"(?:take|capture|grab|get|save) (?:a |an )?(?:screen ?shot|screen capture|snapshot of (?:the|my) screen)|screen ?shot")
def _screenshot(m):
    return Plan(actions=[act("screenshot")])


@rule(r".*\b(?:explain|describe|read|analy[sz]e|summari[sz]e|look at|tell me about)\b.*\bscreen\b.*"
      r"|what(?:'s| is| am i seeing| am i looking at)(?: on| displayed on| shown on)? (?:my |the |this )?screen.*"
      r"|what am i looking at")
def _describe(m):
    return Plan(say="Let me take a look.", actions=[act("describe_screen", question=m.string)])


@rule(r"what(?:'s| is) the time|what time is it|(?:tell me )?the time|time")
def _time(m):
    return Plan(actions=[act("system_status", what="time")])


@rule(r"what(?:'s| is) (?:the |today'?s )?date(?: today)?|what day is (?:it|today)|today'?s date|date")
def _date(m):
    return Plan(actions=[act("system_status", what="date")])


@rule(r"(?:what(?:'s| is) (?:my |the )?)?battery(?: level| status| percentage| life)?|how much battery(?: is left| do i have)?(?: left)?")
def _battery(m):
    return Plan(actions=[act("system_status", what="battery")])


@rule(r"(?:(?:turn|increase|raise) (?:up )?(?:the )?volume(?: up)?|volume up|louder)(?: by (?P<n>\w+))?")
def _vol_up(m):
    return Plan(actions=[act("volume", action="up", steps=NUMBER_WORDS.get(m["n"] or "", 5))])


@rule(r"(?:(?:turn|decrease|lower|reduce) (?:down )?(?:the )?volume(?: down)?|volume down|quieter|softer)(?: by (?P<n>\w+))?")
def _vol_down(m):
    return Plan(actions=[act("volume", action="down", steps=NUMBER_WORDS.get(m["n"] or "", 5))])


@rule(r"(?:un)?mute(?: the)?(?: volume| sound| audio| computer)?")
def _mute(m):
    return Plan(actions=[act("volume", action="mute")])


@rule(r"lock (?:the |my )?(?:computer|pc|screen|laptop|system)")
def _lock(m):
    return Plan(say="Locking.", actions=[act("lock_screen")])


@rule(r"(?P<a>shut ?down|turn off|power off|restart|reboot) (?:the |my )?(?:computer|pc|laptop|system)")
def _power(m):
    a = m["a"].lower()
    return Plan(actions=[act("power", action="restart" if a in ("restart", "reboot") else "shutdown")])


@rule(r"(?:put )?(?:the |my )?(?:computer|pc|laptop) to sleep|sleep (?:the |my )?(?:computer|pc|laptop)")
def _sleep(m):
    return Plan(actions=[act("power", action="sleep")])


# --- contacts and email ---------------------------------------------------------
@rule(r"(?:save|add|store|remember|set)(?: the)? (?P<name>.+?)(?:'s)? (?:e-?mail|mail)(?: id| address)? (?:as|is|to|=) (?P<email>.+)"
      r"|(?:save|add|create)(?: a)?(?: new)? contact (?P<name2>.+?)(?: with (?:e-?mail|address)| e-?mail| as|,) (?P<email2>.+)")
def _save_contact(m):
    return Plan(actions=[act("save_contact", name=m["name"] or m["name2"], email=m["email"] or m["email2"])])


@rule(r"(?:list|show|read)(?: me)?(?: my| the| all)? contacts|who are my contacts|what contacts do (?:you|i) have")
def _contacts(m):
    return Plan(actions=[act("list_contacts")])


@rule(r"(?:open|check|show|go to|read)(?: me)?(?: my)? (?:e-?mails?|mails?|inbox|mailbox)")
def _open_email(m):
    return Plan(say="Opening your inbox.", actions=[act("open_email")])


@rule(r"(?:switch|change)(?: to)?(?: my| the)?(?: (?P<n>first|second|third|other|next))?(?: (?:e-?mail|gmail|google|mail))?"
      r" accounts?(?: (?:in|on|for) (?:my )?(?:e-?mail|gmail|mail))?")
def _switch_account(m):
    n = {"first": 1, "second": 2, "third": 3}.get((m["n"] or "").lower())
    return Plan(actions=[act("switch_email_account", number=n)])


@rule(r"send (?:it|that|this|the (?:e-?mail|mail|message|draft))(?: now)?")
def _send_email(m):
    return Plan(actions=[act("send_email")])


EMAIL_TAIL = (r"(?: (?:about|regarding|with (?:the )?subject|subject) (?P<subj>.+?))?"
              r"(?:,? (?:saying|that says|and say|telling (?:him|her|them)|with (?:the )?message|message) (?P<body>.+))?")


@rule(r"e-?mail (?P<to>(?!me\b)[\w.@' ]+?)" + EMAIL_TAIL)
@rule(r"(?:compose|write|send|draft|create|start|prepare)(?: me)?(?: an?| the| new)* (?:e-?mail|mail|message)"
      r"(?: (?:to|for) (?P<to>.+?))?" + EMAIL_TAIL)
def _compose(m):
    from .tools.email_tools import spoken_email

    text = m.string.lower()
    if re.search(r"\b(whatsapp|sms|text message|teams|slack|telegram|instagram)\b", text):
        return None  # not email
    to = (m["to"] or "").strip()
    subj, body = m["subj"] or "", m["body"] or ""
    # Longer requests ("...to Rahul asking for leave tomorrow") need the LLM to write the email.
    if to and len(to.split()) > 3 and not spoken_email(to):
        return None
    if subj and len(subj.split()) > 6 and not body:
        return None
    if body:
        body = body[0].upper() + body[1:]
    return Plan(actions=[act("compose_email", to=to, subject=subj[:1].upper() + subj[1:], body=body)])


# --- memory -----------------------------------------------------------------
@rule(r"remember (?:that )?(?P<key>.+?) (?:is|are|=) (?P<val>.+)")
def _remember(m):
    return Plan(actions=[act("remember", key=m["key"], value=m["val"])])


@rule(r"forget (?:about )?(?:my )?(?P<key>.+)")
def _forget(m):
    return Plan(actions=[act("forget", key=m["key"])])


@rule(r"what do you (?:know|remember) about me|what do you remember")
def _recall_all(m):
    return Plan(actions=[act("recall")])


@rule(r"what(?:'s| is| are) my (?P<key>.+)|do you (?:know|remember) my (?P<key2>.+)")
def _recall(m):
    return Plan(actions=[act("recall", key=m["key"] or m["key2"])])


# --- web ----------------------------------------------------------------------
@rule(r"(?:how(?:'s| is)|what(?:'s| is)|tell me|check|show me|get)(?: me)? (?:the )?(?:weather|temperature|forecast)"
      r"(?: (?:like|forecast|today|now|tomorrow))?(?: (?:in|at|for|of) (?P<place>[\w ,.'-]+?))?"
      r"(?P<when> today| tomorrow| this week| now| right now)?"
      r"|(?:is it|will it) (?:going to )?(?:rain|be (?:hot|cold|sunny))(?: (?:in|at) (?P<place2>[\w ,.'-]+?))?"
      r"(?P<when2> today| tomorrow)?"
      r"|weather(?: (?:in|at|for))? (?P<place3>[\w ,.'-]+)")
def _weather(m):
    place = (m["place"] or m["place2"] or m["place3"] or "").strip()
    when = (m["when"] or m["when2"] or "").strip()
    q = " ".join(x for x in ("weather", f"in {place}" if place else "", when) if x)
    return Plan(actions=[act("google_search", query=q)])


@rule(r"search (?:on )?youtube for (?P<q>.+)|search (?:for )?(?P<q2>.+?) (?:on|in) youtube|youtube search (?:for )?(?P<q3>.+)")
def _yt_search(m):
    q = m["q"] or m["q2"] or m["q3"]
    return Plan(say=f"Searching YouTube for {q}.", actions=[act("youtube_search", query=q)])


@rule(r"play (?P<q>.+?)(?: (?:on|in|from|using) youtube)?")
def _play(m):
    return Plan(actions=[act("youtube_play", query=m["q"])])


HERE = r"(?:in|on) (?:the |my )?(?:current|same|this) (?:tab|page|window)"


@rule(r"(?:type|write)(?: in)? and (?:search|enter)(?: for)? (?P<q>.+?)(?P<tab> " + HERE + r")?"
      r"|search(?: for)? (?P<q2>.+?) " + HERE + r"|search " + HERE + r" for (?P<q3>.+)")
def _type_and_search(m):
    steps = [act("type_text", text=m["q"] or m["q2"] or m["q3"]), act("press_keys", keys="enter")]
    if m["tab"] or not m["q"]:
        steps.insert(0, act("press_keys", keys="ctrl+l"))  # the browser's address bar
    return Plan(actions=steps)


@rule(r"(?:search|look up|look) (?:for )?(?P<q>.+) (?P<prep>on|in) (?P<site>[\w. ]+?)(?: website| site)?"
      r"|search (?:on )?(?P<site2>[\w.]+) for (?P<q2>.+)"
      r"|open (?P<site3>[\w.]+) and (?:search|look) for (?P<q3>.+)")
def _site_search(m):
    from .tools.web import SITE_SEARCH, _key

    site, q = m["site"] or m["site2"] or m["site3"], m["q"] or m["q2"] or m["q3"]
    key = _key(site)
    if (m["prep"] or "").lower() == "in" and key not in SITE_SEARCH:
        return None  # "search for hotels in Goa"
    if key in ("google", "the web", "the internet", "web", "internet"):
        return Plan(say=f"Searching for {q}.", actions=[act("google_search", query=q)])
    if key not in SITE_SEARCH and not is_site(site):
        return None  # "search for my resume on my computer" etc.
    return Plan(say=f"Searching {strip_article(site)} for {q}.", actions=[act("search_site", site=site, query=q)])


@rule(r"(?:search|google|look up)(?: on)?(?: google| the web| the internet)?(?: for)? (?P<q>.+?)(?: on (?:google|the web|the internet))?")
def _google(m):
    if re.match(r"search (?:my \w+ )?for (?:my|the) ", m.string, re.I):
        return None  # "search for my resume" means the computer: handled by _find
    return Plan(say=f"Searching for {m['q']}.", actions=[act("google_search", query=m["q"])])


# --- corrections ------------------------------------------------------------------
@rule("|".join([
    r"(?:(?:no|nope|wrong)[,.!]? )?(?:it'?s|it is|that'?s|that is) not (?P<wrong>.+?)[,.;!]? "
    r"(?:it'?s|it is|it should be|but|i said) (?P<right>.+)",
    r"(?:no|nope|wrong|not that)[,.!]? (?:i said|i meant|i mean|it'?s|it is|it should be|make it|change it to|"
    r"say|type) (?P<right2>.+)",
    r"(?:i said|i meant|correction|i was saying|actually,? i said|what i said was) (?P<right3>.+)",
]))
def _correct(m):
    right = (m["right"] or m["right2"] or m["right3"]).strip(" .,'\"")
    return Plan(meta="correct", detail={"wrong": (m["wrong"] or "").strip(" .,'\""), "right": right})


# --- email drafts -------------------------------------------------------------------
def _sentence(text: str, end: bool) -> str:
    t = text.strip(" ,'\"")
    t = t[:1].upper() + t[1:]
    return t + "." if end and t and t[-1] not in ".!?" else t


@rule(r"(?:(?:type|write|put|add|set|change|make|enter)(?: in)? )?(?:the |a )?subject(?: line)?"
      r"(?: (?:to|as|is|should be|will be|=)|:)?,? (?P<t>.+)")
def _draft_subject(m):
    return Plan(actions=[act("edit_draft", part="subject", text=_sentence(m["t"], end=False))])


@rule("|".join([
    r"(?:type|write|put|add|enter)(?: in| into)? (?:the |a )?(?:message|body|mail body|e-?mail body|message body)"
    r"(?: (?:as|is|saying|says|that says|=)|:)?,? (?!to\b|for\b)(?P<t>.+)",
    r"(?:the )?(?:message|body)(?: (?:is|should be|saying|says)|:),? (?P<t2>.+)",
]))
def _draft_body(m):
    text = m["t"] or m["t2"]
    if re.match(r"(?:to|for) \w+$", text, re.I):  # "write a mail to rahul" is composing, not the body
        return None
    return Plan(actions=[act("edit_draft", part="body", text=_sentence(text, end=True))])


# --- pages and forms ----------------------------------------------------------------
PAGE = (r"(?:this|the|that|current|my)(?: web)? (?:page|web ?page|article|website|site|tab|e-?mail|mail|message|"
        r"document|doc|pdf|post|story|blog|text)")


@rule("|".join([
    r"(?:summari[sz]e|explain|read(?: out| aloud)?|translate|skim|check)(?: me)? " + PAGE + r"(?:\s.*)?",
    r"(?:give me |tell me |what(?:'s| is) )?(?:a |the )?(?:summary|gist|tl;? ?dr|main points?|key points?|"
    r"highlights) (?:of|from|in) " + PAGE + r"(?:\s.*)?",
    r"what(?:'s| is| does) " + PAGE + r" (?:about|say|saying|mean|talking about)(?:\s.*)?",
    r"what(?:'s| is) (?:on|in|written (?:on|in)) " + PAGE,
    r"read (?:it|this|that)(?: out| aloud| out loud)?(?: to me| for me)?",
]))
def _read_page(m):
    return Plan(actions=[act("read_page", question=m.string)])


FIELD_END = r"(?:field|box|bar|input|text ?box|area)"


@rule("|".join([
    r"(?:fill|enter|put|type|write|input)(?: in)? (?P<text>.+?) (?:in|into|inside|on) (?:the |this )?"
    r"(?P<field>.+?) " + FIELD_END,
    r"fill(?: in| out)? (?:the |this )?(?P<field2>.+?)(?: " + FIELD_END + r")? with (?P<text2>.+)",
]))
def _fill(m):
    text = (m["text"] or m["text2"]).strip(" '\"")
    field = (m["field"] or m["field2"]).strip()
    return Plan(actions=[act("fill_field", field=field, text=spoken_text(text))])


# --- keyboard and mouse -----------------------------------------------------------
@rule(r"(?:type|write|convert|dictate)(?: down)? (?:what(?:ever)?|everything)(?: that)? (?:i'?m|i am|am i|i) (?:say|saying|speak|speaking)"
      r"|(?:start|begin|take) (?:dictation|dictating|typing)|dictation(?: mode)?|convert my speech (?:to|into) text")
def _dictate(m):
    return Plan(say="Go ahead. Say stop typing when you're done.", meta="dictate")


@rule(r"(?:type|dictate)(?: out)?(?: in)?(?: the (?:text|words))?:? (?P<t>.+)")
def _type(m):
    return Plan(actions=[act("type_text", text=spoken_text(m["t"]))])


@rule(r"spell(?: out)? (?P<t>.+)")
def _spell(m):
    letters = re.split(r"[\s,-]+", m["t"])
    word = spelled(m["t"]) or ("".join(letters) if all(len(c) == 1 for c in letters) else None)
    return Plan(actions=[act("type_text", text=word)]) if word else None


@rule(r"(?:erase|clear) (?:everything|it all|all(?: of it)?|(?:all )?the text|the (?:whole |entire )?(?:field|box|search bar))"
      r"(?: " + HERE + r")?|(?:erase|clear)(?: " + HERE + r"| (?:the |this )?current tab)")
def _erase_all(m):
    return Plan(actions=[act("erase_text", what="all")])


@rule(r"(?:erase|scratch|clear|backspace)(?: (?:that|it|this))?"
      r"|(?:erase|delete|remove|clear) (?:the |that )?(?:last )?(?:text |thing |what )?(?:that )?(?:you|i) (?:just )?typed"
      r"|(?:erase|delete|remove|clear) (?:that|the last) text")
def _erase_last(m):
    return Plan(actions=[act("erase_text", what="last")])


SHORTCUTS = {"select all": "ctrl+a", "copy": "ctrl+c", "copy that": "ctrl+c", "copy it": "ctrl+c",
             "paste": "ctrl+v", "paste it": "ctrl+v", "cut": "ctrl+x", "undo": "ctrl+z", "undo that": "ctrl+z",
             "redo": "ctrl+y", "save": "ctrl+s", "save it": "ctrl+s", "save the file": "ctrl+s",
             "new tab": "ctrl+t", "open a new tab": "ctrl+t", "close the tab": "ctrl+w", "close this tab": "ctrl+w",
             "refresh": "f5", "reload": "f5", "go back": "alt+left", "go forward": "alt+right",
             "show desktop": "win+d", "minimize everything": "win+d", "switch window": "alt+tab",
             "find on page": "ctrl+f", "zoom in": "ctrl+plus", "zoom out": "ctrl+minus"}


@rule("|".join(re.escape(k) for k in sorted(SHORTCUTS, key=len, reverse=True)))
def _shortcut(m):
    return Plan(actions=[act("press_keys", keys=SHORTCUTS[m.string.lower()])])


@rule(r"(?:press|hit|push)(?: the)? (?P<k>.+?)(?: keys?)?")
def _press(m):
    if re.search(r"\b(?:button|link|icon)$", m.string, re.I):
        return None  # "press the send button" is a click
    return Plan(actions=[act("press_keys", keys=m["k"])])


@rule(r"scroll (?P<d>up|down)(?: (?:by )?(?P<n>[\w ]+))?")
def _scroll(m):
    n = m["n"]
    amount = int(n) if n and n.isdigit() else NUMBER_WORDS.get(n or "", 5)
    return Plan(actions=[act("scroll", direction=m["d"], amount=amount)])


@rule(r"(?P<kind>double |right |left )?click(?: here| the mouse)?")
def _click(m):
    kind = (m["kind"] or "").strip().lower()
    return Plan(actions=[act("mouse_click", button="right" if kind == "right" else "left",
                             clicks=2 if kind == "double" else 1)])


@rule(r"(?:click|tap|select|hit|press|choose)(?: on)?(?: the)? (?P<n>.+?)(?: button| link| tab| menu| option| icon| field| box)?")
def _click_on(m):
    return Plan(actions=[act("click_on", name=m["n"])])


# --- files --------------------------------------------------------------------
LOC = r"(?: (?:on|in|at|inside|into) (?:the |my )?(?P<loc>[\w :\\/.()-]+?))?(?: folder)?"


@rule(r"(?:create|make|new|add)(?: me)? (?:a |an )?(?:new )?(?:(?P<kind>[\w+]+) )?file"
      r"(?: (?:called|named) (?P<name>.+?))?" + LOC)
def _create_file(m):
    kind = (m["kind"] or "").lower()
    name = (m["name"] or "").strip()
    ext = EXT.get(kind, "")
    if kind and not ext and not name:   # "create a notes file"
        name = kind
    if not name:
        name = {".py": "script", ".html": "index", ".md": "notes"}.get(ext, "new_file")
    if "." not in name:
        name = name.replace(" ", "_") + (ext or ".txt")
    loc = m["loc"] or "desktop"
    return Plan(actions=[act("create_file", name=name, location=loc)])


@rule(r"(?:create|make|add)(?: me)? (?:a |an )?(?:new )?(?:folder|directory)"
      r"(?: (?:called|named) (?P<name>.+?))?" + LOC)
def _create_folder(m):
    return Plan(actions=[act("create_folder", name=m["name"] or "New folder", location=m["loc"] or "desktop")])


@rule(r"(?:find|locate|search (?:my (?:computer|pc|laptop|files|drives?) )?for|where(?:'s| is| are| did i (?:put|save)))"
      r"(?: (?:my|the|a))? (?P<n>.+?)(?: (?P<kind>folder|directory|file|document)s?)?"
      r"(?: (?:on|in) (?:my |the )?(?:computer|pc|laptop|files|drives?))?")
def _find(m):
    text = m.string.lower()
    # "search for X" without "my/the" is a web search
    if text.startswith("search") and not re.match(r"search (?:my \w+ )?for (?:my|the) ", text):
        return None
    kind = {"directory": "folder", "document": "file"}.get((m["kind"] or "").lower(), (m["kind"] or "any").lower())
    return Plan(say="Searching.", actions=[act("find_files", name=m["n"], kind=kind)])


@rule(r"open (?:the )?(?P<o>first|second|third|fourth|fifth|last|1st|2nd|3rd|4th|5th|number \d+|\d+)"
      r"(?: one| result| file| folder| match)?")
def _open_nth(m):
    return Plan(actions=[act("open_path", path=m["o"].replace("number ", ""))])


@rule(r"open (?:it|that|that one|this|that file|that folder)")
def _open_it(m):
    return Plan(actions=[act("open_path", path="it")])


@rule(r"(?:organi[sz]e|clean up|tidy(?: up)?|sort(?: out)?) (?:my |the )?(?P<loc>.+?)(?: folder)?")
def _organize(m):
    return Plan(actions=[act("organize_folder", location=m["loc"])])


@rule(r"what(?:'s| is) (?:in|on) (?:my |the )?(?P<loc>.+?)(?: folder)?")
def _list(m):
    return Plan(actions=[act("list_folder", path=m["loc"])])


# --- apps and sites --------------------------------------------------------------
@rule(r"(?:close|quit|exit|kill)(?: down)? (?P<n>.+)")
def _close(m):
    return Plan(actions=[act("close_app", name=m["n"])])


@rule(r"(?:switch|go|change|move) (?:over )?to (?P<n>.+)|(?:focus on|bring up|show me) (?P<n2>.+)|visit (?P<n3>.+)|navigate to (?P<n4>.+)|browse to (?P<n5>.+)")
def _switch(m):
    n = m["n"] or m["n2"] or m["n3"] or m["n4"] or m["n5"]
    if is_site(n) or m["n3"] or m["n4"] or m["n5"]:
        return Plan(say=f"Opening {strip_article(n)}.", actions=[act("open_website", site=n)])
    return Plan(actions=[act("focus_app", name=n)])


@rule(r"(?:open|launch|start|run|load|fire up|bring up)(?: up)? (?P<n>.+)")
def _open(m):
    if re.search(r"\b(?:and|then) (?:write|type|make|create|click|press|search|look|find|play|tell|show|send|add|open|go)\b",
                 m["n"], re.I):
        return None  # several steps, not one app with a long name: the LLM plans these
    if re.search(r"\s(?:website|site|web ?page)$", m["n"], re.I):
        site = re.sub(r"\s+(?:website|site|web ?page)$", "", strip_article(m["n"]), flags=re.I)
        return Plan(say=f"Opening {site}.", actions=[act("open_website", site=site)])
    n = re.sub(r"\s+(?:app|application|program|website|site|for me)$", "", m["n"].strip(), flags=re.I)
    bare = strip_article(n)
    low = bare.lower()
    if low in KNOWN_FOLDERS or low.removesuffix(" folder") in KNOWN_FOLDERS or re.fullmatch(r"[a-z](?::| drive)", low):
        return Plan(say=f"Opening {bare}.", actions=[act("open_path", path=low.removesuffix(" folder"))])
    if low.endswith((" folder", " directory")):
        name = re.sub(r"\s+(?:folder|directory)$", "", bare, flags=re.I)
        return Plan(say=f"Looking for {name}.", actions=[act("find_files", name=name, kind="folder", open_first=True)])
    if is_site(n):
        return Plan(say=f"Opening {bare}.", actions=[act("open_website", site=n)])
    return Plan(say=f"Opening {bare}.", actions=[act("open_app", name=bare)])


def match_one(text: str) -> Plan | None:
    t = clean(text)
    for rx, fn in RULES:
        m = rx.fullmatch(t)
        if m:
            plan = fn(m)
            if plan is not None:
                plan.source = "rules"
                return plan
    return None


def parse(text: str) -> Plan | None:
    t = clean(text)
    if not t:
        return None
    parts = [p for p in SPLIT.split(t) if p.strip()]
    if len(parts) > 1:
        plans = [match_one(p) for p in parts]
        dictate = plans[-1] is not None and plans[-1].meta == "dictate"  # "open notepad and start typing"
        if all(p is not None and p.actions and not p.meta for p in (plans[:-1] if dictate else plans)):
            merged = Plan(say=" ".join(p.say for p in plans if p.say), meta="dictate" if dictate else "",
                          actions=[a for p in plans for a in p.actions], source="rules")
            return refine(merged)
    plan = match_one(t)
    return refine(plan) if plan else None
