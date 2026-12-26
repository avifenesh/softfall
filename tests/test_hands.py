"""Where typing goes, and what is remembered, against stand-ins."""

import contextlib
import importlib.util
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "softfall"))
import mac
from computer import Refused, pieces
from hands import COMES, Elsewhere, Hands, Look, Unsure, another
from intent import CMD
from models import Trouble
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


class Typing(unittest.TestCase):
    def test_a_long_text_stays_in_the_window_it_began_in(self):
        for text in ("one two three four " * 12, "the first line\nthe second line"):
            sent, desk = [], {"focus": {"id": 1, "title": "Letter", "app": "TextEdit"}}

            def call(name, sent=sent, desk=desk, **args):
                if args.get("text") != "":  # an empty text only asks about passwords
                    sent.append(args.get("window_id"))
                    desk["focus"] = {"id": 2, "title": "Chat", "app": "Slack"}  # it comes to the front after the first part
                return {"ok": True}

            hands = mac.Hands.__new__(mac.Hands)
            hands.alive = hands.tick = lambda: None
            hands.note = lambda *_, **__: None
            hands.desk, hands.computer = desk, SimpleNamespace(call=call)
            with contextlib.suppress(Trouble):
                hands.type(text, Look(desk["focus"], 1))
            self.assertEqual(set(sent), {1}, text)


    def typing(self, kind, comes=2):
        """Hands that type for real into a stand-in, and what they sent. Another window comes to the front with that many parts typed."""
        sent, letter, chat = [], {"id": 1, "title": "Letter", "app": "TextEdit"}, {"id": 2, "title": "Chat", "app": "Slack"}
        hands = kind.__new__(kind)
        hands.alive = hands.tick = lambda: None
        hands.note, hands.look_now = lambda *_, **__: None, Look(letter)
        hands.desk = {"focus": letter, "windows": [letter, chat]}

        def got(what):
            sent.append(what)
            if len(sent) == comes:
                hands.desk = {"focus": chat, "windows": [letter, chat]}
            return {"ok": True}

        hands.computer = SimpleNamespace(call=lambda name, **args: got(args.get("text", args.get("key"))) if args.get("text") != "" else {"ok": True})
        hands.shell = SimpleNamespace(ask=lambda t, **args: got(args.get("text", "enter")) if t != "secret" else False)
        return hands, sent, letter

    def test_a_text_stops_where_another_window_comes_on_every_desktop(self):
        kinds = [Hands, mac.Hands]  # the first is what GNOME uses
        if importlib.util.find_spec("gi"):
            import linux

            kinds.append(linux.Hands)
        for kind in kinds:
            hands, sent, letter = self.typing(kind)
            with self.assertRaises(Elsewhere):
                hands.type("one\ntwo\nthree", Look(letter, 1))
            self.assertEqual(len(sent), 2, sent)
            if kind is Hands:
                continue
            hands, sent, letter = self.typing(kind)
            with self.assertRaises(Elsewhere):
                hands.type("one two three four " * 12, Look(letter, 1))
            self.assertEqual(len(sent), 2, sent)
            self.assertIsNone(hands.into)  # the next key goes where the keys go

    def test_a_refusal_by_the_mac_helper_is_checked_against_the_window_list(self):
        """It sees another window first, and it refuses as well when a busy app does not say which window has the keys."""
        text = "one two three four " * 12
        for front, typed, error in (("Letter", text, None), (None, text, None), ("Chat", pieces(text)[0], Elsewhere), ("Letter 2", text, None)):
            hands, sent, letter = self.typing(mac.Hands, comes=0)
            hands.changed, hands.apps, hands.front = threading.Condition(), {}, letter
            hands.led, hands.lead = time.monotonic(), (letter, None)
            refused, listed = [], {"Letter": letter, "Letter 2": {**letter, "id": 3, "title": "Letter 2"}, "Chat": {"id": 2, "title": "Chat", "app": "Slack"}}

            def call(name, hands=hands, sent=sent, refused=refused, front=front, listed=listed, **args):
                if name == "list_windows":
                    return {"windows": [{"window_id": w["id"], "title": w["title"], "app": w["app"], "pid": 0, "focused": k == front, "bounds": dict.fromkeys(("x", "y", "width", "height"), 0)} for k, w in listed.items()]}
                if args["text"] and len(sent) == 1 and (args["window_id"] == 1 if front in ("Chat", "Letter 2") else not refused):
                    refused.append(args["text"])
                    raise Refused("That window is not focused. Nothing was sent. Use activate_window first.")
                sent.extend([args["text"]] if args["text"] else [])
                return {"ok": True}

            hands.computer.call = call
            with self.assertRaises(error) if error else contextlib.nullcontext():
                hands.type(text, Look(letter, 1))
            self.assertEqual(("".join(sent), hands.there), (typed, typed), front)
            self.assertEqual(hands.desk["focus"] and hands.desk["focus"]["title"], front)

    def test_a_mac_helper_that_stopped_in_the_middle_gets_only_the_rest(self):
        text = "Ça va 👩🏽‍💻🇮🇱 שָׁלוֹם " + "one two three four " * 8
        half = "Ça va 👩🏽‍💻🇮🇱 שָׁלוֹם on"  # 16 letters, as a person counts them
        window = "That window is not focused. The last ones may have gone elsewhere. Use activate_window first."
        for why, chat, typed, error in ((window, False, text, None), (window, True, half, Elsewhere), ("password field", False, half, Trouble)):
            hands, sent, letter = self.typing(mac.Hands, comes=0)
            hands.changed, hands.apps, hands.front, stopped = threading.Condition(), {}, letter, []

            def call(name, sent=sent, stopped=stopped, why=why, chat=chat, **args):
                if name == "list_windows":
                    return {"windows": [{"window_id": i, "title": t, "app": a, "pid": 0, "focused": (i == 2) == chat, "bounds": dict.fromkeys(("x", "y", "width", "height"), 0)} for i, t, a in ((1, "Letter", "TextEdit"), (2, "Chat", "Slack"))]}
                if args["text"] and not stopped:
                    stopped.append(1)
                    sent.append(half)
                    raise Refused(f"Typed 16 of 80 characters, then stopped: {why}")
                sent.append(args["text"])
                return {"ok": True}

            hands.computer.call = call
            with self.assertRaises(error) if error else contextlib.nullcontext():
                hands.type(text, Look(letter, 1))
            self.assertEqual(("".join(sent), hands.there), (typed, typed), why)

    def test_the_mac_window_list_recovers_from_a_moment_without_focus(self):
        """A refused key brings in a list of its own, which the watching thread has not seen."""
        hands, _, letter = self.typing(mac.Hands, comes=0)
        hands.changed, hands.apps = threading.Condition(), {}
        listed = {"windows": [{"window_id": 1, "title": "Letter", "app": "TextEdit", "pid": 0, "focused": True, "bounds": dict.fromkeys(("x", "y", "width", "height"), 0)}]}
        with mock.patch.object(mac, "start", lambda: SimpleNamespace(call=lambda *_, **__: listed)):
            told = threading.Event()
            hands.watch(lambda desk: (hands.set_desk(desk), told.set()))
            self.assertTrue(told.wait(2))
            hands.set_desk({"focus": None, "windows": [{**hands.desk["windows"][0], "focused": False}]})
            told.clear()
            self.assertTrue(told.wait(1))
        self.assertEqual(hands.desk["focus"]["id"], letter["id"])

    def test_an_app_that_never_answers_ends_a_text_with_the_reason(self):
        hands, _, letter = self.typing(mac.Hands, comes=0)
        hands.changed, call = threading.Condition(), hands.computer.call

        def refuse(name, **args):
            if name == "list_windows":
                return {"windows": []}
            if args["text"]:
                raise Refused("That window is not focused. Nothing was sent. Use activate_window first.")
            return call(name, **args)

        hands.computer.call = refuse
        with mock.patch.object(mac, "COMES", 0.0), self.assertRaisesRegex(Trouble, "TextEdit does not answer"):
            hands.type("one", Look(letter, 1))

    @unittest.skipUnless(importlib.util.find_spec("gi"), "the Linux hands need gi")
    def test_the_linux_helper_may_see_the_window_first(self):
        import linux

        for comes, error in ((True, Elsewhere), (False, Trouble)):
            hands, _, letter = self.typing(linux.Hands, comes=0)

            def refuse(name, hands=hands, comes=comes, **args):
                if comes:
                    threading.Timer(0.1, lambda: hands.set_desk({"focus": hands.desk["windows"][1], "windows": hands.desk["windows"]})).start()
                raise Refused("the keyboard focus changed")

            hands.computer.call, hands.changed = refuse, threading.Condition()
            with self.assertRaises(error) as raised:
                hands.type("one", Look(letter, 1))
            self.assertEqual(type(raised.exception), error)

    @unittest.skipUnless(importlib.util.find_spec("gi"), "the Linux hands need gi")
    def test_a_step_that_fails_on_linux_says_why_in_words(self):
        import linux

        for why, heard in (('{"action":"click","ok":false,"message":"The element is\\n gone.","received":{"window_id":1}}', "The element is gone."), ('{"action":"click","ok":false,"message":null}', "That didn’t work."), ("Unknown window.", "Unknown window."), ("7", "7"), ("", "That didn’t work.")):
            def refuse(name, why=why, **args):
                raise Refused(why)

            hands, _, _ = self.typing(linux.Hands)
            hands.computer.call = refuse
            with self.assertRaises(Trouble) as raised:
                hands.do("click")
            self.assertEqual(str(raised.exception), heard)

    def test_nothing_is_typed_when_the_window_changed_before(self):
        letter, field = {"id": 1, "title": "Letter", "app": "TextEdit"}, {"index": 7, "role": "text box", "name": "Text", "states": ["focused"]}
        chat, sheet = {"id": 2, "title": "Chat", "app": "Slack"}, {"id": 3, "title": "Save as", "app": "TextEdit"}
        for new, node, led, typed in ((chat, None, False, False), (chat, None, True, False), (chat, field, True, False), (sheet, field, False, False), (sheet, field, True, False), (sheet, None, False, False), (sheet, None, True, True)):
            hands, sent, _ = self.typing(Hands, comes=0)
            hands.glide, hands.changed, hands.front, hands.apps = lambda *_, **__: None, threading.Condition(), letter, {}
            # It comes while the caret is checked for a password field, just before the first word.
            hands.shell.ask = lambda t, hands=hands, sent=sent, new=new, **args: sent.append(args["text"]) if t == "type" else hands.set_desk({"focus": new, "windows": [letter, chat, sheet]})
            hands.led, hands.lead = time.monotonic() if led else time.monotonic() - COMES - 1, (letter, None)
            if typed:
                hands.type("one", Look(letter, 1), node)
            else:
                with self.assertRaisesRegex(Trouble, "“Letter”"):
                    hands.type("one", Look(letter, 1), node)
            self.assertEqual(sent, ["one"] if typed else [], (new, node, led))  # what its own last step opened is meant

    def test_which_windows_a_step_brings_up(self):
        editor, other, term, launcher = ({"id": i, "title": app, "app": app} for i, app in enumerate(("Editor", "Slack", "Terminal", "KRunner"), 1))
        sheet = {**editor, "id": 9, "title": "Save as"}
        for kind, steps, start, new, meant in (
            (Hands, [("key", "Control_L+s")], editor, sheet, True), (Hands, [("key", "Control_L+s")], editor, other, False), (Hands, [("click", "Reply")], editor, sheet, True), (Hands, [("click", "Reply")], editor, other, False),
            (Hands, [("open", "slack.desktop")], editor, other, True), (Hands, [("open", "slack.desktop")], editor, term, False), (Hands, [("open", "slack.desktop")], editor, {**term, "app": "Nobody knows"}, True),
            (Hands, [("url", "a.b")], editor, other, True), (Hands, [("window", "Slack")], editor, other, True),
            (Hands, [("key", "Alt_L+Tab")], editor, other, True), (Hands, [("key", "Super_L")], editor, other, True), (Hands, [("key", "Control_L+Alt_L+t")], editor, term, True),
            (Hands, [("key", "Super_L"), ("key", "Down"), ("key", "Return")], editor, other, True), (Hands, [("key", "Super_L"), ("key", "Control_L+s"), ("key", "Return")], editor, other, False),
            (Hands, [("key", "Return")], launcher, other, True), (Hands, [("key", "Return")], editor, other, False), (Hands, [("url", "a.b"), ("key", "Return")], editor, other, False),
            (Hands, [("key", "Alt_L+F4")], editor, other, True), (Hands, [("key", f"{CMD}+q")], editor, other, True), (Hands, [("click", "Close")], editor, other, True),            (Hands, [("key", f"{CMD}+w"), ("key", "Return")], editor, other, False), (Hands, [("click", "Schließen")], editor, other, True), (mac.Hands, [("key", "Super_L+q")], editor, other, True), (mac.Hands, [("key", "Super_L+h")], editor, other, True),
            (mac.Hands, [("key", "Super_L+space"), ("key", "Return")], editor, other, True), (mac.Hands, [("key", "Super_L+Tab")], editor, other, True), (mac.Hands, [("key", "Control_L+Right")], editor, other, True),
            (mac.Hands, [("key", "Super_L+s")], editor, other, False), (mac.Hands, [("key", "Super_L+w")], editor, other, False), (mac.Hands, [("key", "Super_L+n")], editor, sheet, True),
        ):
            hands = kind.__new__(kind)
            hands.changed, hands.apps, hands.front = threading.Condition(), {"slack": "slack.desktop", "terminal": "terminal.desktop"}, start
            hands.desk = {"focus": start, "windows": [start]}
            for step in steps:
                hands.leads(*step)
            hands.led = time.monotonic()
            hands.set_desk({"focus": new, "windows": [start, new]})
            self.assertEqual(hands.front, new if meant else start, (steps, new))
            hands.front, hands.led = start, time.monotonic() - COMES
            hands.set_desk({"focus": new, "windows": [start, new]})
            self.assertEqual(hands.front, start, steps)  # too late for that step

    def test_a_page_or_an_app_may_take_its_time(self):
        """The first window after the order is the one, but nothing that comes later or belongs to another app."""
        editor, slack, firefox = ({"id": i, "title": app, "app": app} for i, app in enumerate(("Editor", "Slack", "Firefox"), 1))
        for step, desk, new, late, own in (
            (("url", "a.b"), editor, firefox, 5, True), (("url", "a.b"), editor, firefox, 11, False), (("url", "a.b"), editor, slack, 5, False), (("open", "ff.desktop"), editor, firefox, 5, True), (("open", "ff.desktop"), editor, slack, 5, False),
            (("url", "a.b"), firefox, slack, 5, False), (("url", "a.b"), {**editor, "title": "a.b"}, slack, 5, False),  # the page is there already
            (("click", "Close"), editor, slack, 5, False), (("click", "Reply"), editor, slack, 5, False),
        ):
            hands = Hands.__new__(Hands)
            hands.apps, hands.desk = {"firefox": "ff.desktop"}, {"focus": editor, "windows": [editor]}
            hands.leads(*step)
            hands.led, hands.desk = time.monotonic() - late, {"focus": desk, "windows": [editor, desk]}
            self.assertEqual(hands.awaited(new), own, (step, desk, new, late))

    def test_letters_are_counted_as_the_mac_helper_counts_them(self):
        for text, n in (("abc", 3), ("e\N{COMBINING ACUTE ACCENT}a", 2), ("می\N{ZERO WIDTH NON-JOINER}خ", 3), ("กำa", 2), ("क्षa", 2), ("👍🏽a", 2), ("🇮🇱🇮🇱a", 3)):
            self.assertEqual((mac.letters(text + "z", n), mac.letters(text + "z", n - 1) != text), (text, True), ascii(text))

    def test_the_same_window_under_a_new_number(self):
        letter = {"id": 1, "title": "Letter", "app": "Editor", "x": 0, "y": 0, "w": 0, "h": 0, "by_title": True}
        changed, other = {**letter, "id": 5, "title": "Letter *"}, {**letter, "id": 6, "title": "Chat", "app": "Chat"}
        for focus, windows, result in ((letter, [letter], False), (None, [letter], False), (changed, [changed, other], False), (changed, [changed, letter], True), (other, [other], True)):
            self.assertEqual(another(letter, {"focus": focus, "windows": windows}), result, focus)
        # Elsewhere a number stays, and the list of a Mac leaves out what is on another space.
        self.assertTrue(another({**letter, "by_title": False}, {"focus": {**changed, "by_title": False}, "windows": [changed]}))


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
