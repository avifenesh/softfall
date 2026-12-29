"""Where typing goes, and what is remembered, against stand-ins."""

import base64
import contextlib
import gc
import importlib
import importlib.util
import io
import json
import plistlib
import sys
import tempfile
import textwrap
import threading
import time
import types
import unittest
import warnings
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "softfall"))
import mac
from computer import Computer, Refused, pieces
from hands import COMES, Elsewhere, Hands, Look, SECRET, Stopped, Unsure, View, another, annotate_image, label, should_paste, som_marks
from intent import CMD, danger
from models import Trouble
from planner import Planner, Talk, maybe_annotate, recent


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

    def test_identical_browser_titles_keep_the_original_frame_and_field_numbers(self):
        def page(offset, tag, title):
            return [
                dict(index=offset, role="frame", name=title, object_ref=tag),
                dict(index=offset + 1, parent_index=offset, role="entry", name="Address", object_ref=tag + "/url"),
                dict(index=offset + 2, parent_index=offset, role="document web", name="Page", object_ref=tag + "/doc"),
                dict(index=offset + 3, parent_index=offset + 2, role="entry", name="City", object_ref=tag + "/city",
                     states=["showing", "focused", "editable"])]

        win = {"app": "Google Chrome", "id": 5, "title": "Travel"}
        old = Look(win, 5, 1, page(1, "right", "Travel"), dict(address_bar=2, page_fields=[4]))
        same = {**win, "title": "Done"}
        for change in ("same", "window", "frame", "address", "parent", "focus", "secret"):
            with self.subTest(change=change):
                tree = page(1, "wrong", "Done") + page(6, "right", "Done")
                current = Look(same, 5, 2, tree, dict(page_fields=[4, 9]))
                if change == "window":
                    current.win = {**same, "id": 6}
                if change == "frame":
                    tree[4]["object_ref"] = "new"
                if change == "address":
                    tree[5]["object_ref"] = "different"
                if change == "parent":
                    tree[7]["parent_index"] = 3
                if change == "focus":
                    tree[7]["states"] = ["editable"]
                if change == "secret":
                    current.typing["secret"] = True
                if change == "same":
                    current.scope_browser(old)
                    self.assertEqual(current.other_frames, {"wrong"})
                    self.assertEqual([n["index"] for n in current.nodes], [6, 7, 8, 9])
                    self.assertEqual(current.typing, dict(address_bar=7, page_fields=[9], target=9, focused=9))
                    self.assertEqual(current.field("hello")["object_ref"], "right/city")
                else:
                    current.scope_browser(old)
                    self.assertTrue(current.ambiguous)
                    self.assertEqual((current.nodes, current.other_frames), ([], set()))
                    self.assertEqual(current.typing, {"secret": True} if change == "secret" else {})
                    for use in (lambda look=current: look.field("hello"), lambda look=current: look.find("City"),
                                lambda look=current: look.by_index(9)):
                        with self.assertRaisesRegex(Trouble, "distinguish"):
                            use()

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
    def test_followups_use_the_latest_action_and_expire_old_requests(self):
        asked, now = [], time.monotonic()
        brain = SimpleNamespace(conf={"behavior": {"see": False, "instructions": ""}}, log=lambda *_, **__: None,
                                see=self.fail, lit=lambda *_, **__: None, preview=lambda _: None, say=self.fail,
                                steps=[(now - 1, "Scrolling down", "Page")])
        planner = Planner(SimpleNamespace(alive=lambda: None, apps={}, desk={"windows": []}, pause=self.fail), brain)
        planner.past, planner.past_at = ["Type a private sentence"], now - 10
        planner.model = SimpleNamespace(ask=lambda text, *_: asked.append(text) or ['{"do":"done"}'])
        for words in ("Do that again.", "What was my last request?", "What did I just ask?"):
            question = Talk()
            question.update(words, True)
            planner.steps(question, str, window())
            if len(asked) == 2:
                planner.past_at, brain.steps = now - 5000, []
        self.assertIn("Scrolling down", asked[0])
        self.assertNotIn("private", "".join(asked))

    def test_only_a_request_for_an_earlier_answer_gets_the_full_answer(self):
        answer, asked = "x" * 210, []
        brain = SimpleNamespace(conf={"behavior": {"see": False, "instructions": ""}}, log=lambda *_, **__: None,
                                see=self.fail, lit=lambda *_, **__: None, preview=lambda _: None, say=self.fail,
                                steps=[(time.monotonic() - 1, f"Said: {answer}", "Private document")])
        planner = Planner(SimpleNamespace(alive=lambda: None, apps={"Private app": "app"}, desk={"windows": []}, pause=self.fail), brain)
        planner.model = SimpleNamespace(ask=lambda text, *_: asked.append(text) or ['{"do":"done"}'])
        for words in ("What apps are open?", "What is your answer to two plus two?", "What was your last answer?", "What apps do I have open?"):
            question = Talk()
            question.update(words, True)
            planner.steps(question, str, window())
        self.assertNotIn("Private", "".join(asked))
        self.assertNotIn("Said:", asked[1])
        self.assertNotIn('"for":"apps"', asked[0])
        self.assertNotIn('"for":"apps"', asked[3])
        self.assertIn(answer, asked[2])

    def test_common_words_do_not_share_other_requests_or_installed_apps(self):
        asked = []
        now = time.monotonic()
        brain = SimpleNamespace(conf={"behavior": {"see": False, "instructions": ""}}, log=lambda *_, **__: None,
                                see=self.fail, lit=lambda *_, **__: None, preview=lambda _: None, say=self.fail,
                                steps=[(now - 30, "Typing private text", "Draft"), (now - 1, "Clicked save", "Page")])
        planner = Planner(SimpleNamespace(alive=lambda: None, apps={"private app": "app"}, desk={"windows": []}, pause=self.fail), brain)
        planner.past = ["An old private request", "Save this page"]
        planner.model = SimpleNamespace(ask=lambda text, *_: asked.append(text) or ['{"do":"done"}'])
        for words in ("What buttons are there?", "Use the last line and then scroll down.", "Write that it works.", "Do that again."):
            question = Talk()
            question.update(words, True)
            planner.steps(question, str, window())
        self.assertEqual(len(asked), 4)
        self.assertFalse(any("private" in text for text in asked))
        self.assertEqual([i for i, text in enumerate(asked) if "Save this page" in text], [3])
        self.assertFalse(any("Clicked save" in text for text in asked))
        self.assertFalse(any('"for":' in text for text in asked))

    def test_app_lookup_cannot_request_history(self):
        replies = iter(['{"do":"look","for":"step"}', '{"do":"done"}'])
        asked = []
        brain = SimpleNamespace(conf={"behavior": {"see": False, "instructions": ""}}, log=lambda *_, **__: None,
                                see=window, fresh=threading.Event(), lit=lambda *_, **__: None, preview=lambda _: None, say=self.fail,
                                steps=[(time.monotonic() - 1, "Private step", "Page")])
        planner = Planner(SimpleNamespace(alive=lambda: None, apps={"notes": "app"}, desk={"windows": []}, pause=lambda _: None), brain)
        planner.model = SimpleNamespace(ask=lambda text, *_: asked.append(text) or [next(replies)])
        question = Talk()
        question.update("Launch the notebook", True)
        planner.steps(question, str, window())
        self.assertIn('"for":"apps"', asked[0])
        self.assertNotIn('"step"', asked[0])
        self.assertNotIn("Private step", "".join(asked))

    def test_language_alone_does_not_share_history_or_the_app_list(self):
        asked, replies = [], iter(['{"do":"done"}', '{"do":"look","for":"answer"}', '{"do":"done"}',
                                   '{"do":"look","for":"apps"}', '{"do":"done"}'])
        steps = [(time.monotonic() - 1, "Said: Green.", "Page")]
        brain = SimpleNamespace(conf={"behavior": {"see": False, "instructions": ""}}, log=lambda *_, **__: None,
                                see=self.fail, lit=lambda *_, **__: None, preview=lambda _: None, say=self.fail, steps=steps)
        planner = Planner(SimpleNamespace(alive=lambda: None, apps={"helper": "app"}, desk={"windows": []}, pause=self.fail), brain)
        planner.past = ["Private draft"]
        planner.model = SimpleNamespace(ask=lambda text, *_: asked.append(text) or [next(replies)])
        for words in ("אילו כפתורים יש בחלון?", "מה אמרת?", "אילו יישומים מותקנים?"):
            question = Talk()
            question.update(words, True)
            planner.steps(question, str, window())
        self.assertEqual(len(asked), 5)
        self.assertFalse(any("Private draft" in text for text in asked))
        self.assertEqual([i for i, text in enumerate(asked) if "Green." in text], [2])
        self.assertEqual([i for i, text in enumerate(asked) if "helper" in text], [4])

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

        planner.past = ["Write the private message to Dana."]
        planner.hands.apps = {"unrelated editor": "editor"}
        question = Talk()
        question.update("What buttons are on the screen?", True)
        planner.steps(question, str, window())
        self.assertNotIn("Dana", asked[1])
        self.assertNotIn("unrelated editor", asked[1])
        self.assertIn("What buttons", asked[1])

        steps.append((now - 1, "Said: The square is green.", "Page"))
        for words, expected, unrelated in (("What did you just say?", "green", "Dana"),
                                            ("Repeat that.", "green", "Dana"),
                                            ("Say it again.", "green", "Dana"),
                                            ("What did I just ask you?", "private message", "green")):
            question = Talk()
            question.update(words, True)
            planner.steps(question, str, window())
            self.assertIn(expected, asked[-1])
            self.assertNotIn(unrelated, asked[-1])


