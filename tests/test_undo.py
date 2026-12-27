"""Unit tests for softfall/undo.py: Action-Journal Undo and multilingual undo intents."""

import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "softfall"))

import undo
from undo import MAX_BACKSPACE, UndoJournal, is_plain_undo, is_undo_intent, window_matches

EDITOR = {"id": 1, "title": "Notes", "app": "TextEdit"}
TERM = {"id": 2, "title": "bash", "app": "kitty"}
CHAT = {"id": 3, "title": "General", "app": "Slack"}


class TestUndoJournal(unittest.TestCase):
    def test_empty_journal(self):
        j = UndoJournal()
        self.assertFalse(j.can_undo())
        self.assertIsNone(j.peek())
        self.assertIsNone(j.pop_undo())
        self.assertEqual(len(j), 0)
        self.assertEqual(j.inverse_steps(None), [])

    def test_lifo_stack_and_maxlen(self):
        j = UndoJournal(maxlen=3)
        for i in range(5):
            j.record_scroll("down", amount=0.1 * (i + 1))
        self.assertEqual(len(j), 3)
        self.assertTrue(j.can_undo())
        top = j.peek()
        self.assertAlmostEqual(top["amount"], 0.5)
        self.assertEqual(len(j), 3)
        popped = [j.pop_undo()["amount"] for _ in range(3)]
        self.assertEqual([round(x, 1) for x in popped], [0.5, 0.4, 0.3])
        self.assertFalse(j.can_undo())

    def test_record_aliases(self):
        j = UndoJournal()
        e1 = j.record("switch_window", prior_app="Firefox", prior_title="Docs")
        self.assertEqual(e1["kind"], "window")
        e2 = j.record("non_reversible", what="Sending email")
        self.assertEqual(e2["kind"], "irreversible")
        e3 = j.record({"kind": "type", "window": EDITOR, "text": "abc"})
        self.assertEqual(e3["length"], 3)

    def test_inverse_type_gui_editor(self):
        j = UndoJournal()
        entry = j.record_type(EDITOR, "hello world", node={"index": 5})
        with mock.patch.object(undo, "MAC", False):
            steps = j.inverse_steps(entry)
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["do"], "key")
        self.assertEqual(steps[0]["keys"], "ctrl+z")
        self.assertEqual(steps[0]["length"], 11)
        self.assertEqual(steps[0]["window"], EDITOR)

        with mock.patch.object(undo, "MAC", True):
            steps_mac = j.inverse_steps(entry)
        self.assertEqual(steps_mac[0]["keys"], "cmd+z")

    def test_inverse_type_replace_restores_previous_text(self):
        j = UndoJournal()
        entry = j.record_type(EDITOR, "new draft", node={"index": 7}, replace=True, previous_text="original text")
        steps = j.inverse_steps(entry)
        self.assertEqual(steps, [{
            "do": "type",
            "text": "original text",
            "replace": True,
            "window": EDITOR,
            "node": {"index": 7},
        }])

    def test_inverse_type_terminal_uses_backspace_never_ctrl_z(self):
        j = UndoJournal()
        entry = j.record_type(TERM, "ls -la")
        steps = j.inverse_steps(entry)
        self.assertEqual(steps, [{
            "do": "backspace",
            "count": 6,
            "window": TERM,
            "node": None,
        }])

        long_entry = j.record_type(TERM, "x" * (MAX_BACKSPACE + 10))
        long_steps = j.inverse_steps(long_entry)
        self.assertEqual(long_steps[0]["do"], "say")
        self.assertTrue(long_steps[0]["warning"])
        self.assertNotIn("—", long_steps[0]["text"])

    def test_inverse_type_empty_returns_empty(self):
        j = UndoJournal()
        entry = j.record_type(EDITOR, "")
        self.assertEqual(j.inverse_steps(entry), [])

    def test_inverse_window_switch(self):
        j = UndoJournal()
        entry = j.record_window(prior_app="Firefox", prior_title="Inbox", prior_id=42)
        self.assertEqual(j.inverse_steps(entry), [{
            "do": "window",
            "title": "Inbox",
            "app": "Firefox",
            "window_id": 42,
        }])

        app_only = j.record_window(prior_app="Calculator", prior_title="")
        self.assertEqual(j.inverse_steps(app_only), [{"do": "open", "app": "Calculator"}])

        empty_win = j.record_window(prior_app="", prior_title="")
        self.assertEqual(j.inverse_steps(empty_win)[0]["do"], "say")

    def test_inverse_scroll_directions(self):
        j = UndoJournal()
        cases = [
            ("down", "up"),
            ("up", "down"),
            ("to bottom", "to top"),
            ("bottom", "to top"),
            ("to top", "to bottom"),
            ("top", "to bottom"),
        ]
        for direction, expected in cases:
            entry = j.record_scroll(direction, amount=0.2, window=EDITOR)
            steps = j.inverse_steps(entry)
            self.assertEqual(steps, [{
                "do": "scroll",
                "way": expected,
                "amount": 0.2,
                "window": EDITOR,
                "node": None,
            }], direction)

        bad = j.record_scroll("sideways")
        self.assertEqual(j.inverse_steps(bad)[0]["do"], "say")

    def test_inverse_irreversible_warns_without_em_dash(self):
        j = UndoJournal()
        entry = j.record_irreversible("Clicking Send", reason="The message was already sent.", window=CHAT)
        steps = j.inverse_steps(entry)
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["do"], "say")
        self.assertTrue(steps[0]["warning"])
        self.assertTrue(steps[0]["irreversible"])
        self.assertIn("Clicking Send", steps[0]["text"])
        self.assertNotIn("—", steps[0]["text"])

    def test_window_matches(self):
        self.assertTrue(window_matches(None, EDITOR))
        self.assertFalse(window_matches(EDITOR, None))
        self.assertTrue(window_matches(EDITOR, {"id": 1, "app": "TextEdit", "title": "Notes"}))
        self.assertFalse(window_matches(EDITOR, CHAT))
        self.assertTrue(window_matches({"app": "Slack"}, CHAT))
        self.assertTrue(window_matches("Notes", EDITOR))
        self.assertFalse(window_matches("Notes", CHAT))

    def test_thread_safety(self):
        j = UndoJournal(maxlen=100)
        errors = []

        def worker(i):
            try:
                for k in range(20):
                    j.record_scroll("down", amount=0.5)
                    if k % 2 == 0:
                        j.pop_undo()
            except Exception as err:
                errors.append(err)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])


