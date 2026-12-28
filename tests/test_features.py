"""Tests for the microphone fallback, push-to-talk, hotkeys, page tools and voices
(no microphone, speakers, browser or LLM needed).

    python -m unittest discover -s tests -v
"""
import sys
import threading
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hades.audio import FRAME, SAMPLE_RATE, Microphone, candidates, to_mono_16k  # noqa: E402
from hades.hotkeys import parse_hotkey  # noqa: E402
from hades.rules import parse  # noqa: E402
from hades.tools.pages import READ_ALOUD, readable  # noqa: E402
from hades.wake import WakeMatcher, WhisperWakeDetector  # noqa: E402


def steps(text):
    plan = parse(text)
    assert plan is not None, f"no plan for {text!r}"
    return [(a.tool, a.args) for a in plan.actions]


class AudioTest(unittest.TestCase):
    def test_resampling_keeps_frame_size_and_level(self):
        for rate in (16000, 44100, 48000, 32000, 22050):
            n = FRAME * rate // SAMPLE_RATE
            t = np.arange(n) / rate
            tone = (0.5 * np.sin(2 * np.pi * 300 * t)).astype(np.float32)
            stereo = np.stack([tone, tone], axis=1)
            out = to_mono_16k(stereo, rate)
            self.assertEqual(out.dtype, np.float32)
            self.assertLessEqual(abs(len(out) - FRAME), 1, rate)
            self.assertAlmostEqual(float(np.sqrt(np.mean(out ** 2))), 0.5 / np.sqrt(2), delta=0.03)

    def test_device_order_skips_loopback_and_prefers_real_mics(self):
        hosts = [{"name": "MME"}, {"name": "Windows DirectSound"}, {"name": "Windows WASAPI"},
                 {"name": "Windows WDM-KS"}]
        devs = [
            {"name": "Microsoft Sound Mapper - Input", "hostapi": 0, "max_input_channels": 2},
            {"name": "Microphone Array (Realtek)", "hostapi": 0, "max_input_channels": 2},
            {"name": "Speakers", "hostapi": 0, "max_input_channels": 0},
            {"name": "Microphone Array (Realtek)", "hostapi": 1, "max_input_channels": 2},
            {"name": "Microphone Array (Realtek)", "hostapi": 2, "max_input_channels": 2},
            {"name": "Stereo Mix (Realtek)", "hostapi": 3, "max_input_channels": 2},
            {"name": "Microphone (Realtek HD)", "hostapi": 3, "max_input_channels": 2},
        ]
        order = candidates(devs, hosts, default=1, wanted=None)
        self.assertEqual(order[0], 1)                  # the Windows default first
        self.assertNotIn(2, order)                     # not an input
        self.assertNotIn(5, order)                     # stereo mix records the speakers
        self.assertLess(order.index(4), order.index(3))  # WASAPI before DirectSound
        self.assertLess(order.index(1), order.index(0))  # a real mic before the sound mapper
        self.assertEqual(candidates(devs, hosts, default=1, wanted=6)[0], 6)  # the configured one first

    def test_muted_microphone_is_noticed(self):
        from hades.audio import SILENT_AFTER_S

        mic = Microphone()
        mic._stream = object()  # pretend it's open
        zeros = np.zeros((FRAME, 1), dtype=np.float32)
        for _ in range(int(SILENT_AFTER_S / (FRAME / SAMPLE_RATE)) + 1):
            mic._callback(zeros, FRAME, None, None)
        self.assertTrue(mic.silent)
        self.assertFalse(mic.has_sound)
        room = (np.random.default_rng(1).normal(0, 0.003, (FRAME, 1))).astype(np.float32)
        mic._callback(room, FRAME, None, None)
        self.assertFalse(mic.silent)
        self.assertTrue(mic.has_sound)

    def test_push_to_talk_interrupts_waiting(self):
        ev = threading.Event()
        mic = Microphone(interrupt=ev)
        ev.set()
        self.assertIsNone(mic.record_utterance(start_timeout=None))  # returns at once instead of waiting forever
        det = WhisperWakeDetector(mic, transcriber=None, matcher=WakeMatcher(["hades"]))
        self.assertEqual(det.wait(), "")


class HotkeyTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_hotkey("ctrl+alt+h"), (0x2 | 0x1, ord("H")))
        self.assertEqual(parse_hotkey("Win + Shift + Space"), (0x8 | 0x4, 0x20))
        self.assertEqual(parse_hotkey("ctrl+f12"), (0x2, 0x7B))
        self.assertEqual(parse_hotkey("f9"), (0, 0x78))  # function keys may stand alone

    def test_rejects_unusable(self):
        for bad in ("", "h", "ctrl+alt", "hyper+h", "ctrl+nosuchkey"):
            with self.assertRaises(ValueError, msg=bad):
                parse_hotkey(bad)