class SafetyAndLocalization(unittest.TestCase):
    """Regression coverage for SF-04, SF-02 line splitting, SF-06 label(), and SF-20 open()/mac indexing."""

    def _base_hands(self, win=None):
        win = win or {"id": 1, "title": "Login", "app": "Browser"}
        h = Hands.__new__(Hands)
        h.alive = h.tick = lambda: None
        h.note = lambda *_, **__: None
        h.glide = lambda *_, **__: {"x": 10, "y": 10, "w": 100, "h": 30}
        h.focus = mock.Mock()
        h.insert = lambda *_: False
        h.desk = {"focus": win, "windows": [win]}
        h.look_now = Look(win, 1)
        h.changed = threading.Condition()
        h.apps = {}
        h.shell = SimpleNamespace(ask=lambda t, **args: False if t == "secret" else True)
        return h, win

    def test_sf04_write_blocks_secret_name_and_password_role_before_focus(self):
        for role, name in (
            ("text", "Password"),
            ("entry", "Passwort"),
            ("text box", "Enter PIN"),
            ("text", "Mot de passe"),
            ("text", "סיסמה"),
            ("password text", "Secret"),
            ("PasswordText", "Login"),
        ):
            h, win = self._base_hands()
            node = {"index": 2, "role": role, "name": name, "states": ["showing", "editable"]}
            look = Look(win, 1, 1, [node])
            h.glide = mock.Mock(return_value={"x": 10, "y": 10, "w": 100, "h": 30})
            with self.assertRaisesRegex(Trouble, "passwords"):
                h.type("hunter2", look, node)
            h.focus.assert_not_called()
            h.glide.assert_not_called()

    def test_sf04_focus_marks_look_now_stale_so_send_secret_refreshes(self):
        h, win = self._base_hands()
        unfocused_target = {"index": 3, "role": "text", "name": "Input", "states": ["showing", "editable"]}
        focused_secret = {"index": 3, "role": "password text", "name": "Input", "states": ["showing", "editable", "focused"]}
        stale_look = Look(win, 1, 1, [unfocused_target])
        fresh_look = Look(win, 1, 2, [focused_secret])
        h.look_now = stale_look
        looked = []

        def fake_look():
            looked.append(True)
            h.look_now = fresh_look
            return fresh_look

        def send_secret():
            cur = h.look() if h.look_now.stale else h.look_now
            return any("focused" in n.get("states", []) and ("password" in (n.get("role") or "").lower() or SECRET.search(n.get("name") or "")) for n in cur.nodes)

        h.look = fake_look
        h.send = lambda kind, **args: send_secret() if kind == "secret" else True
        with self.assertRaisesRegex(Trouble, "passwords"):
            h.type("hunter2", stale_look, unfocused_target)
        h.focus.assert_called_once()
        self.assertTrue(looked)
        self.assertTrue(stale_look.stale)

    def test_sf04_mac_secret_matches_password_case_insensitively(self):
        for why, expected in (
            ("password field", True),
            ("Refused: Password field is focused", True),
            ("Cannot type into PASSWORD input", True),
            ("That window is not focused.", False),
        ):
            h = mac.Hands.__new__(mac.Hands)
            h.computer = SimpleNamespace(call=lambda *_, why=why, **__: (_ for _ in ()).throw(Refused(why)))
            self.assertEqual(h.send("secret"), expected, why)

        h = mac.Hands.__new__(mac.Hands)
        h.alive = h.tick = lambda: None
        h.note = lambda *_, **__: None
        h.desk = {"focus": {"id": 1, "title": "Login", "app": "Safari"}, "windows": []}
        h.into = h.desk["focus"]
        h.computer = SimpleNamespace(call=lambda *_, **__: (_ for _ in ()).throw(Refused("Blocked: Password field active")))
        with self.assertRaisesRegex(Trouble, "passwords"):
            h.send("type", text="abc")

    def test_sf02_write_normalizes_crlf_and_cr_to_lf(self):
        h, win = self._base_hands({"id": 1, "title": "Terminal", "app": "Terminal"})
        sent = []
        h.send = lambda kind, **args: False if kind == "secret" else sent.append((kind, args)) or True
        h.type("first\r\nsecond\rthird\r", Look(win, 1))
        typed = [args["text"] for kind, args in sent if kind == "type"]
        keys = [args["keys"] for kind, args in sent if kind == "key"]
        self.assertEqual(typed, ["first", "second", "third"])
        self.assertEqual(len(keys), 2)
        self.assertTrue(all("\r" not in t for t in typed))
        self.assertEqual(h.there, "first\nsecond\nthird")

    def test_sf06_label_uses_search_and_sanitizes_for_long_rows(self):
        for role, text, expected_danger in (
            ("list item", "Permanently delete this repository and data", "ask"),
            ("tree item", "Yes, empty the trash now please", "ask"),
            ("table cell", "Please   send\nthis report to everyone on the list", "wait"),
            ("list item", "A" * 90 + " and permanently delete this workspace right now", "ask"),
        ):
            got = label({"role": role, "name": text, "states": ["showing"]})
            self.assertTrue(got, (role, text))
            self.assertLessEqual(len(got), 80)
            self.assertNotIn("\n", got)
            self.assertEqual(danger("click", got), expected_danger, (text, got))
        # Benign >4-word rows still return "".
        self.assertEqual(label({"role": "list item", "name": "Meeting notes from Tuesday afternoon with Dana", "states": ["showing"]}), "")

    def test_sf20_open_allows_empty_title_when_focused_app_matches(self):
        editor = {"id": 1, "title": "Notes", "app": "Notes"}
        untitled_calc = {"id": 2, "title": "", "app": "Rechner"}
        unrelated_untitled = {"id": 3, "title": "", "app": "Splash"}
        h, _ = self._base_hands(editor)
        h.apps = {"calculator": "/System/Applications/Calculator.app", "rechner": "/System/Applications/Calculator.app"}
        h.send = lambda kind, **args: True

        def focus_later():
            time.sleep(0.03)
            h.set_desk({"focus": untitled_calc, "windows": [editor, untitled_calc]})

        threading.Thread(target=focus_later, daemon=True).start()
        t0 = time.monotonic()
        h.open("/System/Applications/Calculator.app")
        self.assertLess(time.monotonic() - t0, 1.0)

        # An untitled window from an unrelated app must not satisfy open().
        h2, _ = self._base_hands(editor)
        h2.apps = {"calculator": "/System/Applications/Calculator.app"}
        h2.send = lambda kind, **args: True
        h2.desk = {"focus": unrelated_untitled, "windows": [editor, unrelated_untitled]}
        times = iter([0.0, 0.0, 9.0])
        with mock.patch.object(time, "monotonic", side_effect=lambda: next(times, 9.0)), self.assertRaisesRegex(Trouble, "hasn’t opened"):
            h2.open("/System/Applications/Calculator.app")

    def test_sf20_mac_indexes_bundle_id_localized_names_and_lsappinfo_pid(self):
        with tempfile.TemporaryDirectory() as tmp:
            apps_dir = Path(tmp)
            calc = apps_dir / "Calculator.app"
            (calc / "Contents/Resources").mkdir(parents=True)
            (calc / "Contents/Info.plist").write_bytes(
                plistlib.dumps({"CFBundleIdentifier": "com.apple.calculator", "CFBundleDisplayName": "Calculator", "CFBundleName": "Calculator"})
            )
            (calc / "Contents/Resources/InfoPlist.loctable").write_bytes(
                plistlib.dumps({
                    "de": {"CFBundleDisplayName": "Rechner", "CFBundleName": "Rechner"},
                    "he": {"CFBundleDisplayName": "מחשבון", "CFBundleName": "מחשבון"},
                    "fr": {"CFBundleDisplayName": "Calculatrice", "CFBundleName": "Calculatrice"},
                })
            )
            notes = apps_dir / "Notes.app"
            (notes / "Contents/Resources/de.lproj").mkdir(parents=True)
            (notes / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.apple.Notes", "CFBundleName": "Notes"}))
            (notes / "Contents/Resources/de.lproj/InfoPlist.strings").write_text('"CFBundleDisplayName" = "Notizen";\n', encoding="utf-8")

            h = mac.Hands.__new__(mac.Hands)
            with mock.patch.object(mac, "FOLDERS", (apps_dir,)), \
                 mock.patch.object(mac, "_languages", return_value=["de-DE", "de", "en"]), \
                 mock.patch.object(mac, "_running_bundles", return_value=[]):
                h.apps = h.installed()

            # English stem + active locale localized name are in self.apps.
            self.assertEqual(h.apps.get("calculator"), str(calc))
            self.assertEqual(h.apps.get("rechner"), str(calc))
            self.assertEqual(h.apps.get("notizen"), str(notes))
            # Bundle ID and other locales resolve cleanly through desk_app().
            self.assertEqual(h.desk_app({"app": "Rechner"}), str(calc))
            self.assertEqual(h.desk_app({"app": "מחשבון"}), str(calc))
            self.assertEqual(h.desk_app({"app": "Calculatrice"}), str(calc))
            self.assertEqual(h.desk_app({"app": "UnknownName", "bundle_id": "com.apple.calculator"}), str(calc))

            # PID lookup via lsappinfo resolves an unknown localized name.
            fake_out = SimpleNamespace(returncode=0, stdout=f'    bundleID="com.apple.calculator"\n    bundle path="{calc}"\n')
            with mock.patch.object(mac.subprocess, "run", return_value=fake_out) as run_mock:
                self.assertEqual(h.desk_app({"app": "Calcolatrice", "pid": 4242}), str(calc))
                # Second call uses cache.
                self.assertEqual(h.desk_app({"app": "Calcolatrice", "pid": 4242}), str(calc))
                self.assertEqual(run_mock.call_count, 1)


def _import_linux_module():
    """Import softfall.linux even on macOS where PyGObject (gi) is absent."""
    if importlib.util.find_spec("gi"):
        import linux

        return linux
    if "linux" in sys.modules:
        return sys.modules["linux"]
    gi_mod = types.ModuleType("gi")
    repo_mod = types.ModuleType("gi.repository")
    repo_mod.Gio = SimpleNamespace()
    repo_mod.GLib = SimpleNamespace(Error=Exception, Variant=lambda *a: a)
    gi_mod.repository = repo_mod
    with mock.patch.dict(sys.modules, {"gi": gi_mod, "gi.repository": repo_mod}):
        return importlib.import_module("linux")


class ClipboardPaste(unittest.TestCase):
    """Clipboard-preserving atomic paste for long/RTL/Unicode/multiline dictation, keeping terminals keystroke-only."""

    def _make_hands(self, app="Notes", secret=False):
        win = {"id": 1, "title": "Draft", "app": app}
        h = Hands.__new__(Hands)
        h.alive = h.tick = lambda: None
        h.note = lambda *_, **__: None
        h.desk = {"focus": win, "windows": [win]}
        h.look_now = Look(win, 1)
        h.changed = threading.Condition()
        h.apps = {}
        h.clipboard_enabled = True
        events = []
        state = {"clip": "original-clipboard-value"}

        def clip_save():
            events.append(("save", state["clip"]))
            return {"saved": state["clip"]}

        def clip_set(text):
            events.append(("set", text))
            state["clip"] = text
            return True

        def clip_restore(saved):
            events.append(("restore", saved["saved"]))
            state["clip"] = saved["saved"]

        def send(kind, **args):
            if kind == "secret":
                events.append(("secret",))
                return secret() if callable(secret) else secret
            events.append((kind, args))
            return True

        h.clipboard_save = clip_save
        h.clipboard_set = clip_set
        h.clipboard_restore = clip_restore
        h.send = send
        return h, win, events, state

    def test_should_paste_rules(self):
        self.assertFalse(should_paste("short ascii edit", "TextEdit"))
        self.assertFalse(should_paste("a" * 40, "TextEdit"))
        self.assertTrue(should_paste("a" * 41, "TextEdit"))
        self.assertTrue(should_paste("שלום עולם", "TextEdit"))
        self.assertTrue(should_paste("مرحبا بالعالم", "Slack"))
        self.assertTrue(should_paste("hi 👋", "Slack"))
        self.assertTrue(should_paste("café", "Notes"))
        self.assertTrue(should_paste("line 1\nline 2", "Notes"))
        # Terminals NEVER paste regardless of length, script, emoji, or newlines.
        for term_app in ("Terminal", "iTerm2", "Alacritty", "kitty", "WezTerm", "Ghostty", "gnome-terminal"):
            for text in ("a" * 80, "שלום עולם 👋", "line 1\nline 2"):
                self.assertFalse(should_paste(text, term_app), (term_app, text))
        self.assertFalse(should_paste("שלום עולם " * 10, "CustomApp", {"role": "terminal"}))

    def test_rtl_hebrew_unicode_and_long_text_paste_save_and_restore(self):
        for text in (
            "שלום עולם 👋 — שורה 1\nשורה 2",
            "This is a longer dictated sentence exceeding forty characters cleanly.",
            "first line\nsecond line",
        ):
            h, win, events, state = self._make_hands(app="Notes")
            pauses = []
            h.pause = lambda s, p=pauses: p.append(s)
            h.type(text, Look(win, 1))
            self.assertEqual(state["clip"], "original-clipboard-value")
            self.assertEqual(h.there, text)
            kinds = [e[0] for e in events]
            self.assertIn("save", kinds)
            self.assertIn("set", kinds)
            self.assertIn("key", kinds)
            self.assertIn("restore", kinds)
            self.assertNotIn("type", kinds)
            # Restore must be the very last clipboard event, after the paste keystroke and ~60ms settle.
            self.assertLess(kinds.index("save"), kinds.index("set"))
            self.assertLess(kinds.index("set"), kinds.index("key"))
            self.assertLess(kinds.index("key"), kinds.index("restore"))
            key_event = next(e for e in events if e[0] == "key")
            self.assertEqual(key_event[1]["keys"], [CMD, "v"])
            self.assertTrue(any(abs(s - 0.06) < 1e-6 for s in pauses), pauses)

    def test_paste_always_restores_clipboard_on_exceptions(self):
        # 1. Focus switches after clipboard_set -> stay() raises Trouble; clipboard still restored.
        h, win, events, state = self._make_hands(app="Notes")
        orig_set = h.clipboard_set

        def set_and_switch(text):
            orig_set(text)
            h.desk = {"focus": {"id": 2, "title": "Chat", "app": "Slack"}, "windows": [win]}
            return True

        h.clipboard_set = set_and_switch
        with self.assertRaises(Trouble):
            h.type("שלום עולם", Look(win, 1))
        self.assertEqual(state["clip"], "original-clipboard-value")
        self.assertNotIn("key", [e[0] for e in events])

        # 2. Password field activates between write() check and paste() check -> paste aborted, clipboard restored.
        secret_calls = [0]

        def flip_secret():
            secret_calls[0] += 1
            return secret_calls[0] >= 2

        h, win, events, state = self._make_hands(app="Notes", secret=flip_secret)
        with self.assertRaisesRegex(Trouble, "passwords"):
            h.type("שלום עולם", Look(win, 1))
        self.assertEqual(state["clip"], "original-clipboard-value")
        self.assertNotIn("key", [e[0] for e in events])

        # 3. Exception raised by send("key") -> clipboard still restored.
        h, win, events, state = self._make_hands(app="Notes")
        orig_send = h.send

        def failing_send(kind, **args):
            if kind == "key":
                raise Trouble("key failed")
            return orig_send(kind, **args)

        h.send = failing_send
        with self.assertRaisesRegex(Trouble, "key failed"):
            h.type("שלום עולם", Look(win, 1))
        self.assertEqual(state["clip"], "original-clipboard-value")

        # 4. Stopped raised during 60ms wait -> clipboard still restored.
        h, win, events, state = self._make_hands(app="Notes")
        h.pause = lambda _: (_ for _ in ()).throw(Stopped())
        with self.assertRaises(Stopped):
            h.type("שלום עולם", Look(win, 1))
        self.assertEqual(state["clip"], "original-clipboard-value")

    def test_terminal_and_short_ascii_stay_keystroke_only(self):
        # Terminal must use keystrokes even for long, RTL, or multiline text.
        h, win, events, state = self._make_hands(app="Terminal")
        h.type("שלום עולם " * 8 + "\nsecond", Look(win, 1))
        kinds = [e[0] for e in events]
        self.assertNotIn("save", kinds)
        self.assertNotIn("set", kinds)
        self.assertNotIn("restore", kinds)
        self.assertIn("type", kinds)
        self.assertEqual(state["clip"], "original-clipboard-value")

        # Short ASCII edit in non-terminal must also stay direct keystrokes.
        h2, win2, events2, _ = self._make_hands(app="TextEdit")
        h2.type("hello world", Look(win2, 1))
        kinds2 = [e[0] for e in events2]
        self.assertNotIn("save", kinds2)
        self.assertEqual([e[1]["text"] for e in events2 if e[0] == "type"], ["hello world"])

    def test_paste_falls_back_to_keystrokes_when_save_unavailable(self):
        h, win, events, _ = self._make_hands(app="Notes")
        h.clipboard_save = lambda: None
        h.type("שלום עולם", Look(win, 1))
        self.assertEqual([e[1]["text"] for e in events if e[0] == "type"], ["שלום עולם"])

    def test_mac_clipboard_multitype_jxa_and_pbpaste_fallback(self):
        h = mac.Hands.__new__(mac.Hands)
        rich_items = [{"public.utf8-plain-text": base64.b64encode(b"hello").decode(), "public.rtf": base64.b64encode(b"{\\rtf1 hello}").decode()}]
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append((cmd[0], kwargs.get("input")))
            if cmd[0] == "osascript" and kwargs.get("input") is None:
                return SimpleNamespace(returncode=0, stdout=json.dumps({"items": rich_items}))
            return SimpleNamespace(returncode=0, stdout=b"")

        with mock.patch.object(mac.subprocess, "run", side_effect=fake_run):
            saved = h.clipboard_save()
            self.assertEqual(saved, {"kind": "nspasteboard", "items": rich_items})
            self.assertTrue(h.clipboard_set("שלום"))
            h.clipboard_restore(saved)
        self.assertEqual([c[0] for c in calls], ["osascript", "pbcopy", "osascript"])
        self.assertEqual(calls[1][1], "שלום".encode("utf-8"))
        self.assertEqual(json.loads(calls[2][1])["items"], rich_items)

        # Oversized or concealed clipboard returns None so caller falls back to typing without clobbering/leaking.
        with mock.patch.object(mac.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout='{"too_big": true}')):
            self.assertIsNone(h.clipboard_save())
        with mock.patch.object(mac.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout='{"concealed": true}')):
            self.assertIsNone(h.clipboard_save())

        # If osascript fails, return None instead of falling back to pbpaste (which would strip concealed UTIs).
        def fail_run(cmd, **kwargs):
            return SimpleNamespace(returncode=1, stdout="")

        with mock.patch.object(mac.subprocess, "run", side_effect=fail_run):
            self.assertIsNone(h.clipboard_save())

    def test_linux_clipboard_wl_and_xclip(self):
        linux = _import_linux_module()
        h = linux.Controls.__new__(linux.Controls)
        calls = []

        def fake_wl(cmd, **kwargs):
            calls.append((cmd, kwargs.get("input")))
            if cmd == ["wl-paste", "--list-types"]:
                return SimpleNamespace(returncode=0, stdout="TARGETS\ntext/plain;charset=utf-8\ntext/plain\n", stderr="")
            if cmd[:3] == ["wl-paste", "--no-newline", "--type"]:
                return SimpleNamespace(returncode=0, stdout=b"hi", stderr=b"")
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        with mock.patch.dict("os.environ", {"WAYLAND_DISPLAY": "wayland-0"}, clear=False), \
             mock.patch.object(linux.shutil, "which", side_effect=lambda x: f"/usr/bin/{x}" if x in ("wl-copy", "wl-paste") else None), \
             mock.patch.object(linux.subprocess, "run", side_effect=fake_wl):
            saved = h.clipboard_save()
            self.assertEqual(saved["kind"], "wl")
            self.assertEqual(saved["types"], {"text/plain;charset=utf-8": b"hi", "text/plain": b"hi"})
            self.assertTrue(h.clipboard_set("שלום"))
            h.clipboard_restore(saved)
            h.clipboard_restore({"kind": "wl", "empty": True, "types": {}})
        self.assertIn((["wl-copy", "--type", "text/plain;charset=utf-8"], "שלום".encode("utf-8")), calls)
        self.assertIn((["wl-copy", "--clear"], None), calls)

        # Password-manager hint, rich multi-MIME, or read error must return None (never wipe or log passwords).
        for out_res in (
            SimpleNamespace(returncode=0, stdout="text/plain;charset=utf-8\nx-kde-passwordManagerHint\n", stderr=""),
            SimpleNamespace(returncode=0, stdout="text/plain;charset=utf-8\ntext/html\n", stderr=""),
            SimpleNamespace(returncode=1, stdout="", stderr="compositor denied access"),
        ):
            with mock.patch.dict("os.environ", {"WAYLAND_DISPLAY": "wayland-0"}, clear=False), \
                 mock.patch.object(linux.shutil, "which", side_effect=lambda x: f"/usr/bin/{x}" if x in ("wl-copy", "wl-paste") else None), \
                 mock.patch.object(linux.subprocess, "run", return_value=out_res):
                self.assertIsNone(h.clipboard_save())


