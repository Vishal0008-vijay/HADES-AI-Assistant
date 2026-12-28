"""Microphone capture with a simple adaptive energy-based voice detector."""
from __future__ import annotations

import logging
import queue
import time
from collections import deque

import numpy as np

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
FRAME_MS = 30
FRAME = SAMPLE_RATE * FRAME_MS // 1000
FRAME_S = FRAME / SAMPLE_RATE

# Inputs that record the speakers, not the user.
LOOPBACK = ("stereo mix", "what u hear", "loopback", "wave out", "pc speaker")
HOST_ORDER = ("Windows WASAPI", "MME", "Windows DirectSound", "Windows WDM-KS")
SILENCE_PEAK = 0.0003   # quieter than any real room: the mic is muted or sending zeros
SILENT_AFTER_S = 8.0


class MicrophoneError(RuntimeError):
    """No microphone could be opened. The message explains it to the user; .details lists what was tried."""
    details = ""


def to_mono_16k(block: np.ndarray, rate: int) -> np.ndarray:
    """Mix to mono and resample to 16 kHz (block: frames x channels, float32)."""
    mono = block.mean(axis=1) if block.ndim == 2 else block
    mono = mono.astype(np.float32, copy=False)
    if rate == SAMPLE_RATE:
        return mono.copy()
    ratio = rate / SAMPLE_RATE
    if ratio.is_integer() and len(mono) % int(ratio) == 0:  # 48 kHz, 32 kHz: average groups (a cheap low-pass)
        return mono.reshape(-1, int(ratio)).mean(axis=1)
    n = max(1, round(len(mono) / ratio))
    return np.interp(np.linspace(0, len(mono) - 1, n), np.arange(len(mono)), mono).astype(np.float32)


def candidates(devices: list[dict], hostapis: list[dict], default: int | None, wanted: int | None) -> list[int]:
    """Input devices to try, best first: the chosen one, the default, then other real microphones."""
    inputs = [i for i, d in enumerate(devices) if d.get("max_input_channels", 0) > 0
              and not any(w in d["name"].lower() for w in LOOPBACK)]

    def host(i: int) -> str:
        return hostapis[devices[i]["hostapi"]]["name"]

    def rank(i: int) -> tuple:
        h = host(i)
        mapper = "sound mapper" in devices[i]["name"].lower() or "primary sound" in devices[i]["name"].lower()
        return (HOST_ORDER.index(h) if h in HOST_ORDER else len(HOST_ORDER), mapper, i)

    order = [i for i in (wanted, default) if i is not None and i in inputs]
    order += sorted((i for i in inputs if i not in order), key=rank)
    return list(dict.fromkeys(order))


