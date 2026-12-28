"""The AI brain: a local LLM (through Ollama) that turns requests into tool plans."""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import threading
import time

from .plan import Action, Plan, refine
from .tools import REGISTRY, describe_tools

log = logging.getLogger(__name__)

SYSTEM = """You are {name}, a voice-controlled assistant running on the user's Windows 11 laptop. \
You turn what the user says into actions on their computer, like JARVIS: calm, brief, capable.

Reply with ONE JSON object and nothing else:
{{"say": "<what to say aloud>", "actions": [{{"tool": "<tool name>", "args": {{<arguments>}}}}]}}

Tools:
{tools}

Rules:
- Use only the tools above, with their argument names. List steps in the order they should happen.
- "say" is spoken aloud: one or two short sentences, no markdown, lists or URLs. For actions, a short \
acknowledgement like "Opening VS Code." is enough. Tools report their own results, so don't guess results.
- For questions or conversation that need no action, answer in "say" with "actions": [].
- The request comes from speech recognition and may be misheard. Never type it back with type_text.
- If the request is unclear, ask a short question in "say" with no actions.
- Don't add steps the user didn't ask for. Web tools open the browser themselves: don't open the browser first.
- Never invent file paths. To act on a file whose path you weren't given, use find_files first, \
then refer to results by number.
- Use what you know about the user below. If they mention something personal that isn't below \
(like "my favourite song"), ask them.
- Only use the remember tool when the user asks you to remember something.
- Only set "browser" when the user names a browser. Do every part of the request; count the steps.
- Email: in compose_email "to", use the person's name as the user said it (HADES looks up the address) \
or an address the user gave. Write the subject and a short polite body when the user says what the email is \
about; sign it without inventing a name. Only use send_email when the user says to send.
- To search the web use google_search, not open_website. To play music or videos use youtube_play.
- After compose_email, to write the subject or message of that open draft use edit_draft, not a new \
compose_email. When the user says what the message should say, write it as a short polite email body.
- Never write placeholders like [Recipient's Name] or [Your Name]: greet the recipient by the name the user \
said, or just "Hello,", and end with "Thank you." or "Regards," without a name.
- For questions about the web page, email or document in front ("summarize this", "what's the price \
here"), use read_page. To type into a named box on a page or form, use fill_field.

Examples:
User: open YouTube and play Believer
{{"say": "", "actions": [{{"tool": "youtube_play", "args": {{"query": "Believer"}}}}]}}
User: open chrome and look up cheap flights to Goa, then make a text file called trip on my desktop
{{"say": "On it.", "actions": [{{"tool": "google_search", "args": {{"query": "cheap flights to Goa", "browser": "chrome"}}}}, \
{{"tool": "create_file", "args": {{"name": "trip.txt", "location": "desktop"}}}}]}}
User: find my resume and open it
{{"say": "Looking for it.", "actions": [{{"tool": "find_files", "args": {{"name": "resume", "kind": "file", "open_first": true}}}}]}}
User: open notepad and write a shopping list with milk and eggs
{{"say": "Sure.", "actions": [{{"tool": "open_app", "args": {{"name": "notepad"}}}}, {{"tool": "wait", "args": {{"seconds": 2}}}}, \
{{"tool": "type_text", "args": {{"text": "Shopping list:\\n- milk\\n- eggs"}}}}]}}
User: write a mail to Rahul asking for leave tomorrow because I have a fever
{{"say": "Here's a draft.", "actions": [{{"tool": "compose_email", "args": {{"to": "Rahul", "subject": "Leave request for tomorrow", \
"body": "Hi Rahul,\\n\\nI have a fever and won't be able to come in tomorrow. Could I please take the day off?\\n\\nThank you."}}}}]}}
User: open amazon and click sign in
{{"say": "Opening Amazon.", "actions": [{{"tool": "open_website", "args": {{"site": "amazon"}}}}, {{"tool": "wait", "args": {{"seconds": 4}}}}, \
{{"tool": "click_on", "args": {{"name": "Sign in"}}}}]}}
User: open flipkart and look for running shoes
{{"say": "Searching Flipkart.", "actions": [{{"tool": "search_site", "args": {{"site": "flipkart", "query": "running shoes"}}}}]}}
User: put my name David in the first name field and click next
{{"say": "", "actions": [{{"tool": "fill_field", "args": {{"field": "first name", "text": "David"}}}}, \
{{"tool": "click_on", "args": {{"name": "Next"}}}}]}}
User: what is this article about?
{{"say": "Let me read it.", "actions": [{{"tool": "read_page", "args": {{"question": "What is this article about?"}}}}]}}
User: what's the capital of France?
{{"say": "Paris.", "actions": []}}

What you know about the user:
{facts}

Recent results:
{state}

Now: {now}"""