class LatencyAndCapabilities(unittest.TestCase):
    """Removed redundant sleeps, adaptive settles, and typing.secret capability detection."""

    def test_linux_focus_failure_never_types_into_the_previous_field(self):
        linux = _import_linux_module()
        field = {"role": "entry", "index": 2, "name": "City", "object_ref": ":1.12/field",
                 "states": ["editable", "sensitive"]}
        win = {"id": 6, "title": "Travel", "app": "Chrome"}
        for grabbed, focused in ((False, False), (True, False), (True, True)):
            h = linux.Controls.__new__(linux.Controls)
            h.front, h.desk = win, {"focus": win}
            look = h.look_now = Look(win, 6, "now", [field])
            h.alive = h.pause = h.note = mock.Mock()
            h.glide = mock.Mock(return_value=None)
            h.grab = mock.Mock(return_value=grabbed)
            h.ref = mock.Mock(return_value=([1 << 12 if focused else 0, 0],))
            h.send = h.can_paste = mock.Mock(return_value=False)
            h.deliver = mock.Mock()
            if focused:
                h.type("Rome", look, field)
                h.deliver.assert_called_once_with("type", text="Rome")
            else:
                with self.assertRaisesRegex(Trouble, "focus"):
                    h.type("Rome", look, field)
                h.deliver.assert_not_called()

    def test_linux_replacement_requires_the_original_field_selection(self):
        linux = _import_linux_module()
        win = {"id": 7, "app": "Editor", "title": "Example"}
        field = {"role": "entry", "index": 2, "name": "City", "object_ref": ":1.123/field",
                 "text": {"content": "Rome", "character_count": 4}, "states": ["focused", "editable"]}
        for offsets, allowed in (((0, 4), True), ((0, 1), False), ((0, 0), False), ((4, 0), True)):
            h = linux.Controls.__new__(linux.Controls)
            h.desk, h.look_now = {"focus": win}, Look(win, 7, "now", [field], {"target": 2})
            h.alive = h.stay = h.note = h.pause = h.glide = h.key = mock.Mock()
            h.shell = SimpleNamespace(send=mock.Mock())
            h.send = h.can_paste = mock.Mock(return_value=False)
            h.character_count = mock.Mock(return_value=4)
            h.ref = mock.Mock(side_effect=lambda _, __, op, *args, offsets=offsets:
                              ([1 << 12, 0],) if op == "GetState" else (1,) if op == "GetNSelections" else offsets)
            h.deliver = mock.Mock()
            if allowed:
                h.write("Milan", h.look_now, field, True)
                h.deliver.assert_called_once_with("type", text="Milan")
            else:
                with self.assertRaisesRegex(Trouble, "selection"):
                    h.write("Milan", h.look_now, field, True)
                h.deliver.assert_not_called()

    def test_linux_replacement_rechecks_a_previously_empty_field_before_input(self):
        linux = _import_linux_module()
        win = {"id": 7, "app": "Editor", "title": "Example"}
        field = {"role": "entry", "index": 2, "object_ref": ":1.12/field", "states": ["focused", "editable"],
                 "text": {"character_count": 0}}
        for current in (None, 5):
            h = linux.Controls.__new__(linux.Controls)
            h.desk, h.look_now = {"focus": win}, Look(win, 7, "now", [field], {"target": 2})
            h.character_count = mock.Mock(return_value=current)
            h.key = mock.Mock()
            with self.assertRaisesRegex(Trouble, "field"):
                h.select_replacement(field, h.look_now)
            h.key.assert_not_called()

    def test_linux_scroll_to_edge_targets_one_scrollbar_without_pointer_input(self):
        linux = _import_linux_module()
        h = linux.Controls.__new__(linux.Controls)
        h.alive, h.pause = mock.Mock(), mock.Mock()
        h.shell = SimpleNamespace(send=mock.Mock(), ask=mock.Mock(return_value=True))
        bar = {"role": "scroll bar", "index": 7, "object_ref": "vertical", "states": ["vertical", "sensitive", "showing"],
               "value": {"minimum": -2.0, "maximum": 1083.5, "current": 51.0}}
        win = {"id": 1, "x": 20, "y": 30, "w": 400, "h": 300}
        h.look_now = Look(win, 1, "here", [bar])
        h.desk = {"focus": win}
        h.computer = SimpleNamespace(has_param=lambda *args: True, call=mock.Mock(return_value={"ok": True}))
        # A sidebar or a short panel can have the only bar. The gesture goes to the middle of the window instead.
        with mock.patch.object(linux.hands.Hands, "scroll") as gesture:
            for place in ({"x": 180, "y": 30, "w": 10, "h": 300}, {"x": 400, "y": 250, "w": 10, "h": 60}, None):
                h.box = mock.Mock(return_value=place)
                h.scroll("to bottom")
            self.assertEqual(gesture.call_count, 3)
        h.computer.call.assert_not_called()
        h.box = mock.Mock(return_value={"x": 405, "y": 60, "w": 10, "h": 260})
        panel = {"role": "scroll pane", "index": 3, "object_ref": "panel", "states": ["showing"]}
        side = Look(win, 1, "here", [panel, {**bar, "parent_index": 3}])
        h.box = lambda n, _: {"x": 405, "y": 60, "w": 10, "h": 260} if n["index"] == 7 else {"x": 300, "y": 60, "w": 115, "h": 260}
        self.assertIsNone(h.main_bar(side))
        h.box = mock.Mock(return_value={"x": 405, "y": 60, "w": 10, "h": 260})
        h.scroll("to bottom")
        h.computer.call.assert_called_once_with("set_value", window_id=1, snapshot_id="here", element_index=7, value="1083.5")
        h.shell.ask.assert_not_called()
        h.computer.call.side_effect = Refused("stale snapshot")
        with self.assertRaises(Trouble):
            h.scroll("to top")
        h.shell.ask.assert_not_called()
        h.look_now.nodes.append({**bar, "index": 8})
        h.scroll("to top")
        self.assertEqual(h.shell.ask.call_args.kwargs["t"], "scroll")
        h.look_now.nodes.pop()
        h.desk["focus"] = {"id": 22}
        with self.assertRaises(Trouble):
            h.scroll("to top")
        self.assertEqual(h.computer.call.call_count, 2)

    def test_linux_can_animate_during_semantic_click_and_focused_insert(self):
        linux = _import_linux_module()
        h = linux.Controls.__new__(linux.Controls)
        h.pace = 1.0
        h.alive = h.tick = h.note = mock.Mock()
        h.shell = SimpleNamespace(send=mock.Mock())
        h.pause, h.tap = mock.Mock(), mock.Mock()
        h.place = lambda *_: {"x": 0, "y": 0, "w": 20, "h": 20}
        h.computer = SimpleNamespace(call=mock.Mock(return_value={"ok": True}))
        win = {"id": 6, "title": "Notes", "app": "Editor"}
        h.front, h.desk = win, {"focus": win}
        look = h.look_now = Look(win, 6, "current")
        button = {"index": 1, "role": "button", "actions": ["press"]}
        h.click(button, look)
        h.send = lambda *a, **k: False
        h.insert = mock.Mock(return_value=True)
        h.type("yes", look, {"role": "entry", "states": ["focused", "editable"], "index": 2})
        self.assertEqual(h.shell.send.call_count, 2)
        self.assertFalse(any(c.args[0] for c in h.pause.call_args_list))
        h.computer.call.assert_called_once()
        h.insert.assert_called_once()
        h.tap.assert_not_called()
        h.grab = mock.Mock(return_value=True)
        h.click({"role": "entry", "object_ref": ":1.12/input", "index": 3}, look)
        h.grab.assert_called_once()
        self.assertFalse(any(c.args[0] > 0.04 for c in h.pause.call_args_list))
        for pace, target, side in ((2.5, button, "left"), (1, button, "right"), (1, {"role": "button"}, "left")):
            h.pace = pace
            h.click(target, look, side)
            self.assertGreater(h.pause.call_args.args[0], 0)
        h.pace = 1
        h.shell.send = lambda **_: h.desk.update(focus={"id": 9})
        with self.assertRaisesRegex(Trouble, "window changed"):
            h.click(button, look)
        self.assertEqual(h.computer.call.call_count, 2)

    def test_refused_linux_input_cannot_fall_through_to_a_second_input(self):
        linux = _import_linux_module()
        h = linux.Controls.__new__(linux.Controls)
        h.selected = lambda _n: False
        look = Look({"id": 6}, 6, "current")
        target = {"index": 1, "actions": ["press"], "supports_editable_text": True}
        for reply in (Refused("stale snapshot"), {"ok": False}):
            with self.subTest(reply=reply):
                h.computer = SimpleNamespace(call=mock.Mock(side_effect=[reply, reply]))
                with self.assertRaises(Trouble):
                    h.press(target, look)
                with self.assertRaises(Trouble):
                    h.insert(target, look, "apricot")
                self.assertEqual(h.computer.call.call_count, 2)

    def test_no_post_type_sleep_on_synchronous_type(self):
        win = {"id": 1, "title": "Notes", "app": "Notes"}
        h = Hands.__new__(Hands)
        h.alive = h.tick = lambda: None
        h.note = lambda *_, **__: None
        h.desk = {"focus": win, "windows": [win]}
        h.look_now = Look(win, 1)
        h.changed = threading.Condition()
        h.clipboard_enabled = False
        h.send = lambda kind, **args: False if kind == "secret" else True
        h.pause = mock.Mock()
        h.type("short text", Look(win, 1))
        h.pause.assert_not_called()

    def test_adaptive_tap_settle_exits_early_when_desk_changes(self):
        win1 = {"id": 1, "title": "Main", "app": "Browser"}
        win2 = {"id": 2, "title": "Dialog", "app": "Browser"}
        h = Hands.__new__(Hands)
        h.alive = h.tick = lambda: None
        h.desk = {"focus": win1, "windows": [win1]}
        h.changed = threading.Condition()
        h.apps = {}

        # Deliver the window event during the first condition wait. A real timer
        # can miss the entire deadline while the test runner is descheduled.
        elapsed = 0.0

        def advance(seconds):
            nonlocal elapsed
            elapsed += seconds

        def changed(timeout):
            self.assertGreaterEqual(timeout, 0.015)
            advance(0.015)
            h.set_desk({"focus": win2, "windows": [win1, win2]})
            return True

        h.send = mock.Mock(return_value=True)
        with mock.patch("hands.time", SimpleNamespace(monotonic=lambda: elapsed, sleep=advance)):
            with mock.patch.object(h.changed, "wait", side_effect=changed) as wait:
                h.tap(100, 100)
                wait.assert_called_once()
                self.assertEqual(h.desk["focus"], win2)
                self.assertAlmostEqual(elapsed, 0.015 + 0.05)
            elapsed = 0.0
            with mock.patch.object(h.changed, "wait", side_effect=advance):
                h.tap(100, 100)
                self.assertAlmostEqual(elapsed, 0.15)

    def test_mac_typing_secret_skips_dummy_type_text_rpc(self):
        win = {"id": 1, "title": "Login", "app": "Safari"}
        h = mac.Hands.__new__(mac.Hands)
        h.desk = {"focus": win, "windows": [win]}
        h.words = False
        rpc_calls = []

        def call(name, **args):
            rpc_calls.append((name, args))
            if name == "get_app_state":
                return {
                    "snapshot_id": "s1",
                    "accessibility_tree": [],
                    "typing": {"target": 1, "secret": True},
                }
            raise AssertionError(f"unexpected RPC {name}")

        h.computer = SimpleNamespace(call=call, has_output_path=lambda *p: p == ("get_app_state", "typing", "secret"))
        h.look_now = h.read(win)
        self.assertEqual(len(rpc_calls), 1)
        # Fresh look with typing.secret=True skips dummy type_text("") with 0 RPCs!
        self.assertTrue(h.send("secret"))
        self.assertEqual(len(rpc_calls), 1)

        # Fresh look with typing.secret=False also uses 0 RPCs!
        h.look_now = Look(win, 1, "s2", [], {"target": 1, "secret": False})
        self.assertFalse(h.send("secret"))
        self.assertEqual(len(rpc_calls), 1)

        # Stale look refreshes via get_app_state (no dummy type_text("")).
        h.look_now.stale = True
        self.assertTrue(h.send("secret"))
        self.assertEqual([c[0] for c in rpc_calls], ["get_app_state", "get_app_state"])

        # Older computer-use-mac without typing.secret falls back to dummy type_text("").
        old_calls = []
        h_old = mac.Hands.__new__(mac.Hands)
        h_old.desk = {"focus": win, "windows": [win]}
        h_old.look_now = Look(win, 1, "s1", [], {"target": 1})

        def old_call(name, **args):
            old_calls.append((name, args))
            raise Refused("password field")

        h_old.computer = SimpleNamespace(call=old_call)
        self.assertTrue(h_old.send("secret"))
        self.assertEqual(old_calls, [("type_text", {"text": ""})])