class PageRulesTest(unittest.TestCase):
    def test_read_page(self):
        for text in ("summarize this page", "Summarise this article for me", "what is this page about?",
                     "read this email", "give me a summary of this page", "read it out loud",
                     "what does this document say", "explain this page in simple words"):
            self.assertEqual(steps(text)[0][0], "read_page", text)
            question = steps(text)[0][1]["question"].lower()
            self.assertTrue(text.lower().startswith(question), (text, question))  # filler like "for me" dropped

    def test_existing_phrases_unchanged(self):
        self.assertEqual(steps("read my email"), [("open_email", {})])
        self.assertEqual(steps("what's in my downloads"), [("list_folder", {"path": "downloads"})])
        self.assertEqual(steps("type hello world"), [("type_text", {"text": "hello world"})])
        self.assertEqual(steps("explain what is displayed on my screen")[0][0], "describe_screen")

    def test_fill(self):
        self.assertEqual(steps("type cheap flights in the search box"),
                         [("fill_field", {"field": "search", "text": "cheap flights"})])
        self.assertEqual(steps("fill the email field with rahul at gmail dot com"),
                         [("fill_field", {"field": "email", "text": "rahul@gmail.com"})])
        self.assertEqual(steps("fill in first name with David and click next"),
                         [("fill_field", {"field": "first name", "text": "David"}), ("click_on", {"name": "next"})])
        self.assertEqual(steps("open notepad and type hello")[-1], ("type_text", {"text": "hello"}))

    def test_read_aloud_detection(self):
        self.assertTrue(READ_ALOUD.match("read it out loud"))
        self.assertTrue(READ_ALOUD.match("read this page"))
        self.assertFalse(READ_ALOUD.match("summarize this page"))

    def test_readable_skips_menus(self):
        text = "Home\nNews\nSign in\nThe quick brown fox jumps over the lazy dog today.\nShare\n" \
               "It was the best of times, it was the worst of times."
        out = readable(text)
        self.assertTrue(out.startswith("The quick brown fox"))
        self.assertNotIn("Sign in", out)
        self.assertLessEqual(len(readable("word " * 1000, limit=200)), 204)


class CorrectionTest(unittest.TestCase):
    def test_rules(self):
        p = parse("no, I said open notepad")
        self.assertEqual((p.meta, p.detail["right"]), ("correct", "open notepad"))
        p = parse("It's not visual, visual command. It's Arjun Mehta.")
        self.assertEqual(p.meta, "correct")
        self.assertEqual(p.detail["wrong"].lower(), "visual, visual command")
        self.assertEqual(p.detail["right"].lower(), "arjun mehta")
        self.assertEqual(parse("I meant Chennai").detail["right"], "Chennai")
        self.assertNotEqual(parse("it is changing it") and parse("it is changing it").meta, "correct")

    def test_substitute(self):
        from hades.assistant import substitute

        self.assertEqual(substitute("Compose a mail to visual visual command 2 0 2 4 at gmail.com",
                                    "visual, visual command", "arjun mehta"),
                         "Compose a mail to arjun mehta 2 0 2 4 at gmail.com")
        self.assertEqual(substitute("How is weather in chenai?", "chenai", "Chennai"), "How is weather in Chennai?")
        self.assertIsNone(substitute("open notepad", "spotify music", "chrome"))

    def test_main_arg(self):
        from hades.assistant import main_arg
        from hades.plan import Action

        self.assertEqual(main_arg(Action("google_search", {"query": "weather in chenai", "browser": "chrome"})),
                         "query")
        self.assertIsNone(main_arg(Action("screenshot", {})))


