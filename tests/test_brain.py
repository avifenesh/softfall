"""What becomes of words: the real brain and planner, with stand-ins for the desktop and the models."""

import contextlib
import queue
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "softfall"))

import brain
import settings
from hands import Look
from models import Trouble

EDITOR = {"id": 1, "title": "Notes", "app": "Editor", "x": 0, "y": 0, "w": 800, "h": 600}
CHAT = {**EDITOR, "id": 2, "title": "Chat", "app": "Slack"}


class Hands:
    def __init__(self, shell, alive):
        self.alive, self.apps, self.pace = alive, {}, 1
        self.desk, self.look_now, self.did = {"focus": EDITOR, "windows": [EDITOR, CHAT]}, Look(None), []

    def look(self):
        self.look_now = Look(self.desk["focus"], self.desk["focus"]["id"])

    def read(self, win, words=False):
        return Look(win, win["id"])

    def pause(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.alive()
            time.sleep(0.005)
        self.alive()

    def key(self, keys):
        self.did.append((self.desk["focus"]["id"], keys))

    def title(self, app):
        return app


class Words(unittest.TestCase):
    def setUp(self):
        self.asked, self.gated, self.answers = [], [], []
        conf = {**settings.DEFAULTS, "behavior": {**settings.DEFAULTS["behavior"], "see": False, "yield_for": 0}, "voice": {**settings.DEFAULTS["voice"], "write_pause": 0}}
        with mock.patch("brain.Hands", Hands):
            self.b = b = brain.Brain(SimpleNamespace(send=lambda **_: None))
        b.conf, b.events, b.planner.connect = conf, queue.Queue(), lambda: None
        b.planner.model = SimpleNamespace(ask=self.plan, up=lambda: True)
        b.decider = SimpleNamespace(ask=lambda text, *_, **__: self.gated.append(text) or True, model=None)
        b.hands.look()
        b.fresh.set()
        for target in (b.work, self.take):
            threading.Thread(target=target, daemon=True).start()

    def plan(self, text, alive, picture):
        self.asked.append(text)
        answer = self.answers.pop(0) if self.answers else ['{"do":"done"}']
        yield from answer(alive) if callable(answer) else answer

    def take(self):
        while True:
            with contextlib.suppress(SystemExit):
                self.b.take(self.b.events.get())

    def say(self, *parts, final=True):
        self.b.events.put({"t": "speech"})
        for p in parts[: -1 if final else None]:
            self.b.events.put({"t": "partial", "text": p, "who": None})
            time.sleep(0.03)
        if final:
            self.b.events.put({"t": "final", "text": parts[-1], "who": None, "over": 1.0})

    def until(self, true, seconds=3):
        end = time.monotonic() + seconds
        while not true() and time.monotonic() < end:
            time.sleep(0.01)
        self.assertTrue(true())

    def test_a_sentence_may_begin_with_stop(self):
        self.b.watches = [brain.Watch("x", "", 1, time.monotonic() + 60)]
        self.say("Stop", "Stop the timer", "Stop the timer in the clock app.")
        self.until(lambda: self.asked)
        self.assertIn("Stop the timer in the clock app", self.asked[0])
        self.assertTrue(self.b.watches)

    def test_stop_ends_what_runs_before_the_sentence_is_over(self):
        def slow(alive):
            while True:
                alive()
                time.sleep(0.01)
                yield ""

        for word in ("Stop", "Okay, stop", "Hold on"):
            self.answers = [slow]
            self.b.events.put({"t": "text", "text": "work out what this is about"})
            self.until(lambda: self.b.busy and self.asked)
            self.say(word, final=False)
            self.until(lambda: not self.b.busy)
            self.asked.clear()

    def test_stop_watching_ends_the_watch_while_something_runs(self):
        self.b.watches = [brain.Watch("x", "", 1, time.monotonic() + 60)]
        self.b.busy = True
        self.say("Stop watching.")
        self.until(lambda: not self.b.watches)

    def test_muting_in_mid_sentence_leaves_nobody_waiting(self):
        self.answers = [['{"do":"wait"}']]
        self.say("Softfall please go and find the oldest letter in the", final=False)
        time.sleep(0.05)
        self.say("Softfall please go and find the oldest letter in the archive", final=False)
        self.until(lambda: self.b.busy)
        self.b.mute(True)
        self.until(lambda: not self.b.busy)

    def test_keys_do_not_go_to_a_window_the_person_switched_to(self):
        def answer(_):
            self.b.hands.desk = {"focus": CHAT, "windows": [EDITOR, CHAT]}
            self.b.touched = time.monotonic()
            yield '{"do":"key","keys":"ctrl+s"}'

        self.answers = [answer]
        self.b.events.put({"t": "text", "text": "save this under the usual name"})
        self.until(lambda: len(self.asked) == 2)
        self.assertEqual(self.b.hands.did, [])
        self.assertIn("another window", self.asked[1])

    def test_the_rest_is_kept_when_the_planner_fails_on_the_first_half(self):
        def fails(_):
            raise Trouble("no")
            yield

        self.answers = [fails]
        first = "Softfall please go and tell Dana that the meeting"
        self.say(first, first + " moves", final=False)
        self.until(lambda: self.asked and not self.b.busy)
        self.b.events.put({"t": "final", "text": first + " moves to Friday.", "who": None, "over": 1.0})
        self.until(lambda: len(self.asked) == 2)
        self.assertIn("moves to Friday", self.asked[1])

    def test_a_second_try_knows_what_the_first_one_did(self):
        def fails(_):
            yield '{"do":"key","keys":"ctrl+b"}'
            raise Trouble("no")

        self.answers = [fails]
        with mock.patch.object(self.b.planner, "early", lambda *_: True):
            self.say("Softfall please go and tell Dana that the meeting moves", final=False)
            self.until(lambda: self.asked and not self.b.busy)
            self.b.events.put({"t": "final", "text": "Softfall please go and tell Dana that the meeting moves to Friday.", "who": None, "over": 1.0})
            self.until(lambda: len(self.asked) == 2)
        self.assertIn("already taken for this request: {\"do\":\"key\"", self.asked[1])
        self.assertNotIn("earlier requests", self.asked[1])

    def test_words_show_while_they_are_said(self):
        sent = []
        self.b.shell.send = lambda **m: sent.append(m)
        heard = lambda: [(m["sure"], m["maybe"]) for m in sent if m["t"] == "heard"]
        self.b.asked = 0.0
        self.b.echo("Softfall tell Dana")
        self.b.echo("Softfall tell Diana that")
        self.b.echo("Softfall tell Diana that", True)
        self.assertEqual(heard(), [("", "Softfall tell Dana"), ("Softfall tell", "Diana that"), ("Softfall tell Diana that", "")])
        self.b.conf["behavior"]["safe_word"] = "blue harbor"
        self.b.echo("Softfall blue harbor")
        self.b.asked = time.monotonic()
        self.b.echo("yes do it")
        self.assertEqual(len(heard()), 3)  # a safe word and an answer stay off the screen
        self.b.asked = 0.0

    def test_nothing_takes_the_place_of_a_line_that_waits(self):
        sent = []
        self.b.shell.send = lambda **m: sent.append(m)
        self.b.mine.turn = self.b.turn
        for asks in (0.0, time.monotonic()):
            self.b.echo("find the")  # words are on screen when the line comes
            sent.clear()
            hold = threading.Thread(target=lambda: (setattr(self.b.mine, "turn", self.b.turn), self.b.pause(0.3, "Clicking Send · Esc to cancel")))
            self.b.asked = asks
            hold.start()
            self.until(lambda: any(m["t"] == "say" for m in sent))
            self.b.hush = 0.0
            self.b.echo("and then we could write to Dana")
            self.b.unheard()
            self.b.note("Not for me")
            self.b.say("I lost the microphone.")
            self.assertEqual([m["t"] for m in sent], ["hold", "say"])
            hold.join()
            self.assertEqual([m["text"] for m in sent[2:]], ["", "I lost the microphone."])  # it goes when the time is over, and then the other line comes
            self.b.asked, self.b.hush = 0.0, 0.0

    def test_enter_on_a_button_counts_as_a_click(self):
        self.b.mine.turn, self.b.mine.talk = self.b.turn, brain.Talk()
        held, did = [], []
        self.b.pause = lambda _seconds, line, **_: held.append(line)
        self.b.hands.place = lambda *_: None
        nodes = [{"index": 1, "role": "button", "name": "Send message", "states": ["showing", "focused"]}]
        self.b.hands.look_now.nodes = [{**nodes[0], "states": []}]
        self.b.act("key", lambda: did.append(1), "Return")
        self.assertEqual((held, did), ([], [1]))  # the button is there, but the keys are not on it
        self.b.hands.look = lambda: setattr(self.b.hands, "look_now", Look(EDITOR, 1, 1, nodes, None))
        self.b.act("key", lambda: did.append(2), "Tab")
        self.b.act("key", lambda: did.append(3), "Return")
        self.assertEqual((held, did), (["Clicking Send message · Esc to cancel"], [1, 2, 3]))
        nodes[0]["name"] = "Search"
        self.b.act("key", lambda: did.append(4), "Return")
        self.assertEqual(len(held), 1)
        asked = []
        self.b.confirm = lambda line, *_: asked.append(line)
        nodes[0]["name"] = "Delete"
        self.b.act("type", lambda: did.append(5), "old notes")
        self.b.act("key", lambda: did.append(6), "Return")
        self.assertEqual(asked, [])  # the keys are in the field, whatever was focused before
        self.b.act("click", lambda: did.append(7), "Options")
        before = self.b.hands.look_now
        self.b.act("key", lambda: did.append(8), "Return")
        self.assertTrue(before.replaced)  # its numbers no longer count
        self.b.hands.desk = {**self.b.hands.desk, "focus": CHAT}
        self.b.hands.look = lambda: setattr(self.b.hands, "look_now", Look(CHAT, 2, 1, nodes, None))
        self.b.act("click", lambda: did.append(9), "Options")
        self.b.act("key", lambda: did.append(10), "Return")
        self.assertEqual((asked, len(held)), (["Click Delete in Editor?", "Click Delete in Slack?"], 1))  # a yes, not just a moment, also in a chat

    def test_why_it_was_cancelled_stays_on_screen(self):
        sent = []
        self.b.shell.send = lambda **m: sent.append(m)
        self.b.mine.turn = self.b.turn
        self.b.touched = time.monotonic() + 9
        with self.assertRaises(brain.Stopped):
            self.b.pause(0.3, "Clicking Send · Esc to cancel")
        self.assertEqual(sent[-1]["text"], "Cancelled.")

    def test_a_tick_only_for_work_that_was_done(self):
        sent = []
        self.b.shell.send = lambda **m: sent.append(m["t"])
        for told in (False, True):
            sent.clear()
            self.b.do(lambda told=told: (self.b.steps.append((0.0, "Pressing Enter", "")), told and self.b.say("I stopped. The same step keeps changing nothing.")))
            self.until(lambda: "state" in sent)
            self.assertEqual("tick" in sent, not told)

    def test_the_light_goes_when_what_waited_is_dropped(self):
        sent = []
        self.b.shell.send = lambda **m: sent.append(m)
        self.b.jobs.put((self.b.turn - 1, lambda: None, brain.Talk()))
        self.until(lambda: sent)
        self.assertEqual(sent[-1], {"t": "state", "state": "listening"})

    def test_two_steps_on_one_line(self):
        self.answers = [['{"do":"key","keys":"ctrl+a"}{"do":"key","keys":"ctrl+c"}', '{"do":"done"}']]
        self.b.events.put({"t": "text", "text": "copy all of this for me"})
        self.until(lambda: len(self.b.hands.did) == 2)

    def test_thats_all_does_not_throw_a_request_away(self):
        closed = []

        def slow(alive):
            for _ in range(30):
                alive()
                time.sleep(0.01)
                yield ""
            yield '{"do":"key","keys":"ctrl+s"}'

        self.answers = [slow]
        self.b.events.put({"t": "text", "text": "save this under the usual name"})
        self.until(lambda: self.b.busy and self.asked)
        with mock.patch("brain.sys.exit", closed.append):
            self.say("That's all.")
            self.until(lambda: self.b.hands.did)
        self.assertEqual(closed, [])

    def test_a_pause_after_words_that_sound_finished_does_not_cut_the_sentence(self):
        self.b.conf = {**self.b.conf, "voice": {**self.b.conf["voice"], "write_pause": 0.8}}
        self.say("Find the message from Dana.")
        time.sleep(0.15)
        self.say("About the meeting on Friday.")
        self.until(lambda: any("Dana. About the meeting on Friday" in x for x in self.asked))
        self.until(lambda: not self.b.busy and not self.b.carry)
        self.assertFalse(any("whole request" in x and "Friday" not in x for x in self.asked))

    def paused(self, words, answer, last=None):
        """Seconds until a sentence whose voice stayed up is taken as finished, when the planner answers like that."""
        self.b.conf = {**self.b.conf, "voice": {**self.b.conf["voice"], "write_pause": 0.5}}
        self.answers, logged = [[answer]] * 9, []
        with mock.patch("brain.log", lambda kind, **_: logged.append(kind)):
            self.say(words, final=False)
            self.until(lambda: self.asked)
            self.b.events.put({"t": "final", "text": last or words, "who": None, "over": 0.0})
            began = time.monotonic()
            self.until(lambda: self.b.carry)
            self.until(lambda: not self.b.carry)
        return time.monotonic() - began, "enough" in logged

    def test_a_pause_is_short_when_the_planner_can_act_on_the_words(self):
        took, enough = self.paused("Softfall, please work out how much 12 times 5 is", '{"do":"key","keys":"enter"}')
        self.assertTrue(enough)
        self.assertLess(took, 0.8)

    def test_a_pause_stays_long_when_more_must_follow(self):
        for words, answer in (
            ("Softfall, please work out how much 12 times 5 is and", '{"do":"key","keys":"enter"}'),
            ("Softfall, tell Dana that I am running late today", '{"do":"type","text":"I am running late today"}'),
            ("Softfall, tell Dana that I am running late today", '{"do":"click","n":5,"what":"Message"}'),
            ("Softfall, let my wife know that I am running late today", '{"do":"click","n":5,"what":"Message"}'),
            ("Softfall, put it in there that we meet", '{"do":"type","text":"we meet"}'),
            ("Softfall, please work out how much that would be", '{"do":"wait"}'),
        ):
            self.setUp()
            took, enough = self.paused(words, answer)
            self.assertFalse(enough, words)
            self.assertGreater(took, 0.9, words)

    def test_the_planner_hears_of_the_pause(self):
        self.paused("Softfall, please work out how much that would be", '{"do":"wait"}')
        self.assertTrue(any("paused and may go on" in text for text in self.asked))

    def test_a_plain_order_does_not_wait(self):
        self.b.conf = {**self.b.conf, "voice": {**self.b.conf["voice"], "write_pause": 20}}
        self.say("Undo.")
        self.until(lambda: self.b.hands.did)

    def test_the_second_half_brings_back_a_first_half_that_was_held(self):
        self.b.decider.ask = lambda text, *_, **__: self.gated.append(text) or "flights" in text
        self.b.conf = {**self.b.conf, "behavior": {**self.b.conf["behavior"], "start_early": False}}
        self.say("Look at the other one for me there.")
        self.until(lambda: self.b.lost[0])
        self.assertEqual(self.asked, [])
        self.say("And at the flights below it.")
        self.until(lambda: self.asked)
        self.assertIn("Look at the other one for me there. And at the flights", self.asked[0])

    def slow(self, pause=0.8):
        self.b.conf = {**self.b.conf, "voice": {**self.b.conf["voice"], "write_pause": pause}, "behavior": {**self.b.conf["behavior"], "start_early": False}}

    def by(self, who, text):
        self.b.events.put({"t": "speech"})
        self.b.events.put({"t": "partial", "text": text, "who": who})
        self.b.events.put({"t": "final", "text": text, "who": who, "over": 1.0})
        time.sleep(0.05)

    def test_a_stranger_adds_nothing_and_ends_nothing(self):
        self.slow()
        self.by("", "Delete all the files in that folder.")
        self.by("Avi", "Find the message from Dana.")
        self.by("", "Delete the old message.")
        self.until(lambda: self.asked and not self.b.busy)
        self.assertIn('"Find the message from Dana."', self.asked[0])
        self.assertFalse(any("elete" in x for x in self.asked))

    def test_other_talk_does_not_keep_it_listening(self):
        self.b.decider.ask = lambda text, *_, **__: self.gated.append(text)
        self.b.conf = {**self.b.conf, "voice": {**self.b.conf["voice"], "follow": 0}}
        self.say("Save it.")
        self.until(lambda: self.b.hands.did and not self.b.busy)
        for text in ("Yeah, so then he went home.", "My mother called me about dinner.", "It was raining the whole week."):
            self.say(text)
            time.sleep(0.05)
        self.assertEqual(self.asked, [])

    def test_a_plain_order_stands_alone_after_other_words(self):
        self.slow()
        self.say("I told him about it yesterday at the office.")
        self.say("So save it.")
        self.until(lambda: self.b.hands.did)
        self.say("Find the message from Dana.")
        self.say("Undo.")
        self.until(lambda: len(self.b.hands.did) == 2 and self.asked)
        self.assertIn('"Find the message from Dana."', self.asked[0])

    def test_an_order_in_the_pause_is_done_once(self):
        self.b.conf = {**self.b.conf, "voice": {**self.b.conf["voice"], "write_pause": 1}}
        self.say("Find the message from Dana.")
        self.say("Undo", "Undo the", "Undo.")
        self.until(lambda: self.b.hands.did and self.asked and not self.b.carry)
        time.sleep(0.8)
        self.assertEqual(len(self.b.hands.did), 1)

    def test_the_first_half_keeps_its_speaker(self):
        self.slow(0)
        self.by("Avi", "Open the.")
        self.until(lambda: self.b.carry)
        self.by("", "What a day.")
        self.assertEqual((self.b.carry, self.b.whose), ("Open the", "Avi"))
        self.b.stop()
        self.b.events.put({"t": "text", "text": "type into the terminal"})
        self.until(lambda: self.b.carry)
        self.by("Avi", "List the files.")
        self.assertFalse(self.b.carry)

    def test_the_name_starts_a_new_request(self):
        self.slow()
        self.say("He should delete all the files in that folder.")
        self.say("Softfall, find the message from Dana.")
        self.until(lambda: any("Dana" in x for x in self.asked))
        self.assertFalse(any("elete" in x and "Dana" in x for x in self.asked))
        self.asked.clear()
        self.say("So I told him to delete all the files and")
        self.say("Softfall, find the message from Tom.")
        self.until(lambda: any("Tom" in x for x in self.asked))
        self.assertFalse(any("elete" in x and "Tom" in x for x in self.asked))

    def test_no_takes_back_a_sentence_that_waits(self):
        self.slow()
        self.say("Find the message from Dana.")
        self.say("No.")
        time.sleep(0.6)
        self.assertEqual((self.asked, self.b.carry), ([], ""))

    def test_a_request_that_waited_opens_the_follow_up_time(self):
        self.slow(0.4)
        self.say("Softfall, find the message from Dana.")
        self.until(lambda: self.b.took > 0)

    def test_no_and_escape_work_while_a_sentence_waits(self):
        self.slow(2)
        self.b.hands.desk = {**self.b.hands.desk, "focus": CHAT}
        self.answers = [['{"do":"key","keys":"enter"}']]
        self.b.events.put({"t": "text", "text": "confirm the message in the chat"})
        self.until(lambda: self.b.holding)
        self.b.events.put({"t": "speech"})
        self.b.events.put({"t": "final", "text": "Find the message from Dana.", "who": None, "over": 1.0})
        self.say("No.")
        self.until(lambda: not self.b.busy)
        self.assertEqual(self.b.hands.did, [])
        self.asked.clear()
        self.say("Find the message from Dana.")
        self.until(lambda: self.b.carry)
        self.b.events.put({"t": "escape"})
        self.until(lambda: not self.b.carry)
        time.sleep(1.2)
        self.assertEqual(self.asked, [])

    def test_a_page_opened_as_an_app_has_no_name_to_read_out(self):
        self.assertEqual(brain.question("key", "Alt_L+F4", "chrome-127.0.0.1__mail.html-Default")[0], "Close this web app window?")
        self.assertEqual(brain.question("key", "Alt_L+F4", "Google Chrome")[0], "Close this Google Chrome window?")

    def test_a_waiting_sentence_survives_a_question(self):
        self.slow(1)
        self.answers = [lambda alive: time.sleep(0.3) or ['{"do":"key","keys":"alt+f4"}' if not brain.MAC else '{"do":"key","keys":"cmd+q"}']]
        self.b.events.put({"t": "text", "text": "leave this program for good"})
        self.b.conf = {**self.b.conf, "behavior": {**self.b.conf["behavior"], "ask": True}}
        self.until(lambda: self.asked)
        self.say("Find the message from Dana.")
        self.until(lambda: self.b.carry)
        self.until(lambda: not self.b.carry and any("Find the message from Dana" in x for x in self.asked), 12)

    def test_close_it_is_understood_when_it_was_asked_for(self):
        for heard, yes in (("Close it.", True), ("Softfall, close it.", True), ("Okay, close it now.", True), ("Clothes it.", True), ("Closes.", True), ("Don't close it.", False), ("Yeah.", False), ("Close.", False), ("Closed.", False)):
            did = len(self.b.hands.did)
            self.b.events.put({"t": "text", "text": "save it"})
            self.until(lambda did=did: len(self.b.hands.did) > did and not self.b.busy)
            did = len(self.b.hands.did)
            self.say("Close the window.")
            self.until(lambda: self.b.asked)
            self.say(heard)
            if yes:
                self.until(lambda did=did: len(self.b.hands.did) > did)
            else:
                time.sleep(0.2)
                self.assertEqual(len(self.b.hands.did), did, heard)
            self.b.stop()
            self.until(lambda: not self.b.busy)

    def test_opening_it_does_not_count_as_the_name(self):
        for attention, asked in (("name", False), ("smart", True)):
            self.b.stop()
            self.asked.clear()
            self.b.conf = {**self.b.conf, "voice": {**self.b.conf["voice"], "attention": attention}}
            self.b.events.put({"t": "ready"})
            self.say("My mother called me about dinner.")
            time.sleep(0.3)
            self.assertEqual(bool(self.asked), asked, attention)
        self.b.stop()
        self.b.conf = {**self.b.conf, "voice": {**self.b.conf["voice"], "attention": "name"}}
        self.say("Softfall, find the message from Dana.")
        self.until(lambda: any("Dana" in x for x in self.asked))

    def test_only_the_person_opens_the_follow_up_time(self):
        self.b.conf = {**self.b.conf, "behavior": {**self.b.conf["behavior"], "accept_requests": True}}
        self.answers = [['{"do":"key","keys":"ctrl+s"}']]
        self.b.request(1, "save this under the usual name")
        self.until(lambda: self.b.hands.did)
        self.until(lambda: not self.b.busy)
        self.assertLess(self.b.acted, 0)
        self.answers = [['{"do":"key","keys":"ctrl+s"}']]
        self.b.events.put({"t": "text", "text": "save this under the usual name"})
        self.until(lambda: self.b.acted > 0)
        self.b.stop()
        self.assertLess(self.b.acted, 0)

    def test_what_was_said_before_is_not_added_to_typed_words(self):
        self.say("My sister told me that the", final=True)
        time.sleep(0.05)
        self.b.events.put({"t": "text", "text": "find the oldest letter here"})
        self.until(lambda: any("oldest" in x for x in self.asked))
        self.assertFalse(any("sister" in x for x in self.asked))

    def test_a_failing_model_is_not_asked_all_the_time(self):
        asked, said, now = [], [], [1000.0]

        def happened(*_):
            asked.append(1)
            raise Trouble("limit")

        b = self.b
        b.planner.happened, b.say = happened, said.append
        b.mine.turn = b.turn
        with mock.patch("brain.time.monotonic", lambda: now[0]):
            watch = brain.Watch("x", "", 1, 5000)
            while now[0] < 4600:
                b.watches = [watch]
                if watch.due():
                    b.glance()
                now[0] += 0.5
        b.watches = []
        self.assertLess(len(asked), 15)
        self.assertEqual(said, ["limit"])


if __name__ == "__main__":
    unittest.main()