class MacEventDrivenFocus(unittest.TestCase):
    """Pushed {"t":"desk"} events from App.swift disable spawning the 2nd 120ms poller."""

    def test_pushed_desk_before_watch_never_spawns_poller(self):
        h = mac.Hands.__new__(mac.Hands)
        h.changed = threading.Condition()
        h.apps = {}
        h.desk = {"focus": None, "windows": []}
        win = {"id": 1, "title": "Editor", "app": "TextEdit"}
        h.set_desk({"t": "desk", "focus": win, "windows": [win]})
        with mock.patch.object(mac, "start") as start_mock:
            h.watch(lambda d: None)
            time.sleep(0.05)
            start_mock.assert_not_called()

    def test_pushed_desk_during_grace_window_avoids_spawning_poller(self):
        h = mac.Hands.__new__(mac.Hands)
        h.PUSH_WAIT = 0.25
        h.changed = threading.Condition()
        h.apps = {}
        h.desk = {"focus": None, "windows": []}
        win = {"id": 1, "title": "Editor", "app": "TextEdit"}
        with mock.patch.object(mac, "start") as start_mock:
            h.watch(lambda d: None)
            time.sleep(0.02)
            h.set_desk({"t": "desk", "focus": win, "windows": [win]})
            time.sleep(0.08)
            start_mock.assert_not_called()

    def test_late_pushed_desk_stops_fallback_poller_and_closes_helper(self):
        h = mac.Hands.__new__(mac.Hands)
        h.PUSH_WAIT = 0.02
        h.changed = threading.Condition()
        h.apps = {}
        h.desk = {"focus": None, "windows": []}
        listed = {"windows": [{"window_id": 1, "title": "Letter", "app": "TextEdit", "pid": 0, "focused": True, "bounds": dict.fromkeys(("x", "y", "width", "height"), 0)}]}
        closed = threading.Event()
        polled = threading.Event()
        fake_comp = SimpleNamespace(call=lambda *_, **__: listed, close=lambda: closed.set())
        with mock.patch.object(mac, "start", return_value=fake_comp):
            h.watch(lambda desk: (h.set_desk(desk), polled.set()))
            self.assertTrue(polled.wait(1.0))
            self.assertFalse(closed.is_set())
            # Now an external pushed desk arrives from App.swift -> poller must stop and close.
            h.set_desk({"t": "desk", "focus": {"id": 2, "title": "Browser", "app": "Safari"}, "windows": []})
            self.assertTrue(closed.wait(1.0))