class DraftTest(unittest.TestCase):
    def test_rules(self):
        self.assertEqual(steps("type the subject, rejecting offer"),
                         [("edit_draft", {"part": "subject", "text": "Rejecting offer"})])
        self.assertEqual(steps("subject rejecting offer"),
                         [("edit_draft", {"part": "subject", "text": "Rejecting offer"})])
        self.assertEqual(steps("the message is I won't be joining"),
                         [("edit_draft", {"part": "body", "text": "I won't be joining."})])
        self.assertEqual(steps("write in the message thanks for the offer"),
                         [("edit_draft", {"part": "body", "text": "Thanks for the offer."})])
        # composing is unchanged
        self.assertEqual(steps("compose a mail to rahul")[0][0], "compose_email")
        self.assertEqual(steps("write a mail to rahul")[0][0], "compose_email")

    def test_open_draft_redirects_compose_without_recipient(self):
        import time as _time

        from hades.assistant import Hades
        from hades.plan import Action, Plan

        h = Hades.__new__(Hades)  # only what _with_draft needs
        h.ctx = type("C", (), {"state": {"draft": {"to": ["rahul"], "at": _time.time()}}})()
        plan = h._with_draft(Plan(actions=[Action("compose_email", {"body": "See you soon."})]))
        self.assertEqual([(a.tool, a.args) for a in plan.actions],
                         [("edit_draft", {"part": "body", "text": "See you soon."})])
        plan = h._with_draft(Plan(actions=[Action("compose_email", {"to": "priya", "body": "Hi"})]))
        self.assertEqual(plan.actions[0].tool, "compose_email")  # a recipient means a new email
        h.ctx.state["draft"]["at"] = 0
        plan = h._with_draft(Plan(actions=[Action("compose_email", {"body": "Hi"})]))
        self.assertEqual(plan.actions[0].tool, "compose_email")  # an old draft doesn't count


class EmailAddressTest(unittest.TestCase):
    def test_misheard_domains_and_digits(self):
        from hades.tools.email_tools import resolve_recipients, spoken_email

        self.assertEqual(spoken_email("ArjunMehta2024 at Genium.com."), "arjunmehta2024@gmail.com")
        self.assertEqual(spoken_email("arjun mehta, 2, 0, 2, 4 at gmail dot com"), "arjunmehta2024@gmail.com")
        self.assertEqual(spoken_email("rahul at gmial dot com"), "rahul@gmail.com")
        self.assertEqual(spoken_email("ab12 at college.ac.in"), "ab12@college.ac.in")      # other domains untouched
        self.assertEqual(spoken_email("hr at infosys dot com"), "hr@infosys.com")
        from hades.tools.email_tools import clean_body

        body = "Dear [Recipient's Name],\n\nI won't be joining.\n\nBest regards,\n[Your Name]"
        self.assertEqual(clean_body(body, ["rahul"]), "Hi Rahul,\n\nI won't be joining.\n\nBest regards,")
        self.assertTrue(clean_body(body).startswith("Hello,"))
        ctx = type("C", (), {"memory": None})()
        self.assertEqual(resolve_recipients(ctx, "Arjun Mehta, 2, 0, 2, 4 at Genium.com"),
                         [("arjunmehta2024@gmail.com", "arjunmehta2024@gmail.com")])


class SpeechTest(unittest.TestCase):
    def test_noise_filter(self):
        from hades.stt import noise

        for junk in ("BAM! BAM! BAM! BAM!", "It is.", "you", "Thank you."):
            self.assertTrue(noise(junk), junk)
        for real in ("yes yes", "okay", "open notepad", "no"):
            self.assertFalse(noise(real), real)

    def test_accurate_model_rereads_the_command(self):
        class Mic:
            def interrupted(self): return False
            def record_utterance(self, **kw): return np.zeros(16000, dtype=np.float32)

        class Fake:
            def __init__(self, text): self.text = text
            def transcribe(self, audio, hotwords="HADES"): return self.text

        m = WakeMatcher(["hades"])
        fast, good = Fake("Hey Hades, compose a mail to visual"), Fake("Hey HADES, compose a mail to Arjun.")
        self.assertEqual(WhisperWakeDetector(Mic(), fast, m, accurate=good).wait(), "compose a mail to Arjun.")
        # the accurate model missed the wake phrase: drop the same number of words
        good.text = "Hey this, compose a mail to Arjun."
        self.assertEqual(WhisperWakeDetector(Mic(), fast, m, accurate=good).wait(), "compose a mail to Arjun.")
        # without an accurate model, the fast text is used
        self.assertEqual(WhisperWakeDetector(Mic(), fast, m).wait(), "compose a mail to visual")


class VoiceTest(unittest.TestCase):
    def test_muted_speaker_prints_only(self):
        from hades.tts import Speaker

        s = Speaker(mute=True)
        self.assertEqual(s.voice_name, "(muted)")
        s.say("hello")  # must not raise

    def test_missing_piper_voice(self):
        from hades.tts import piper_model_path

        self.assertIsNone(piper_model_path("xx_XX-nobody-low"))


if __name__ == "__main__":
    unittest.main()
