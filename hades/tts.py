"""Offline text to speech.

Two engines:
* "piper" - a natural neural voice (piper-tts), still fully offline. Needs a voice model in
            data\\voices; get one with  python run_hades.py --get-voice en_US-ryan-medium
* "sapi"  - the built-in Windows voices. Always available.
"auto" (the default) uses Piper when a voice model is installed, SAPI otherwise. If Piper ever
fails, HADES falls back to SAPI so it never goes silent."""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from .config import DATA_DIR

log = logging.getLogger(__name__)

SVSF_IS_NOT_XML = 16
VOICES_DIR = DATA_DIR / "voices"
DEFAULT_PIPER_VOICE = "en_US-ryan-medium"


def piper_model_path(voice: str) -> Path | None:
    """The .onnx file for a voice name or path, if it is installed."""
    v = (voice or DEFAULT_PIPER_VOICE).strip()
    p = Path(v).expanduser()
    for cand in (p, p.with_suffix(".onnx"), VOICES_DIR / v, VOICES_DIR / f"{v}.onnx"):
        if cand.suffix == ".onnx" and cand.is_file() and Path(str(cand) + ".json").is_file():
            return cand
    return None


def installed_piper_voices() -> list[str]:
    return sorted(p.stem for p in VOICES_DIR.glob("*.onnx") if Path(str(p) + ".json").is_file())


class _Sapi:
    def __init__(self, voice: str, rate: int, volume: int):
        import win32com.client

        self.v = win32com.client.Dispatch("SAPI.SpVoice")
        self.v.Rate = max(-10, min(10, int(rate)))
        self.v.Volume = max(0, min(100, int(volume)))
        if voice:
            for item in self.v.GetVoices():
                if voice.lower() in item.GetDescription().lower():
                    self.v.Voice = item
                    break
            else:
                log.warning("voice %r not found, using the default", voice)
        self.name = self.v.Voice.GetDescription()

    def speak(self, text: str) -> None:
        self.v.Speak(text, SVSF_IS_NOT_XML)  # blocks until finished


class _Piper:
    def __init__(self, model: Path, rate: int, volume: int):
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            try:
                from piper_tts import PiperVoice
                from piper_tts.config import SynthesisConfig
            except ImportError:
                from piper import PiperVoice
                from piper.config import SynthesisConfig
        self.voice = PiperVoice.load(str(model))
        # SAPI-style rate -10..10 -> Piper length scale (smaller = faster)
        self.config = SynthesisConfig(length_scale=max(0.5, min(2.0, 1.0 - 0.05 * int(rate))),
                                      volume=max(0.0, min(1.0, int(volume) / 100)))
        self.rate = self.voice.config.sample_rate
        self.name = f"Piper {model.stem}"

    def audio(self, text: str):
        import numpy as np

        chunks = [c.audio_int16_array for c in self.voice.synthesize(text, syn_config=self.config)]
        return np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.int16)

    def speak(self, text: str) -> None:
        import numpy as np
        import sounddevice as sd

        pcm = self.audio(text)
        if len(pcm):
            tail = np.zeros(int(self.rate * 0.08), dtype=np.int16)  # avoid clipping the last syllable
            sd.play(np.concatenate([pcm, tail]), self.rate, blocking=True)


class Speaker:
    def __init__(self, voice: str = "", rate: int = 1, volume: int = 100, mute: bool = False,
                 engine: str = "auto", piper_voice: str = ""):
        self._engine = None
        self._fallback_args = (voice, rate, volume)
        self._lock = threading.Lock()
        if mute:
            return
        engine = (engine or "auto").lower()
        if engine in ("auto", "piper"):
            model = piper_model_path(piper_voice)
            if model is not None:
                try:
                    self._engine = _Piper(model, rate, volume)
                except Exception:
                    log.exception("Piper voice failed to load, using the Windows voice")
            elif engine == "piper":
                log.warning("Piper voice %r is not installed (run  python run_hades.py --get-voice), "
                            "using the Windows voice", piper_voice or DEFAULT_PIPER_VOICE)
        if self._engine is None:
            self._use_sapi()
        if self._engine is not None:
            log.info("voice: %s", self._engine.name)

    def _use_sapi(self) -> None:
        try:
            self._engine = _Sapi(*self._fallback_args)
        except Exception:
            log.exception("text to speech unavailable, replies will only be printed")
            self._engine = None

    @property
    def voice_name(self) -> str:
        return self._engine.name if self._engine is not None else "(muted)"

    def say(self, text: str) -> None:
        if not text:
            return
        print(f"HADES: {text}", flush=True)
        log.info("say: %s", text)
        if self._engine is None:
            return
        with self._lock:
            try:
                self._engine.speak(text)
            except Exception:
                log.exception("speech failed with %s", self._engine.name)
                if isinstance(self._engine, _Piper):
                    self._use_sapi()
                    if self._engine is not None:
                        try:
                            self._engine.speak(text)
                        except Exception:
                            log.exception("speech failed")

    @staticmethod
    def list_voices() -> list[str]:
        import win32com.client

        sapi = ["Windows: " + v.GetDescription() for v in win32com.client.Dispatch("SAPI.SpVoice").GetVoices()]
        return sapi + ["Piper: " + v for v in installed_piper_voices()]
