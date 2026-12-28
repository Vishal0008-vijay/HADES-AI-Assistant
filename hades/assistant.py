"""The assistant: wake -> listen -> understand -> confirm -> act -> reply."""
from __future__ import annotations

import difflib
import logging
import re
import threading
import time

from . import rules
from .brain import Brain, BrainError
from .config import DATA_DIR
from .memory import Memory
from .plan import Action, Plan
from .tools import REGISTRY, ToolContext, ToolError, clean_args, load_all
from .tools.desktop import spoken_text
from .tts import Speaker
from .wake import WakeMatcher

log = logging.getLogger(__name__)

YES = re.compile(r"\b(yes|yeah|yep|yup|sure|do it|go ahead|okay|ok|confirm|please do|affirmative|correct)\b", re.I)
NO = re.compile(r"\b(no|nope|don't|do not|cancel|stop|wait|negative)\b", re.I)
STOP_TYPING = re.compile(r"(?:stop|end|finish|done|finished)(?: the)? (?:dictation|dictating|typing)", re.I)
NEW_LINE = re.compile(r"(?:new|next) (?:line|paragraph)", re.I)
DICTATION_IDLE_S = 30.0  # dictation ends after this much silence
CORRECT_WITHIN_S = 180.0  # "no, I said ..." fixes a command given this recently
DRAFT_FRESH_S = 15 * 60   # an email draft counts as open this long after HADES made it
THINKING_CUE_S = 1.5      # say "one moment" if the AI brain takes longer than this
MIC_WATCH_S = 5.0         # how often to check that the microphone isn't muted


def substitute(text: str, wrong: str, right: str) -> str | None:
    """Replace the misheard words in text with the right ones ("it's not X, it's Y").
    Finds X even if punctuation or a word differs. None if X isn't in text."""
    if not wrong.strip() or not right.strip():
        return None
    words = text.split()
    plain = [re.sub(r"[^\w@.']", "", w).lower().strip(".") for w in words]
    target = " ".join(re.sub(r"[^\w@.']", " ", wrong).lower().split())
    n = len(target.split())
    best, where = 0.0, None
    for size in {max(1, n - 1), n, n + 1}:
        for start in range(0, len(words) - size + 1):
            chunk = " ".join(plain[start:start + size])
            score = difflib.SequenceMatcher(None, chunk, target).ratio()
            if score > best:
                best, where = score, (start, size)
    if where is None or best < 0.65:
        return None
    start, size = where
    tail = words[start + size - 1][len(words[start + size - 1].rstrip(".,!?")):]  # keep "." after the words
    return " ".join(words[:start] + [right.strip() + tail] + words[start + size:])


def main_arg(action: Action) -> str | None:
    """The argument a correction most likely fixes: the longest text argument."""
    texts = {k: v for k, v in action.args.items() if isinstance(v, str) and k != "browser"}
    return max(texts, key=lambda k: len(texts[k])) if texts else None


