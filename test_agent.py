"""Offline tests. All desktop actions and model replies are simulated."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from io import BytesIO
from types import SimpleNamespace

import main
import brain
import config
import executor
import perception
from PIL import Image

SETTINGS = {"base_url": "http://localhost:1234/v1", "api_key": "", "model": "mock"}
STEP = dict(thought="Explore | Checking tool", hypothesis="A menu opens", action="click",
            element_id=1, text=None, keys=None, new_learning=None)


def frame(color=0, name="editor"):
    return perception.Frame(9, name, b"test", {1: (10, 12, "File", "Button")},
                            Image.new("L", (160, 90), color), 1, False)


class AgentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.memory = main.Memory(self.base)
        self.ctrl = main.Controls()
        self.agent = main.Agent(SETTINGS, self.ctrl, self.memory, "Explore")
        self.agent.active.set()

    def test_parser(self):
        fence = chr(96)*3
        response = fence + "JSON\n" + json.dumps(dict(STEP, element_id="1")) + "\n" + fence
        self.assertEqual(brain.parse(response), STEP)
        for field, value in [("action", "drag"), ("element_id", True), ("element_id", None),
                             ("element_id", 1.5), ("thought", 123), ("keys", [2]),
                             ("action", "hotkey"), ("action", "type"), ("action", "scroll")]:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                brain.parse(json.dumps(dict(STEP, **{field: value})))

    def test_retry_and_rulebook(self):
        token = Mock()
        token.is_set.return_value = False
        token.wait.return_value = False
        reply = {"choices": [{"message": {"content": json.dumps(STEP)}}]}
        responses = [HTTPError("", c, "busy", {}, None) for c in (429, 503, 503, 429)]
        responses.append(BytesIO(json.dumps(reply).encode()))
        rules = "x" * 10000 + "\nLast rule"
        with patch("brain.urlopen", side_effect=responses) as post:
            self.assertEqual(brain.decide(SETTINGS, frame(), rules, {}, token), STEP)
            for call in post.call_args_list:
                req = call.args[0]
                self.assertEqual(req.full_url, "http://localhost:1234/v1/chat/completions")
                self.assertIn(rules, json.loads(req.data)["messages"][0]["content"])
        self.assertEqual([c.args[0] for c in token.wait.call_args_list], [2, 4, 8, 15])

    def test_config(self):
        with patch("builtins.input", side_effect=[SETTINGS["base_url"], "mock"]), \
                patch("getpass.getpass", return_value=""):
            self.assertEqual(config.load_config(self.base), SETTINGS)
        self.assertEqual(config.load_config(self.base), SETTINGS)

    def test_slow_cached_results_and_nested_targets(self):
        # Reproduce a provider that consumes the 155 ms budget before returning
        # its first, unnamed pane. Its child is the first useful foreground mark.
        clock = [0.]
        def node(kind, name, children=()):
            def fetch(scope, condition, cache):
                self.assertEqual(scope, 2)
                clock[0] += .329
                return SimpleNamespace(Length=len(children), GetElement=children.__getitem__)
            return SimpleNamespace(
                CachedBoundingRectangle=SimpleNamespace(left=1, top=5, right=45, bottom=16),
                CachedIsOffscreen=False, CachedName=name, CachedControlType=kind,
                FindAllBuildCache=fetch)
        button = node(50000, "OK")
        pane = node(50033, "", [button])
        active = SimpleNamespace(Element=node(50032, "App", [pane]))
        with patch("perception._AutomationClient"), patch("perception.foreground", return_value=9), \
                patch("perception.user32") as win, patch("perception.perf_counter", side_effect=lambda:clock[0]), \
                patch("perception.uiautomation.GetForegroundControl", return_value=active):
            win.FindWindowW.return_value = 0
            regions, _ = perception._walk([dict(left=0, top=0, width=100, height=90)], 5, .155)
        self.assertEqual(regions, [((1, 5, 45, 16), "OK", "ButtonControl")])

    def test_no_marks_or_stale_target(self):
        empty = frame()
        empty.elements.clear()
        def response(step):
            return BytesIO(json.dumps({"choices":[{"message":{"content":json.dumps(step)}}]}).encode())
        key = dict(STEP, action="hotkey", keys=["win", "r"])
        with patch("brain.urlopen", side_effect=[response(STEP), response(key)]) as post:
            with self.assertRaisesRegex(ValueError, "Target absent"):
                brain.decide(SETTINGS, empty, "", {}, self.agent.cancel)
            self.assertIsNone(brain.decide(SETTINGS, empty, "", {}, self.agent.cancel)["element_id"])
            self.assertIn("NO numbered controls", json.loads(post.call_args.args[0].data)["messages"][0]["content"])

    def test_focus_changed_after_typing(self):
        browser = frame(255, "browser")
        browser.hwnd = 11
        steps = [dict(STEP, action="type", text="Test", element_id=None),
                 dict(STEP, action="done", element_id=None, new_learning="Unverified")]
        with patch("perception.capture", side_effect=[frame(), browser]), \
                patch("perception.foreground", side_effect=[9,9,11,11]), \
                patch("main.request", side_effect=steps), patch("executor.execute") as act:
            self.agent.step(self.agent.cancel)
            self.agent.step(self.agent.cancel)
        self.assertEqual(act.call_count, 1)
        self.assertEqual(self.ctrl.events.get_nowait(), "OPEN_MENTOR")
        self.assertIn("Unable to verify typing", self.agent.error)
        self.assertEqual(self.memory.read("editor")[1], "")

    def test_memory(self):
        self.memory.teach("Remember the toolbar.")
        self.memory.record("editor", "File\nopens a menu.")
        self.memory.record("editor", "File opens a menu.")
        rules, notes = main.Memory(self.base).read("editor")
        self.assertIn("Remember the toolbar.", rules)
        self.assertEqual(notes.count("File opens a menu."), 1)
        self.assertNotEqual(self.memory.app_file("human_rules"), self.memory.rules)

    def test_virtual_screen(self):
        image = Image.new("RGB", (200, 100))
        marks = perception.mark(image, [((-200, -50, -100, 30), "X", "Button")], (-200, -50))
        self.assertEqual(marks, {1: (-150, -10, "X", "Button")})
        self.assertIsNotNone(image.getbbox())

    def test_actions(self):
        with patch("executor.gui") as gui, patch("executor.keyboard") as keys:
            for action, method in (("click", "click"), ("double_click", "doubleClick"),
                                   ("right_click", "rightClick")):
                executor.execute(dict(STEP, action=action), frame().elements, lambda: False)
                getattr(gui, method).assert_called_once_with(10, 12)
            executor.execute(dict(STEP, action="hotkey", keys=["win", "r"]), frame().elements, lambda: False)
            gui.hotkey.assert_called_once_with("win", "r")
            executor.execute(dict(STEP, action="type", text="漢"), frame().elements, lambda: False)
            keys.write.assert_called_once_with("漢", exact=True)
            executor.execute(dict(STEP, action="scroll", text="-2"), frame().elements, lambda: False)
            gui.scroll.assert_called_once_with(-240)
            with self.assertRaises(ValueError):
                executor.execute(STEP, {}, lambda: False)
            with self.assertRaises(brain.Interrupted):
                executor.execute(STEP, frame().elements, lambda: True)

    def test_interrupt_invalidates_inflight_reply(self):
        def interrupt(*args):
            self.ctrl.interrupt()
            self.assertTrue(self.ctrl.pause_event.is_set())
            self.assertEqual(self.ctrl.events.get_nowait(), "OPEN_MENTOR")
            self.agent.pause()
            self.agent.resume("Explore Paint", True)
            return STEP
        with patch("perception.capture", return_value=frame()), patch("perception.foreground", return_value=9), \
                patch("main.request", side_effect=interrupt), patch("executor.execute") as act:
            with self.assertRaises(brain.Interrupted):
                self.agent.step(self.agent.cancel)
            act.assert_not_called()
            self.assertEqual(self.agent.goal, "Explore Paint")
            self.assertIn(self.agent.mentor, self.memory.read("Paint")[0])

    def test_observation_and_reflection(self):
        step = dict(STEP, new_learning="File opens a menu.")
        with patch("perception.capture", side_effect=[frame(), frame(), frame(255, "viewer")]), \
                patch("perception.foreground", return_value=9), patch("main.request", return_value=step), \
                patch("executor.execute"):
            for _ in range(2):
                self.agent.step(self.agent.cancel)
                self.assertEqual(self.memory.read("editor")[1], "")
            self.agent.step(self.agent.cancel)
            self.assertIn("File opens a menu.", self.memory.read("editor")[1])
            self.assertEqual(self.memory.read("viewer")[1], "")

    def test_mentor_popup(self):
        root = main.tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        host = main.Mentor(root, self.agent)
        with patch("perception.foreground", return_value=None):
            thread = threading.Thread(target=self.ctrl.interrupt)
            thread.start()
            thread.join()
            host.poll()
            root.update()
            self.assertFalse(self.agent.active.is_set())
            self.assertTrue(host.popup.attributes("-topmost"))
            host.entry.insert(0, "Task: Learn the menu")
            host.entry.event_generate("<Return>")
            root.update()
            self.assertIsNone(host.popup)
            self.assertTrue(self.agent.active.is_set())
            self.assertEqual(self.agent.goal, "Task: Learn the menu")


if __name__ == "__main__":
    unittest.main()