class TestUndoIntentMatching(unittest.TestCase):
    def test_english_undo_phrases(self):
        positives = [
            "undo",
            "Undo.",
            "undo that",
            "Undo that!",
            "undo it",
            "undo this",
            "take that back",
            "Take it back.",
            "Softfall, undo that",
            "Hey Softfall, please take that back.",
            "wait, undo that",
            "oops, undo",
            "revert that",
            "undo the last step",
            "undo the last action",
            "scratch that",
        ]
        for phrase in positives:
            self.assertTrue(is_undo_intent(phrase), phrase)

    def test_multilingual_undo_phrases(self):
        positives = [
            "בטל",
            "תבטל את זה",
            "בטל את זה",
            "תחזיר אחורה",
            "deshacer",
            "deshaz eso",
            "annuler",
            "annule ça",
            "rückgängig machen",
            "mach das rückgängig",
            "desfazer",
            "annulla",
            "ongedaan maken",
            "отмени это",
            "отменить",
            "скасуй це",
            "cofnij to",
            "تراجع",
            "撤销",
            "元に戻す",
            "실행 취소",
        ]
        for phrase in positives:
            self.assertTrue(is_undo_intent(phrase), phrase)

    def test_non_undo_phrases_rejected(self):
        negatives = [
            "",
            "   ",
            "don't undo that",
            "do not undo",
            "never undo",
            "אל תבטל את זה",
            "how do I undo a git commit",
            "undo the knot in the rope",
            "open settings",
            "scroll down",
            "click undo button in menu bar tomorrow",
        ]
        for phrase in negatives:
            self.assertFalse(is_undo_intent(phrase), phrase)

    def test_plain_undo_distinction(self):
        self.assertTrue(is_plain_undo("Undo."))
        self.assertTrue(is_plain_undo("please undo that"))
        self.assertFalse(is_plain_undo("take that back"))
        self.assertFalse(is_plain_undo("scratch that"))
        self.assertFalse(is_plain_undo("don't undo"))


if __name__ == "__main__":
    unittest.main()
