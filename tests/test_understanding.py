"""Tests for command understanding, wake phrase matching and memory (no mic or LLM needed).

    python -m unittest discover -s tests -v
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hades.memory import Memory  # noqa: E402
from hades.rules import parse  # noqa: E402
from hades.wake import WakeMatcher  # noqa: E402

ALIASES = ["hades", "haydes", "hadis", "hadys", "hadies", "hadez", "heydis", "hey dis"]


def steps(text):
    plan = parse(text)
    assert plan is not None, f"no plan for {text!r}"
    return [(a.tool, a.args) for a in plan.actions]


class RulesTest(unittest.TestCase):
    def test_examples_from_the_brief(self):
        self.assertEqual(steps("open VS Code"), [("open_app", {"name": "VS Code"})])
        self.assertEqual(steps("Search Google for artificial intelligence notes."),
                         [("google_search", {"query": "artificial intelligence notes"})])
        self.assertEqual(steps("Create a Python file on my desktop."),
                         [("create_file", {"name": "script.py", "location": "desktop"})])
        self.assertEqual(steps("Find my project folder."),
                         [("find_files", {"name": "project", "kind": "folder"})])
        self.assertEqual(steps("Take a screenshot."), [("screenshot", {})])
        self.assertEqual(steps("Explain what is displayed on my screen.")[0][0], "describe_screen")

    def test_multi_step_drops_redundant_browser(self):
        self.assertEqual(steps("open YouTube and play my favourite song"),
                         [("youtube_play", {"query": "my favourite song"})])
        self.assertEqual(steps("Open Chrome and search for today's news"),
                         [("google_search", {"query": "today's news", "browser": "chrome"})])
        self.assertEqual(steps("open notepad and then type hello world"),
                         [("open_app", {"name": "notepad"}), ("wait", {"seconds": 2}),
                          ("type_text", {"text": "hello world"})])

    def test_no_split_inside_free_text(self):
        self.assertEqual(steps("search google for salt and pepper"),
                         [("google_search", {"query": "salt and pepper"})])
        self.assertEqual(steps("type hello and goodbye"), [("type_text", {"text": "hello and goodbye"})])
        self.assertEqual(steps("play tom and jerry"), [("youtube_play", {"query": "tom and jerry"})])

    def test_sites_folders_and_apps(self):
        self.assertEqual(steps("open youtube"), [("open_website", {"site": "youtube"})])
        self.assertEqual(steps("open github.com"), [("open_website", {"site": "github.com"})])
        self.assertEqual(steps("open my downloads folder"), [("open_path", {"path": "downloads"})])
        self.assertEqual(steps("open the hades folder"),
                         [("find_files", {"name": "hades", "kind": "folder", "open_first": True})])
        self.assertEqual(steps("close chrome"), [("close_app", {"name": "chrome"})])
        self.assertEqual(steps("open the second one"), [("open_path", {"path": "second"})])

    def test_find_vs_web_search(self):
        self.assertEqual(steps("search for my resume")[0], ("find_files", {"name": "resume", "kind": "any"}))
        self.assertEqual(steps("search for cheap flights")[0][0], "google_search")

    def test_memory_and_status(self):
        self.assertEqual(steps("remember that my favourite song is Believer"),
                         [("remember", {"key": "my favourite song", "value": "Believer"})])
        self.assertEqual(steps("what's my favourite song"), [("recall", {"key": "favourite song"})])
        self.assertEqual(steps("what time is it"), [("system_status", {"what": "time"})])
        self.assertEqual(steps("can you turn up the volume please"), [("volume", {"action": "up", "steps": 5})])

    def test_meta_and_unknown(self):
        self.assertEqual(parse("goodbye").meta, "sleep")
        self.assertEqual(parse("shut down HADES").meta, "exit")
        self.assertEqual(parse("close chrome").actions[0].tool, "close_app")
        self.assertEqual(parse("never mind").meta, "cancel")
        self.assertIsNone(parse("how far away is the moon"))

    def test_risky_power(self):
        self.assertEqual(steps("shut down the computer"), [("power", {"action": "shutdown"})])


class EmailAndClickTest(unittest.TestCase):
    def test_email_rules(self):
        self.assertEqual(steps("open my email"), [("open_email", {})])
        self.assertEqual(steps("compose a mail to Rahul about the meeting saying I'll be 10 minutes late"),
                         [("compose_email", {"to": "Rahul", "subject": "The meeting",
                                             "body": "I'll be 10 minutes late"})])
        self.assertEqual(steps("email priya"), [("compose_email", {"to": "priya"})])
        self.assertEqual(steps("send it"), [("send_email", {})])
        self.assertEqual(steps("save Rahul's email as rahul dot sharma at gmail dot com"),
                         [("save_contact", {"name": "Rahul", "email": "rahul dot sharma at gmail dot com"})])
        self.assertIsNone(parse("write a mail to Rahul asking for leave tomorrow"))  # LLM writes this one
        self.assertIsNone(parse("send a message to mom on whatsapp"))

    def test_spoken_email(self):
        from hades.tools.email_tools import spoken_email

        self.assertEqual(spoken_email("rahul dot sharma at gmail dot com"), "rahul.sharma@gmail.com")
        self.assertEqual(spoken_email("john underscore doe at the rate yahoo dot co dot in"), "john_doe@yahoo.co.in")
        self.assertEqual(spoken_email("Priya@Outlook.com."), "priya@outlook.com")
        self.assertIsNone(spoken_email("rahul"))

    def test_contacts(self):
        with tempfile.TemporaryDirectory() as d:
            mem = Memory(Path(d) / "t.db")
            mem.add_contact("Rahul Sharma's", "rahul@x.com")
            self.assertEqual(mem.find_contact("rahul"), ("rahul sharma", "rahul@x.com"))
            self.assertEqual(mem.find_contact("my Rahul Sharma")[1], "rahul@x.com")
            self.assertIsNone(mem.find_contact("priya"))
            mem.db.close()

    def test_clicks_keys_sites(self):
        self.assertEqual(steps("click on compose"), [("click_on", {"name": "compose"})])
        self.assertEqual(steps("press the send button"), [("click_on", {"name": "send"})])
        self.assertEqual(steps("press enter"), [("press_keys", {"keys": "enter"})])
        self.assertEqual(steps("select all and copy"), [("press_keys", {"keys": "ctrl+a"}), ("press_keys", {"keys": "ctrl+c"})])
        self.assertEqual(steps("close this tab"), [("press_keys", {"keys": "ctrl+w"})])
        self.assertEqual(steps("double click"), [("mouse_click", {"button": "left", "clicks": 2})])
        self.assertEqual(steps("open the flipkart website"), [("open_website", {"site": "flipkart"})])
        self.assertEqual(steps("open flipkart and search for headphones"),
                         [("search_site", {"site": "flipkart", "query": "headphones"})])
        self.assertEqual(steps("search amazon for a laptop stand"),
                         [("search_site", {"site": "amazon", "query": "a laptop stand"})])
        self.assertEqual(steps("search for pizza on google")[0][0], "google_search")
        self.assertEqual(steps("search for my resume on my computer")[0][0], "find_files")

    def test_refine_waits_before_clicking(self):
        from hades.plan import Action, Plan, refine

        p = refine(Plan(actions=[Action("open_website", {"site": "gmail"}), Action("focus_app", {"name": "Gmail"}),
                                 Action("click_on", {"name": "Compose"})]))
        self.assertEqual([a.tool for a in p.actions], ["open_website", "wait", "click_on"])


class WakeTest(unittest.TestCase):
    def test_wake_phrases(self):
        m = WakeMatcher(ALIASES)
        self.assertEqual(m.match("Hey HADES, open VS Code."), "open VS Code.")
        self.assertEqual(m.match("Hey, Hades."), "")
        self.assertEqual(m.match("Okay Haydes take a screenshot"), "take a screenshot")
        self.assertIsNone(m.match("I had a shower"))
        self.assertIsNone(m.match("the shades are down"))

    def test_require_prefix(self):
        m = WakeMatcher(ALIASES, require_prefix=True)
        self.assertIsNone(m.match("Hades is a Greek god"))
        self.assertEqual(m.match("hey hades what time is it"), "what time is it")


class RealSpeechTest(unittest.TestCase):
    """Phrases taken from a real session's log."""

    def test_maps_and_current_tab(self):
        self.assertEqual(steps("Search Sarat City Mall in Google Maps."),
                         [("search_site", {"site": "Google Maps", "query": "Sarat City Mall"})])
        self.assertEqual(steps("search for hotels in Goa"), [("google_search", {"query": "hotels in Goa"})])
        self.assertEqual(steps("look up pizza on google"), [("google_search", {"query": "pizza"})])
        self.assertEqual(steps("type and search Sarath city mall in current tab."),
                         [("press_keys", {"keys": "ctrl+l"}), ("type_text", {"text": "Sarath city mall"}),
                          ("press_keys", {"keys": "enter"})])

    def test_spelling_and_addresses(self):
        self.assertEqual(steps("type caps H caps E small V, 4")[0][1], {"text": "HEv4"})
        self.assertEqual(steps("spell h e l l o")[0][1], {"text": "hello"})
        self.assertEqual(steps("Now just type in 2 ab 3 0 1 3 at example dot in.")[0][1], {"text": "2ab3013@example.in"})
        for plain in ("meet me at example dot com", "I am at example dot com", "a small dog", "see you at 5"):
            self.assertEqual(steps("type " + plain)[0][1], {"text": plain})

    def test_erase_dictate_accounts(self):
        self.assertEqual(steps("Erase in current tab."), [("erase_text", {"what": "all"})])
        self.assertEqual(steps("erase that"), [("erase_text", {"what": "last"})])
        self.assertIsNone(parse("delete that"))  # could mean a file
        self.assertEqual(parse("Now type what I'm saying").meta, "dictate")
        both = parse("open notepad and start typing")
        self.assertEqual((both.meta, [a.tool for a in both.actions]), ("dictate", ["open_app"]))
        self.assertEqual(steps("switch accounts in email."), [("switch_email_account", {})])
        self.assertEqual(steps("switch to the second account"), [("switch_email_account", {"number": 2})])

    def test_multi_step_is_not_an_app_name(self):
        self.assertIsNone(parse("open notepad and write a shopping list with milk and eggs"))
        self.assertEqual(steps("open command and conquer")[0][0], "open_app")

    def test_misheard_plans(self):
        from hades.brain import misheard
        from hades.plan import Action

        self.assertTrue(misheard("GEME MAN!", [Action("type_text", {"text": "GEME MAN!"})]))
        self.assertTrue(misheard("Here it is.", [Action("press_keys", {"keys": "enter"})]))
        self.assertFalse(misheard("submit the form", [Action("press_keys", {"keys": "enter"})]))
        self.assertFalse(misheard("write a shopping list", [Action("type_text", {"text": "- milk"})]))

    def test_wake_sound_alikes(self):
        m = WakeMatcher(ALIASES, sound_alikes=["here it is"])
        self.assertEqual(m.match("Here it is."), "")
        self.assertIsNone(m.match("here it is on the table"))
        self.assertIsNone(m.match("It is."))
        self.assertIsNone(WakeMatcher(ALIASES, True, ["here it is"]).match("Here it is."))


