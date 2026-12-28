"""Configuration: config.toml merged over built-in defaults."""
from __future__ import annotations

import copy
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

DEFAULTS: dict = {
    "assistant": {
        "name": "HADES",
        "user_name": "",
        "confirm_risky": True,          # ask before deleting, moving, organizing, shutting down
        "conversation_window_s": 10.0,  # after a reply, keep listening this long without the wake word
        "chime": True,
        "thinking_cue": True,           # say "one moment" when the AI brain takes a while
    },
    "wake": {
        "engine": "whisper",            # "whisper" (works out of the box) or "openwakeword"
        "aliases": ["hades", "haydes", "hadis", "hadys", "hadies", "hadez", "heydis", "hey dis"],
        # How Whisper mishears "Hey HADES". Only counts when it is everything that was said.
        "sound_alikes": ["here it is", "hey here it is", "okay here it is", "hey this", "i hear this"],
        "require_prefix": False,        # True: only "hey/ok HADES" wakes it, not "HADES" alone
        "openwakeword_model": "",       # path to a custom hey_hades.onnx; empty = built-in "hey_jarvis"
        "threshold": 0.5,
    },
    "audio": {
        "device": -1,                   # -1 = system default microphone
        "min_rms": 0.006,               # raise if background noise keeps triggering, lower for quiet mics
        "silence_s": 0.8,
        "max_command_s": 15.0,
        "start_timeout_s": 6.0,
    },
    "stt": {
        "model": "small.en",            # commands: tiny.en / base.en / small.en / medium.en (more accurate, slower)
        "wake_model": "base.en",        # spots "Hey HADES" in every burst of sound: keep it fast
        "device": "cpu",
        "compute_type": "int8",
        "language": "en",
        "beam_size": 2,                 # for commands: higher = a little more accurate, a little slower
        "cpu_threads": 0,               # 0 = automatic
        "vocabulary": [],               # names, places and words Whisper should expect, e.g. ["Chennai"]
    },
    "llm": {
        "provider": "ollama",           # "ollama" or "none" (simple commands only)
        "host": "http://localhost:11434",
        "model": "qwen2.5:3b",
        "vision_model": "llava",
        "timeout_s": 120,
        "num_ctx": 8192,                # context window in tokens: fits the tool list plus a web page
        "history_turns": 6,
        "prefer_rules": True,           # handle simple commands instantly, use the LLM for the rest
    },
    "tts": {
        "engine": "auto",               # "auto" (Piper if a voice is installed), "piper" or "sapi"
        "piper_voice": "en_US-ryan-medium",  # a voice in data\voices, or a path to an .onnx file
        "voice": "",                    # Windows (SAPI) voice: part of its name, e.g. "David" or "Zira"
        "rate": 1,                      # -10 .. 10
        "volume": 100,
    },
    "hotkeys": {
        "talk": "ctrl+alt+h",           # push-to-talk: listen for a command now, no wake word
        "type": "ctrl+alt+k",           # open a box to type a command
    },
    "web": {
        "browser": "default",           # "default", "chrome", "edge", "firefox", "brave"
        "engine": "system",             # "system": your normal browser; "playwright": a HADES-controlled
                                        # browser (pip install -r requirements-browser.txt)
        "playwright_channel": "msedge", # installed browser Playwright drives: "msedge" or "chrome"
    },
    "email": {
        "provider": "gmail",            # "gmail", "outlook", "outlook work", or "default" (Windows mail app)
        "gmail_account": 0,             # which signed-in Google account: 0 = first
    },
    "paths": {
        "screenshots": "",              # empty = Pictures\HADES
        "search_roots": [],             # empty = your user folders plus other fixed drives
        "max_search_s": 8.0,
    },
    "memory": {
        "log_history": False,           # store commands you give so HADES can learn frequent ones
    },
}


def _merge(base: dict, over: dict) -> dict:
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


def load_config(path: str | Path | None = None) -> dict:
    """Defaults, then config.toml, then config.local.toml (your personal settings: names,
    vocabulary, devices. It is git-ignored, so it never ends up in the repository)."""
    cfg = copy.deepcopy(DEFAULTS)
    p = Path(path) if path else ROOT / "config.toml"
    for f_path in (p, p.with_name("config.local.toml")):
        if f_path.exists():
            with open(f_path, "rb") as f:
                _merge(cfg, tomllib.load(f))
    DATA_DIR.mkdir(exist_ok=True)
    return cfg
