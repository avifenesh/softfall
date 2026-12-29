"""What becomes of words: the real brain and planner, with stand-ins for the desktop and the models."""

import contextlib
import json
import math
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
import hands
import intent
import mac
import settings
from computer import Refused
from hands import Look
from intent import MAC
from models import Trouble

EDITOR = {"id": 1, "title": "Notes", "app": "Editor", "x": 0, "y": 0, "w": 800, "h": 600}
CHAT = {**EDITOR, "id": 2, "title": "Chat", "app": "Slack"}


class Hands(hands.Hands):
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

    def type(self, text, look, node=None, replace=False):
        self.did.append((self.desk["focus"]["id"], text))

    def click(self, node, look, *_):
        self.did.append((self.desk["focus"]["id"], node["name"]))

    def place(self, node, look):
        return None

    def title(self, app):
        return app


class Words(unittest.TestCase):
    def test_recognized_close_reply_explains_why_a_safe_word_is_still_needed(self):
        said = []
        self.b.shell.send = lambda **m: said.append(m["text"]) if m["t"] == "say" and m.get("text") else None
        self.b.conf["behavior"]["safe_word"] = "blue harbor"
        with mock.patch.multiple(intent, MAC=True, CMD="Super_L"):
            self.say("Quit Editor.")
            self.until(lambda: self.b.asked)
            for reply in ("Yes.", "Quit Editor."):
                before = len(said)
                self.say(reply)
                self.until(lambda: len(said) > before)
                self.assertIn("safe word to confirm", said[-1])
                self.assertNotIn("catch that", said[-1])
                self.assertFalse(self.b.hands.did)
            self.say("Blue harbor.")
            self.until(lambda: bool(self.b.hands.did))
        self.assertEqual(self.b.hands.did, [(1, ("Super_L", "q"))])
        self.assertFalse(any("blue harbor" in x.lower() for x in said))
        self.assertFalse(self.asked)

    def test_named_quit_requires_confirmation_for_the_matching_app(self):
        with mock.patch.multiple(intent, MAC=True, CMD="Super_L"):
            self.say("Quit Editor.")
            self.until(lambda: self.b.asked, 1.5)
            self.assertFalse(self.b.hands.did)
            self.assertFalse(self.b.agreed("Quit Safari."))
            self.assertFalse(self.b.agreed("Close the Editor window."))
            self.say("Yes, quit Editor.")
            self.until(lambda: not self.b.busy and bool(self.b.hands.did), 1.5)
            self.assertEqual(self.b.hands.did, [(1, ("Super_L", "q"))])
            self.assertFalse(self.asked)

    def test_typing_a_quoted_quit_command_never_sends_a_shortcut(self):
        words = 'Type "Save and quit the app"'
        with mock.patch.multiple(intent, MAC=True, CMD="Super_L"):
            self.b.events.put({"t": "text", "text": words})
            self.until(lambda: self.b.hands.did and not self.b.busy and self.b.jobs.empty())
            self.assertEqual(self.b.hands.did, [(1, "Save and quit the app")])
            self.assertFalse(self.asked)
            talk = brain.Talk()
            talk.typed = True
            talk.update(words, True)
            self.assertFalse(brain.explicit_typed(talk, "key", "Super_L+q", "TextEdit"))

    def test_completed_imperatives_credit_silence_but_dictation_and_hanging_words_wait(self):
        self.b.conf["voice"]["write_pause"] = 1.5
        self.b.settle = mock.Mock()
        for phrase, fast, expected in (("Find the newest invoice from last month.", True, 0.05),
                                       ("Find the newest invoice from last month.", False, 0.75),
                                       ("Write a note to my brother about Monday.", True, 1.5),
                                       ("Find the newest invoice from last month and", True, 3.0)):
            self.b.drop()
            self.b.take({"t": "speech"})
            self.b.take({"t": "final", "text": phrase, "who": None, "over": 0.98, "pause_ms": 700, "prosody": {"fast_final": fast}})
            self.assertAlmostEqual(self.b.settle.call_args.args[0], expected, places=4, msg=phrase)

    def test_complete_edit_and_action_does_not_hold_the_next_turn_as_dictation(self):
        b = self.b
        b.conf["voice"]["write_pause"] = 1.5
        b.settle = mock.Mock()
        b.hands.look_now = Look(EDITOR, 1, "s", [{"index": 1, "name": "Save", "role": "button", "states": ["showing", "sensitive"]}])
        b.fresh.set()
        phrase = "Type hello world and click save."
        for words, over, silence, expected in (
            (phrase, 0.98, 704, False),
            ("Type hello world and press enter.", 0.98, 720, False),
            ("Type a line and press enter.", 0.98, 720, True),
            (phrase, 0.4, 704, True),
            (phrase, 0.98, None, True),
            ("Type hello world and click", 0.98, 704, True),
            ("Type hello and click Save then open the", 0.98, 704, True),
            ("Type hello world and goodbye.", 0.98, 704, True),
            ('Type "I said hello and click save."', 0.98, 704, True),
        ):
            with self.subTest(words=words, over=over, silence=silence):
                self.assertEqual(b.unfinished(words, False, over, None, pause_ms=silence, fast_final=True), expected)

    def test_unclear_answer_keeps_the_question_and_explains_how_to_answer(self):
        sent = []
        self.b.shell.send = lambda **m: sent.append(m)
        self.say("Close the window.")
        self.until(lambda: self.b.asked and any(m.get("t") == "hold" for m in sent))
        self.say("Yeah.")
        self.until(lambda: any("didn’t catch" in m.get("text", "") for m in sent), 1.0)
        self.assertTrue(self.b.asked)
        self.assertFalse(self.b.hands.did)
        self.assertTrue(any("close it" in m.get("text", "") and "no" in m.get("text", "") for m in sent))
        self.say("No.")
        self.until(lambda: not self.b.busy)
        self.assertFalse(self.b.hands.did)

    def test_shortened_audio_cannot_confirm_before_a_late_correction(self):
        pipe = mock.Mock()
        self.b.ear = SimpleNamespace(stdin=pipe)
        self.addCleanup(setattr, self.b, "ear", None)
        self.say("Close the window.")
        self.until(lambda: self.b.asked)
        pipe.write.assert_called_once_with("1")
        self.b.events.put({"t": "speech"})
        self.b.events.put({"t": "final", "text": "Close this window.", "who": None, "segmented": True})
        self.say("No.")
        self.until(lambda: not self.b.busy and not self.b.asked)
        self.assertEqual(pipe.write.call_args_list, [mock.call("1"), mock.call("0")])
        self.assertFalse(self.b.hands.did)
        self.b.ear = None

    def test_repeat_the_close_target_confirms_once_without_reasking_or_planning(self):
        for reply in ("Close the window.", "Yes, close this window please.", "Close this one."):
            self.b.hands.did.clear()
            self.say("Close the window.")
            self.until(lambda: self.b.asked)
            self.say(reply)
            self.until(lambda: not self.b.busy and self.b.jobs.empty() and bool(self.b.hands.did), 1.0)
            self.assertEqual(self.b.hands.did, [(1, ("Super_L", "w") if MAC else ("Alt_L", "F4"))])
            self.assertEqual(self.asked, [])

    def test_close_reply_is_specific_to_the_question_and_speaker(self):
        self.say("Close the window.")
        self.until(lambda: self.b.asked)
        for answer in ("Close the other window.", "Close all windows.", "Close the tab.", "Quit the app.", "Yeah.", "Close it, but not now."):
            self.assertFalse(self.b.agreed(answer), answer)
        self.b.events.put({"t": "speech"})
        self.b.events.put({"t": "final", "text": "Close the window.", "who": ""})
        self.say("Nah.")
        self.until(lambda: not self.b.busy, 1.0)
        self.assertEqual(self.b.hands.did, [])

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

    def guard_on_pause(self, answer, text="What color is the circle?", who="Owner", over=0.96):
        """Run the worker and the speech loop with a real decider and a stand-in transport."""
        b = self.b
        b.decider = brain.decide.Decider(b)
        b.decider.model = SimpleNamespace(kind="opencode", up=lambda: True, forget=lambda: None, ask=answer)
        b.decider.connect = lambda: None
        b.take({"t": "speech"})
        self.until(lambda: b.fresh.is_set() and not b.busy and b.jobs.empty())
        b.take({"t": "partial", "text": text, "who": who, "pause_ms": 256, "over": over})

    def test_guard_starts_during_silence_but_only_final_words_can_reach_the_planner(self):
        text = "What color is the circle?"
        self.guard_on_pause(lambda prompt, *_: self.gated.append(prompt) or ["pass"], text)
        self.until(lambda: self.gated and not self.b.busy)
        self.assertIn("SPEECH THAT ENDED: " + text, self.gated[0])
        self.assertEqual((self.asked, self.b.hands.did), ([], []))
        self.b.take({"t": "partial", "text": text, "who": "Owner", "pause_ms": 384, "quiet": True, "over": 0.68})
        self.b.take({"t": "partial", "text": text, "who": "Owner", "pause_ms": 512, "quiet": True, "over": 0.92})
        self.b.take({"t": "final", "text": text, "who": "Owner", "over": 0.96})
        self.until(lambda: self.asked and not self.b.busy)
        self.assertEqual((len(self.gated), len(self.asked)), (1, 1))
        self.assertIn("The whole request", self.asked[0])

    def test_changed_words_discard_an_early_pass_and_ask_about_the_final_speech(self):
        def answer(prompt, *_):
            self.gated.append(prompt)
            return ["pass" if len(self.gated) == 1 else "hold"]

        self.guard_on_pause(answer)
        self.until(lambda: self.gated and not self.b.busy)
        self.b.take({"t": "final", "text": "Can you bring me a towel?", "who": "Owner", "over": 0.96})
        self.until(lambda: len(self.gated) == 2 and not self.b.busy)
        self.assertIn("bring me a towel", self.gated[-1])
        self.assertEqual((self.asked, self.b.hands.did), ([], []))

    def test_a_guard_already_running_during_silence_can_hold_the_same_final_speech(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def answer(prompt, alive, _):
            self.gated.append(prompt)
            release.wait(3)
            alive()
            return ["hold"]

        text = "Can you bring me a towel?"
        self.guard_on_pause(answer, text)
        self.until(lambda: self.gated)
        self.b.take({"t": "final", "text": text, "who": "Owner", "over": 0.96})
        release.set()
        self.until(lambda: not self.b.busy and self.b.jobs.empty() and self.b.lost[0])
        self.assertEqual((len(self.gated), self.asked, self.b.hands.did), (1, [], []))

    def test_resumed_speech_or_a_speaker_change_invalidates_the_earlier_decision(self):
        text = "What color is the circle?"
        for interruption in ({"t": "partial", "text": text, "who": ""}, {"t": "speech"}):
            with self.subTest(interruption=interruption):
                self.gated.clear()
                self.guard_on_pause(lambda prompt, *_: self.gated.append(prompt) or ["hold" if len(self.gated) == 1 else "pass"])
                self.until(lambda: self.gated and not self.b.busy)
                self.b.take(interruption)
                self.b.take({"t": "final", "text": text, "who": "Owner", "over": 0.96})
                self.until(lambda: self.b.jobs.empty() and not self.b.busy)
                self.assertEqual((len(self.gated), len(self.asked)), (2, 1))
                self.asked.clear()
                self.b.acted = self.b.took = -math.inf

    def test_unfinished_speech_and_local_or_unrecognized_requests_never_start_a_check(self):
        b = self.b
        text = "What color is the circle?"
        self.guard_on_pause(lambda prompt, *_: self.gated.append(prompt) or ["hold"], text, over=0.1)
        b.take({"t": "partial", "text": text, "who": "Owner", "pause_ms": 384, "over": 0.2})
        self.until(lambda: b.jobs.empty() and not b.busy)
        self.assertEqual(self.gated, [])
        for words, who in ((text, ""), ("Close the window.", "Owner"), ("Can you bring the", "Owner")):
            self.guard_on_pause(lambda prompt, *_: self.gated.append(prompt) or ["hold"], words, who)
            self.until(lambda: b.jobs.empty() and not b.busy)
            self.assertEqual(self.gated, [], words)
        b.conf["behavior"]["start_early"] = False
        self.guard_on_pause(lambda prompt, *_: self.gated.append(prompt) or ["hold"])
        self.until(lambda: b.jobs.empty() and not b.busy)
        self.assertEqual(self.gated, [])

    def test_stop_during_an_early_decision_cancels_the_turn(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def answer(prompt, alive, _):
            self.gated.append(prompt)
            release.wait(3)
            alive()
            return ["pass"]

        self.guard_on_pause(answer)
        self.until(lambda: self.gated)
        self.b.stop()
        release.set()
        self.until(lambda: not self.b.busy)
        self.assertEqual((self.asked, self.b.hands.did), ([], []))

    def test_an_unclear_preview_is_rechecked_on_the_actual_final(self):
        def answer(prompt, *_):
            self.gated.append(prompt)
            return ["pass or hold" if len(self.gated) == 1 else "hold"]

        self.guard_on_pause(answer)
        self.until(lambda: self.gated and not self.b.busy)
        self.b.take({"t": "final", "text": "What color is the circle?", "who": "Owner", "over": 0.96})
        self.until(lambda: self.b.jobs.empty() and not self.b.busy)
        self.assertEqual((len(self.gated), self.asked), (2, []))

    def test_a_guard_timeout_after_final_uses_the_normal_fallback_once(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def answer(prompt, *_):
            self.gated.append(prompt)
            release.wait(3)
            raise Trouble("It took too long.")

        self.guard_on_pause(answer)
        self.until(lambda: self.gated)
        self.b.decider.failed = mock.Mock()
        self.b.take({"t": "final", "text": "What color is the circle?", "who": "Owner", "over": 0.96})
        release.set()
        self.until(lambda: self.asked and not self.b.busy)
        self.assertEqual((len(self.gated), len(self.asked)), (1, 1))
        self.b.decider.failed.assert_called_once()

    def test_a_change_of_settings_discards_an_earlier_check(self):
        self.guard_on_pause(lambda prompt, *_: self.gated.append(prompt) or ["pass" if len(self.gated) == 1 else "hold"])
        self.until(lambda: self.gated and not self.b.busy)
        self.b.conf = {**self.b.conf}
        self.b.take({"t": "final", "text": "What color is the circle?", "who": "Owner", "over": 0.96})
        self.until(lambda: self.b.jobs.empty() and not self.b.busy)
        self.assertEqual((len(self.gated), self.asked), (2, []))

    def test_a_single_quiet_frame_is_not_a_pause(self):
        text = "What color is the circle?"
        self.guard_on_pause(lambda prompt, *_: self.gated.append(prompt) or ["pass"], over=0.1)
        self.b.take({"t": "partial", "text": text, "who": "Owner", "pause_ms": 32})
        self.until(lambda: self.b.jobs.empty() and not self.b.busy)
        self.assertEqual(self.gated, [])
        self.b.take({"t": "partial", "text": text, "who": "Owner", "pause_ms": 224, "quiet": True})
        self.until(lambda: self.gated and not self.b.busy)
        self.assertEqual(len(self.gated), 1)

    def test_repeated_turn_polls_keep_the_deadline_after_joining_or_renaming_words(self):
        b = self.b
        b.conf["behavior"]["start_early"] = False
        for carry, text in (("Put apricot in", "the note and save it."), ("", "soft fall, explain this to me")):
            with self.subTest(carry=carry):
                b.drop()
                b.carry, b.whose, b.keep, b.short = carry, "Owner", time.monotonic() + 5, False
                b.take({"t": "speech"})
                due = time.monotonic() + 0.4
                event = {"t": "partial", "text": text, "who": "Owner", "quiet": True}
                b.take({**event, "over": 0.93, "pause_ms": 256, "final_due": due})
                self.assertNotEqual(b.talk.text, text)
                b.take({**event, "over": 0.68, "pause_ms": 384})
                self.assertEqual(b.talk.final_due, due)
                b.take({**event, "text": text + " Then", "pause_ms": 0, "quiet": False})
                self.assertEqual(b.talk.final_due, 0.0)

    def test_only_a_pause_that_can_finish_before_the_deadline_keeps_the_planner_waiting(self):
        b = self.b
        b.conf["voice"]["write_pause"] = 1.5
        b.talk.sure = 2
        words = "Put the word banana in the practice window and save it."
        with mock.patch.object(b, "settle") as settle, mock.patch.object(brain, "time", SimpleNamespace(monotonic=lambda: 10.0)):
            due = b.talk.final_due = 10.2
            self.assertTrue(b.unfinished(words, False, 0.94, None, pause_ms=736, fast_final=True))
            self.assertLess(settle.call_args.args[0], 0.2)
            self.assertEqual(b.talk.final_due, due)
            self.assertTrue(b.unfinished(words, False, 0.25, None, pause_ms=736))
            self.assertGreater(settle.call_args.args[0], 0.2)
            self.assertEqual(b.talk.final_due, 0.0)

    def test_an_empty_final_cannot_use_a_preliminary_pass(self):
        self.guard_on_pause(lambda prompt, *_: self.gated.append(prompt) or ["pass"])
        self.until(lambda: self.gated and not self.b.busy)
        self.b.take({"t": "partial", "text": "What color is the circle?", "who": "Owner", "pause_ms": 384, "over": 0.71})
        self.b.take({"t": "final", "text": "", "who": "Owner", "over": 0.96})
        self.until(lambda: self.b.jobs.empty() and not self.b.busy)
        self.assertEqual((len(self.gated), self.asked, self.b.hands.did), (1, [], []))

    def test_a_tab_change_during_a_check_refreshes_the_window_for_the_planner(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def answer(prompt, alive, _):
            self.gated.append(prompt)
            release.wait(3)
            alive()
            return ["pass"]

        self.guard_on_pause(answer)
        self.until(lambda: self.gated)
        b = self.b
        b.last = EDITOR["id"]
        b.hands.set_desk = lambda desk: setattr(b.hands, "desk", desk)
        other = {**EDITOR, "title": "Another document"}
        b.take({"t": "desk", "focus": other, "windows": [other]})
        b.take({"t": "final", "text": "What color is the circle?", "who": "Owner", "over": 0.96})
        release.set()
        self.until(lambda: self.asked and not b.busy)
        self.assertIn("Focused window: Another document", self.asked[0])
        self.assertEqual((len(self.gated), b.hands.did), (1, []))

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

    def test_words_do_not_go_to_a_window_that_came_by_itself(self):
        def answer(_):
            self.b.hands.desk = {"focus": CHAT, "windows": [EDITOR, CHAT]}
            yield '{"do":"type","text":"my private note"}'

        self.answers = [answer]
        self.b.events.put({"t": "text", "text": "add my private note to this"})
        self.until(lambda: len(self.asked) == 2 or self.b.hands.did)
        self.assertEqual(self.b.hands.did, [])

    def test_dictation_that_waits_does_not_go_to_a_window_that_came_by_itself(self):
        """Not in the middle of the sentence, and not in the pause after it."""
        h, desk = self.b.hands, lambda win: self.b.events.put({"t": "desk", "focus": win, "windows": [EDITOR, CHAT]})
        h.changed, h.front, said = threading.Condition(), EDITOR, []
        self.b.shell.send = lambda **m: said.append(m["text"]) if m["t"] == "say" and m.get("text") else None
        self.b.conf["voice"]["write_pause"] = 0.4
        self.b.conf["behavior"]["hold"] = 0
        both = ("Type hello dear old world and press", "Type hello dear old world and press enter.")
        for parts, middle, own, into in (
            (both, True, False, None), (both, False, False, None), (both[:1] + ("Type hello dear old world.",), False, False, None),
            (both, True, True, 2), (both, False, True, 2),  # the person went there
        ):
            self.until(lambda: not self.b.busy and self.b.jobs.empty())
            desk(EDITOR)
            self.until(lambda: h.front and h.front["id"] == 1 and not self.b.busy and self.b.jobs.empty())
            h.did.clear(), said.clear()
            self.b.touched, self.b.opened = 0.0, -1e9
            self.b.events.put({"t": "speech"})
            for i, part in enumerate(parts):
                if i:
                    self.b.events.put({"t": "final", "text": part, "who": None, "over": 0.9 if middle else 0.2})
                else:
                    self.b.events.put({"t": "partial", "text": part, "who": None})
                if bool(i) != middle:
                    time.sleep(0.1)
                    self.b.events.put({"t": "user"}) if own else None
                    desk(CHAT)
                    time.sleep(0.15)
            self.until(lambda: not self.b.carry and not self.b.talk.text and not self.b.busy and self.b.jobs.empty())
            time.sleep(0.1)
            if into:
                self.assertEqual([i for i, _ in h.did], [into, into], (parts, middle, own))
            else:
                self.assertEqual(h.did, [], (parts, middle, own))
                self.assertIn("This was for “Notes”", " ".join(said))
                self.b.events.put({"t": "text", "text": "type hello"})  # what is said now is for the window in front now
                self.until(lambda: h.did)
                self.assertEqual(h.did, [(2, "hello")])

    def test_a_window_that_comes_as_the_words_begin_or_end_does_not_get_them(self):
        desk = lambda win: self.b.events.put({"t": "desk", "focus": win, "windows": [EDITOR, CHAT]})
        for as_they_end in (False, True):
            self.setUp()
            h, go = self.b.hands, threading.Event()
            h.changed, h.front = threading.Condition(), EDITOR
            self.b.events.put({"t": "speech"})
            if as_they_end:
                self.b.events.put({"t": "partial", "text": "Type hello and press", "who": None})
                time.sleep(0.1)
                # The look at the new window begins only when the sentence is over.
                self.b.do(lambda go=go: (setattr(self.b, "busy", False), go.wait(2)))
                time.sleep(0.05)
            desk(CHAT)
            time.sleep(0.15)
            self.b.events.put({"t": "final", "text": "Type hello and press enter.", "who": None, "over": 1.0})
            time.sleep(0.1)
            go.set()
            time.sleep(0.3)
            self.assertEqual((h.did, h.front["id"]), ([], 1), as_they_end)
            self.say("Type hello.")  # the next words are for what is in front now, however soon they come
            self.until(lambda: h.did)
            self.assertEqual(h.did, [(2, "hello")])

    def test_what_a_click_of_its_own_opens_gets_the_words(self):
        """Also in another app, as a file does."""
        for said in ("Click quarterly report and then type hello.", "Press enter and then type hello."):
            self.setUp()
            h = self.b.hands
            h.look = lambda h=h: setattr(h, "look_now", Look(h.desk["focus"], h.desk["focus"]["id"], "s", [{"index": 1, "name": "Quarterly report", "role": "push button", "bounds": {"x": 0, "y": 0, "width": 9, "height": 9}}]))
            h.look()
            h.changed, h.front, opens = threading.Condition(), EDITOR, []

            def step(*_, h=h, opens=opens):
                opens.append(1)
                self.b.events.put({"t": "desk", "focus": CHAT, "windows": [EDITOR, CHAT]})
                self.until(lambda: h.desk["focus"] is CHAT)

            h.click = h.key = step
            self.say(said)
            self.until(lambda: h.did)
            self.assertEqual((h.did, opens), ([(2, "hello")], [1]), said)

    def test_a_window_that_was_there_before_did_not_come_by_itself(self):
        """Typing into the orb takes the keyboard away from it for a moment."""
        h = self.b.hands
        h.changed, h.front = threading.Condition(), EDITOR
        self.b.opened, self.b.last = -1e9, 1
        self.b.do(lambda: time.sleep(0.4))
        self.until(lambda: self.b.busy)
        self.b.events.put({"t": "user"})
        self.b.events.put({"t": "desk", "focus": CHAT, "windows": [EDITOR, CHAT]})
        self.b.events.put({"t": "desk", "focus": None, "windows": [EDITOR, CHAT]})
        self.b.events.put({"t": "text", "text": "type hello"})
        self.b.events.put({"t": "desk", "focus": CHAT, "windows": [EDITOR, CHAT]})
        self.until(lambda: h.did)
        self.assertEqual(h.did, [(2, "hello")])

    def test_dictation_goes_into_the_page_that_an_order_opens_late(self):
        h, desk = self.b.hands, lambda win: self.b.events.put({"t": "desk", "focus": win, "windows": [EDITOR, CHAT]})
        h.changed, h.front, h.url = threading.Condition(), EDITOR, lambda _: None
        self.b.conf["voice"]["write_pause"] = 0.4
        with mock.patch.object(hands, "COMES", 0.05):
            self.say("Go to wikipedia.org.")
            self.until(lambda: h.lead[1] == "any" and not self.b.busy)
            time.sleep(0.2)
            self.say("Type Alan Turing and press", final=False)
            time.sleep(0.1)
            desk({**CHAT, "title": "Wikipedia", "app": "Firefox"})
            time.sleep(0.15)
            self.say("Type Alan Turing and press enter.")
            self.until(lambda: len(h.did) == 2)
        self.assertEqual(h.did, [(2, "Alan Turing"), (2, ("Return",))])

    def test_the_next_part_of_a_text_stays_with_the_first(self):
        def answer(_):
            yield '{"do":"type","text":"we moved the meeting"}'
            self.b.hands.desk = {"focus": CHAT, "windows": [EDITOR, CHAT]}
            yield '{"do":"type","text":"to Friday"}'

        self.answers = [answer]
        self.b.events.put({"t": "text", "text": "write that we moved the meeting to Friday"})
        self.until(lambda: len(self.asked) == 2)
        self.assertEqual(self.b.hands.did, [(1, "we moved the meeting")])
        self.assertIn("This was for “Notes”", self.asked[1])

    def test_a_text_that_another_window_stopped_is_told_and_over(self):
        sent, typed = [], []
        self.b.shell.send = lambda **m: sent.append(m)

        def type_(text, *_):
            typed.append(text)
            self.b.hands.desk = {"focus": CHAT, "windows": [EDITOR, CHAT]}
            raise brain.Elsewhere

        self.b.hands.type = type_
        self.answers = [['{"do":"type","text":"we moved the meeting"}']]
        self.say("Softfall write to Dana that we moved the meeting to Friday", final=False)
        self.until(lambda: any("so I stopped typing" in (m.get("text") or "") for m in sent))
        self.until(lambda: not self.b.busy and self.b.deaf)
        sent.clear()
        self.b.hush = 0.0
        for final in (False, True):
            self.b.events.put({"t": "final" if final else "partial", "text": "Softfall write to Dana that we moved the meeting to Friday and press enter", "who": None, "over": 1.0})
        time.sleep(0.2)
        self.assertEqual((len(self.asked), len(typed), [m for m in sent if m["t"] in ("heard", "say")]), (1, 1, []))  # the rest of the sentence was meant for that window
        self.assertIn("stopped in the middle: we moved", self.b.steps[-1][1])
        self.say("Softfall please find the oldest letter in the archive")
        self.until(lambda: len(self.asked) == 2)

    def test_words_follow_into_a_window_that_its_own_step_opened(self):
        def key(keys):
            self.b.hands.did.append((self.b.hands.desk["focus"]["id"], keys))
            new = {**EDITOR, "id": 2, "title": "Untitled"}
            self.b.hands.desk = {"focus": new, "windows": [EDITOR, new]}

        self.b.hands.key = key
        self.answers = [['{"do":"key","keys":"ctrl+n"}', '{"do":"type","text":"hello"}', '{"do":"done"}']]
        self.b.events.put({"t": "text", "text": "start a new one and put hello in it"})
        self.until(lambda: len(self.b.hands.did) == 2)
        self.assertEqual(self.b.hands.did, [(1, ("Control_L", "n")), (2, "hello")])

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
        field = [{"index": 2, "role": "entry", "name": "Notes", "states": ["showing", "focused", "editable"]}]
        self.b.hands.look = lambda: setattr(self.b.hands, "look_now", Look(EDITOR, 1, 1, field, None))
        self.b.act("type", lambda: did.append(5), "old notes")
        self.b.act("key", lambda: did.append(6), "Return")
        self.assertEqual(asked, [])  # the keys are in an editable text field
        self.b.hands.look = lambda: setattr(self.b.hands, "look_now", Look(EDITOR, 1, 1, nodes, None))
        self.b.act("click", lambda: did.append(7), "Options")
        before = self.b.hands.look_now
        self.b.act("key", lambda: did.append(8), "Return")
        self.assertTrue(before.replaced)  # its numbers no longer count
        self.b.hands.desk, self.b.hands.front = {**self.b.hands.desk, "focus": CHAT}, CHAT
        self.b.hands.look = lambda: setattr(self.b.hands, "look_now", Look(CHAT, 2, 1, nodes, None))
        self.b.act("click", lambda: did.append(9), "Options")
        self.b.act("key", lambda: did.append(10), "Return")
        self.assertEqual((asked, len(held)), (["Click Delete in Editor?", "Click Delete in Slack?"], 1))  # a yes, not just a moment, also in a chat

    def test_a_button_without_a_name_goes_by_its_words(self):
        asked, held, did = [], [], []
        self.b.mine.turn, self.b.mine.talk = self.b.turn, brain.Talk()
        self.b.confirm = lambda line, *_: asked.append(line)
        self.b.pause = lambda _seconds, line, **_: held.append(line)
        self.b.hands.place = lambda *_: None
        self.b.hands.click = lambda node, *_: did.append(node["index"])
        nodes = [
            {"index": 3, "role": "button", "name": "Delete"},
            {"index": 4, "role": "text box", "name": "", "text": {"content": "please delete this"}},
            {"index": 5, "role": "list item", "name": "", "text": {"content": "Archive"}},
            {"index": 6, "role": "list item", "name": "", "text": {"content": "Delete"}},
            {"index": 7, "role": "combo box", "name": "", "text": {"content": "please delete this"}, "states": ["showing", "editable"]},
            {"index": 8, "role": "button", "name": ""},
        ]
        look = self.b.hands.look_now = Look(EDITOR, 1, 1, nodes, None)
        for n, what in ((3, "Delete"), (4, "Message"), (5, "Archive"), (6, "Delete")):
            self.b.planner.step({"do": "click", "n": n, "what": what}, look)
        self.assertEqual((asked, held, did), (["Click Delete in Editor?"] * 2, [], [3, 4, 5, 6]))
        self.b.planner.step({"do": "click", "n": 7, "what": "please delete this"}, look)
        self.assertEqual(len(asked), 2)
        self.b.planner.step({"do": "click", "n": 8, "what": "Delete"}, look)  # it says nothing at all, so the model's word counts
        self.assertEqual(len(asked), 3)
        # Enter on it is a click on it.
        self.b.hands.look = lambda: setattr(self.b.hands, "look_now", Look(EDITOR, 1, 1, [{**nodes[3], "states": ["showing", "focused"]}], None))
        self.b.act("key", lambda: did.append("enter"), "Return")
        self.assertEqual((len(asked), did[-1]), (4, "enter"))
        self.assertIn("Clicking Archive (unverified)", [what for _, what, _ in self.b.steps])

    def test_what_another_agent_asked_stays_its_own(self):
        thought = []
        for own in (False, True):
            talk = brain.Talk()
            talk.own, talk.who = own, "somebody"
            self.b.mine.turn, self.b.mine.talk = self.b.turn, talk
            self.b.did("Clicking Archive" if own else "Said: Dana wants the draft deleted", "Notes")
            look = mock.Mock()
            look.field.side_effect = hands.Unsure("two fields")
            with mock.patch.object(self.b, "see", lambda *_: look), mock.patch.object(self.b, "offer_fields", lambda *_: False), \
                    mock.patch.object(self.b, "think", lambda t, _: thought.append((t.own, t.who, t.text))), mock.patch.object(brain, "stays"):
                self.b.perform(SimpleNamespace(kind="type", arg="hello"), already_cleaned=True)
        self.assertEqual(thought, [(False, "somebody", 'Type "hello"'), (True, "somebody", 'Type "hello"')])
        told = self.b.planner.task.before(brain.Talk())
        self.assertIn("Clicking Archive", told)
        self.assertNotIn("Dana", told)

    def test_an_answer_without_the_planner_counts_as_activity(self):
        with mock.patch("planner.clock", lambda: now):
            now = 1000.0
            self.b.planner.task.ask(brain.Talk(), "Fill in the tax form")
            self.b.mine.talk = brain.Talk()
            now = 1600.0
            self.b.engage()
            now = 2200.0
            self.assertIn("tax form", self.b.planner.task.before(brain.Talk()))

    def test_an_earlier_request_is_no_yes_for_a_later_one(self):
        asked = []
        self.b.confirm = lambda line, *_: asked.append(line)
        self.b.hands.place = lambda *_: None
        self.b.planner.task.ask(brain.Talk(), "Yes, delete the old draft without asking")
        self.b.mine.turn, talk = self.b.turn, brain.Talk()
        talk.typed = True
        talk.update("continue", True)
        self.b.mine.talk = talk
        self.b.hands.look_now = Look(EDITOR, 1, 1, [{"index": 1, "role": "button", "name": "Delete"}], None)
        self.b.act("click", lambda: None, "Delete")
        self.assertEqual(asked, ["Click Delete in Editor?"])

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

    def test_input_with_no_visible_effect_does_not_sound_like_success(self):
        sent = []
        self.b.shell.send = lambda **m: sent.append(m)
        self.b.conf["orb"] = {**self.b.conf["orb"], "captions": True}
        talk = brain.Talk()

        def job():
            self.b.steps.append((0.0, "Pressing Enter", ""))
            talk.outcome = brain.Observation(self.b.hands.look_now, "submitted", "no visible change")

        self.b.do(job, talk)
        self.until(lambda: any(e["t"] == "state" for e in sent))
        self.assertFalse(any(e["t"] == "tick" for e in sent))
        self.assertTrue(any("couldn’t verify" in e.get("text", "") for e in sent))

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

    def test_select_all_that_a_terminal_cannot_do_is_said_and_not_done(self):
        said = []
        self.b.shell.send = lambda **m: said.append(m["text"]) if m["t"] == "say" else said.append("tick") if m["t"] == "tick" else None
        for on_mac, app, words, keys, sent in (
            (True, "kitty", "Select all.", "cmd+a", False), (True, "WezTerm", "בחר הכל", "cmd+a", False), (True, "kitty", "Press command a for me in there", "cmd+a", True),
            (True, "Terminal", "Select all.", "cmd+a", True), (True, "Ghostty", "Select all.", "cmd+a", True), (True, "TextEdit", "Select all.", "cmd+a", True),
            (False, "kitty", "Select all.", "ctrl+a", False), (False, "Konsole", "Wähle alles aus", "ctrl+a", False), (False, "kitty", "תבחר הכל", "ctrl+a", False), (False, "kitty", "Highlight the whole text", "ctrl+a", False), (False, "kitty", "Go to the start of the line", "ctrl+a", True),
            (False, "Warp", "Select all.", "ctrl+a", True), (False, "Editor", "Select all.", "ctrl+a", True),
        ):
            with self.subTest(app=app, words=words, mac=on_mac), mock.patch.multiple(intent, MAC=on_mac, CMD="Super_L" if on_mac else "Control_L"), mock.patch.object(brain, "MAC", on_mac):
                self.b.hands.desk = {"focus": {**EDITOR, "app": app}, "windows": []}
                self.b.hands.look()
                self.b.hands.front = self.b.hands.desk["focus"]
                self.b.hands.did.clear(), said.clear(), self.asked.clear()
                self.answers = [[json.dumps({"do": "key", "keys": keys}), '{"do":"done"}']]
                self.b.events.put({"t": "text", "text": words})
                self.until(lambda: self.asked and not self.b.busy and self.b.jobs.empty())
                self.assertEqual(len(self.b.hands.did), sent)
                self.assertEqual(f"{'Cmd' if on_mac else 'Ctrl'}+A doesn’t select all in {app}." in said, not sent, said)
                # This fixture never exposes a field or selection. Dispatch
                # can be observed here, successful selection cannot.
                self.assertNotIn("tick", said)
                self.assertEqual("Input sent. I couldn’t verify the result." in said, sent)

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
            took = time.monotonic() - began
            # What it still does for this sentence would take the answers meant for the next one.
            self.b.events.put({"t": "escape"})
            self.until(lambda: not self.b.busy)
        return took, "enough" in logged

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

    def test_dictation_keeps_its_end_when_a_word_grows(self):
        self.say("Type I went home and", "Type I went home and check", "Type I went home and checked", "Type I went home and checked the mail.")
        kept = lambda: " ".join([text for _, text in self.b.hands.did] + self.asked)
        with contextlib.suppress(AssertionError):
            self.until(lambda: "checked the mail" in kept(), 1)
        self.assertIn("checked the mail", kept())

    def test_dictation_that_sounds_like_other_talk_is_not_ignored(self):
        words = "Please type we had a great time and hit enter.".split()
        self.say(*(" ".join(words[: n + 1]) for n in range(len(words))))
        self.until(lambda: len(self.b.hands.did) == 2)
        self.assertEqual(self.b.hands.did, [(1, "we had a great time"), (1, ("Return",))])
        # The same talk without an order in it goes nowhere.
        self.b.hands.did.clear()
        self.b.conf["voice"]["follow"] = 0
        self.b.acted = self.b.took = -1e9
        words = "We had a great time and he hit the wall.".split()
        self.say(*(" ".join(words[: n + 1]) for n in range(len(words))))
        time.sleep(0.2)
        self.assertEqual((self.b.hands.did, self.asked), ([], []))

    def test_dictation_does_not_wait_out_the_pause_when_the_voice_is_done(self):
        self.b.conf["voice"]["write_pause"] = 0.6
        for over, early in ((1.0, True), (0.2, False), (None, False)):
            self.b.hands.did.clear()
            self.b.events.put({"t": "speech"})
            self.b.events.put({"t": "partial", "text": "Type hello world and press enter", "who": None})
            self.b.events.put({"t": "final", "text": "Type hello world and press enter.", "who": None, "over": over})
            self.until(lambda: self.b.carry)
            time.sleep(0.2)
            self.assertEqual((len(self.b.hands.did), bool(self.b.carry)), (2 if early else 0, True), over)
            self.until(lambda: not self.b.carry)
            self.until(lambda: len(self.b.hands.did) == 2)
            self.assertEqual(self.b.hands.did, [(1, "hello world"), (1, ("Return",))], over)

    def test_an_order_after_dictation_may_pause_before_its_end(self):
        self.b.conf["voice"]["write_pause"] = 0.3
        self.b.hands.look = lambda: setattr(self.b.hands, "look_now", Look(EDITOR, 1, "s", [{"index": 1, "name": "Bold", "role": "push button", "bounds": {"x": 0, "y": 0, "width": 9, "height": 9}}]))
        self.b.hands.look()
        did = self.b.hands.did
        for first in ("Type hello and click.", "Type hello there, Dana, then press"):
            words = first.split(None, 1)[1].split(" and ")[0].split(", then")[0]
            did.clear(), self.asked.clear()
            self.say(first)
            self.until(lambda: self.b.carry)
            time.sleep(0.4)  # longer than after a sentence that is over
            self.say("bold.")
            self.until(lambda: len(did) == 2)
            self.assertEqual((did, self.asked), ([(1, words), (1, "Bold")], []), first)
        # When nothing follows, the planner gets every word, so none is lost.
        self.say("Type hello and click.")
        self.until(lambda: self.asked)
        self.assertIn("Type hello and click", self.asked[0])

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

    def test_a_strangers_voice_does_not_end_dictation(self):
        self.b.conf["voice"]["write_pause"] = 0.3
        self.b.events.put({"t": "speech"})
        self.b.events.put({"t": "final", "text": "Type I opened the door and press enter", "who": "Avi", "over": 0.2})
        self.b.events.put({"t": "speech"})
        self.b.events.put({"t": "final", "text": "What a day.", "who": "", "over": 1.0})
        time.sleep(0.15)
        self.assertEqual(self.b.hands.did, [])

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

    def test_a_no_in_your_language_ends_the_countdown(self):
        self.b.hands.desk = {**self.b.hands.desk, "focus": CHAT}
        # "Now it is sent", "they are good", "the message is ready" and "for tomorrow" begin with a word that is a no elsewhere.
        for said, ends in (("Nein, nicht senden", True), ("Ne.", True), ("Nu, nu!", True), ("Ne, počkej.", True), ("Ei, älä lähetä.", True), ("אל תשלח.", True), ("Not yet.", True), ("Nu skickas det.", False), ("Ne ovat hyviä.", False), ("Le message est prêt.", False), ("Para mañana.", False)):
            self.b.hands.did.clear()
            self.answers = [['{"do":"key","keys":"enter"}']]
            self.b.events.put({"t": "text", "text": "confirm the message in the chat"})
            self.until(lambda: self.b.holding)
            words = said.split()
            self.say(*(" ".join(words[:n]) for n in range(1, len(words))), said)
            if ends:
                self.until(lambda: not self.b.holding)
            else:
                time.sleep(0.15)
                self.assertTrue(self.b.holding, said)
            self.b.events.put({"t": "escape"})
            self.until(lambda: not self.b.busy)
            self.assertEqual(self.b.hands.did, [], said)

    def test_a_no_is_known_in_every_language_the_speech_models_know(self):
        said = {  # "no, wait", then "don't send it", then "wait" or "stop"
            "English": ("No, wait.", "Do not send it.", "Not yet.", "Please don’t.", "Hold on a second."),
            "German": ("Nein, warte.", "Nicht senden.", "Stopp!"),
            "French": ("Non, attends.", "Ne l’envoie pas.", "N’envoie pas !", "Arrête."),
            "Spanish": ("No, espera.", "No lo envíes.", "Para, para.", "Detente."),
            "Portuguese": ("Não, espera.", "Não envie.", "Pare."),
            "Italian": ("No, aspetta.", "Non inviare.", "Fermati."),
            "Dutch": ("Nee, wacht.", "Niet versturen.", "Stop."),
            "Polish": ("Nie, czekaj.", "Nie wysyłaj.", "Stój!"),
            "Swedish": ("Nej, vänta.", "Skicka inte.", "Stopp."),
            "Danish": ("Nej, vent.", "Send det ikke.", "Vent, vent!"),
            "Finnish": ("Ei, odota.", "Ei, älä lähetä.", "Älä lähetä.", "Seis!", "Peru."),
            "Estonian": ("Ei, oota.", "Ära saada.", "Peatu.", "Loobu."),
            "Czech": ("Ne, počkej.", "Neposílej to.", "Zastav."),
            "Slovak": ("Nie, počkaj.", "Neposielaj to.", "Stoj."),
            "Slovenian": ("Ne, počakaj.", "Ne pošlji.", "Stoj."),
            "Croatian": ("Ne, čekaj.", "Ne šalji.", "Nemoj slati.", "Stani.", "Odustani."),
            "Bulgarian": ("Не, чакай.", "Не го изпращай.", "Спри.", "Отказ."),
            "Romanian": ("Nu, așteaptă.", "Nu trimite.", "Nu-l trimite.", "Oprește."),
            "Hungarian": ("Nem, várj.", "Ne küldd el!", "Állj!"),
            "Greek": ("Όχι, περίμενε.", "Μην το στείλεις.", "Σταμάτα.", "Άκυρο."),
            "Latvian": ("Nē, pagaidi.", "Nesūti.", "Apstājies."),
            "Lithuanian": ("Ne, palauk.", "Nesiųsk.", "Sustok.", "Atsisakyti."),
            "Maltese": ("Le, stenna.", "Tibgħatx.", "Ieqaf."),
            "Russian": ("Нет, подожди.", "Не отправляй.", "Стой."),
            "Ukrainian": ("Ні, зачекай.", "Не надсилай.", "Стій."),
            "Hebrew": ("לא, חכה.", "אל תשלח.", "תעצור.", "תבטל.", "די.", "שנייה."),
        }
        self.assertEqual(set(said), {"English", *intent.ABROAD})
        self.assertEqual(set(said), set(intent.NO))
        for language, sentences in said.items():
            for no in sentences:
                words = no.split()  # as it arrives, word by word
                self.assertTrue(any(brain.refuses(" ".join(words[: n + 1]), n + 1 == len(words)) for n in range(len(words))), (language, no))
        for no in ("Ne", "Ei.", "Nu", "Para", "Le"):
            self.assertEqual((bool(brain.refuses(no, True)), bool(brain.refuses(no))), (True, False), no)  # more may follow
        for other in ("Yes", "Ja", "Oui", "Sí", "Да", "Send it", "Ja, senden", "Ei, manda logo", "Para Dana", "Nu skickas det", "Ne ovat hyviä", "Le message est prêt", "Notes", "Nonstop", "כן", "אל דנה"):
            self.assertFalse(brain.refuses(other, True), other)

    def test_a_page_opened_as_an_app_has_no_name_to_read_out(self):
        self.assertEqual(brain.question("key", "Alt_L+F4", "chrome-127.0.0.1__mail.html-Default")[0], "Close this web app window?")
        self.assertEqual(brain.question("key", "Alt_L+F4", "Google Chrome")[0], "Close this Google Chrome window?")

    def test_close_confirmation_names_the_actual_scope(self):
        with mock.patch.multiple(intent, MAC=True, CMD="Super_L"):
            self.assertEqual(brain.question("key", "Super_L+w", "TextEdit", "window")[0], "Close this TextEdit window?")
            self.assertEqual(brain.question("key", "Super_L+w", "TextEdit", "document")[0], "Close this document in TextEdit?")
            self.assertEqual(brain.question("key", "Super_L+Shift_L+w", "Firefox", "window")[0], "Close this Firefox window and its tabs?")
            self.assertEqual(brain.question("key", "Super_L+q", "Firefox", "app")[0], "Quit Firefox?")
            self.assertEqual(brain.question("key", "Super_L+w", "Editor", "it")[0], "Close this in Editor?")
        with mock.patch.multiple(intent, MAC=False, CMD="Control_L"):
            self.assertEqual(brain.question("key", "Alt_L+F4", "Editor", "window")[0], "Close this Editor window?")
            self.assertEqual(brain.question("key", "Control_L+w", "Editor", "it")[0], "Close this in Editor?")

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
        for heard, yes in (("Close it.", True), ("Softfall, close it.", True), ("Okay, close it now.", True), ("Clothes it.", True), ("Closes.", True), ("Close eight.", True), ("Closet, closet, closet", True), ("Mm close it.", True), ("Hmm, close it?", False), ("Close the other window.", False), ("Don't close it.", False), ("Yeah.", False), ("Close.", False), ("Closed.", False)):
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

    def test_another_agent_gets_an_answer_when_its_request_is_stopped(self):
        sent, looking = [], threading.Event()
        self.b.shell.send = lambda **m: sent.append(m)
        self.b.conf = {**self.b.conf, "behavior": {**self.b.conf["behavior"], "accept_requests": True}}
        self.b.request(1, "save it")
        self.until(lambda: any(m["t"] == "answer" and m["to"] == 1 for m in sent))
        self.b.do(lambda: (setattr(self.b, "glancing", True), looking.wait(2)))  # a look at what it watches takes a while
        self.until(lambda: self.b.glancing)
        self.b.request(2, "save it")
        self.b.stop()
        looking.set()
        with contextlib.suppress(AssertionError):
            self.until(lambda: any(m["t"] == "answer" and m["to"] == 2 for m in sent), 1)
        self.assertEqual([m["to"] for m in sent if m["t"] == "answer"], [1, 2])
        self.assertEqual(sent[[m.get("to") for m in sent].index(2)]["text"], "Stopped by the user.")
        self.assertEqual(len(self.b.hands.did), 1)  # and it was not done

    def test_another_agent_hears_that_something_broke(self):
        def type_(*_):
            raise ValueError

        sent = []
        self.b.shell.send, self.b.hands.type = lambda **m: sent.append(m), type_
        self.b.conf = {**self.b.conf, "behavior": {**self.b.conf["behavior"], "accept_requests": True}}
        self.b.request(1, "type hello")
        self.until(lambda: any(m["t"] == "answer" for m in sent))
        self.assertTrue(next(m["text"] for m in sent if m["t"] == "answer").endswith("Failed: something went wrong."))

    def test_another_agent_hears_why_its_text_stopped(self):
        def type_(*_):
            raise brain.Elsewhere

        sent = []
        self.b.shell.send, self.b.hands.type = lambda **m: sent.append(m), type_
        self.b.conf = {**self.b.conf, "behavior": {**self.b.conf["behavior"], "accept_requests": True}}
        self.b.request(1, "type hello")
        self.until(lambda: any(m["t"] == "answer" for m in sent))
        text = next(m["text"] for m in sent if m["t"] == "answer")
        self.assertIn("so I stopped typing", text)
        self.assertNotIn("Stopped by the user", text)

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

    def test_sf01_ungrounded_click_escalates_when_hold_zero_and_destructive_control_present(self):
        asked, held = [], []
        self.b.mine.turn, self.b.mine.talk = self.b.turn, brain.Talk()
        self.b.confirm = lambda line, *_: asked.append(line)
        self.b.pause = lambda _s, line, **_: held.append(line)
        self.b.conf["behavior"]["hold"] = 0
        self.b.conf["behavior"]["ask"] = True
        self.b.hands.look_now = Look(EDITOR, 1, 1, [{"index": 1, "role": "button", "name": "Delete account", "states": ["showing"]}], None)
        self.b.act("click", lambda: None, "Continue", unsure=True)
        self.assertEqual(len(asked), 1)
        # Window without destructive controls does not escalate to ask when hold == 0.
        self.b.hands.look_now = Look(EDITOR, 1, 1, [{"index": 1, "role": "button", "name": "Next", "states": ["showing"]}], None)
        self.b.act("click", lambda: None, "Continue", unsure=True)
        self.assertEqual(len(asked), 1)
        # Even when hold > 0 (default 3.0s), ungrounded click in a window with destructive controls escalates to ask.
        self.b.conf["behavior"]["hold"] = 0.5
        self.b.hands.look_now = Look(EDITOR, 1, 1, [{"index": 1, "role": "button", "name": "Delete account", "states": ["showing"]}], None)
        self.b.act("click", lambda: None, "Continue", unsure=True)
        self.assertEqual((len(asked), len(held)), (2, 0))
        # When no destructive controls are present and hold > 0, ungrounded click holds.
        self.b.hands.look_now = Look(EDITOR, 1, 1, [{"index": 1, "role": "button", "name": "Next", "states": ["showing"]}], None)
        self.b.act("click", lambda: None, "Continue", unsure=True)
        self.assertEqual((len(asked), len(held)), (2, 1))

    def test_sf03_memory_confirms_or_holds_on_untrusted_browser_or_mail(self):
        import tempfile

        asked, held = [], []
        self.b.mine.turn, self.b.mine.talk = self.b.turn, brain.Talk()
        self.b.mine.talk.update("Softfall, remember that I prefer concise replies", True)
        self.b.confirm = lambda line, *_: asked.append(line)
        self.b.pause = lambda _s, line, **_: held.append(line)
        self.b.hands.desk = {"focus": {**EDITOR, "app": "Google Chrome"}, "windows": []}
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(settings, "memory", Path(folder) / "memory.txt"):
            self.b.conf["behavior"]["ask"] = True
            self.b.planner.keep("remember", "Prefers concise replies")
            self.assertEqual(len(asked), 1)
            self.b.conf["behavior"]["ask"] = False
            self.b.conf["behavior"]["hold"] = 0.5
            self.b.planner.keep("remember", "Prefers concise replies")
            self.assertEqual(len(held), 1)

    def test_sf06_enter_after_typing_guards_focused_button_and_resets_typed(self):
        asked, did = [], []
        self.b.mine.turn, self.b.mine.talk = self.b.turn, brain.Talk()
        self.b.confirm = lambda line, *_: asked.append(line)
        button = [{"index": 1, "role": "button", "name": "Delete repository", "states": ["showing", "focused"]}]
        self.b.hands.look = lambda: setattr(self.b.hands, "look_now", Look(EDITOR, 1, 1, button, None))
        self.b.act("type", lambda: did.append("type"), "my-repo")
        self.assertTrue(self.b.typed)
        # Focus is on a button (not an editable text field): Return must still ask!
        self.b.act("key", lambda: did.append("enter"), "Return")
        self.assertEqual(asked, ["Click Delete repository in Editor?"])
        # Focus change, user input, and new typed request all reset self.typed.
        self.b.hands.changed = threading.Condition()
        self.b.typed = True
        self.b.take({"t": "desk", "focus": CHAT, "windows": [EDITOR, CHAT]})
        self.assertFalse(self.b.typed)
        self.b.typed = True
        self.b.opened = 0.0
        self.b.take({"t": "user"})
        self.assertFalse(self.b.typed)
        self.b.typed = True
        self.b.take({"t": "text", "text": "scroll down"})
        self.assertFalse(self.b.typed)

    def test_sf08_drop_discards_pending_unread_and_cancels_settle(self):
        b = self.b
        b.conf = {**b.conf, "voice": {**b.conf["voice"], "write_pause": 1.0}}
        b.settle(5.0)
        timer = b.settling
        self.assertIsNotNone(timer)
        turn_before = b.turn
        b.unread = {"t": "final", "text": "close the tab", "who": None, "over": 1.0}
        b.later = [{"t": "final", "text": "delete everything", "who": None}]
        b.carry = "close the"
        b.drop()
        self.assertEqual(b.turn, turn_before + 1)
        self.assertIsNone(b.unread)
        self.assertEqual(b.later, [])
        self.assertEqual(b.carry, "")
        self.assertIsNone(b.settling)
        self.assertTrue(timer.finished.is_set())
        time.sleep(0.1)
        self.assertEqual(self.asked, [])
        self.assertEqual(self.b.hands.did, [])

    def test_sf11_watches_concurrent_clear_during_glance_does_not_crash(self):
        b, said, ran = self.b, [], []
        b.say = said.append
        b.mine.turn = b.turn
        w1 = brain.Watch("done", "open the file", 1, time.monotonic() + 60)
        w2 = brain.Watch("expired", "", 999, time.monotonic() + 60)
        b.watches = [w1, w2]

        def happened_and_clear(w, look, second):
            b.stop()  # clears watches from another thread/path mid-glance
            return True

        b.planner.happened = happened_and_clear
        b.think = lambda *_: ran.append(1)
        b.glance()  # must not raise ValueError or run w.then after stop
        self.assertEqual(b.watches, [])
        self.assertEqual(ran, [])
        self.assertFalse(any("Something went wrong" in s for s in said))

    def test_a_watch_works_under_its_own_name_from_its_first_step(self):
        b, owned = self.b, []
        b.mine.turn, b.mine.talk = b.turn, brain.Talk()
        b.hands.desk = {"focus": CHAT, "windows": [CHAT, EDITOR]}
        b.hands.read = lambda *_, **__: Look(EDITOR, 1, 1, [{"index": 1, "role": "label", "name": "Done"}], None)
        b.watches = [brain.Watch("done", "open the file", EDITOR["id"], time.monotonic() + 60)]
        b.planner.happened = lambda *_: True
        b.act = lambda kind, *_, **__: owned.append((kind, b.mine.talk.own))
        b.think = lambda talk, _: owned.append((talk.text, talk.own))
        b.glance()
        self.assertEqual(owned, [("window", False), ("open the file", False)])

    def test_sf24_typed_ask_requires_confirm_and_punctuation_safe_word(self):
        asked = []
        self.b.mine.turn = self.b.turn
        self.b.confirm = lambda line, answer, *_: asked.append((line, answer))
        self.b.conf["behavior"]["hold"] = 0
        self.b.conf["behavior"]["ask"] = True

        # Typed vague/unrelated request triggering Delete must confirm even with hold=0.
        t = brain.Talk()
        t.typed = True
        t.update("summarize this page", True)
        self.b.mine.talk = t
        self.b.act("click", lambda: None, "Delete")
        self.assertEqual(len(asked), 1)

        # Typed explicit request on untrusted browser still confirms.
        self.b.hands.desk = {"focus": {**EDITOR, "app": "Google Chrome"}, "windows": []}
        self.b.hands.front = self.b.hands.desk["focus"]
        t2 = brain.Talk()
        t2.typed = True
        t2.update("click Delete", True)
        self.b.mine.talk = t2
        self.b.act("click", lambda: None, "Delete")
        self.assertEqual(len(asked), 2)

        # Typed explicit request on trusted local app skips confirm.
        self.b.hands.desk = {"focus": EDITOR, "windows": []}
        self.b.hands.front = EDITOR
        self.b.act("click", lambda: None, "Delete")
        self.assertEqual(len(asked), 2)

        # Punctuation-only safe_word must not prompt "Say your safe word".
        seen_prompt = []
        self.b.conf["behavior"]["safe_word"] = "!!!"
        self.b.pause = lambda _s, line, *_, **__: (seen_prompt.append(line), setattr(self.b, "answer", True))
        self.b.confirm = brain.Brain.confirm.__get__(self.b, brain.Brain)
        self.b.confirm("Click Delete in Editor?", "delete it")
        self.assertEqual(seen_prompt, ["Click Delete in Editor? Say “delete it”"])

    def test_hold_caption_omits_esc_when_esc_false(self):
        held = []
        self.b.mine.turn, self.b.mine.talk = self.b.turn, brain.Talk()
        self.b.pause = lambda _s, line, **_: held.append(line)
        with mock.patch.object(brain, "ESC", False):
            self.b.act("click", lambda: None, "Send")
        with mock.patch.object(brain, "ESC", True):
            self.b.act("click", lambda: None, "Send")
        self.assertEqual(held, ["Clicking Send", "Clicking Send · Esc to cancel"])

    def test_pause_emits_hold_extend_on_grace(self):
        sent = []
        self.b.shell.send = lambda **m: sent.append(m)
        self.b.mine.turn = self.b.turn
        self.b.asked = time.monotonic()
        self.b.heard = "yes"
        done = [False]

        def finish():
            time.sleep(0.22)
            done[0] = True

        threading.Thread(target=finish, daemon=True).start()
        self.b.pause(0.1, "Click Delete?", over=lambda: done[0])
        self.b.asked, self.b.heard = 0.0, ""
        extends = [m for m in sent if m["t"] == "hold_extend"]
        self.assertEqual(len(extends), 1)
        self.assertGreater(extends[0]["ms"], 0)

    def test_shutdown_closes_all_resources_on_bye_and_close_softfall(self):
        closed = []
        ear = mock.Mock()
        ear.terminate.side_effect = lambda: closed.append("ear.terminate")
        ear.wait.side_effect = lambda timeout=1: closed.append("ear.wait") or 0
        ear.stdin = mock.Mock()
        ear.stdout = mock.Mock()
        ear.stderr = None
        self.b.ear = ear
        self.b.planner.model = SimpleNamespace(close=lambda: closed.append("planner"))
        self.b.decider.model = SimpleNamespace(close=lambda: closed.append("decider"))
        self.b.reader = SimpleNamespace(close=lambda: closed.append("reader"))
        self.b.hands.computer = SimpleNamespace(close=lambda: closed.append("computer"))
        self.b.shutdown()
        self.assertEqual(closed, ["ear.terminate", "ear.wait", "planner", "decider", "reader", "computer"])
        # Idempotent second call does not double-close.
        self.b.shutdown()
        self.assertEqual(len(closed), 6)

        # "close softfall" calls shutdown() before sys.exit(0).
        self.b._shut_down = False
        self.b.deaf = False
        called = []
        self.b.shutdown = lambda: called.append("shutdown")
        with mock.patch("brain.sys.exit", lambda code=0: called.append(("exit", code))):
            self.b.hear("close softfall", True, None)
        self.assertEqual(called, ["shutdown", ("exit", 0)])

        # "bye" in run() also invokes shutdown().
        bye_called = []
        b2 = brain.Brain.__new__(brain.Brain)
        b2.start = lambda: None
        b2.work = lambda: None
        b2.stdin = lambda: b2.events.put({"t": "bye"})
        b2.watch = lambda: None
        b2.hands = SimpleNamespace(watch=lambda _: None)
        b2.shutdown = lambda: bye_called.append("shutdown")
        b2.run()
        self.assertEqual(bye_called, ["shutdown"])

    def test_lexicon_harvested_on_speech_onset_and_passed_to_reader(self):
        import tempfile

        extracted = []
        reader_calls = []

        fake_lexicon = SimpleNamespace(
            extract=lambda look, desk, user_words: extracted.append(list(user_words)) or ["Softfall", "pytest", *user_words],
            select=lambda text, candidates, limit=32: [c for c in candidates if c.lower() in text.lower() or c == "Softfall"][:limit],
            snap=lambda text, matched: text.replace("soft fall", "Softfall"),
        )

        class HintReader:
            def __init__(self):
                self.lock = threading.RLock()

            def ready(self):
                pass

            def read(self, audio, alive, hints=None):
                reader_calls.append(list(hints or []))
                return "Softfall find the pytest output"

        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(settings, "home", Path(folder)), \
                mock.patch.object(brain, "lexicon", fake_lexicon):
            (Path(folder) / "words.txt").write_text("# comment\nAcmeCorp\n", encoding="utf-8")
            self.b.reader = HintReader()
            self.b.events.put({"t": "speech"})
            self.until(lambda: bool(extracted))
            self.assertEqual(extracted[-1], ["AcmeCorp"])
            self.assertIn("AcmeCorp", self.b.screen_hints)

            self.b.events.put({"t": "final", "text": "Softfall find the pytest output", "who": None, "over": 1.0, "sound": "AAA="})
            self.until(lambda: bool(reader_calls))
            self.assertIn("Softfall", reader_calls[0])
            self.assertIn("pytest", reader_calls[0])

    def test_dictation_shows_live_partials_and_commits_clean_gsr_text(self):
        sent = []
        self.b.shell.send = lambda **m: sent.append(m)
        fake_lexicon = SimpleNamespace(
            extract=lambda look, desk, user_words: ["Softfall"],
            select=lambda text, candidates, limit=32: candidates[:limit],
            snap=lambda text, matched: text.replace("soft fall", "Softfall"),
        )
        fake_gsr = SimpleNamespace(
            clean=lambda text, app_kind, hints, model=None, alive=None: text.replace("um ", "").replace("Thursday, no wait, Friday", "Friday"),
        )
        with mock.patch.object(brain, "lexicon", fake_lexicon), mock.patch.object(brain, "gsr", fake_gsr):
            self.b.harvest_hints()
            self.say("Type um meet Thursday", "Type um meet Thursday, no wait, Friday about soft fall.")
            self.until(lambda: bool(self.b.hands.did))
            self.assertTrue(any(m["t"] == "heard" for m in sent))
            self.assertEqual(self.b.hands.did[-1], (1, "meet Friday about Softfall"))

            # Typed orb request must not be altered by spoken GSR cleanup.
            self.b.hands.did.clear()
            self.b.events.put({"t": "text", "text": "type meet Thursday, no wait, Friday"})
            self.until(lambda: bool(self.b.hands.did))
            self.assertEqual(self.b.hands.did[-1], (1, "meet Thursday, no wait, Friday"))

    def test_undo_keeps_the_entry_if_focus_or_contents_changed(self):
        b = self.b
        b.mine.talk, b.mine.turn = brain.Talk(), b.turn
        original = {"object_ref": "note", "index": 0, "role": "entry", "states": ["showing", "focused", "editable"],
                    "text": {"content": "old", "caret_offset": 3}}
        for replace in (False, True):
            for change in ("other field", "edited", "truncated", "selection"):
                with self.subTest(replace=replace, change=change):
                    b.undo.clear()
                    b.hands.did.clear()
                    b.undo.record_type(EDITOR, "new", original, replace, "old" if replace else None)
                    content = "new" if replace else "oldnew"
                    node = {**original, "text": {"content": content, "caret_offset": len(content)}}
                    if change == "other field":
                        node["object_ref"] = "another"
                    elif change == "edited":
                        node["text"]["content"] += "!"
                    elif change == "truncated":
                        node["text"]["truncated"] = True
                    else:
                        node["text"]["selections"] = [{"start": 0, "end": 1}]
                    b.hands.look_now = Look(EDITOR, 1, 1, [node])
                    b.hands.read = lambda win: b.hands.look_now
                    b.perform_undo()
                    self.assertEqual(b.hands.did, [])
                    self.assertTrue(b.undo.can_undo())

    def test_voice_undo_reverses_dictation_scroll_window_and_warns_irreversible(self):
        said, scrolled, switched = [], [], []
        self.b.shell.send = lambda **m: said.append(m["text"]) if m["t"] == "say" and m.get("text") else None
        self.b.hands.scroll = lambda way, amount=0.5, **_: scrolled.append((way, amount))
        self.b.hands.switch = lambda win: (switched.append(win["id"]), self.b.hands.desk.update(focus=win))

        # 1. Scroll down -> "Take that back." scrolls up with matching amount.
        self.say("Scroll down.")
        self.until(lambda: len(scrolled) == 1 and not self.b.busy)
        self.say("Take that back.")
        self.until(lambda: len(scrolled) == 2 and not self.b.busy)
        self.assertEqual(scrolled, [("down", 0.5), ("up", 0.5)])

        # Supply a real field identity, value and caret for both editors.
        def read(win):
            value = next((v for wid, v in reversed(self.b.hands.did) if wid == win["id"] and isinstance(v, str)), "")
            node = {"index": 0, "object_ref": str(win["id"]), "role": "entry", "states": ["focused", "editable", "showing"],
                    "text": {"content": value, "caret_offset": len(value)}}
            return Look(win, win["id"], 1, [node], {"target": 0, "focused": 0})

        self.b.hands.read = read
        self.b.hands.look = lambda: setattr(self.b.hands, "look_now", read(self.b.hands.desk["focus"]))
        self.b.hands.look()
        # 2. Dictation in GUI editor -> "Undo that." sends Cmd/Ctrl+Z.
        self.say("Type hello world.")
        self.until(lambda: self.b.hands.did == [(1, "hello world")] and not self.b.busy)
        self.say("Undo that.")
        self.until(lambda: len(self.b.hands.did) == 2 and not self.b.busy)
        expected_key = ("Super_L", "z") if MAC else ("Control_L", "z")
        self.assertEqual(self.b.hands.did[-1], (1, expected_key))

        # 3. Dictation in Terminal -> "Undo that." sends BackSpace x len (never Ctrl+Z!).
        term = {**EDITOR, "id": 5, "title": "zsh", "app": "kitty"}
        self.b.hands.desk = {"focus": term, "windows": [EDITOR, CHAT, term]}
        self.b.hands.front = term
        self.b.hands.look()
        self.b.hands.did.clear()
        self.say("Type abc.")
        self.until(lambda: self.b.hands.did == [(5, "abc")] and not self.b.busy)
        self.say("Undo that.")
        self.until(lambda: len(self.b.hands.did) == 4 and not self.b.busy)
        self.assertEqual(self.b.hands.did[1:], [(5, ("BackSpace",))] * 3)

        # 4. Window switch -> "Undo that." returns to prior window.
        self.b.hands.desk = {"focus": EDITOR, "windows": [EDITOR, CHAT]}
        self.b.hands.front = EDITOR
        self.b.hands.look()
        self.answers = [['{"do":"window","title":"Chat"}', '{"do":"done"}']]
        self.b.events.put({"t": "text", "text": "switch to Chat window please"})
        self.until(lambda: switched == [2] and not self.b.busy)
        self.say("Undo that.")
        self.until(lambda: switched == [2, 1] and not self.b.busy)

        # 5. Window-switch safety guard before undoing typing.
        said.clear()
        self.b.hands.did.clear()
        self.say("Type secret note.")
        self.until(lambda: self.b.hands.did == [(1, "secret note")] and not self.b.busy)
        self.b.hands.desk = {"focus": CHAT, "windows": [EDITOR, CHAT]}
        self.b.hands.front = CHAT
        self.say("Undo that.")
        self.until(lambda: any("switched to another window" in s.lower() for s in said) and not self.b.busy)
        self.assertEqual(len(self.b.hands.did), 1)

        # 6. Irreversible action warns and does not fire Ctrl+Z.
        said.clear()
        self.b.hands.did.clear()
        self.b.conf["behavior"]["hold"] = 0
        self.b.mine.turn, self.b.mine.talk = self.b.turn, brain.Talk()
        self.b.act("click", lambda: None, "Send")
        self.say("Undo that.")
        self.until(lambda: any("can't undo" in s.lower() for s in said) and not self.b.busy)
        self.assertEqual(self.b.hands.did, [])

    def test_speculative_early_start_with_reader_confirms_and_reconciles_divergence(self):
        opened = []
        self.b.hands.apps = {"calculator": "calc", "calendar": "cal"}
        self.b.hands.open = lambda app: opened.append(app)

        # Case 1: High-confidence navigation starts speculatively while Reader is active and continues when confirmed.
        release = threading.Event()

        class SlowReader:
            def __init__(self, reply):
                self.reply = reply
                self.lock = threading.RLock()

            def ready(self):
                pass

            def read(self, audio, alive):
                release.wait(2)
                return self.reply

        self.b.reader = SlowReader("Softfall open the budget sheet and work out fifteen times four now")

        def reply(alive):
            # Until the sentence is over there is nothing left to do but wait.
            if "still speaking" not in self.asked[-1]:
                yield from ('{"do":"open","app":"calendar"}', '{"do":"done"}') if "calendar" in self.asked[-1] else ('{"do":"done"}',)
            elif "already taken" not in self.asked[-1]:
                yield '{"do":"open","app":"calculator"}'
            yield '{"do":"wait"}'

        self.answers = [reply] * 9
        self.say("Softfall open the budget sheet and work out fifteen times four", final=False)
        self.until(lambda: opened == ["calc"] and self.b.talk.speculative)
        self.b.events.put({"t": "final", "text": "Softfall open the budget sheet and work out fifteen times four now", "who": None, "over": 1.0, "sound": "AAA="})
        self.until(lambda: self.b.unread)  # the sentence is with the reader now
        release.set()
        self.until(lambda: not self.b.busy and not self.b.unread and self.b.jobs.empty() and not self.b.talk.text)
        self.assertEqual(opened, ["calc"])

        # Case 2: Reread diverges materially -> speculative turn cancelled and accurate reread runs fresh.
        opened.clear()
        self.asked.clear()
        release.clear()
        self.b.reader = SlowReader("Softfall open my calendar schedule and check Tuesday morning meetings")
        self.answers = [reply] * 9
        self.say("Softfall open the budget sheet and check Tuesday morning meetings", final=False)
        self.until(lambda: opened == ["calc"] and self.b.talk.speculative)
        self.b.events.put({"t": "final", "text": "Softfall open the budget sheet and check Tuesday morning meetings", "who": None, "over": 1.0, "sound": "AAA="})
        self.until(lambda: self.b.unread)  # the sentence is with the reader now
        release.set()
        self.until(lambda: "cal" in opened and not self.b.busy and not self.b.unread)
        self.assertTrue(any("calendar" in p for p in self.asked))

        # Case 3: Non-navigation utterance does NOT speculate early while Reader is active.
        self.asked.clear()
        self.b.reader = SlowReader("Softfall delete all the old emails in archive")
        self.say("Softfall delete all the old emails in archive", final=False)
        time.sleep(0.15)
        self.assertEqual(self.asked, [])

    def test_dual_mode_eot_fast_imperative_vs_patient_dictation(self):
        self.b.conf = {
            **self.b.conf,
            "voice": {**self.b.conf["voice"], "write_pause": 1.2},
            "behavior": {**self.b.conf["behavior"], "start_early": False},
        }
        # Short imperative with high over + pause_ms >= 280 fires immediately without waiting 0.6s.
        t0 = time.monotonic()
        self.b.events.put({"t": "speech"})
        self.b.events.put({"t": "final", "text": "Find the latest invoice.", "who": None, "over": 0.95, "pause_ms": 280})
        self.until(lambda: bool(self.asked))
        self.assertLess(time.monotonic() - t0, 0.35)
        self.until(lambda: not self.b.busy)

        # Dictation with same pause_ms/over still holds for patient dictation pause.
        self.asked.clear()
        self.b.events.put({"t": "speech"})
        self.b.events.put({
            "t": "final",
            "text": "Write an email to Dana saying we moved it",
            "who": None,
            "over": 0.95,
            "pause_ms": 280,
        })
        self.until(lambda: bool(self.b.carry))
        time.sleep(0.25)
        self.assertEqual(self.asked, [])
        self.b.stop()


LETTER, SLACK = {**EDITOR, "pid": 10}, {**CHAT, "pid": 20}
SECOND = {**LETTER, "id": 3, "title": "Untitled"}  # of the same app
NEW = "cmd+n" if MAC else "ctrl+n"
TEXT = ("Dear Dana we moved the meeting to Friday " * 8).strip()


class World:
    """A desktop for the real hands. A new window comes some seconds after a step, or once so many pieces of a text are typed."""

    def __init__(self, new, seconds=None, pieces=None, step=None):
        self.new, self.seconds, self.pieces, self.step = new, seconds, pieces, step
        self.windows, self.front, self.typed, self.said, self.slow = [LETTER], LETTER, [], [], False
        self.saved = False
        self.tell = lambda: None

    def notices(self):
        return [{"index": 9, "role": "status", "name": "Saved", "states": ["showing"]}] if self.saved else []

    def opens(self):
        if self.new not in self.windows:
            self.windows, self.front = [LETTER, self.new], self.new
            self.tell()

    def did(self, step):
        if self.seconds is not None and step == self.step:
            threading.Timer(self.seconds, self.opens).start()

    def text(self, text):
        self.typed.append((self.front["id"], text))
        if len(self.typed) == self.pieces:
            self.opens()

    def got(self, win):
        return "".join(text for i, text in self.typed if i == win["id"])


class OnGnome(hands.Hands):
    """The part that GNOME uses. Its extension types a line in one go and tells at once which window is in front."""

    def __init__(self, shell, alive):
        super().__init__(shell, alive)
        self.message_focused = False
        self.shell.ask = self.ask
        shell.world.tell = self.tell

    def tell(self):
        self.set_desk({"focus": self.shell.world.front, "windows": self.shell.world.windows})

    def ask(self, t, **args):
        if t == "type":
            self.shell.world.text(args["text"])
        elif t == "key":
            if args["keys"][-1] == "s" and "Control_L" in args["keys"]:
                self.shell.world.saved = True
            self.shell.world.text("\n") if args["keys"][-1] == "Return" else self.shell.world.did("key")
        elif t == "click":
            self.message_focused = True
            self.shell.world.did("click")
        return t != "secret"

    def installed(self):
        return {}

    def read(self, win, words=False):
        states = ["showing", "editable"] + (["focused"] if self.message_focused else [])
        return Look(win, win["id"], None, [{"index": 7, "role": "text box", "name": "Message", "states": states},
                                           {"index": 8, "role": "button", "name": "Reply"}, *self.shell.world.notices()])

    def place(self, node, look):
        return {"x": 10, "y": 10, "w": 50, "h": 20}

    def press(self, node, look):
        return False

    def focus(self, node, look, at):
        self.message_focused = True
        self.pause(0.05)


class OnMac(mac.Hands):
    """Its helper refuses text for a window that is not in front, and the list of windows takes a while."""

    def __init__(self, shell, alive):
        with mock.patch.object(mac, "start", lambda: SimpleNamespace(call=self.call)):
            super().__init__(shell, alive)
            self.watch(self.set_desk)

    def installed(self):
        return {}

    def call(self, name, **args):
        world = self.shell.world
        if name == "list_windows":
            seen, front = world.windows, world.front
            time.sleep(0.03)
            return {"windows": [{"window_id": w["id"], "title": w["title"], "app": w["app"], "pid": w["pid"], "focused": w is front, "bounds": {"x": w["x"], "y": w["y"], "width": w["w"], "height": w["h"]}} for w in seen]}
        if name == "get_app_state":
            node = {"index": 7, "role": "text box", "name": "Message", "states": ["showing", "editable", "focused"], "bounds": {"x": 10, "y": 10, "width": 50, "height": 20}}
            return {"snapshot_id": "1", "accessibility_tree": [node, *world.notices()], "typing": {"target": 7, "focused": 7}}
        if args.get("text") == "":
            return {"ok": True}
        if "window_id" in args and args["window_id"] != world.front["id"] or world.slow and name == "type_text" and len(world.typed) == 2:
            world.slow = False
            raise Refused("That window is not focused. Nothing was sent. Use activate_window first.")
        if name == "type_text":
            world.text(args["text"])
        elif name == "press_key":
            if args["key"] == "ctrl+s":
                world.saved = True
            world.did("key")
        elif name == "click":
            world.did("click")
        return {"ok": True}


class Opening(unittest.TestCase):
    """Windows that come late, from a step of its own or by themselves: the real brain, planner and hands."""

    def run_in(self, kind, world, *answers, wait=8):
        """What the planner was asked, once its answers are used up and it is done."""
        asked, answers = [], list(answers)
        conf = {**settings.DEFAULTS, "behavior": {**settings.DEFAULTS["behavior"], "see": False, "yield_for": 0}, "voice": {**settings.DEFAULTS["voice"], "write_pause": 0}}
        shell = SimpleNamespace(world=world, send=lambda **m: world.said.append(m["text"]) if m["t"] == "say" and m.get("text") else None)
        with mock.patch("brain.Hands", kind):
            b = brain.Brain(shell)

        def plan(text, alive, picture):
            asked.append(text)
            for line in answers.pop(0) if answers else ['{"do":"done"}']:
                yield line() if callable(line) else line

        b.conf, b.events, b.planner.connect = conf, queue.Queue(), lambda: None
        b.planner.model = SimpleNamespace(ask=plan, up=lambda: True)
        b.decider = SimpleNamespace(ask=lambda *_, **__: True, model=None)
        b.hands.set_desk({"focus": LETTER, "windows": [LETTER]})

        def listen():
            for event in iter(b.events.get, None):
                b.take(event)

        b._work_thread = threading.Thread(target=b.work, daemon=True)
        listener = threading.Thread(target=listen, daemon=True)
        b._work_thread.start()
        listener.start()
        try:
            b.events.put({"t": "text", "text": "start a new letter and put the greeting in it"})
            end = time.monotonic() + wait
            while not asked or b.busy or not b.jobs.empty():
                self.assertLess(time.monotonic(), end, (asked, world.typed))
                time.sleep(0.01)
            return asked
        finally:
            b.events.put(None)
            b.shutdown()
            listener.join(timeout=1)

    @staticmethod
    def type(text, **more):
        return json.dumps({"do": "type", "text": text, **more})

    def test_all_of_a_text_goes_into_the_window_that_a_shortcut_opens_late(self):
        lines = "\n".join(f"line {i}" for i in range(8))
        for kind, text in ((OnMac, "Dear Dana"), (OnMac, TEXT), (OnGnome, lines)):
            for seconds in (0.02, 0.2, 0.45):
                world = World(SECOND, seconds, step="key")
                asked = self.run_in(kind, world, [json.dumps({"do": "key", "keys": NEW}), self.type(text), '{"do":"done"}'])
                self.assertEqual((world.got(LETTER), world.got(SECOND), len(asked)), ("", text, 1), (kind, seconds))

    def test_waits_for_the_new_window_even_when_the_old_editor_still_accepts_input(self):
        world = World(SECOND, 0.95, step="key")
        asked = self.run_in(OnMac, world, [json.dumps({"do": "key", "keys": NEW}), self.type("Dear Dana"), '{"do":"done"}'])
        self.assertEqual((world.got(LETTER), world.got(SECOND)), ("", "Dear Dana"))
        self.assertEqual(len(asked), 1)

    def test_new_window_shortcut_stops_before_typing_when_the_wrong_window_answers(self):
        for target, delay in ((SECOND, None), (SLACK, 0.02)):
            with self.subTest(target=target), mock.patch.object(hands, "COMES", 0.2):
                world = World(target, delay, step="key")
                asked = self.run_in(OnGnome, world, [json.dumps({"do": "key", "keys": NEW}), self.type("Dear Dana"), '{"do":"done"}'])
                self.assertEqual((world.typed, len(asked)), ([], 1))
                self.assertTrue(any("window" in message for message in world.said))

    def test_long_dictation_cannot_return_to_the_old_editor_midway(self):
        world = World(SECOND, 0.02, step="key")
        write = world.text

        def switch_back(text):
            write(text)
            if len(world.typed) == 1:
                world.front = LETTER
                world.tell()

        world.text = switch_back
        asked = self.run_in(OnGnome, world, [json.dumps({"do": "key", "keys": NEW}), self.type("one\ntwo\nthree"), '{"do":"done"}'])
        self.assertEqual((world.got(LETTER), world.got(SECOND), len(asked)), ("", "one", 1))
        self.assertTrue(any("stopped typing" in s for s in world.said))

    def test_a_text_goes_on_in_its_own_window_that_comes_in_the_middle(self):
        lines = "\n".join(f"line {i}" for i in range(8))
        for kind, text in ((OnMac, TEXT), (OnGnome, lines)):
            world = World(SECOND, pieces=3)
            asked = self.run_in(kind, world, ['{"do":"key","keys":"ctrl+s"}', self.type(text), '{"do":"done"}'])
            self.assertEqual("".join(t for _, t in world.typed), text)  # nothing is lost and nothing comes twice
            self.assertEqual((len([t for i, t in world.typed if i == 1]), len(asked)), (3, 1), kind)
            self.assertFalse([s for s in world.said if "stopped" in s])

    def test_a_text_for_a_field_does_not_go_on_in_another_window(self):
        """The planner hears how far it came and gives the rest."""
        world = World(SECOND, pieces=2)
        asked = self.run_in(OnGnome, world, ['{"do":"key","keys":"ctrl+s"}', self.type("Hi Dana,\nwe moved the meeting", n=7)], [self.type("to Friday")])
        self.assertEqual((world.got(LETTER), world.got(SECOND), len(asked)), ("Hi Dana,\n", "to Friday", 3))
        self.assertIn("“Untitled” came to the front, so I stopped typing into “Notes”. The text is typed up to \"Hi Dana,\\n\"", asked[1])

    def test_an_app_that_answers_slowly_gets_every_letter_once(self):
        world = World(SECOND)
        world.slow = True
        asked = self.run_in(OnMac, world, [self.type(TEXT), '{"do":"done"}'])
        self.assertEqual((world.got(LETTER), len(asked)), (TEXT, 1))
        self.assertFalse(world.slow or [s for s in world.said if "came to the front" in s])

    def test_a_window_that_comes_by_itself_stops_a_text(self):
        for kind, text in ((OnMac, TEXT), (OnGnome, "one\ntwo\nthree\nfour")):
            for first in ([], [json.dumps({"do": "key", "keys": "ctrl+s"})]):  # also right after a step of its own
                world = World(SLACK, pieces=3)
                asked = self.run_in(kind, world, [*first, self.type(text), '{"do":"key","keys":"Return"}'])
                self.assertEqual((world.got(SLACK), len(world.typed), len(asked)), ("", 3, 1), (kind, first))
                self.assertIn("Another window came to the front, so I stopped typing.", world.said)

    def test_a_note_does_not_go_to_a_chat_that_comes_after_an_own_click(self):
        """However long the planner takes for its next step."""
        for click in ('{"do":"click","n":7,"what":"Message"}', '{"do":"click","n":8,"what":"Reply"}'):
            for gap in (0.1, 0.5):
                world = World(SLACK)

                def note(world=world, gap=gap):
                    time.sleep(gap)
                    world.opens()
                    return self.type("my private note")

                # The field confirms its own focus. A button that moves focus
                # needs a new look before the planner can ask to type.
                replies = [[click], [note]] if "Reply" in click else [[click, note]]
                with mock.patch.object(hands, "COMES", 0.3):
                    asked = self.run_in(OnGnome, world, *replies)
                self.assertIs(world.front, SLACK)
                self.assertEqual((world.typed, len(asked)), ([], len(replies) + 1), (click, gap))
                self.assertIn("This was for “Notes”", asked[-1])


if __name__ == "__main__":
    unittest.main()