class AssistantTest(unittest.TestCase):
    def setUp(self):
        from unittest import mock

        from hades import assistant, config
        from hades.tools import REGISTRY

        self.dir = tempfile.TemporaryDirectory()
        cfg = config.copy.deepcopy(config.DEFAULTS)
        with mock.patch.object(assistant, "DATA_DIR", Path(self.dir.name)), mock.patch.object(assistant, "Speaker"):
            self.h = assistant.Hades(cfg, text_mode=True, mute=True, use_llm=False)
        self.calls = []
        for name in ("type_text", "click_on", "erase_text"):
            patch = mock.patch.object(REGISTRY[name], "func", self.fake(name, REGISTRY[name].func))
            patch.start()
            self.addCleanup(patch.stop)

    def fake(self, name, real):
        import functools

        @functools.wraps(real)
        def run(ctx, **args):
            self.calls.append((name, args))
        return run

    def tearDown(self):
        self.h.memory.db.close()
        self.dir.cleanup()

    def test_clicking_send_asks_first(self):
        asked = []
        self.h.confirm = lambda q: asked.append(q) or False
        self.h.handle("Click Send.")
        self.assertEqual((asked, self.calls), (["Should I click Send?"], []))
        self.h.handle("click compose")
        self.assertEqual((len(asked), self.calls), (1, [("click_on", {"name": "compose"})]))

    def test_dictation(self):
        for said in ("type what I'm saying", "Hello there.", "new line", "open the door", "erase that", "Stop typing."):
            self.h.handle(said)
        self.assertEqual(self.calls, [("type_text", {"text": "Hello there. "}), ("type_text", {"text": "\n"}),
                                      ("type_text", {"text": "open the door "}), ("erase_text", {"what": "last"})])
        self.assertFalse(self.h.dictating)

    def test_wake_phrase_leaves_dictation(self):
        self.h.handle("start dictation")
        self.h.handle("Hey HADES, click compose")
        self.assertEqual(self.calls, [("click_on", {"name": "compose"})])
        self.assertFalse(self.h.dictating)


class MemoryTest(unittest.TestCase):
    def test_remember_resolve_forget(self):
        with tempfile.TemporaryDirectory() as d:
            mem = Memory(Path(d) / "t.db")
            mem.remember("my favourite song", "Believer by Imagine Dragons")
            self.assertEqual(mem.resolve("play my favorite song"), "play Believer by Imagine Dragons")
            self.assertEqual(mem.resolve("favorite song"), "Believer by Imagine Dragons")
            self.assertEqual(mem.resolve("lofi beats"), "lofi beats")
            self.assertEqual(mem.recall("favourite song")[1], "Believer by Imagine Dragons")
            self.assertTrue(mem.forget("my favourite song"))
            self.assertEqual(mem.facts(), {})
            mem.db.close()


if __name__ == "__main__":
    unittest.main()