class ComputerDiagnosticsAndSchema(unittest.TestCase):
    """4 KB stderr ring buffer capture and MCP tools/list schema negotiation."""

    def _write_helper(self, tmp, body):
        path = Path(tmp) / "helper.py"
        path.write_text(textwrap.dedent(body), encoding="utf-8")
        return [sys.executable, str(path)]

    def test_stderr_4kb_ring_buffer_logged_on_refusal_and_crash_without_leaks(self):
        helper = """
            import json, sys
            for line in sys.stdin:
                m = json.loads(line)
                method = m.get("method")
                if method == "initialize":
                    print(json.dumps({"id": m["id"], "result": {"capabilities": {}}}), flush=True)
                elif method == "tools/call":
                    name = m["params"]["name"]
                    if name == "refuse_loud":
                        sys.stderr.write("START_EVICTED_" + ("X" * 5000) + "_TAIL_REFUSAL\\n")
                        sys.stderr.flush()
                        print(json.dumps({"id": m["id"], "result": {"isError": True, "content": [{"type": "text", "text": "focus lost"}]}}), flush=True)
                    elif name == "crash_loud":
                        sys.stderr.write("FATAL_CRASH_REASON\\n")
                        sys.stderr.flush()
                        sys.exit(2)
        """
        with tempfile.TemporaryDirectory() as tmp, warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            c = Computer(*self._write_helper(tmp, helper))
            try:
                err_buf = io.StringIO()
                with mock.patch.object(sys, "stderr", err_buf), self.assertRaises(Refused) as raised:
                    c.call("refuse_loud")
                self.assertEqual(raised.exception.why, "focus lost")
                tail = c.stderr_tail()
                self.assertLessEqual(len(tail.encode("utf-8")), Computer.STDERR_MAX)
                self.assertIn("_TAIL_REFUSAL", tail)
                self.assertNotIn("START_EVICTED_", tail)
                self.assertIn("_TAIL_REFUSAL", err_buf.getvalue())

                crash_buf = io.StringIO()
                with mock.patch.object(sys, "stderr", crash_buf), self.assertRaisesRegex(Trouble, "stopped"):
                    c.call("crash_loud")
                self.assertIn("FATAL_CRASH_REASON", c.stderr_tail())
                self.assertIn("FATAL_CRASH_REASON", crash_buf.getvalue())
            finally:
                c.close()
            del c
            gc.collect()
        self.assertEqual([w for w in caught if issubclass(w.category, ResourceWarning)], [])

    def test_schema_feature_detection_and_linux_require_focused_window_id(self):
        helper = """
            import json, sys
            TOOLS = [
                {
                    "name": "type_text",
                    "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}, "require_focused_window_id": {"type": "integer"}}},
                },
                {
                    "name": "press_key",
                    "inputSchema": {"type": "object", "properties": {"key": {"type": "string"}, "require_focused_window_id": {"type": "integer"}}},
                },
                {
                    "name": "click",
                    "inputSchema": {"type": "object", "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}, "require_focused_window_id": {"type": "integer"}}},
                },
                {
                    "name": "get_app_state",
                    "inputSchema": {"type": "object", "properties": {"window_id": {"type": "integer"}}},
                    "outputSchema": {"type": "object", "properties": {"typing": {"type": "object", "properties": {"secret": {"type": "boolean"}}}}},
                },
                {
                    "name": "screenshot",
                    "inputSchema": {"type": "object", "properties": {"window_id": {"type": "integer"}, "annotate": {"type": "boolean"}}},
                },
            ]
            for line in sys.stdin:
                m = json.loads(line)
                method = m.get("method")
                if method == "initialize":
                    print(json.dumps({"id": m["id"], "result": {"capabilities": {"tools": {}}}}), flush=True)
                elif method == "tools/list":
                    print(json.dumps({"id": m["id"], "result": {"tools": TOOLS}}), flush=True)
                elif method == "tools/call":
                    args = m["params"]["arguments"]
                    print(json.dumps({"id": m["id"], "result": {"structuredContent": {"ok": True, "echo": args}}}), flush=True)
        """
        linux = _import_linux_module()
        with tempfile.TemporaryDirectory() as tmp:
            c = Computer(*self._write_helper(tmp, helper))
            self.addCleanup(c.close)
            self.assertTrue(c.has_tool("type_text"))
            self.assertTrue(c.has_param("type_text", "require_focused_window_id"))
            self.assertTrue(c.has_param("screenshot", "annotate"))
            self.assertTrue(c.has_output_path("get_app_state", "typing", "secret"))
            self.assertFalse(c.has_param("get_app_state", "require_focused_window_id"))

            # Verify linux.Hands passes require_focused_window_id on input calls when supported.
            h = linux.Hands.__new__(linux.Hands)
            h.alive = h.tick = lambda: None
            h.changed = threading.Condition()
            h.desk = {"focus": {"id": 42, "title": "Editor", "app": "Code"}, "windows": []}
            h.own = 0.0
            h.scale = 1.0
            h.computer = c
            seen_args = []
            orig_call = c.call

            def spy_call(name, **args):
                seen_args.append((name, dict(args)))
                return orig_call(name, **args)

            c.call = spy_call
            h.send_key(["Control_L", "s"])
            h.send_click(10, 20)
            h.send_focus(42)
            self.assertEqual(seen_args[0][0], "press_key")
            self.assertEqual(seen_args[0][1]["require_focused_window_id"], 42)
            self.assertEqual(seen_args[1][0], "click")
            self.assertEqual(seen_args[1][1]["require_focused_window_id"], 42)
            self.assertEqual(seen_args[2][0], "activate_window")
            self.assertNotIn("require_focused_window_id", seen_args[2][1])

            # Older computer-use-linux without require_focused_window_id must NOT receive it.
            c.tools = {"press_key": {"name": "press_key", "inputSchema": {"properties": {"key": {"type": "string"}}}}}
            seen_args.clear()
            h.send_key(["Control_L", "s"])
            self.assertNotIn("require_focused_window_id", seen_args[0][1])


