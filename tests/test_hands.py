"""Where typing goes, and what is remembered, against stand-ins."""

import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "softfall"))
from hands import Look, Unsure
from planner import Planner, Talk, recent


def window(typing=None):
    nodes = [{"index": i, "role": "text box", "name": f"Field {i}", "states": ["showing", "editable"]} for i in range(3)]
    return Look({"id": 1, "title": "Page", "app": "Google Chrome"}, 1, 1, nodes, typing)


class Target(unittest.TestCase):
    """Computer Use says which field is which. What the words are, and what was just done, only Softfall knows."""

    one = {"target": 1, "focused": 0, "address_bar": 0, "page_fields": [1]}
    two = {"focused": 0, "address_bar": 0, "page_fields": [1, 2]}

    def test_words_go_to_the_page(self):
        for text in ("Alan Turing", "see you at 4.30 tomorrow"):
            self.assertEqual(window(self.one).field(text)["index"], 1, text)

    def test_an_address_goes_to_the_address_bar(self):
        for text in ("wikipedia.org", "https://a.b/c?d=1", "localhost:8765/form.html"):
            self.assertEqual(window(self.one).field(text)["index"], 0, text)
        self.assertEqual(window({"target": 2, "focused": 2, "address_bar": 0, "page_fields": [1, 2]}).field("wikipedia.org")["index"], 2)

    def test_several_fields_are_a_question_for_the_planner(self):
        with self.assertRaises(Unsure):
            window(self.two).field("hi")

    def test_one_field_in_sight_is_the_one(self):
        def field(typing, *unseen):
            nodes = [{"index": i, "role": "text box", "name": f"Field {i}", "states": ["editable"] + ["showing"] * (i not in unseen)} for i in range(3)]
            return Look({"id": 1, "title": "Page", "app": "Google Chrome"}, 1, 1, nodes, typing).field("hi")

        self.assertEqual(field(self.two, 2)["index"], 1)
        with self.assertRaises(Unsure):
            field(self.one, 1)  # the only one is far down the page
        self.assertIsNone(field({"target": 2, "focused": 2, "address_bar": 0, "page_fields": [1, 2]}, 2))  # its caret is still in it

    def test_a_page_without_fields_leaves_the_address_bar_alone(self):
        look = window({"focused": 0, "address_bar": 0})
        with self.assertRaises(Unsure):
            look.field("hi")
        self.assertEqual(look.field("wikipedia.org")["index"], 0)

    def test_after_a_click_the_old_look_moves_nothing(self):
        look = window(self.two)
        look.stale = True
        self.assertIsNone(look.field("hi"))  # it goes to the caret, wherever that is now

    def test_no_field_leaves_it_to_the_caret(self):
        self.assertIsNone(window().field("hi"))


class Memory(unittest.TestCase):
    def test_recent_steps_reach_the_model_and_old_ones_do_not(self):
        now, asked = time.monotonic(), []
        steps = [(now - 5000, "Clicking Ancient", "Page"), (now - 30, "Typing Dana", "Contact us")]
        brain = SimpleNamespace(conf={"behavior": {"see": False, "instructions": ""}}, log=lambda *_, **__: None, see=window, lit=lambda *_, **__: None, preview=lambda _: None, fresh=threading.Event(), say=self.fail, steps=steps)
        planner = Planner(SimpleNamespace(alive=lambda: None, apps={}, desk={"windows": []}, pause=lambda _: None), brain)
        planner.model = SimpleNamespace(ask=lambda text, *_: asked.append(text) or ['{"do":"done"}'])
        talk = Talk()
        talk.update("Now put the same in the other field", True)
        planner.steps(talk, str, window())
        self.assertIn("Typing Dana", asked[0])
        self.assertIn("Contact us", asked[0])
        self.assertNotIn("Ancient", asked[0])
        self.assertEqual(recent([], now), "")


if __name__ == "__main__":
    unittest.main()
