"""Speech to text with faster-whisper (an optimized Whisper that runs well on CPU).

HADES uses two models: a fast one (stt.wake_model) that runs on every burst of sound to
spot "Hey HADES", and an accurate one (stt.model) for the commands themselves, so names,
places and email addresses come out right without making the wake word slow."""
from __future__ import annotations

import logging
import os
import re

import numpy as np

log = logging.getLogger(__name__)

# Whisper tends to "hear" these in background noise.
HALLUCINATIONS = {"", "you", "thank you", "thanks for watching", "thank you for watching", "bye", "uh", "um",
                  "bam", "it is", "it", "so", "oh", "hmm", "mm", "huh", "the end"}  # not "okay": it means yes
REPEAT = re.compile(r"^(\w+)(?:[\s,.!?]+\1){2,}[\s.!?]*$", re.I)  # "BAM! BAM! BAM!" (but "yes yes" is fine)


def default_threads() -> int:
    """Use the performance cores but leave some CPU for everything else."""
    n = os.cpu_count() or 4
    return max(2, min(8, n - 2))


def noise(text: str) -> bool:
    plain = re.sub(r"[^\w\s]", "", text).strip().lower()
    return plain in HALLUCINATIONS or bool(REPEAT.match(text.strip()))


class Transcriber:
    def __init__(self, model: str = "base.en", device: str = "cpu", compute_type: str = "int8",
                 language: str = "en", beam_size: int = 1, cpu_threads: int = 0):
        from faster_whisper import WhisperModel

        threads = int(cpu_threads) or default_threads()
        log.info("loading Whisper model %s (first run downloads it)", model)
        self.model = WhisperModel(model, device=device, compute_type=compute_type, cpu_threads=threads)
        self.name = model
        self.language = language
        self.beam_size = max(1, int(beam_size))

    def transcribe(self, audio: np.ndarray, hotwords: str = "HADES") -> str:
        kwargs = dict(language=self.language, beam_size=self.beam_size, condition_on_previous_text=False,
                      without_timestamps=True)
        try:
            segments, _ = self.model.transcribe(audio, hotwords=hotwords or None, **kwargs)
        except TypeError:  # older faster-whisper without hotwords
            segments, _ = self.model.transcribe(audio, **kwargs)
        parts = [s.text.strip() for s in segments
                 if s.no_speech_prob < 0.6 and s.avg_logprob > -1.0]
        text = " ".join(parts).strip()
        if noise(text):
            return ""
        log.info("heard [%s]: %r", self.name, text)
        return text