class BrainError(Exception):
    pass


CONSEQUENTIAL_KEYS = {"enter", "return", "delete", "backspace", "alt+f4", "ctrl+w", "ctrl+enter"}
KEY_INTENT = re.compile(r"\b(?:press|hit|push|key|enter|submit|send|search|delete|erase|remove|clear|close|quit|"
                        r"exit|go|confirm|line|run|type|write)\b", re.I)


def _norm(s) -> str:
    return " ".join(re.findall(r"\w+", str(s or "").lower()))


def misheard(text: str, actions: list[Action]) -> bool:
    """Small models given garbled speech tend to type it back verbatim or press Enter.
    Both would land in whatever window is open, so treat those plans as not understood."""
    for a in actions:
        echo = {"type_text": "text", "compose_email": "to"}.get(a.tool)
        if echo and _norm(a.args.get(echo)) == _norm(text):
            return True
        if a.tool == "press_keys":
            keys = str(a.args.get("keys", "")).lower().replace(" ", "")
            if keys in CONSEQUENTIAL_KEYS and not KEY_INTENT.search(text):
                return True
    return False


class Brain:
    def __init__(self, cfg: dict, memory, state: dict):
        self.cfg = cfg
        self.llm = cfg["llm"]
        self.memory = memory
        self.state = state
        self.history: list[dict] = []
        # One context size for every call: Ollama reloads the model whenever it changes.
        self.num_ctx = int(self.llm.get("num_ctx", 8192))
        self._checked_at = 0.0
        self._ok = False

    def _post(self, path: str, payload: dict, timeout: float) -> dict:
        import requests

        r = requests.post(self.llm["host"].rstrip("/") + path, json=payload, timeout=timeout)
        if r.status_code == 404 and "not found" in r.text.lower():
            raise BrainError(f"model not installed: run  ollama pull {payload.get('model')}")
        r.raise_for_status()
        return r.json()

    def available(self) -> bool:
        """Is Ollama running with the model installed? (re-checked every 30 s)"""
        if self.llm["provider"] != "ollama":
            return False
        if time.monotonic() - self._checked_at < 30:
            return self._ok
        self._checked_at = time.monotonic()
        try:
            import requests

            tags = requests.get(self.llm["host"].rstrip("/") + "/api/tags", timeout=3).json()
            names = {m["name"] for m in tags.get("models", [])}
            want = self.llm["model"]
            self._ok = want in names or f"{want}:latest" in names
            if not self._ok:
                log.warning("Ollama is running but model %s is missing: run  ollama pull %s", want, want)
        except Exception:
            self._ok = False
            log.info("Ollama not reachable at %s", self.llm["host"])
        return self._ok

    def warm_up(self) -> None:
        """Load the model in the background so the first question isn't slow. Ollama may
        still be starting at login, so keep trying for a couple of minutes."""
        def run() -> None:
            for _ in range(5):
                if self.available():
                    try:
                        self._post("/api/chat", {
                            "model": self.llm["model"], "stream": False, "keep_alive": "30m",
                            "messages": [{"role": "system", "content": self._system()}],
                            "options": {"num_predict": 1, "num_ctx": self.num_ctx},
                        }, timeout=300)
                        log.info("AI model loaded")
                    except Exception as e:
                        log.warning("couldn't preload the AI model: %s", e)
                    return
                time.sleep(31)  # available() re-checks every 30 s
        threading.Thread(target=run, name="hades-warm-up", daemon=True).start()

    def _system(self) -> str:
        facts = self.memory.facts()
        results = self.state.get("results") or []
        state = []
        if results:
            state.append("find_files results: " + "; ".join(f"{i}. {p}" for i, p in enumerate(results[:5], 1)))
        if self.state.get("last_path"):
            state.append(f"last file: {self.state['last_path']}")
        draft = self.state.get("draft")
        if draft and time.time() - draft.get("at", 0) < 15 * 60:
            who = ", ".join(draft.get("to") or []) or "no recipient yet"
            state.append(f"an email draft is open (to: {who}; subject: {draft.get('subject') or 'none'})")
        return SYSTEM.format(
            name=self.cfg["assistant"]["name"],
            tools=describe_tools(),
            facts="\n".join(f"- {k}: {v}" for k, v in facts.items()) or "(nothing yet)",
            state="\n".join(state) or "(none)",
            now=dt.datetime.now().strftime("%A %d %B %Y, %H:%M"),
        )

    def record(self, text: str, plan: Plan) -> None:
        """Keep recent turns, including rule-handled ones, so follow-ups make sense."""
        reply = {"say": plan.say, "actions": [{"tool": a.tool, "args": a.args} for a in plan.actions]}
        self.history += [{"role": "user", "content": text},
                         {"role": "assistant", "content": json.dumps(reply)}]
        self.history = self.history[-2 * int(self.llm["history_turns"]):]

    def plan(self, text: str) -> Plan:
        messages = [{"role": "system", "content": self._system()}, *self.history,
                    {"role": "user", "content": text}]
        try:
            data = self._post("/api/chat", {
                "model": self.llm["model"], "messages": messages, "format": "json", "stream": False,
                "keep_alive": "30m", "options": {"temperature": 0.2, "num_ctx": self.num_ctx},
            }, timeout=float(self.llm["timeout_s"]))
            raw = json.loads(data["message"]["content"])
        except BrainError:
            raise
        except Exception as e:
            raise BrainError(str(e)) from e

        actions = []
        for a in raw.get("actions") or []:
            if isinstance(a, dict) and a.get("tool") in REGISTRY:
                args = dict(a.get("args")) if isinstance(a.get("args"), dict) else {}
                b = str(args.get("browser", "")).lower()
                if b and b.split()[-1] not in text.lower():  # small models add a browser nobody asked for
                    args.pop("browser")
                actions.append(Action(a["tool"], args))
            else:
                log.warning("LLM proposed an unknown action: %r", a)
        if misheard(text, actions):
            log.info("ignored a plan that looks misheard: %s", actions)
            return Plan(say="I didn't quite catch that. Could you say it again?", source="llm")
        plan = refine(Plan(say=str(raw.get("say") or ""), actions=actions, source="llm"))
        log.info("llm plan: %s", plan)
        return plan

    def correct(self, request: str, correction: str) -> str:
        """Merge a spoken correction into the misheard request it fixes, as one corrected request."""
        data = self._post("/api/chat", {
            "model": self.llm["model"], "stream": False, "keep_alive": "30m",
            "options": {"temperature": 0, "num_predict": 120, "num_ctx": self.num_ctx},
            "messages": [
                {"role": "system", "content": (
                    "Speech recognition misheard part of a voice command. Rewrite the command with the user's "
                    "correction applied. Keep everything else the same. Reply with the corrected command only, "
                    "on one line, no quotes or explanation.\n"
                    "Example: command 'search for weather in chenai', correction 'Chennai' -> "
                    "search for weather in Chennai\n"
                    "Example: command 'compose a mail to visual at gmail.com', correction 'Arjun at gmail dot com' "
                    "-> compose a mail to Arjun at gmail dot com")},
                {"role": "user", "content": f"Command: {request}\nCorrection: {correction}"},
            ],
        }, timeout=float(self.llm["timeout_s"]))
        line = data["message"]["content"].strip().splitlines()[0] if data["message"]["content"].strip() else ""
        return line.strip(" \"'`")

    def ask(self, question: str, context: str) -> str:
        """Answer a question about some text (a web page, an email), as speech."""
        data = self._post("/api/chat", {
            "model": self.llm["model"], "stream": False, "keep_alive": "30m",
            "options": {"temperature": 0.3, "num_predict": 300, "num_ctx": self.num_ctx},
            "messages": [
                {"role": "system", "content": (
                    f"You are {self.cfg['assistant']['name']}, a voice assistant. Below is the text of the window "
                    "the user is looking at. Answer their request from it in two to five short spoken sentences: "
                    "no markdown, lists, URLs or emojis. Skip menus, ads and cookie notices. If the answer "
                    "isn't in the text, say so briefly.")},
                {"role": "user", "content": f"{context}\n\n---\nRequest: {question}"},
            ],
        }, timeout=float(self.llm["timeout_s"]))
        text = data["message"]["content"].strip()
        return re.sub(r"[*#`_]+", "", text)

    def vision(self, prompt: str, image_b64: str) -> str:
        data = self._post("/api/chat", {
            "model": self.llm["vision_model"], "stream": False, "keep_alive": "10m",
            "messages": [{"role": "user", "content": prompt, "images": [image_b64]}],
        }, timeout=float(self.llm["timeout_s"]) * 2)
        return data["message"]["content"].strip()
