"""Background mode: HADES listens with no console window, with a system-tray icon
(Type a command / Push to talk / Pause / Open log / Quit) and automatic restart if the
voice loop crashes. When the microphone can't be opened, HADES keeps running: you can
still type commands, and it retries the microphone quietly in the background."""
from __future__ import annotations

import logging
import os
import threading
import time

from .config import DATA_DIR

log = logging.getLogger(__name__)

MIC_RETRY_S = (15, 30, 60, 120)    # back-off between microphone retries, then every 2 minutes
MIC_RELOG_S = 30 * 60              # repeat the "no microphone" log line at most this often


def _icon_image(state: str = "ok"):
    """state: ok (red ring), paused (grey), nomic (amber)."""
    from PIL import Image, ImageDraw, ImageFont

    ring = {"ok": (220, 40, 40), "paused": (120, 120, 120), "nomic": (230, 150, 30)}.get(state, (220, 40, 40))
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([2, 2, 62, 62], fill=(20, 20, 24), outline=ring, width=5)
    d.text((32, 33), "H", fill=ring, anchor="mm", font=ImageFont.load_default(36))
    return img


def run_background(cfg: dict) -> None:
    import pystray

    from .assistant import Hades
    from .audio import MicrophoneError

    hades = Hades(cfg)
    icon = pystray.Icon("HADES", _icon_image(), "HADES - starting...")
    retry_now = threading.Event()
    keys = cfg.get("hotkeys", {})

    def set_status() -> None:
        if hades.paused:
            state, title = "paused", "HADES - paused"
        elif hades.mic_muted:
            state = "nomic"
            title = "HADES - microphone muted? (mic key / volume)"
        elif hades.mic_error and not hades.listening:
            state = "nomic"
            title = "HADES - no microphone" + (f" (type: {keys['type']})" if keys.get("type") else "")
        elif hades.listening:
            state, title = "ok", 'HADES - say "Hey HADES"' + (f" or {keys['talk']}" if keys.get("talk") else "")
        else:
            state, title = "ok", "HADES - loading..."
        icon.icon = _icon_image(state)
        icon.title = title[:127]  # Windows tooltip limit
        try:
            icon.update_menu()  # re-check which items are enabled or visible
        except Exception:
            pass

    hades.on_status = set_status
    hades.on_notice = lambda text: notify(text)

    def in_thread(fn):
        return lambda _icon=None, _item=None: threading.Thread(target=fn, daemon=True).start()

    def toggle_pause(_icon=None, _item=None) -> None:
        hades.set_paused(not hades.paused)

    def open_log(_icon=None, _item=None) -> None:
        os.startfile(DATA_DIR / "hades.log")

    def retry_mic(_icon=None, _item=None) -> None:
        retry_now.set()
        hades.reopen_mic()  # also when the mic is open but muted

    def quit_hades(_icon=None, _item=None) -> None:
        log.info("quit from tray")
        hades.stop()
        icon.stop()

    def label(text: str, key: str) -> str:
        return f"{text}\t{keys[key]}" if keys.get(key) else text

    icon.menu = pystray.Menu(
        pystray.MenuItem(label("Type a command...", "type"), in_thread(hades.type_command), default=True),
        pystray.MenuItem(label("Push to talk", "talk"), in_thread(hades.push_to_talk),
                         enabled=lambda item: hades.listening),
        pystray.MenuItem(lambda item: "Resume listening" if hades.paused else "Pause listening", toggle_pause),
        pystray.MenuItem("Retry microphone", retry_mic,
                         visible=lambda item: bool(hades.mic_error) or hades.mic_muted),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Open log", open_log),
        pystray.MenuItem("Quit HADES", quit_hades),
    )

    def notify(text: str) -> None:
        try:
            icon.notify(text, "HADES")
        except Exception:
            pass

    def worker() -> None:
        failures = mic_failures = 0
        last_mic_log = 0.0
        hades.start_hotkeys()
        hades.prepare()  # warm up the AI brain even if the microphone isn't working
        while hades.running:
            started = time.monotonic()
            try:
                set_status()
                hades.run_voice()
            except MicrophoneError as e:
                mic_failures += 1
                if mic_failures == 1:
                    log.warning("microphone unavailable: %s\n  %s", e, e.details)
                    notify(f"{e} You can still type commands" + (f" with {keys['type']}." if keys.get("type")
                                                                  else " from the tray icon."))
                    last_mic_log = time.monotonic()
                elif time.monotonic() - last_mic_log > MIC_RELOG_S:
                    log.warning("microphone still unavailable after %d tries", mic_failures)
                    last_mic_log = time.monotonic()
                set_status()
                retry_now.wait(MIC_RETRY_S[min(mic_failures, len(MIC_RETRY_S)) - 1])
                retry_now.clear()
                hades._refresh_audio = True  # look for newly plugged-in microphones too
                continue
            except Exception as e:
                log.exception("voice loop crashed")
                mic_failures = 0  # the microphone did open
                failures = failures + 1 if time.monotonic() - started < 60 else 1
                if failures == 1:
                    notify(f"HADES hit a problem and is restarting: {e}")
                icon.title = "HADES - restarting (check the log)"
                time.sleep(min(60, 5 * failures))  # back off if it keeps failing
                continue
            mic_failures = 0
        icon.stop()

    def setup(icon_) -> None:
        icon_.visible = True
        threading.Thread(target=worker, name="hades-voice", daemon=True).start()

    icon.run(setup=setup)
    log.info("HADES stopped")
    os._exit(0)  # don't wait on the audio thread