class SetOfMarks(unittest.TestCase):
    """Lightweight Set-of-Marks screenshot annotator and computer-use-mac annotate=True delegation."""

    def test_mac_annotate_delegates_when_schema_supports_annotate(self):
        win = {"id": 7, "title": "Canvas", "app": "Figma", "x": 10, "y": 20, "w": 800, "h": 600}
        look = Look(win, 7, "s1", [])
        look.picture = View("RAW_BASE64", 800, 600, {"x": 10, "y": 20, "w": 800, "h": 600})
        rpc_calls = []

        def fake_rpc(method, params):
            rpc_calls.append((method, params))
            return {
                "content": [{"type": "image", "data": "ANNOTATED_BY_HELPER"}],
                "structuredContent": {"width": 800, "height": 600, "bounds": {"x": 10, "y": 20, "width": 800, "height": 600}},
            }

        h = mac.Hands.__new__(mac.Hands)
        h.computer = SimpleNamespace(has_param=lambda t, p: t == "screenshot" and p == "annotate", rpc=fake_rpc)
        self.assertTrue(maybe_annotate(look, h, prior_click_missed=True))
        self.assertEqual(look.picture.data, "ANNOTATED_BY_HELPER")
        self.assertTrue(rpc_calls[0][1]["arguments"]["annotate"])

    def test_som_marks_maps_controls_and_sparse_grid(self):
        win = {"id": 1, "title": "App", "app": "App", "x": 100, "y": 50, "w": 400, "h": 200}
        nodes = [
            {"index": 3, "role": "button", "name": "Save", "states": ["showing", "sensitive"], "bounds": {"x": 140, "y": 70, "width": 80, "height": 30}},
            {"index": 4, "role": "text box", "name": "Search", "states": ["showing", "editable"], "bounds": {"x": 240, "y": 70, "width": 120, "height": 30}},
        ]
        look = Look(win, 1, "s1", nodes)
        look.picture = View("img", 800, 400, {"x": 100, "y": 50, "w": 400, "h": 200})  # 2x retina scale
        marks = som_marks(look)
        tags = [m[0] for m in marks]
        self.assertEqual(tags[:2], ["3", "4"])
        # Mapped at 2x scale: (140-100)*2 = 80, (70-50)*2 = 40
        self.assertEqual(marks[0][1:], (80.0, 40.0, 160.0, 60.0))
        # Sparse screen (<4 interactive controls) also gets 3x3 G1..G9 grid anchors.
        self.assertIn("G1", tags)
        self.assertIn("G9", tags)

    def test_annotate_graceful_noop_without_pillow_and_works_with_pillow(self):
        win = {"id": 1, "title": "App", "app": "App", "x": 0, "y": 0, "w": 200, "h": 100}
        node = {"index": 5, "role": "button", "name": "Go", "states": ["showing", "sensitive"], "bounds": {"x": 10, "y": 10, "width": 60, "height": 25}}
        look = Look(win, 1, "s1", [node])
        look.picture = View(base64.b64encode(b"fake-jpeg").decode(), 200, 100, {"x": 0, "y": 0, "w": 200, "h": 100})

        h = Hands.__new__(Hands)
        # Missing Pillow -> graceful None no-op, never raises.
        with mock.patch.dict(sys.modules, {"PIL": None}):
            self.assertIsNone(h.annotate(look))
            self.assertFalse(maybe_annotate(look, h, prior_click_missed=True))

        # With a Pillow implementation available -> draws badges and returns annotated View.
        drawn = []

        class FakeImg:
            width, height = 200, 100

            def convert(self, mode):
                return self

            def save(self, buf, format="JPEG", quality=82):
                buf.write(b"ANNOTATED_JPEG")

        class FakeDraw:
            def rectangle(self, xy, **kw):
                drawn.append(("rect", xy, kw))

            def text(self, xy, text, **kw):
                drawn.append(("text", xy, text))

        pil_pkg = types.ModuleType("PIL")
        pil_pkg.Image = SimpleNamespace(open=lambda bio: FakeImg())
        pil_pkg.ImageDraw = SimpleNamespace(Draw=lambda img: FakeDraw())
        with mock.patch.dict(sys.modules, {"PIL": pil_pkg}):
            self.assertTrue(maybe_annotate(look, h, prior_click_missed=True))
            self.assertEqual(base64.b64decode(look.picture.data), b"ANNOTATED_JPEG")
            self.assertTrue(any(d[0] == "text" and d[2] == "5" for d in drawn), drawn)
            raw_out = annotate_image(b"raw-bytes", [("7", 10, 10, 40, 20)])
            self.assertEqual(raw_out, b"ANNOTATED_JPEG")


if __name__ == "__main__":
    unittest.main()