class Microphone:
    def __init__(self, device: int | None = None, min_rms: float = 0.006, interrupt=None):
        self.device = None if device in (None, -1) else device
        self.min_rms = min_rms
        self.noise = min_rms / 2
        self.paused = False  # when True, incoming audio is dropped
        self.interrupt = interrupt  # a threading.Event: push-to-talk stops waiting for speech
        self._q: queue.Queue[np.ndarray] = queue.Queue()
        self._stream = None
        self._rate = SAMPLE_RATE
        self.name = ""
        self._silent_frames = 0  # consecutive frames of (near) digital silence: a muted mic
        self.frames = 0          # frames received since the stream opened

    @property
    def has_sound(self) -> bool:
        """The stream is delivering real sound (not just opened, not silent)."""
        return self._stream is not None and self.frames > 100 and self._silent_frames == 0

    @property
    def silent(self) -> bool:
        """True after 8 s of digital silence: real microphones always pick up some noise,
        so this means the mic is muted (mic key, volume 0) or sending nothing."""
        return self._stream is not None and self._silent_frames * FRAME_S >= SILENT_AFTER_S

    # -- stream -------------------------------------------------------------
    def start(self, refresh: bool = False) -> None:
        """Open the microphone. If the chosen one fails (busy, unsupported 16 kHz, a broken
        driver), try its native rate and channel count, then the other microphones.
        refresh=True re-reads Windows' device list first (a headset was plugged in, the default changed)."""
        import sounddevice as sd

        if refresh:
            try:
                sd._terminate()
                sd._initialize()
            except Exception:
                log.debug("refreshing the audio device list failed", exc_info=True)

        try:
            devices, hostapis = list(sd.query_devices()), list(sd.query_hostapis())
        except Exception as e:
            raise MicrophoneError(f"Windows audio isn't answering ({e}).") from e
        default = sd.default.device[0] if sd.default.device[0] is not None and sd.default.device[0] >= 0 else None
        order = candidates(devices, hostapis, default, self.device)
        if not order:
            raise MicrophoneError("I can't find a microphone. Plug one in or turn it on in Windows sound settings.")
        failures = []
        for i in order:
            d = devices[i]
            rates = list(dict.fromkeys([SAMPLE_RATE, int(d["default_samplerate"]), 48000, 44100]))
            chans = list(dict.fromkeys([1, min(2, int(d["max_input_channels"]))]))
            for rate in rates:
                for ch in chans:
                    try:
                        stream = sd.InputStream(samplerate=rate, channels=ch, dtype="float32", device=i,
                                                blocksize=FRAME * rate // SAMPLE_RATE, callback=self._callback)
                        self._rate = rate
                        stream.start()
                    except Exception as e:
                        failures.append(f"{d['name']} ({hostapis[d['hostapi']]['name']}, {rate} Hz, {ch} ch): {e}")
                        continue
                    self._stream = stream
                    self.name = f"{d['name']} ({hostapis[d['hostapi']]['name']}, {rate} Hz)"
                    log.info("microphone: %s", self.name)
                    return
        more = f"\n  ... and {len(failures) - 12} more" if len(failures) > 12 else ""
        err = MicrophoneError(
            "Windows won't let me open the microphone. Check that it isn't muted with a mic key, that no other "
            "app is using it, and that 'Let desktop apps access your microphone' is on in Settings > Privacy.")
        err.details = "\n  ".join(failures[:12]) + more  # the caller decides whether to log it
        log.debug("no microphone could be opened:\n  %s", err.details)
        raise err

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                log.debug("closing the microphone failed", exc_info=True)
            self._stream = None

    def _callback(self, indata, frames, t, status) -> None:  # runs on the audio thread
        if status:
            log.debug("audio status: %s", status)
        frame = to_mono_16k(indata, self._rate)
        self.frames += 1
        if float(np.abs(frame).max(initial=0.0)) < SILENCE_PEAK:
            self._silent_frames += 1
        else:
            self._silent_frames = 0
        if self.paused:
            return
        self._q.put(frame)

    def interrupted(self) -> bool:
        return self.interrupt is not None and self.interrupt.is_set()

    def read(self, timeout: float | None = 0.5) -> np.ndarray | None:
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def flush(self) -> None:
        """Discard buffered audio, e.g. HADES's own voice after it spoke."""
        while True:
            try:
                self._q.get_nowait()
            except queue.Empty:
                return

    # -- voice detection ----------------------------------------------------
    @staticmethod
    def rms(frame: np.ndarray) -> float:
        return float(np.sqrt(np.mean(frame * frame)) + 1e-9)

    def calibrate(self, seconds: float = 0.6) -> None:
        levels = []
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            f = self.read(0.2)
            if f is not None:
                levels.append(self.rms(f))
        if levels:
            self.noise = max(float(np.median(levels)), self.min_rms / 4)  # a silent start mustn't make it hair-trigger
        log.info("noise floor %.4f, speech threshold %.4f", self.noise, self.threshold)

    @property
    def threshold(self) -> float:
        return max(self.min_rms, self.noise * 3.0)

    def is_speech(self, frame: np.ndarray) -> bool:
        level = self.rms(frame)
        speech = level > self.threshold
        if not speech:  # track the background level slowly
            self.noise = 0.97 * self.noise + 0.03 * level
        return speech

    def record_utterance(
        self,
        start_timeout: float | None = None,
        silence_s: float = 0.8,
        max_s: float = 15.0,
        min_speech_s: float = 0.2,
    ) -> np.ndarray | None:
        """Wait for speech, then record until a pause. Returns None if nobody
        spoke within start_timeout seconds (None = wait forever)."""
        pre_roll: deque[np.ndarray] = deque(maxlen=int(0.35 / FRAME_S))
        frames: list[np.ndarray] = []
        started = False
        voiced_run = silent = voiced_total = 0
        t0 = time.monotonic()

        while True:
            if not started and self.interrupted():
                return None
            f = self.read(0.3)
            if f is None:
                if not started and start_timeout is not None and time.monotonic() - t0 > start_timeout:
                    return None
                continue
            speech = self.is_speech(f)
            if not started:
                pre_roll.append(f)
                voiced_run = voiced_run + 1 if speech else 0
                if voiced_run >= 3:          # ~90 ms of sound, ignores clicks
                    started = True
                    frames = list(pre_roll)
                    voiced_total = voiced_run
                elif start_timeout is not None and time.monotonic() - t0 > start_timeout:
                    return None
                continue
            frames.append(f)
            if speech:
                silent = 0
                voiced_total += 1
            else:
                silent += 1
            if silent * FRAME_S >= silence_s or len(frames) * FRAME_S >= max_s:
                break

        if voiced_total * FRAME_S < min_speech_s:
            return None
        return np.concatenate(frames)
