"""Start HADES.

    python run_hades.py              voice mode: say "Hey HADES, open VS Code"
    python run_hades.py --text       type commands instead of speaking
    python run_hades.py --mic-test   show microphone levels to tune audio.min_rms
    python run_hades.py --voices     list installed text-to-speech voices
    python run_hades.py --get-voice [name]   download a natural Piper voice (default en_US-ryan-medium)
    python run_hades.py --devices    list microphones and speakers
    python run_hades.py --background run hidden with a tray icon
    python run_hades.py --install-startup / --remove-startup
                                     start HADES in the background at login + Start menu entry
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from hades.config import DATA_DIR, ROOT, load_config

PROGRAMS = Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs"
STARTUP_LINK = PROGRAMS / "Startup" / "HADES.lnk"   # starts at login
MENU_LINK = PROGRAMS / "HADES.lnk"                   # search "HADES" in Start to relaunch


def setup_logging(verbose: bool) -> None:
    DATA_DIR.mkdir(exist_ok=True)
    handlers: list[logging.Handler] = [RotatingFileHandler(DATA_DIR / "hades.log", maxBytes=2_000_000,
                                                           backupCount=2, encoding="utf-8")]
    if sys.stdout is not None and verbose:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("faster_whisper").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def single_instance() -> object | None:
    import win32api
    import win32event
    import winerror

    mutex = win32event.CreateMutex(None, False, "Local\\HADES_assistant")
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        return None
    return mutex


def install_startup() -> None:
    import win32com.client

    pythonw = Path(sys.executable).with_name("pythonw.exe")
    shell = win32com.client.Dispatch("WScript.Shell")
    for path in (STARTUP_LINK, MENU_LINK):
        link = shell.CreateShortCut(str(path))
        link.TargetPath = str(pythonw if pythonw.exists() else sys.executable)
        link.Arguments = f'"{ROOT / "run_hades.py"}" --background'
        link.WorkingDirectory = str(ROOT)
        link.Description = "HADES voice assistant"
        link.save()
    print("HADES will start in the background when you log in, "
          "and you can start it any time by searching HADES in the Start menu.")


def get_voice(name: str) -> int:
    """Download a Piper voice into data\\voices (voices: https://rhasspy.github.io/piper-samples/)."""
    import subprocess

    from hades.tts import DEFAULT_PIPER_VOICE, VOICES_DIR, piper_model_path

    name = name or DEFAULT_PIPER_VOICE
    VOICES_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Downloading Piper voice {name} into {VOICES_DIR} ...")
    r = subprocess.run([sys.executable, "-m", "piper_tts.download_voices", "--download-dir", str(VOICES_DIR), name])
    if r.returncode != 0 or piper_model_path(name) is None:
        print("Download failed. Is piper-tts installed (pip install -r requirements.txt), and is the name right?")
        return 1
    print(f'Done. Set  piper_voice = "{name}"  under [tts] in config.toml (engine "auto" or "piper").')
    return 0


def list_devices() -> None:
    import sounddevice as sd

    from hades.audio import LOOPBACK

    hosts = sd.query_hostapis()
    default_in, default_out = sd.default.device
    print("Microphones (set [audio] device = <number> in config.toml):")
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0 and not any(w in d["name"].lower() for w in LOOPBACK):
            mark = "*" if i == default_in else " "
            print(f" {mark}{i:3}  {d['name']}  [{hosts[d['hostapi']]['name']}, {int(d['default_samplerate'])} Hz]")
    print("Speakers:")
    for i, d in enumerate(sd.query_devices()):
        if d["max_output_channels"] > 0:
            mark = "*" if i == default_out else " "
            print(f" {mark}{i:3}  {d['name']}  [{hosts[d['hostapi']]['name']}]")
    print("* = Windows default")


def mic_test(cfg: dict) -> None:
    import time

    from hades.audio import Microphone

    mic = Microphone(device=cfg["audio"]["device"], min_rms=cfg["audio"]["min_rms"])
    mic.start()
    print(f"Using {mic.name}")
    print("Speak, then stay quiet. Ctrl+C to stop.")
    try:
        end = time.monotonic() + 30
        while time.monotonic() < end:
            f = mic.read(1)
            if f is None:
                continue
            level = mic.rms(f)
            speech = mic.is_speech(f)
            bar = "#" * min(60, int(level * 600))
            print(f"\r{level:.4f} thr {mic.threshold:.4f} {'SPEECH' if speech else '      '} {bar:<60}", end="")
    except KeyboardInterrupt:
        pass
    finally:
        mic.stop()
        print()


def main() -> int:
    p = argparse.ArgumentParser(description="HADES voice assistant")
    p.add_argument("--background", action="store_true", help="run hidden with a tray icon (used at login)")
    p.add_argument("--text", action="store_true", help="type commands instead of speaking")
    p.add_argument("--mute", action="store_true", help="print replies without speaking them")
    p.add_argument("--no-llm", action="store_true", help="use only the built-in command rules")
    p.add_argument("--config", help="path to a config.toml")
    p.add_argument("--mic-test", action="store_true")
    p.add_argument("--voices", action="store_true")
    p.add_argument("--get-voice", nargs="?", const="", metavar="NAME", help="download a Piper voice")
    p.add_argument("--devices", action="store_true", help="list microphones and speakers")
    p.add_argument("--say", metavar="TEXT", help="speak TEXT with the configured voice and exit")
    p.add_argument("--install-startup", action="store_true")
    p.add_argument("--remove-startup", action="store_true")
    p.add_argument("-v", "--verbose", action="store_true", help="show the log in the console")
    args = p.parse_args()

    cfg = load_config(args.config)
    setup_logging(args.verbose)

    if args.voices:
        from hades.tts import Speaker

        print("\n".join(Speaker.list_voices()))
        return 0
    if args.get_voice is not None:
        return get_voice(args.get_voice)
    if args.devices:
        list_devices()
        return 0
    if args.say:
        from hades.tts import Speaker

        t = cfg["tts"]
        s = Speaker(t["voice"], t["rate"], t["volume"], engine=t["engine"], piper_voice=t["piper_voice"])
        print(f"[{s.voice_name}]")
        s.say(args.say)
        return 0
    if args.install_startup:
        install_startup()
        return 0
    if args.remove_startup:
        STARTUP_LINK.unlink(missing_ok=True)
        MENU_LINK.unlink(missing_ok=True)
        print("Removed HADES from startup and the Start menu.")
        return 0
    from hades.audio import MicrophoneError

    if args.mic_test:
        try:
            mic_test(cfg)
        except MicrophoneError as e:
            print(e, "\nTried:\n ", e.details, "\nRun  python run_hades.py --devices  to see what Windows reports.")
            return 1
        return 0

    lock = single_instance()
    if lock is None:
        print("HADES is already running.")
        return 1

    if args.background:
        from hades.tray import run_background

        run_background(cfg)
        return 0

    from hades.assistant import Hades

    hades = Hades(cfg, text_mode=args.text, mute=args.mute, use_llm=not args.no_llm)
    try:
        if args.text:
            hades.run_text()
        else:
            while hades.running:  # run_voice returns when it reopens the microphone
                hades.run_voice()
    except KeyboardInterrupt:
        pass
    except MicrophoneError as e:
        logging.warning("microphone unavailable: %s\n  %s", e, e.details)
        print(f"\n{e}\nYou can still use HADES by typing:  python run_hades.py --text")
        return 1
    except Exception:
        logging.exception("HADES crashed")
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