class Hades:
    def __init__(self, cfg: dict, text_mode: bool = False, mute: bool = False, use_llm: bool = True):
        load_all()
        self.cfg = cfg
        self.name = cfg["assistant"]["name"]
        self.text_mode = text_mode
        self.running = True
        t = cfg["tts"]
        self.speaker = Speaker(t["voice"], t["rate"], t["volume"], mute=mute,
                               engine=t.get("engine", "auto"), piper_voice=t.get("piper_voice", ""))
        self.memory = Memory(DATA_DIR / "hades.db", log_history=cfg["memory"]["log_history"])
        self.ctx = ToolContext(cfg=cfg, memory=self.memory)
        self.brain = Brain(cfg, self.memory, self.ctx.state) \
            if use_llm and cfg["llm"]["provider"] != "none" else None
        self.ctx.brain = self.brain
        self.mic = self.stt = self.wake_stt = self.wake = None
        self.paused = False
        self.conversation_over = False
        self.dictating = False
        self._name_matcher = WakeMatcher(cfg["wake"]["aliases"])
        self._greeted = self._prepared = False
        self._busy = threading.RLock()       # one command at a time, spoken or typed
        self._local = threading.local()      # .typed is True while handling a typed command
        self.ptt = threading.Event()         # push-to-talk was pressed
        self.mic_error = ""                  # why the microphone can't be used, if it can't
        self.listening = False               # the voice loop has the microphone open
        self.typed_history: list[str] = []
        self._last: tuple[str, Plan, float] | None = None  # last command, for "no, I said ..."
        self._reopen = False                 # reopen the microphone (it went silent)
        self._refresh_audio = False
        self._watching = False
        self.on_notice = None                # shows a notice without speaking (tray notification)
        self.hotkeys = None
        self.on_status = None                # called when listening/paused/mic state changes (tray)

    # -- speaking and listening -------------------------------------------------
    def say(self, text: str) -> None:
        self.speaker.say(text)
        if self.mic is not None:
            self.mic.flush()  # don't hear ourselves

    def chime(self) -> None:
        if self.cfg["assistant"]["chime"] and not self.text_mode:
            import winsound

            winsound.Beep(880, 110)
            if self.mic is not None:
                self.mic.flush()

    def listen(self, timeout: float | None = None) -> str:
        a = self.cfg["audio"]
        audio = self.mic.record_utterance(
            start_timeout=timeout if timeout is not None else a["start_timeout_s"],
            silence_s=a["silence_s"], max_s=a["max_command_s"])
        return self.stt.transcribe(audio, hotwords=self.hotwords()) if audio is not None else ""

    def hotwords(self) -> str:
        """Words Whisper should expect: HADES, the user's name, contacts and stt.vocabulary."""
        words = [self.name, self.cfg["assistant"].get("user_name", ""), "Gmail"]
        words += list(self.cfg["stt"].get("vocabulary") or [])
        try:
            words += [n.title() for n in self.memory.contacts()]
        except Exception:
            pass
        seen, out = set(), []
        for w in words:
            w = str(w or "").strip()
            if w and w.lower() not in seen:
                seen.add(w.lower())
                out.append(w)
        return ", ".join(out[:40])  # a long prompt slows Whisper down and can confuse it

    def confirm(self, question: str) -> bool:
        if getattr(self._local, "typed", False):
            from .typebox import ask_yes_no

            print(f"HADES: {question}", flush=True)
            log.info("ask: %s", question)
            answer = ask_yes_no(question)
            log.info("answer: %s", "yes" if answer else "no")
            return answer
        if self.text_mode:
            self.say(question)
            try:
                answer = input("(yes/no) > ")
            except EOFError:
                return False
        else:
            self.say(question)
            self.chime()
            answer = self.listen(timeout=7)
            print(f"You: {answer}")
        return bool(YES.search(answer)) and not NO.search(answer)

    # -- understanding and acting -------------------------------------------------
    def understand(self, text: str) -> Plan:
        return self._with_draft(self._understand(text))

    def _with_draft(self, plan: Plan) -> Plan:
        """While a draft is open, "write a message saying ..." (no recipient) writes into it
        instead of starting another email."""
        draft = self.ctx.state.get("draft") or {}
        if not draft or time.time() - draft.get("at", 0) > DRAFT_FRESH_S:
            return plan
        for i, a in enumerate(plan.actions):
            if a.tool == "compose_email" and not a.args.get("to"):
                if a.args.get("body"):
                    plan.actions[i] = Action("edit_draft", {"part": "body", "text": a.args["body"]})
                elif a.args.get("subject"):
                    plan.actions[i] = Action("edit_draft", {"part": "subject", "text": a.args["subject"]})
        return plan

    def _understand(self, text: str) -> Plan:
        prefer_rules = self.cfg["llm"]["prefer_rules"]
        quick = rules.parse(text)
        if quick and (prefer_rules or quick.meta):
            return quick
        if self.brain and self.brain.available():
            cue = None
            if self.cfg["assistant"].get("thinking_cue", True) and not self.text_mode \
                    and not getattr(self._local, "typed", False):
                cue = threading.Timer(THINKING_CUE_S, self.say, args=("One moment.",))  # say() flushes the mic
                cue.daemon = True
                cue.start()
            try:
                return self.brain.plan(text)
            except BrainError as e:
                log.error("LLM failed: %s", e)
                if quick:
                    return quick
                return Plan(say="My AI brain had a problem with that. " + (
                    str(e) if "ollama pull" in str(e) else "Please try again."))
            finally:
                if cue is not None:
                    cue.cancel()  # no "one moment" if the answer came quickly
        if quick:
            return quick
        if self.brain is None:
            return Plan(say="Sorry, I didn't catch that. Without my AI brain I only understand simple commands.")
        return Plan(say="Sorry, I didn't understand. My AI brain is offline. Start Ollama for anything complex.")

    def execute(self, plan: Plan) -> bool:
        if plan.say:
            self.say(plan.say)
        ok = True
        for action in plan.actions:
            t = REGISTRY.get(action.tool)
            if t is None:
                continue
            args = clean_args(t, action.args)
            log.info("run %s %s", t.name, args)
            try:
                if t.needs_confirm(self.ctx, args) and self.cfg["assistant"]["confirm_risky"]:
                    question = t.confirm(self.ctx, **args) if t.confirm else f"Should I run {t.name}?"
                    if not self.confirm(question):
                        self.say("Okay, I won't.")
                        return False
                result = t.func(self.ctx, **args)
            except ToolError as e:
                self.say(str(e))
                return False
            except TypeError as e:
                log.exception("bad arguments for %s", t.name)
                self.say("I was missing some details for that. Could you say it another way?")
                return False
            except Exception:
                log.exception("tool %s failed", t.name)
                self.say("Something went wrong while doing that.")
                return False
            if t.name not in ("type_text", "fill_field", "wait"):
                self.ctx.state.pop("typed", None)  # the cursor may have moved: "erase that" is no longer safe
            if result:
                self.say(result)
        return ok

    def handle(self, text: str) -> None:
        with self._busy:
            self._handle(text)

    def handle_typed(self, text: str) -> None:
        """A command typed in the HADES box: confirmations come up as Yes/No buttons."""
        text = (text or "").strip()
        if not text:
            return
        print(f"You (typed): {text}")
        log.info("typed: %s", text)
        if text in self.typed_history:
            self.typed_history.remove(text)
        self.typed_history = (self.typed_history + [text])[-30:]
        with self._busy:
            self._local.typed = True
            was_dictating, self.dictating = self.dictating, False  # typed text is a command, not dictation
            try:
                self._handle(text)
            finally:
                self._local.typed = False
                self.dictating = self.dictating or was_dictating

    def type_command(self) -> None:
        """Ask for a command in a small window and run it."""
        from .typebox import ask_text

        text = ask_text(self.name, f"What should {self.name} do?", self.typed_history)
        if text:
            self.handle_typed(text)

    def _handle(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        if self.dictating:
            self._dictate(text)
            return
        plan = self.understand(text)
        log.info("plan (%s): %s", plan.source or "fallback", plan)
        if plan.meta == "dictate" and getattr(self._local, "typed", False):
            self.say(f"Dictation is by voice. Say Hey {self.name}, start typing, or just type into the window yourself.")
            return
        if plan.meta == "exit":
            self.say(plan.say)
            self.stop()
            return
        if plan.meta in ("sleep", "cancel"):
            self.say(plan.say)
            self.conversation_over = True
            return
        if plan.meta == "correct":
            self._correct(plan.detail.get("wrong", ""), plan.detail.get("right", ""))
            return
        ok = self.execute(plan)
        if plan.meta == "dictate":
            self.dictating = ok
            return
        if plan.actions:
            self._last = (text, plan, time.time())
        if self.brain:
            self.brain.record(text, plan)
        if plan.actions:
            self.memory.log(text, {"actions": [a.__dict__ for a in plan.actions]}, ok)

    def _correct(self, wrong: str, right: str) -> None:
        """'No, I said X' / 'It's not X, it's Y': redo the last command with the fix."""
        last = self._last if self._last and time.time() - self._last[2] < CORRECT_WITHIN_S else None
        if not right:
            self.say("What should it be?")
            return
        if last is None:  # nothing to fix: treat it as a new command
            self._handle(right)
            return
        text, plan, _ = last
        fixed = substitute(text, wrong, right) if wrong else None
        if fixed is None:
            own = rules.parse(right)
            if own is not None and own.actions and not own.meta:
                fixed = right  # "no, I said open notepad": a whole command
            elif self.brain and self.brain.available():
                try:
                    fixed = self.brain.correct(text, (f"not {wrong}, " if wrong else "") + right)
                except Exception as e:
                    log.warning("couldn't merge the correction with the LLM: %s", e)
        self._undo_typing(plan)
        if fixed:
            log.info("corrected %r -> %r", text, fixed)
            self._handle(fixed)
            return
        # No AI brain: put the correction in place of the last command's main detail.
        acts = [Action(a.tool, dict(a.args)) for a in plan.actions if a.tool != "wait"]
        key = main_arg(acts[-1]) if acts else None
        if key is None:
            self.say("Sorry, I couldn't work out what to change. Please say the whole command again.")
            return
        acts[-1].args[key] = spoken_text(right)
        fixed_plan = Plan(actions=acts, source="correction")
        log.info("corrected plan: %s", fixed_plan)
        if self.execute(fixed_plan):
            self._last = (text, fixed_plan, time.time())

    def _undo_typing(self, plan: Plan) -> None:
        """If the misheard command typed something, remove it before typing the fix."""
        if plan.actions and plan.actions[-1].tool in ("type_text", "fill_field") and self.ctx.state.get("typed"):
            try:
                REGISTRY["erase_text"].func(self.ctx, what="last")
            except Exception:
                log.debug("couldn't erase the misheard text", exc_info=True)

    def _dictate(self, text: str) -> None:
        """Type what was said. "Hey HADES, <command>" or "stop typing" ends dictation."""
        command = self._name_matcher.match(text, anywhere=False)
        if command is not None:
            self.dictating = False
            if command and not STOP_TYPING.fullmatch(command.strip(" .!?,")):
                self._handle(command)
            else:
                self.say("Okay, I've stopped typing.")
            return
        plain = text.strip(" .!?,")
        if STOP_TYPING.fullmatch(plain):
            self.dictating = False
            self.say("Okay, I've stopped typing.")
            return
        quick = rules.parse(text)
        if quick and [a.tool for a in quick.actions] == ["erase_text"]:
            self.execute(quick)
        else:
            typed = "\n" if NEW_LINE.fullmatch(plain) else spoken_text(text) + " "
            self.execute(Plan(actions=[Action("type_text", {"text": typed})]))

    # -- main loops -------------------------------------------------------------
    def _status_changed(self) -> None:
        if self.on_status:
            try:
                self.on_status()
            except Exception:
                log.debug("status callback failed", exc_info=True)

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        if self.mic is not None:
            self.mic.paused = paused
            self.mic.flush()
        log.info("listening %s", "paused" if paused else "resumed")
        self._status_changed()

    def stop(self) -> None:
        self.running = False
        self.ptt.set()  # wakes the voice loop so it can finish
        if self.hotkeys is not None:
            self.hotkeys.stop()
        self._status_changed()

    @property
    def mic_muted(self) -> bool:
        return bool(self.listening and self.mic is not None and self.mic.silent and not self.paused)

    def notice(self, text: str) -> None:
        """Tell the user something without speaking (the tray shows it as a notification)."""
        print(f"[{self.name}] {text}", flush=True)
        if self.on_notice:
            try:
                self.on_notice(text)
            except Exception:
                log.debug("notice failed", exc_info=True)

    def _start_mic_watch(self) -> None:
        if not self._watching:
            self._watching = True
            threading.Thread(target=self._watch_mic, name="hades-mic-watch", daemon=True).start()

    def _watch_mic(self) -> None:
        """Warn once when the microphone goes silent (muted), and reopen it now and then, so
        a newly plugged-in headset or a new default microphone gets picked up."""
        warned, tries, next_reopen = False, 0, 0.0
        while self.running:
            time.sleep(MIC_WATCH_S)
            if self.mic_muted:
                if not warned:
                    warned = True
                    log.warning("the microphone is sending silence (muted?): %s", self.mic.name)
                    self.notice("Your microphone is sending silence. It may be muted with the mic key "
                                "(often F4) or its volume is at zero. Plugging in a headset works too.")
                    self._status_changed()
                if time.monotonic() >= next_reopen:
                    tries += 1
                    next_reopen = time.monotonic() + min(600, 30 * 2 ** (tries - 1))
                    self.reopen_mic()
            elif warned and self.listening and self.mic is not None and self.mic.has_sound:
                warned, tries, next_reopen = False, 0, 0.0
                log.info("the microphone has sound again: %s", self.mic.name)
                self.notice(f"I can hear you again ({self.mic.name.split(' (')[0]}).")
                self._status_changed()

    def reopen_mic(self) -> None:
        """Close and reopen the microphone with a fresh device list (e.g. a headset was plugged in)."""
        if self.listening:
            self._reopen = True
            self.ptt.set()  # wakes the voice loop

    def push_to_talk(self) -> None:
        """The talk hotkey: listen for a command right away, without the wake word."""
        if self.listening:
            log.info("push-to-talk")
            self.ptt.set()
        else:  # no microphone: offer the type box instead
            self.say("I can't use the microphone right now, so type it.")
            self.type_command()

    def start_hotkeys(self) -> None:
        if self.hotkeys is not None or self.text_mode:
            return
        from .hotkeys import Hotkeys

        h = self.cfg.get("hotkeys", {})
        self.hotkeys = Hotkeys()
        self.hotkeys.add(h.get("talk", ""), self.push_to_talk)
        self.hotkeys.add(h.get("type", ""), self.type_command)
        self.hotkeys.start()

    def prepare(self) -> None:
        """Check the AI brain and preload it. Safe to call more than once."""
        if self._prepared:
            return
        self._prepared = True
        brain = "online" if self.brain and self.brain.available() else "offline, simple commands only"
        log.info("AI brain %s", brain)
        if self.brain and not self.brain.available():
            print(f"[AI brain offline: start Ollama and run  ollama pull {self.cfg['llm']['model']}]")
        if self.brain:
            self.brain.warm_up()

    def greet(self) -> None:
        self.prepare()
        if self._greeted:
            return
        self._greeted = True
        user = self.cfg["assistant"]["user_name"]
        self.say(f"{self.name} online" + (f". Hello {user}." if user else "."))

    def run_text(self) -> None:
        self.greet()
        print('Type a command (e.g. "open notepad"), or "exit".')
        while self.running:
            try:
                text = input("You: ")
            except (EOFError, KeyboardInterrupt):
                break
            self.handle(text)

    def run_voice(self) -> None:
        from .audio import Microphone, MicrophoneError
        from .stt import Transcriber
        from .wake import OpenWakeWordDetector, WhisperWakeDetector

        a, s, w = self.cfg["audio"], self.cfg["stt"], self.cfg["wake"]
        self.start_hotkeys()
        self.mic = Microphone(device=a["device"], min_rms=a["min_rms"], interrupt=self.ptt)
        self.mic.paused = self.paused
        try:
            self.mic.start(refresh=self._refresh_audio)  # before loading Whisper: a missing mic is reported quickly
            self._refresh_audio = False
        except MicrophoneError as e:
            self.mic = None
            self.mic_error = str(e)
            self._status_changed()
            raise
        if self.mic_error:
            log.info("microphone working again")
        self.mic_error = ""
        try:
            if self.stt is None:  # keep the loaded models across restarts
                self.stt = Transcriber(s["model"], s["device"], s["compute_type"], s["language"],
                                       beam_size=s.get("beam_size", 1), cpu_threads=s.get("cpu_threads", 0))
                wake_model = s.get("wake_model") or s["model"]
                self.wake_stt = self.stt if wake_model == s["model"] else Transcriber(
                    wake_model, s["device"], s["compute_type"], s["language"], beam_size=1,
                    cpu_threads=s.get("cpu_threads", 0))
            matcher = WakeMatcher(w["aliases"], w["require_prefix"], w["sound_alikes"])
            if w["engine"] == "openwakeword":
                self.wake = OpenWakeWordDetector(self.mic, w["openwakeword_model"], w["threshold"])
            else:
                self.wake = WhisperWakeDetector(self.mic, self.wake_stt, matcher, accurate=self.stt,
                                                hotwords=self.hotwords)
            self.dictating = False
            self.mic.flush()  # drop the audio that piled up while the models loaded
            self.mic.calibrate()
            self.listening = True
            self._start_mic_watch()
            self._status_changed()
            self.greet()
            keys = self.hotkeys.registered if self.hotkeys else []
            print(f'Listening for "Hey {self.name}"' + (f" (or press {keys[0]})" if keys else "")
                  + "... (Ctrl+C to quit)")
            while self.running:
                command = self.wake.wait()
                if not self.running:
                    break
                if self._reopen:  # the tray asked for a fresh microphone: run_voice is called again
                    self._reopen = False
                    self._refresh_audio = True
                    self.ptt.clear()
                    log.info("reopening the microphone")
                    break
                pushed = self.ptt.is_set()
                self.ptt.clear()
                self.conversation_over = False
                if pushed:
                    self.mic.paused = False  # push-to-talk works even while the wake word is paused
                    self.mic.flush()
                try:
                    self._converse(command, matcher)
                finally:
                    self.mic.paused = self.paused
        finally:
            self.listening = False
            self.mic.stop()
            self._status_changed()

    def _converse(self, command: str, matcher: WakeMatcher) -> None:
        """One exchange after the wake word: the command, then follow-ups without the wake word."""
        if not command.split():
            self.chime()
            command = self.listen()
        if command:
            print(f"You: {command}")
            self.handle(command)
        # Follow-up: keep listening briefly without the wake word.
        window = float(self.cfg["assistant"]["conversation_window_s"])
        heard_at = time.monotonic()
        while self.running and (window > 0 or self.dictating) and not self.conversation_over:
            if self.ptt.is_set():  # push-to-talk starts a fresh command (and ends dictation)
                self.dictating = False
                return
            if self.dictating:
                text = self.listen(timeout=DICTATION_IDLE_S)
                if text:
                    self.handle(text)
                    heard_at = time.monotonic()
                elif time.monotonic() - heard_at >= DICTATION_IDLE_S:
                    self.dictating = False
                    self.say("I've stopped typing.")
                continue
            follow = self.listen(timeout=window)
            if not follow:
                return
            rest = matcher.match(follow, anywhere=False)
            follow = follow if rest is None else rest
            if follow:
                print(f"You: {follow}")
                self.handle(follow)
                heard_at = time.monotonic()
