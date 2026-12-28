"""Wake word detection.

Two engines:
* "whisper"      - transcribes short bursts of speech and looks for "Hey HADES".
                   Works out of the box and catches "Hey HADES, open VS Code" in one breath.
* "openwakeword" - a tiny always-on neural detector, lighter on CPU. openWakeWord does not
                   ship a "hey hades" model, so train one with its notebook and set
                   wake.openwakeword_model; without one it uses the built-in "hey_jarvis".
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

PREFIXES = r"(?:hey|hi|hay|ok|okay|yo|oi)"


class WakeMatcher:
    def __init__(self, aliases: list[str], require_prefix: bool = False, sound_alikes: list[str] = ()):
        names = "|".join(sorted((re.escape(a).replace(r"\ ", r"\s+") for a in aliases), key=len, reverse=True))
        prefix = rf"{PREFIXES}[\s,.!]*" if require_prefix else rf"(?:{PREFIXES}[\s,.!]*)?"
        self._alikes = set() if require_prefix else {self._plain(s) for s in sound_alikes}
        self._rx = re.compile(rf"\b{prefix}(?:{names})(?:'s)?\b[\s,.!?:;-]*", re.I)

    @staticmethod
    def _plain(text: str) -> str:
        return " ".join(re.findall(r"[\w']+", text.lower()))

    def match(self, text: str, anywhere: bool = True) -> str | None:
        """Return what was said after the wake phrase ("" if nothing), or None if no wake phrase.
        anywhere=False only accepts the wake phrase at the start."""
        t = text or ""
        m = self._rx.search(t) if anywhere else self._rx.match(t.lstrip())
        if m and not anywhere:
            t = t.lstrip()
        if not m:
            return "" if self._plain(t) in self._alikes else None
        return t[m.end():].strip()


class WhisperWakeDetector:
    def __init__(self, mic, transcriber, matcher: WakeMatcher, accurate=None, hotwords=None):
        """transcriber: the fast model that spots the wake phrase. accurate: the model that
        re-reads "Hey HADES, <command>" said in one breath, so the command comes out right."""
        self.mic, self.stt, self.matcher = mic, transcriber, matcher
        self.accurate = accurate if accurate is not None and accurate is not transcriber else None
        self.hotwords = hotwords or (lambda: "HADES")

    def wait(self) -> str:
        """Block until the wake phrase, and return what followed it. Push-to-talk returns ""."""
        while True:
            if self.mic.interrupted():
                return ""
            audio = self.mic.record_utterance(start_timeout=None, silence_s=0.6, max_s=12.0)
            if audio is None:
                continue
            text = self.stt.transcribe(audio)
            rest = self.matcher.match(text)
            if rest is None:
                continue
            if rest and self.accurate is not None:
                better = self.accurate.transcribe(audio, hotwords=self.hotwords())
                again = self.matcher.match(better)
                if again:  # the accurate model heard the wake phrase too: use its command
                    return again
                if better and again is None:  # it heard no wake phrase: drop the first word or two
                    words = better.split()
                    cut = len(text.split()) - len(rest.split())
                    if 0 < cut < len(words):
                        return " ".join(words[cut:]).lstrip(" ,.!?")
            return rest


class OpenWakeWordDetector:
    CHUNK = 1280  # 80 ms at 16 kHz, what openWakeWord expects

    def __init__(self, mic, model_path: str = "", threshold: float = 0.5):
        import openwakeword
        from openwakeword.model import Model

        try:
            openwakeword.utils.download_models()
        except Exception as e:  # already present, or offline
            log.debug("openwakeword model download skipped: %s", e)
        if model_path and Path(model_path).exists():
            models = [str(Path(model_path))]
        else:
            if model_path:
                log.warning("wake model %s not found, using hey_jarvis", model_path)
            models = ["hey_jarvis"]
        self.model = Model(wakeword_models=models, inference_framework="onnx")
        self.mic, self.threshold = mic, threshold

    def wait(self) -> str:
        self.model.reset()
        buf = np.zeros(0, dtype=np.int16)
        while True:
            if self.mic.interrupted():
                return ""
            f = self.mic.read(0.3)
            if f is None:
                continue
            buf = np.concatenate([buf, (np.clip(f, -1, 1) * 32767).astype(np.int16)])
            while len(buf) >= self.CHUNK:
                chunk, buf = buf[: self.CHUNK], buf[self.CHUNK:]
                scores = self.model.predict(chunk)
                if scores and max(scores.values()) >= self.threshold:
                    return ""
