"""Actions acknowledged by the helper may still fail in the application."""

import json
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
import mac
import settings
from intent import CMD, Act, Intent
from models import Trouble

WIN = {"id": 7, "app": "Editor", "title": "Draft", "x": 0, "y": 0, "w": 800, "h": 600}


def node(index, role, name, *states, **more):
    return dict(index=index, role=role, name=name, states=["showing", "sensitive", *states], **more)


class Desk(hands.Hands):
    def installed(self):
        return {}

    def __init__(self, shell, alive):
        super().__init__(shell, alive)
        self.desk, self.front = {"focus": WIN, "windows": [WIN]}, WIN
        self.actions, self.pauses, self.reads, self.pictures = [], [], 0, 0
        self.checked, self.value = False, ""
        self.toggle = lambda: None
        self.page = self.form

    def form(self):
        return [
            node(1, "check box", "Wrap", *(["checked"] if self.checked else []), object_ref="wrap"),
            node(2, "entry", "Note", "editable", "focused", text={"content": self.value}, object_ref="note"),
            node(3, "button", "Send"),
            node(4, "button", "Save"),
        ]

    def read(self, win, words=False):
        self.reads += 1
        return hands.Look(win, win["id"], str(self.reads), self.page(), {"target": 2})

    def picture(self, look):
        self.pictures += 1
        look.picture = hands.View("pixels", 800, 600, WIN)

    def pause(self, seconds):
        self.pauses.append(seconds)
        self.alive()

    def place(self, *args):
        return None

    def click(self, n, *_):
        self.actions.append(n["name"])
        if n["name"] == "Wrap":
            self.toggle()

    def type(self, text, *_):
        self.actions.append("type")

    def key(self, keys):
        self.actions.append("key")


class Feedback(unittest.TestCase):
    def setUp(self):
        self.events, self.asks, self.answers = [], [], []
        with mock.patch("brain.Hands", Desk):
            self.b = b = brain.Brain(SimpleNamespace(send=lambda **m: self.events.append(m)))
        b.conf = {**settings.DEFAULTS, "behavior": {**settings.DEFAULTS["behavior"], "see": False,
                  "yield_for": 0, "hold": 0, "accept_requests": True}}
        b.harvest_hints = lambda *_: []
        b.planner.connect = lambda: None
        b.planner.model = SimpleNamespace(ask=self.plan, up=lambda: True)
        b.mine.turn, b.mine.talk = b.turn, brain.Talk()
        self.h = b.hands
        self.talk = b.mine.talk
        self.talk.direct = self.talk.typed = True

    def plan(self, prompt, alive, picture):
        self.asks.append((prompt, picture))
        reply = self.answers.pop(0) if self.answers else [{"do": "done"}]
        yield from map(json.dumps, reply)

    def run_plan(self, text, *replies):
        self.answers = list(replies)
        self.talk.update(text, True)
        self.b.think(self.talk, str)

    def test_noop_checkbox_rejects_done_even_if_unrelated_content_changes(self):
        self.h.page = lambda: [*self.h.form(), node(5, "label", f"News item {self.h.reads}")]
        self.run_plan("Enable wrapping", [{"do": "click", "n": 1}, {"do": "done"}])
        self.assertEqual(self.h.actions, ["Wrap"])
        self.assertEqual(self.talk.did[0]["status"], "failed")
        self.assertIn("unchanged", self.asks[1][0].lower())
        self.assertTrue(self.b.told)

    def test_checked_state_proves_success_without_a_second_prompt_or_scan(self):
        self.h.toggle = lambda: setattr(self.h, "checked", True)
        self.run_plan("Enable wrapping", [{"do": "click", "n": 1}, {"do": "done"}])
        self.assertEqual((self.h.reads, len(self.asks)), (2, 1))
        self.assertIn("checked", self.talk.did[0]["observed_diff"])
        self.assertTrue(self.b.fresh.is_set())
        self.assertIn("checked", self.b.see().by_index(1)["states"])
        self.assertEqual(self.h.reads, 2)

    def test_failed_edit_blocks_streamed_send_and_does_not_create_undo(self):
        self.run_plan("Enter apricot and send", [{"do": "type", "n": 2, "text": "apricot"},
                      {"do": "click", "n": 3}, {"do": "done"}])
        self.assertEqual(self.h.actions, ["type"])
        self.assertEqual(self.talk.did[0]["status"], "failed")
        self.assertEqual(len(self.asks), 1)
        self.assertIn("field", self.talk.did[0]["observed_diff"].lower())
        self.assertTrue(self.b.told)
        self.assertFalse(self.b.undo.can_undo())

    def test_delayed_text_checked_before_dependent_key_without_retyping(self):
        def update():
            if self.h.reads >= 3:
                self.h.value = "apricot"
            return self.h.form()

        self.h.page = update
        self.h.key = lambda keys: self.h.actions.append(("key", self.h.value))
        self.run_plan("Enter apricot and save", [{"do": "type", "n": 2, "text": "apricot"},
                      {"do": "key", "keys": "ctrl+s"}, {"do": "done"}])
        self.assertEqual(self.h.actions, ["type", ("key", "apricot")])
        self.assertEqual(len(self.asks), 1)

    def test_no_second_send_when_no_confirmation_was_visible(self):
        self.run_plan("Send it once", [{"do": "click", "n": 3}, {"do": "done"}],
                      [{"do": "click", "n": 3, "what": "Send"}])
        self.assertEqual(self.h.actions, ["Send"])
        self.assertEqual(self.talk.did[0]["status"], "unverified")
        self.assertTrue(self.b.told)

    def test_shortcut_local_to_softfall_reports_ignored_click_to_requester(self):
        self.b.request(31, "click Wrap")
        _, job, _ = self.b.jobs.get_nowait()
        with self.assertRaises(Trouble):
            job()
        reply = [m["text"] for m in self.events if m["t"] == "answer"][-1]
        self.assertNotIn("Finished.", reply)
        self.assertIn("unchanged", reply.lower())
        self.assertEqual(self.h.actions, ["Wrap"])

    def test_recent_read_reused_for_typed_request_until_user_input(self):
        self.b.see()
        self.b.hear = lambda *_args, **_kw: self.b.see()
        self.b.take({"t": "text", "text": "What is here?"})
        self.assertEqual(self.h.reads, 1)
        self.b.opened = time.monotonic() - 5
        self.b.take({"t": "user"})
        self.b.take({"t": "text", "text": "What is here now?"})
        self.assertEqual(self.h.reads, 2)

    def test_view_from_an_earlier_request_can_expire_while_speaking(self):
        self.h.value = "old field contents"
        old = self.b.see()
        self.b.take({"t": "speech"})
        self.assertTrue(self.b.jobs.empty())
        self.b.mine.talk = self.talk = self.b.talk
        self.talk.typed = self.talk.direct = True
        old.at -= 2
        self.h.value = "current field contents"
        self.run_plan("What is in the note?", [{"do": "say", "text": "Current."}])
        self.assertEqual(self.h.reads, 2)
        self.assertIn("current field contents", self.asks[0][0])

    def test_background_title_updates_invalidate_without_queueing_a_scan_per_change(self):
        prior = self.b.see()
        self.b.last = WIN["id"]
        for title in ("Inbox (1)", "Inbox (2)", "Draft"):
            win = dict(WIN, title=title)
            self.b.take({"t": "desk", "focus": win, "windows": [win]})
        self.assertTrue(prior.replaced)
        self.assertFalse(self.b.fresh.is_set())
        self.assertTrue(self.b.jobs.empty())
        self.b.take({"t": "speech"})
        _, job, self.b.mine.talk = self.b.jobs.get_nowait()
        job()
        self.assertTrue(self.b.jobs.empty())
        self.assertEqual(self.h.reads, 2)
        self.assertTrue(self.b.fresh.is_set())

    def test_read_begun_during_this_request_is_not_repeated_after_speech(self):
        self.b.take({"t": "speech"})
        _, job, self.b.mine.talk = self.b.jobs.get_nowait()
        job()
        self.talk = self.b.mine.talk
        self.talk.first -= 3
        self.h.look_now.at -= 2
        self.talk.typed = self.talk.direct = True
        self.run_plan("What is here?", [{"do": "say", "text": "Note."}])
        self.assertEqual(self.h.reads, 1)

    def test_read_only_question_has_no_fixed_start_wait(self):
        self.b.conf["behavior"]["see"] = True
        self.run_plan("What color is the chart?", [{"do": "say", "text": "Green."}])
        self.assertEqual((len(self.asks), self.asks[0][1]), (1, "pixels"))
        self.assertEqual((self.h.reads, self.h.pictures, self.h.pauses), (1, 1, []))

    def test_close_waits_for_a_refusal_begun_during_its_countdown(self):
        for mode in ("speech", "onset", "silence", "noise", "unfinished"):
            self.setUp()
            self.b.busy = True
            self.b.stop = mock.Mock(side_effect=brain.Stopped)
            tick = 0

            def step(seconds, mode=mode):
                nonlocal tick
                tick += 1
                self.assertLess(tick, 100)
                if tick == 8:
                    if mode in ("speech", "unfinished"):
                        self.b.take({"t": "speech"})
                    elif mode in ("onset", "noise"):
                        self.b.take({"t": "level", "v": 0 if mode == "onset" else 0.6, "audible": mode == "onset"})
                if tick == 12 and mode == "onset":
                    self.b.take({"t": "speech"})
                if tick == 19 and mode in ("speech", "onset"):
                    self.b.take({"t": "final", "who": None, "text": "No."})

            self.h.pause = step
            with mock.patch.object(brain, "time", SimpleNamespace(monotonic=lambda: 100 + tick / 20)):
                if mode in ("silence", "noise"):
                    self.b.pause(0.5, "Close")
                    if mode == "silence":
                        self.assertEqual(tick, 10)
                    else:
                        self.assertLessEqual(tick, 17)
                else:
                    with self.assertRaises(brain.Stopped, msg=mode):
                        self.b.pause(0.5, "Close")
                    self.assertEqual(tick, 70 if mode == "unfinished" else 19)
            self.assertFalse(self.b.holding)

    def test_isolated_spoken_stopped_cancels_active_work_only_at_the_end(self):
        for holding, busy, words, final, typed, cancels in (
                (True, False, "Stopped.", True, False, True),
                (False, True, "Stopped", True, False, True),
                (True, False, "Stopped", False, False, False),
                (False, True, "Stopped at the light", True, False, False),
                (False, False, "Stopped", True, False, False),
                (False, True, "Stopped", True, True, False)):
            self.setUp()
            self.b.holding, self.b.busy = holding, busy
            self.b.stop = mock.Mock()
            self.b.hear(words, final, typed=typed, settled=True)
            self.assertEqual(self.b.stop.called, cancels, (words, final, holding, busy))

    def test_reading_a_stale_view_is_not_a_task_for_partial_stop_to_cancel(self):
        self.b.take({"t": "speech"})
        self.assertFalse(self.b.jobs.empty())
        self.b.take({"t": "partial", "text": "Stop", "who": None})
        self.assertFalse(self.b.deaf)
        self.b.decider.ask = lambda *_a, **_kw: True
        self.b.hear("Stop the timer in the clock app.", True, settled=True)
        while not self.b.jobs.empty():
            _, job, self.b.mine.talk = self.b.jobs.get_nowait()
            job()
        self.assertIn("Stop the timer", self.asks[0][0])

    def test_planner_cannot_submit_unreadable_caret_typing(self):
        self.h.page = lambda: [node(3, "button", "Send")]
        self.run_plan("Type apricot and send", [{"do": "type", "text": "apricot"}, {"do": "click", "n": 3}])
        self.assertEqual(self.h.actions, ["type"])
        self.assertTrue(self.b.told)

    def test_visual_button_question_uses_pixels_on_first_request(self):
        self.b.conf["behavior"]["see"] = True
        self.run_plan("Which buttons are blue?", [{"do": "say", "text": "Save."}])
        self.assertEqual([pic for _, pic in self.asks], ["pixels"])

    def test_status_with_no_errors_does_not_fail_a_confirmed_save(self):
        self.h.click = lambda *_: setattr(self.h, "page", lambda: [
            *self.h.form(), node(5, "status", "Saved"), node(6, "label", "Error count: 0")])
        self.run_plan("Save the file", [{"do": "click", "n": 4}, {"do": "done"}])
        self.assertEqual(self.talk.did[-1]["status"], "ok")
        self.assertFalse(self.b.told)

    def test_mac_explicit_negative_response_is_not_success(self):
        helper = mac.Hands.__new__(mac.Hands)
        helper.desk, helper.into = self.h.desk, None
        helper.computer = SimpleNamespace(call=lambda *_a, **_kw: {"ok": False})
        with self.assertRaises(Trouble):
            helper.send("key", keys=["Tab"])

    def test_failed_local_edit_stops_before_next_clause(self):
        self.talk.update("Type apricot and then press enter", True)
        with self.assertRaises(Trouble):
            self.b.finish(self.talk, Intent())
        self.assertEqual(self.h.actions, ["type"])

    def test_queued_follow_up_does_not_run_after_failed_local_edit(self):
        self.talk.update("Type apricot then press enter", True)
        self.b.do(lambda: self.b.perform(Act("type", "apricot")), self.talk)
        self.b.do(lambda: self.b.perform(Act("key", keys=("Return",))), self.talk)
        self.b.jobs.put((None, None, None))
        self.b.work()
        self.assertEqual(self.h.actions, ["type"])
        self.assertFalse(any(m["t"] == "tick" for m in self.events))

    def test_dropped_tree_is_not_evidence_that_a_button_worked(self):
        self.h.page = lambda: [node(7, "button", "Refresh")]
        self.h.click = lambda *_: setattr(self.h, "read", lambda *_: None)
        self.run_plan("Refresh the list", [{"do": "click", "n": 7}, {"do": "done"}])
        self.assertEqual(self.talk.did[0]["status"], "unverified")
        self.assertTrue(self.b.told)
        self.b.prepare_view()
        self.assertFalse(self.b.fresh.is_set())

    def test_known_launch_uses_the_app_list_and_reads_only_when_the_destination_needs_it(self):
        launch = dict(WIN, id=12, app="Music", title="Player")
        seen = []
        self.h.apps = {"music": "music.app"}
        self.h.title = lambda _: "Music"

        def activate(kind, **kw):
            self.assertEqual((kind, kw), ("open", {"app": "music.app"}))
            self.h.set_desk({"focus": launch, "windows": [WIN, launch]})
            return True

        self.h.send = activate
        read = self.h.read
        self.h.read = lambda win, *args: (seen.append(win["id"]), read(win, *args))[1]
        self.talk.update("Open Music", True)
        self.b.finish(self.talk, Intent())
        self.assertEqual((self.h.front["id"], seen), (12, []))
        self.h.set_desk({"focus": WIN, "windows": [WIN, launch]})
        self.talk = self.b.mine.talk = brain.Talk()
        self.talk.typed = True
        self.talk.update("Open Music and click Wrap", True)
        self.h.toggle = lambda: setattr(self.h, "checked", True)
        self.b.finish(self.talk, Intent())
        self.assertEqual((self.h.actions, seen, self.asks), (["Wrap"], [12, 12], []))

    def test_open_waits_for_the_requested_app_even_if_a_titled_window_arrives(self):
        other = dict(WIN, id=25, title="Mail", app="Mail")
        self.h.apps = {"music": "music.app", "mail": "mail.app"}

        def open_app(*_a, **_kw):
            self.h.desk = {"focus": other, "windows": [WIN, other]}
            return True

        self.h.send = open_app
        now = 0.0

        def expire(_):
            nonlocal now
            now += 10

        with mock.patch.object(hands, "time", SimpleNamespace(monotonic=lambda: now)), \
                mock.patch.object(self.h.changed, "wait", side_effect=expire) as wait:
            with self.assertRaisesRegex(Trouble, "hasn’t opened"):
                self.h.open("music.app")
            wait.assert_called_once()

    def test_link_dispatch_does_not_let_dictation_land_in_the_old_editor(self):
        self.h.url = lambda _: self.h.actions.append("url")
        self.talk.update("Go to example.org then type zulu", True)
        with mock.patch.object(hands, "COMES", 0), self.assertRaisesRegex(Trouble, "browser"):
            self.b.finish(self.talk, Intent())
        self.assertEqual(self.h.actions, ["url"])
        self.assertEqual(self.h.reads, 1)  # no polling the old editor

    def test_a_preexisting_editor_cannot_receive_text_for_a_new_window(self):
        other = dict(WIN, id=20, title="Another draft")
        self.h.desk["windows"].append(other)
        self.h.key = lambda keys: hands.Hands.key(self.h, keys)
        self.h.send = lambda *_a, **_kw: self.h.set_desk({"focus": other, "windows": [WIN, other]})
        self.run_plan("Make a new draft", [{"do": "key", "keys": "cmd+n" if brain.MAC else "ctrl+n"},
                                           {"do": "type", "text": "zulu"}, {"do": "done"}])
        self.assertEqual(self.h.actions, [])
        self.assertEqual(self.talk.did[0]["status"], "failed")

    def test_a_new_tab_needs_a_new_editing_surface_before_dictation(self):
        for cleared in (True, False):
            with self.subTest(cleared=cleared), mock.patch.object(hands, "COMES", 0.15):
                self.setUp()
                self.h.value = "Previous draft"
                self.h.key = lambda keys: hands.Hands.key(self.h, keys)

                def launch(*_a, **_kw):
                    if cleared:
                        self.h.value = ""
                    tab = dict(WIN, title="Untitled")
                    self.h.set_desk({"focus": tab, "windows": [tab]})

                self.h.send = launch
                self.run_plan("Make a new draft", [{"do": "key", "keys": "cmd+n" if brain.MAC else "ctrl+n"},
                                                   {"do": "type", "text": "zulu"}, {"do": "done"}])
                self.assertEqual(self.h.actions, ["type"] if cleared else [])
                self.assertEqual(self.talk.did[0]["status"], "ok" if cleared else "unverified")

    def test_shift_n_does_not_require_another_window(self):
        self.h.send = mock.Mock(return_value=True)
        with mock.patch.object(self.h, "wait_for_focus", side_effect=AssertionError("not a new window")):
            hands.Hands.key(self.h, (CMD, "Shift_L", "n"))
        self.h.send.assert_called_once_with("key", keys=[CMD, "Shift_L", "n"])

    def browser(self, address, *, title="Inbox", focused=False):
        win = dict(WIN, id=19, app="Firefox", title=title)
        previous = dict(win, title="Old tab")
        self.h.set_desk({"focus": previous, "windows": [WIN, previous]})

        def launch(_):
            self.h.actions.append("url")
            self.h.set_desk({"focus": win, "windows": [WIN, win]})

        def read(win, words=False):
            self.h.reads += 1
            bar = node(8, "entry", "Address", "editable", text={"content": address()})
            typing = {"address_bar": 8, "target": 2, "focused": 8 if focused else 2}
            return hands.Look(win, win["id"], str(self.h.reads), [bar, *self.h.form()], typing)

        self.h.read, self.h.url = read, launch

    def test_browser_must_show_the_requested_address_before_the_planner_can_continue(self):
        self.browser(lambda: "example.org.invalid/inbox")
        self.h.value = "example.org/inbox"
        self.run_plan("Open the inbox and save", [{"do": "url", "url": "https://example.org/inbox"}],
                      [{"do": "click", "n": 4}, {"do": "done"}])
        self.assertEqual(self.h.actions, ["url"])
        self.assertEqual(self.talk.did[-1]["status"], "unverified")
        self.assertEqual(len(self.asks), 1)

    def test_wait_for_the_new_address_without_reopening_or_reading_it_again(self):
        self.browser(lambda: "Example.org/inbox" if self.h.reads >= 3 else "example.org/drafts")
        self.run_plan("Open the inbox", [{"do": "url", "url": "https://example.org/inbox"}])
        self.assertEqual(self.h.actions, ["url"])
        self.assertEqual(self.talk.did[-1]["status"], "ok")
        self.assertIn("address", self.talk.did[-1]["observed_diff"])
        self.assertEqual(self.h.reads, 3)

    def test_local_url_preserves_path_query_and_fragment_case(self):
        self.browser(lambda: "example.org/RoomA?Key=AbC#Start")
        go = self.h.url
        self.h.url = mock.Mock(wraps=go)
        self.talk.update("Go to Example.org/RoomA?Key=AbC#Start", True)
        self.b.finish(self.talk, Intent())
        self.h.url.assert_called_once_with("example.org/RoomA?Key=AbC#Start")
        self.assertEqual(self.talk.outcome.status, "ok")

    def test_tab_switch_after_partial_navigation_cannot_redirect_final_dictation(self):
        page = "example.org"
        self.browser(lambda: page)
        self.talk.update("Go to example.org and then", False)
        self.b.see()
        self.b.perform(Act("url", "example.org"))
        self.assertEqual(self.talk.outcome.status, "ok")
        page = "example.org/other"
        self.b.busy = True
        win = dict(self.h.desk["focus"], title="Different tab")
        self.b.take({"t": "desk", "focus": win, "windows": [WIN, win]})
        self.talk.update("Go to example.org and then type zulu", True)
        with self.assertRaisesRegex(Trouble, "page"):
            self.b.perform(Act("type", "zulu"))
        self.assertEqual(self.h.actions, ["url"])

    def test_existing_browser_waits_for_the_tab_event_instead_of_polling_the_old_page(self):
        self.browser(lambda: "example.org" if self.h.desk["focus"]["title"] == "Inbox" else "example.org/drafts")
        arrive = self.h.url
        self.h.url = lambda _: None
        with mock.patch.object(self.h.changed, "wait", side_effect=arrive):
            self.run_plan("Open the inbox", [{"do": "url", "url": "https://example.org/"}])
        self.assertEqual(self.talk.did[-1]["status"], "ok")
        self.assertEqual(self.h.actions, ["url"])
        self.assertEqual(self.h.reads, 3)

    def test_loading_error_beats_a_matching_address(self):
        self.browser(lambda: "https://example.org/", title="Problem loading page")
        self.b.request(38, "Go to example.org")
        self.b.jobs.put((None, None, None))
        self.b.work()
        reply = [e["text"] for e in self.events if e["t"] == "answer"][-1]
        self.assertNotIn("Finished.", reply)
        self.assertIn("error", reply)
        self.assertEqual(self.h.actions, ["url"])

    def test_an_address_still_being_edited_is_not_a_loaded_page(self):
        self.browser(lambda: "example.org", focused=True)
        self.run_plan("Open the inbox", [{"do": "url", "url": "https://example.org"}])
        self.assertEqual(self.talk.did[-1]["status"], "unverified")

    def test_matching_address_with_a_browser_error_heading_stops_the_following_edit(self):
        self.browser(lambda: "https://example.org/", title="example.org")
        self.h.form = lambda: [node(5, "heading", "This site can’t be reached")]
        self.run_plan("Open the inbox", [{"do": "url", "url": "https://example.org"}],
                      [{"do": "type", "text": "apricot"}])
        self.assertEqual(self.talk.did[0]["status"], "failed")
        self.assertEqual(self.h.actions, ["url"])

    def test_close_reports_ignored_shortcut_without_repeating(self):
        self.b.confirm = lambda *_: None
        self.talk.update("Close this window", True)
        self.b.see()
        with self.assertRaisesRegex(Trouble, "confirm it closed"):
            self.b.perform(Act("key", keys=(CMD, "w")))
        self.assertEqual(self.h.actions, ["key"])

    def test_close_confirmed_by_window_disappearing(self):
        self.b.confirm = lambda *_: None
        self.talk.update("Close this window", True)
        self.b.see()
        self.h.key = lambda *_: self.h.set_desk({"focus": None, "windows": []})
        self.b.perform(Act("key", keys=(CMD, "w")))
        self.assertEqual(self.talk.outcome.status, "ok")

    def test_control_names_need_no_pixels_and_no_sweep(self):
        self.b.conf["behavior"]["see"] = True
        self.run_plan("What are the names of the two buttons in this window?", [{"do": "say", "text": "Send and Save."}])
        self.assertIn('3 button "Send"', self.asks[0][0])
        self.assertEqual((self.h.reads, self.h.pictures), (1, 0))
        self.assertFalse(any(m.get("read") for m in self.events))

    def test_writing_in_a_named_field_starts_with_controls(self):
        self.b.conf["behavior"]["see"] = True
        self.h.type = lambda text, *_: setattr(self.h, "value", text)
        self.run_plan("Can you put the word apricot in the note and save it?",
                      [{"do": "type", "n": 2, "text": "apricot"}, {"do": "key", "keys": "ctrl+s"}, {"do": "done"}])
        self.assertEqual((self.h.pictures, len(self.asks), self.h.value), (0, 1, "apricot"))

    def test_model_can_expand_the_same_view_without_a_rescan(self):
        self.b.conf["behavior"]["see"] = True
        self.run_plan("What buttons are here?", [{"do": "look"}], [{"do": "say", "text": "Send and Save."}])
        self.assertEqual([pic for _, pic in self.asks], [None, "pixels"])
        self.assertEqual((self.h.reads, self.h.pictures, self.h.pauses), (1, 1, []))

    def test_check_then_look_reuses_the_observation(self):
        self.h.toggle = lambda: setattr(self.h, "checked", True)
        self.run_plan("Enable Wrap and check it", [{"do": "click", "n": 1}, {"do": "look"}], [{"do": "done"}])
        self.assertEqual((self.h.reads, len(self.asks)), (2, 2))
        self.assertIn("checked", self.asks[-1][0])

    def test_checkbox_error_stops_a_later_reply_from_sending(self):
        self.run_plan("Enable Wrap then send", [{"do": "click", "n": 1}], [{"do": "click", "n": 3}])
        self.assertEqual(self.h.actions, ["Wrap"])
        self.assertTrue(self.b.told)

    def test_changed_control_index_never_redirects_an_action(self):
        def new_form():
            return [self.h.form()[0], self.h.form()[1], node(4, "button", "Send"), node(9, "button", "Save")]

        def write(text, *_):
            self.h.value, self.h.page = text, new_form

        self.h.type = write
        self.run_plan("Enter apricot, then save", [{"do": "type", "n": 2, "text": "apricot"},
                      {"do": "click", "n": 4, "what": "Save"}, {"do": "done"}])
        self.assertEqual(self.h.actions, ["Save"])

    def test_focusing_the_wrong_field_does_not_prove_a_click_worked(self):
        self.h.page = lambda: [*self.h.form(), node(5, "entry", "Other", "editable", text={"content": ""})]
        self.run_plan("Click Other then type here", [{"do": "click", "n": 5}, {"do": "type", "text": "apricot"}])
        self.assertEqual(self.h.actions, ["Other"])
        self.assertTrue(self.b.told)

    def test_same_value_elsewhere_cannot_verify_an_edit(self):
        def misdirect(text, *_):
            self.h.page = lambda: [*self.h.form(), node(7, "entry", "Other", "editable", text={"content": text})]
        self.h.type = misdirect
        self.run_plan("Put apricot in Note", [{"do": "type", "n": 2, "text": "apricot"}, {"do": "done"}])
        self.assertEqual(self.talk.did[0]["status"], "failed")
        self.assertIn("another field", self.talk.did[0]["observed_diff"])

    def test_existing_word_and_an_unrelated_edit_cannot_verify_insertion(self):
        self.h.value = "apricot"
        self.h.type = lambda *_: setattr(self.h, "value", "apricot plus other words")
        self.run_plan("Add another apricot", [{"do": "type", "n": 2, "text": "apricot"}, {"do": "done"}])
        self.assertNotEqual(self.talk.did[0]["status"], "ok")
        self.assertTrue(self.b.told)

    def test_duplicate_insertion_is_not_verified_or_sent(self):
        self.h.type = lambda text, *_: setattr(self.h, "value", text + text)
        self.run_plan("Type apricot and send", [{"do": "type", "n": 2, "text": "apricot"}, {"do": "click", "n": 3}])
        self.assertEqual(self.h.actions, [])
        self.assertEqual(self.talk.did[0]["status"], "unverified")

    def test_structural_ref_reassigned_to_different_field_does_not_confirm_typing(self):
        self.h.type = lambda text, *_: setattr(self.h, "page", lambda: [
            node(2, "entry", "Other", "editable", text={"content": text}, object_ref="note"), self.h.form()[2]])
        self.run_plan("Type apricot in Note and send", [{"do": "type", "n": 2, "text": "apricot"}, {"do": "click", "n": 3}])
        self.assertEqual(self.h.actions, [])
        self.assertEqual(self.talk.did[0]["status"], "unverified")

    def test_desired_toggle_state_already_met_does_not_switch_it_off(self):
        self.h.checked = True
        self.h.toggle = lambda: setattr(self.h, "checked", False)
        self.run_plan("Enable Wrap", [{"do": "click", "n": 1}, {"do": "done"}])
        self.assertEqual(self.h.actions, [])
        self.assertTrue(self.h.checked)
        self.assertEqual(self.talk.did[0]["status"], "ok")

    def test_direction_matters_even_when_the_label_is_not_the_whole_request(self):
        for request, state in (("Enable wrapping", True), ("Turn off word wrap", False),
                               ("Please disable wrapping in this document", False)):
            with self.subTest(request=request):
                self.setUp()
                self.h.checked = state
                self.h.toggle = lambda: setattr(self.h, "checked", not state)
                self.run_plan(request, [{"do": "click", "n": 1}, {"do": "done"}])
                self.assertEqual(self.h.actions, [])
                self.assertEqual(self.talk.did[0]["status"], "ok")
                self.assertIs(self.h.checked, state)

    def test_different_directions_in_the_same_request_stay_with_the_right_controls(self):
        self.h.page = lambda: [node(1, "check box", "Wrap", "checked"), node(2, "switch", "Sync")]
        self.run_plan("Enable Wrap and disable Sync", [{"do": "click", "n": 1}, {"do": "click", "n": 2}, {"do": "done"}])
        self.assertEqual(self.h.actions, [])
        self.assertEqual([e["status"] for e in self.talk.did], ["ok", "ok"])

    def test_already_selected_radio_does_not_require_a_change(self):
        self.h.page = lambda: [node(1, "radio button", "Blue", "checked")]
        self.run_plan("Choose Blue", [{"do": "click", "n": 1}, {"do": "done"}])
        self.assertEqual(self.h.actions, [])
        self.assertEqual(self.talk.did[0]["status"], "ok")

    def test_opposite_result_is_not_success_even_if_state_changed(self):
        old, new = self.h.form()[0], self.h.form()[0]
        old["states"].append("checked")
        before = hands.Look(WIN, nodes=[old])
        after = hands.Look(WIN, nodes=[new])
        status, _ = brain.assess(before, after, self.h.desk, "click", "Wrap", {"node": old}, "Enable wrapping")
        self.assertEqual(status, "failed")

    def test_verification_can_follow_a_renamed_or_moved_toggle(self):
        for before, after in (
            (node(1, "switch", "Mute", object_ref="sound"), node(7, "switch", "Unmute", "checked", object_ref="sound")),
            (node(1, "check box", "Wrap", bounds={"x": 1, "y": 1}), node(7, "check box", "Wrap", "checked", bounds={"x": 15, "y": 1})),
        ):
            with self.subTest(label=before["name"]):
                self.setUp()
                self.h.page = lambda: [after if self.h.actions else before]
                self.run_plan("Toggle " + before["name"], [{"do": "click", "n": 1}, {"do": "done"}])
                self.assertEqual(self.talk.did[0]["status"], "ok")
                self.assertEqual(len(self.asks), 1)

    def test_a_sibling_taking_the_same_slot_cannot_confirm_a_toggle(self):
        wrap = node(1, "switch", "Wrap", object_ref="slot1")
        sync = node(2, "switch", "Sync", "checked", object_ref="slot2")
        self.h.page = lambda: ([dict(sync, index=1, object_ref="slot1"), dict(wrap, index=2, object_ref="slot2")]
                               if self.h.actions else [wrap, sync])
        self.h.click = lambda n, *_: self.h.actions.append(n["name"])
        self.run_plan("Enable Wrap then save", [{"do": "click", "n": 1}, {"do": "key", "keys": "ctrl+s"}])
        self.assertEqual(self.h.actions, ["Wrap"])
        self.assertEqual(self.talk.did[0]["status"], "unverified")

    def test_disappearing_menu_replans_without_claiming_the_setting_changed(self):
        self.h.page = lambda: self.h.form() if self.h.actions else [node(1, "check menu item", "Grid")]
        self.run_plan("Show grid", [{"do": "click", "n": 1}, {"do": "key", "keys": "enter"}])
        self.assertEqual(self.talk.did[0]["status"], "changed")
        self.assertEqual(self.h.actions, ["Grid"])
        self.assertIn("menu", self.asks[1][0].lower())

    def test_a_missed_button_that_focuses_an_entry_must_replan(self):
        self.h.page = lambda: [node(1, "button", "Next"),
                               node(2, "entry", "Other", "editable", *(["focused"] if self.h.actions else []))]
        self.run_plan("Click Next then type apricot", [{"do": "click", "n": 1}, {"do": "type", "text": "apricot"}])
        self.assertEqual(self.h.actions, ["Next"])
        self.assertEqual(self.talk.did[0]["status"], "changed")
        self.assertEqual(len(self.asks), 2)

    def test_save_shortcut_without_english_save_verb_still_requires_confirmation(self):
        self.run_plan("שמור את הטיוטה", [{"do": "key", "keys": "cmd+s"}, {"do": "click", "n": 3}])
        self.assertEqual(self.h.actions, ["key"])
        self.assertEqual(self.talk.did[0]["status"], "unverified")

    def test_window_change_on_destination_glide_stops_drag(self):
        view = self.h.read(WIN)
        self.h.picture(view)
        self.h.send = lambda kind, **kwargs: self.h.actions.append(kind) or True

        def move(**msg):
            if msg["t"] == "glide" and msg["x"] == 30:
                self.h.desk["focus"] = dict(WIN, title="Another tab")

        self.h.shell.send = move
        with self.assertRaises(Trouble):
            self.h.drag(view, (10, 10), (30, 40))
        self.assertEqual(self.h.actions, [])

    def test_repeated_words_and_explicit_selection_verify_the_expected_edit(self):
        self.h.value = "banana"
        self.h.type = lambda text, *_: setattr(self.h, "value", "ban" + text + "ana")
        self.run_plan("Insert ana", [{"do": "type", "n": 2, "text": "ana"}, {"do": "done"}])
        self.assertEqual(self.talk.did[0]["status"], "ok")

        self.setUp()
        self.h.page = lambda: [node(2, "entry", "Note", "editable", text={
            "content": "red sky", "selections": [{"start": 0, "end": 3}]}, object_ref="note")]
        self.h.type = lambda *_: (setattr(self.h, "page", self.h.form), setattr(self.h, "value", "blue sky"))
        self.run_plan("Type blue", [{"do": "type", "n": 2, "text": "blue"}, {"do": "done"}])
        self.assertEqual(self.talk.did[0]["status"], "ok")

    def test_atspi_selection_is_visible_even_when_the_content_did_not_change(self):
        self.h.value = "hello there"
        self.b.see()
        self.h.page = lambda: [{**self.h.form()[1], "text": {
            "content": self.h.value, "caret_offset": 0,
            "selections": [{"start_offset": 0, "end_offset": len(self.h.value)}],
        }}]
        self.talk.update("Press control a", True)
        self.b.perform(Act("key", keys=(CMD, "a")))
        self.assertEqual(self.talk.outcome.status, "ok")

        def replace(value, *_):
            self.h.value, self.h.page = value, self.h.form

        self.h.type = replace
        self.b.perform(Act("type", "maple"))
        self.assertEqual(self.talk.outcome.status, "ok")

    def test_editor_save_requires_the_same_document_and_its_own_modified_marker(self):
        def document(modified, *, app="gnome-text-editor", text="spring", ref="editor", title="Draft"):
            controls = [node(0, "application", app), node(1, "window", title, object_ref="frame"),
                        node(5, "tab panel", title, object_ref="tab")]
            if modified:
                controls.append(node(6, "label", "•", parent_index=1))
            controls.extend([node(7, "label", title, parent_index=1, object_ref="filename"),
                             node(2, "text box", "", "editable", "focused", text={"content": text}, object_ref=ref)])
            return controls

        for app, after, expected in (("gnome-text-editor", document(False), "ok"),
                                     ("gnome-text-editor", document(True), "unverified"),
                                     ("gnome-text-editor", document(False, text="other"), "unverified"),
                                     ("gnome-text-editor", document(False, ref="other"), "unverified"),
                                     ("gnome-text-editor", document(False, title="Elsewhere"), "unverified"),
                                     ("Other", document(False, app="Other"), "unverified")):
            self.setUp()
            self.h.page = lambda: document(True, app=app)
            self.h.key = lambda *_: setattr(self.h, "page", lambda: after)
            self.run_plan("Save the file", [{"do": "key", "keys": "ctrl+s"}, {"do": "done"}])
            self.assertEqual(self.talk.did[0]["status"], expected)

    def test_replace_and_save_uses_the_same_open_document(self):
        def editor():
            return [node(0, "application", "gnome-text-editor"), node(1, "window", "Draft"),
                    node(5, "tab panel", "Draft", object_ref="tab"),
                    *([node(6, "label", "•", parent_index=1)] if modified else []),
                    node(7, "label", "Draft", parent_index=1, object_ref="filename"),
                    node(8, "label", folder, parent_index=1),
                    node(2, "text box", "", "editable", "focused", text={"content": self.h.value}, object_ref="editor")]

        def replace(value, look, field, replacing):
            nonlocal modified, folder
            self.assertTrue(replacing)
            self.h.value, modified = value, True
            if switch == "interrupt":
                self.b.take({"t": "user"})
            elif switch:
                folder = "/elsewhere"

        def key(keys):
            nonlocal modified
            self.assertTrue(modified)
            self.assertEqual(keys, (CMD, "s"))
            self.h.actions.append("save")
            modified = False

        for initial, switch, order, runs in (("/writing", False, "save it", True), ("/writing", True, "save", True),
                                             ("/writing", "interrupt", "save", True),
                                             ("Draft", False, "save it", False), ("/writing", False, "click Save", False)):
            self.setUp()
            folder = initial
            self.h.page, self.h.type, self.h.key = editor, replace, key
            self.h.value, modified = "oak", False
            self.talk.update(f"Replace the text with pine and {order}", True)
            if switch:
                with self.assertRaisesRegex(Trouble, "stopped before saving"):
                    self.b.finish(self.talk, Intent())
            else:
                self.b.finish(self.talk, Intent())
            self.assertEqual(self.h.actions, ["save"] if runs and not switch else [])
            self.assertEqual(self.h.value, "pine" if runs else "oak")
            self.assertEqual(len(self.asks), int(not runs))
            if self.h.actions:
                self.assertEqual(self.talk.outcome.status, "ok")

    def test_search_and_escape_check_where_the_focus_went(self):
        def page():
            return [node(1, "text box", "Document", "editable", *([] if active else ["focused"]), object_ref="doc"),
                    *([node(2, "text box", "Search", "editable", "focused", object_ref="search")] if active else [])]

        def key(_):
            nonlocal active
            active = not active

        self.h.page, self.h.key = page, key
        active = False
        for cmd in ("Press control f" if CMD == "Control_L" else "Press command f", "Press escape"):
            self.talk = self.b.mine.talk = brain.Talk()
            self.talk.typed = self.talk.direct = True
            self.talk.update(cmd, True)
            self.b.finish(self.talk, Intent())
            self.assertEqual(self.talk.outcome.status, "ok")
        self.assertFalse(active)
        self.assertFalse(self.asks)

    def test_an_ignored_selection_or_find_does_not_type_into_the_document(self):
        for key in ("a", "f"):
            self.setUp()
            self.h.value = "existing text"
            self.run_plan("Select all and type purple" if key == "a" else "Find purple",
                          [{"do": "key", "keys": ("cmd+" if CMD == "Super_L" else "ctrl+") + key},
                           {"do": "type", "text": "purple"}, {"do": "done"}])
            self.assertEqual(self.h.actions, ["key"])
            self.assertEqual(self.talk.did[0]["status"], "unverified")
            self.assertTrue(self.b.told)

    def test_ignored_find_in_an_unreadable_editor_stops_following_text(self):
        self.h.page = lambda: [node(2, "text box", "Body", "editable", "focused", object_ref="body")]
        self.run_plan("Find orange", [{"do": "key", "keys": ("cmd+" if CMD == "Super_L" else "ctrl+") + "f"},
                                     {"do": "type", "text": "orange"}, {"do": "done"}])
        self.assertEqual(self.h.actions, ["key"])
        self.assertEqual(self.talk.did[0]["status"], "unverified")

    def test_select_all_in_one_editor_uses_and_checks_the_shortcut(self):
        self.h.value = "existing text"
        self.talk.update("Select All.", True)

        def select(keys):
            self.assertEqual(keys, (CMD, "a"))
            self.h.page = lambda: [{**self.h.form()[1], "text": {"content": self.h.value, "selections": [
                {"start_offset": 0, "end_offset": len(self.h.value)}]}}]

        self.h.key = select
        self.b.finish(self.talk, Intent())
        self.assertFalse(self.asks)
        self.assertEqual(self.talk.outcome.status, "ok")

    def test_focus_can_return_before_the_find_bar_finishes_closing(self):
        editor = node(1, "text box", "Document", "editable", object_ref="doc")
        search = node(2, "text box", "Search", "editable", object_ref="query")
        self.h.page = lambda: [editor, {**search, "states": [*search["states"], "focused"]}]
        self.h.key = lambda _: setattr(self.h, "page", lambda: [
            {**editor, "states": [*editor["states"], "focused"]}, search])
        self.talk.update("Press escape", True)
        self.b.finish(self.talk, Intent())
        self.assertEqual(self.talk.outcome.status, "ok")

    def test_new_error_does_not_count_as_saving(self):
        self.h.click = lambda *_: setattr(self.h, "page", lambda: [*self.h.form(), node(5, "alert", "Save failed")])
        self.run_plan("Save the file", [{"do": "click", "n": 4}, {"do": "done"}])
        self.assertEqual(len(self.asks), 1)
        self.assertEqual(self.talk.did[-1]["status"], "failed")
        self.assertIn("save failed", self.talk.did[-1]["observed_diff"].lower())
        self.assertTrue(self.b.told)

    def test_save_status_confirms_the_goal_without_a_second_model_call(self):
        self.h.click = lambda *_: setattr(self.h, "page", lambda: [*self.h.form(), node(5, "label", "Saved")])
        self.run_plan("Save the file", [{"do": "click", "n": 4}, {"do": "done"}])
        self.assertEqual((len(self.asks), self.talk.did[-1]["status"]), (1, "ok"))
        self.assertFalse(self.b.told)

    def test_literal_edit_uses_the_focused_field_and_checks_each_action(self):
        values, receipt = [], []

        def write(value, look, field, replace):
            values.append((field["index"], value, replace))
            self.h.value = value

        self.h.type = write
        self.h.click = lambda button, *_: receipt.append(node(5, "status", "Saved " + self.h.value))
        # GTK also reports the non-interactive label inside the Save button.
        self.h.page = lambda: [*self.h.form(), node(6, "label", "Save"), *receipt]
        for text in ("Put the word lemon in the Draft window and save it.",
                     'Replace the text with "Red fox" and click Save.',
                     "Set the Note field to Lime."):
            self.talk = self.b.mine.talk = brain.Talk()
            self.talk.typed = self.talk.direct = True
            self.talk.update(text, True)
            self.b.finish(self.talk, Intent())
        self.assertEqual(values, [(2, "lemon", False), (2, "Red fox", True), (2, "Lime", True)])
        self.assertEqual((len(receipt), self.h.reads, self.asks, self.h.pictures), (2, 6, [], 0))

    def test_user_input_after_the_edit_stops_save_even_when_the_field_is_unchanged(self):
        def write(value, *_):
            self.h.value = value
            self.b.take({"t": "user"})

        self.h.type = write
        self.talk.update("Set the Note field to peach and click Save", True)
        with self.assertRaisesRegex(Trouble, "stopped before saving"):
            self.b.finish(self.talk, Intent())
        self.assertEqual((self.h.value, self.h.actions), ("peach", []))

    def test_user_takeover_during_the_first_readback_disarms_save(self):
        original = self.h.read

        def read(*args, **kwargs):
            if self.h.reads == 1:
                self.b.take({"t": "user"})
            return original(*args, **kwargs)

        self.h.read = read
        self.h.type = lambda value, *_: setattr(self.h, "value", value)
        self.talk.update("Set the Note field to peach and click Save", True)
        with self.assertRaisesRegex(Trouble, "stopped before saving"):
            self.b.finish(self.talk, Intent())
        self.assertEqual((self.h.value, self.h.actions), ("peach", []))

    def test_local_edit_never_uses_a_failed_write_or_a_new_save_target(self):
        self.talk.update("Put the word test in the text box and save it", True)
        with self.assertRaisesRegex(Trouble, "unchanged"):
            self.b.finish(self.talk, Intent())
        self.assertEqual(self.h.actions, ["type"])

        def write(value, *_):
            self.h.value = value
            self.h.page = lambda: [*self.h.form()[:-1], node(4, "button", "Save", object_ref="different")]

        self.h.type = write
        self.talk = self.b.mine.talk = brain.Talk()
        self.talk.direct = True
        self.talk.update("Set the Note field to peach and click Save", True)
        with self.assertRaisesRegex(Trouble, "Save"):
            self.b.finish(self.talk, Intent())
        self.assertEqual((self.h.actions, self.asks), (["type"], []))

    def test_ambiguous_or_nonliteral_edits_still_need_a_plan(self):
        self.b.think = mock.Mock()
        self.h.value = "important"
        for order in ("Put the word kiwi in the Draft window and save it.",
                      "Replace the text with that", "Replace the text with a shorter explanation",
                      "Replace the title with Pear", "Replace the text with pear and send it",
                      "Set the Note field to pear if it is blank", "Don't set the Note field to pear"):
            self.talk.update(order, True)
            self.b.finish(self.talk, Intent())
            self.b.think.assert_called_once()
            self.b.think.reset_mock()
        self.h.value = ""
        for page in (lambda: [*self.h.form(), node(9, "entry", "Title", "editable")],
                     lambda: [*self.h.form(), node(9, "button", "Save")],
                     lambda: [self.h.form()[0], {**self.h.form()[1], "name": "Password"}, *self.h.form()[2:]]):
            self.b.invalidate_view()
            self.h.page = page
            self.talk.update("Put the word kiwi in the text box and save it.", True)
            self.b.finish(self.talk, Intent())
            self.b.think.assert_called_once()
            self.b.think.reset_mock()
        self.assertEqual(self.h.actions, [])

    def test_button_list_uses_visible_labels_and_respects_the_guard(self):
        self.talk.update("What are the names of the two buttons in this window?", True)
        self.talk.typed = self.talk.direct = False
        self.talk.doubt = True
        self.b.decider.ask = mock.Mock(side_effect=[False, True])
        self.b.finish(self.talk, Intent())
        self.assertFalse(any("Save" in e.get("text", "") for e in self.events))
        self.b.finish(self.talk, Intent())
        self.assertTrue(any("Send" in e.get("text", "") and "Save" in e["text"] for e in self.events))
        self.assertEqual((self.b.decider.ask.call_count, self.asks, self.h.pictures), (2, [], 0))
        self.talk.typed = self.talk.direct = True
        self.talk.update("Which buttons are blue?", True)
        self.b.finish(self.talk, Intent())
        self.assertEqual(len(self.asks), 1)

    def test_uncertain_edit_still_needs_the_planner(self):
        self.talk.typed = self.talk.direct = False
        self.talk.doubt = True
        self.talk.update("Set the Note field to pear", True)
        self.b.decider.ask = mock.Mock(return_value=True)
        self.b.finish(self.talk, Intent())
        self.assertEqual((self.h.actions, len(self.asks)), ([], 1))

    def test_empty_gtk_entry_then_save_receipt_and_scroll(self):
        receipt = "No changes"
        position = 10

        def page():
            nodes = self.h.form()
            field = nodes[1]
            field.pop("name")
            if not self.h.value:
                field["text"] = {"character_count": 0, "caret_offset": 0}
            return [*nodes, node(5, "label", receipt),
                    node(6, "scroll bar", "", "vertical", object_ref="bar", value={"current": position, "minimum": 0, "maximum": 40})]

        def click(button, *_):
            nonlocal receipt
            self.h.actions.append(button["name"])
            receipt = "Saved " + self.h.value

        def scroll(*_, **_kw):
            nonlocal position
            position = 40

        self.h.page = page
        self.h.type = lambda value, *_: setattr(self.h, "value", value)
        self.h.click, self.h.scroll = click, scroll
        self.run_plan("Type plum and save it, then scroll to the bottom",
                      [{"do": "type", "n": 2, "text": "plum"}, {"do": "click", "n": 4},
                       {"do": "scroll", "way": "bottom"}, {"do": "done"}])
        self.assertEqual((self.h.value, self.h.actions, position), ("plum", ["Save"], 40))
        self.assertEqual([step["status"] for step in self.talk.did], ["ok", "ok", "ok"])
        self.assertEqual(len(self.asks), 1)

    def test_scroll_after_a_literal_edit_waits_for_the_receipt_and_the_same_bar(self):
        for outcome, text in (
            ("saved", "Put the word pear in the Draft window save it and scroll to the bottom."),
            ("wrong", "Set the Note field to pear, click Save, then scroll to the top."),
            ("moved", "Replace the text with pear and save it and scroll to the bottom."),
        ):
            with self.subTest(outcome=outcome):
                self.b.invalidate_view()
                self.talk = self.b.mine.talk = brain.Talk()
                self.talk.direct = True
                self.h.value = ""
                self.h.actions.clear()
                self.talk.update(text, True)
                position, receipt = 10, "Ready"

                def page():
                    bar = "other" if outcome == "moved" and receipt != "Ready" else "list"
                    return [*self.h.form(), node(5, "label", receipt),
                            node(6, "scroll bar", "", "vertical", object_ref=bar,
                                 value={"current": position, "minimum": 0, "maximum": 40})]

                def click(button, *_):
                    nonlocal receipt
                    self.h.actions.append(button["name"])
                    receipt = "Saved " + ("other" if outcome == "wrong" else self.h.value)

                def scroll(way, *_):
                    nonlocal position
                    self.h.actions.append(way)
                    position = 40

                self.h.page, self.h.click, self.h.scroll = page, click, scroll
                self.h.type = lambda value, *_: setattr(self.h, "value", value)
                if outcome == "saved":
                    self.b.finish(self.talk, Intent())
                    self.assertEqual(self.h.actions, ["Save", "to bottom"])
                    self.assertEqual((self.talk.outcome.status, position), ("ok", 40))
                else:
                    with self.assertRaises(Trouble):
                        self.b.finish(self.talk, Intent())
                    self.assertEqual(self.h.actions, ["Save"])
                self.assertEqual((self.h.value, self.asks), ("pear", []))

    def test_the_whole_edit_needs_a_unique_scroll_target_and_a_complete_command(self):
        self.b.think = mock.Mock()
        bars = [node(i, "scroll bar", "", "vertical", object_ref=str(i), value={"current": 0, "minimum": 0, "maximum": 40})
                for i in (7, 8)]
        for count, suffix in ((0, "bottom"), (2, "top"), (1, "top of the table"), (1, "top and send it")):
            self.b.invalidate_view()
            self.h.page = lambda count=count: [*self.h.form(), *bars[:count]]
            self.talk.update("Set the Note field to plum and save it, then scroll to the " + suffix, True)
            self.b.finish(self.talk, Intent())
            self.b.think.assert_called_once()
            self.b.think.reset_mock()
        self.assertEqual(self.h.actions, [])

    def test_save_receipt_has_to_match_the_text_in_the_field(self):
        self.h.value = "two + three"
        self.h.click = lambda *_: setattr(self.h, "page", lambda: [*self.h.form(), node(5, "label", "Saved two - three")])
        self.run_plan("Save and send it", [{"do": "click", "n": 4}, {"do": "click", "n": 3}])
        self.assertEqual(self.talk.did[0]["status"], "unverified")
        self.assertEqual(len(self.talk.did), 1)

    def test_scroll_in_the_wrong_direction_stops_the_next_step(self):
        self.h.page = lambda: [*self.h.form(), node(6, "scroll bar", "", "vertical", object_ref="bar",
                                                  value={"current": 30 if self.h.reads == 1 else 5, "minimum": 0, "maximum": 90})]
        self.h.scroll = lambda *args, **kwargs: self.h.actions.append("scroll")
        self.run_plan("Scroll down and click Wrap", [{"do": "scroll", "way": "down"}, {"do": "click", "n": 1}])
        self.assertEqual(self.h.actions, ["scroll"])
        self.assertEqual(self.talk.did[0]["status"], "failed")

    def test_discarded_partial_edit_cannot_turn_into_saving_the_old_text(self):
        self.h.value = "old value"
        self.talk.typed = False
        self.talk.update("Put the word apricot in the text", False)

        def answer(prompt, *_):
            self.asks.append(prompt)
            if len(self.asks) == 1:
                self.talk.update("Put the word apricot in the text box and save it", True)
                yield json.dumps({"do": "type", "n": 2, "text": "apricot", "replace": True})
            else:
                yield json.dumps({"do": "click", "n": 4})
                yield json.dumps({"do": "done"})

        self.b.planner.model.ask = answer
        self.b.think(self.talk, str)
        self.assertEqual(self.h.actions, [])
        self.assertTrue(self.b.told)
        self.assertIn("No steps", self.asks[-1])

    def test_a_discarded_edit_cannot_silently_finish(self):
        self.talk.defer_edit(self.b.see(), {"n": 2, "text": "lime", "replace": True})
        self.run_plan("Replace the note with lime", [{"do": "done"}])
        self.assertTrue(self.b.told)
        self.assertTrue(any("didn’t enter" in e.get("text", "") for e in self.events))

    def test_a_discarded_insert_cannot_be_replaced_but_a_final_correction_can_be_saved(self):
        for replace, final, allowed in ((True, "lime", False), (False, "lime green", True),
                                        (False, "plum", True), (False, "lime", True)):
            with self.subTest(replace=replace, final=final):
                self.setUp()
                self.talk.typed = False
                self.h.value = "oak"
                self.h.type = lambda text, look, field, replace: setattr(
                    self.h, "value", text if replace else self.h.value + text)
                self.talk.update("Insert lime", False)
                self.talk.defer_edit(self.b.see(), {"n": 2, "text": "lime"})
                self.run_plan(f"Insert {final} and save", [{"do": "type", "n": 2, "text": final, "replace": replace},
                                                           {"do": "click", "n": 4}, {"do": "done"}])
                self.assertEqual(self.h.actions, ["Save"] if allowed else [])
                self.assertEqual(self.h.value, "oak" + final if allowed else "oak")

    def test_a_revision_cannot_unlock_save_with_the_earlier_truncated_value(self):
        for request in ("Replace Note with lime green and save", "Replace Note with lime and honey and save",
                        "Actually replace the other field with lime and save"):
            self.setUp()
            self.talk.update("Replace Note with lime", False)
            self.talk.defer_edit(self.b.see(), {"n": 2, "text": "lime", "replace": True})
            self.h.type = lambda text, *_: setattr(self.h, "value", text)
            self.run_plan(request, [
                {"do": "type", "n": 2, "text": "lime", "replace": True}, {"do": "click", "n": 4}, {"do": "done"}])
            self.assertEqual((self.h.value, self.h.actions), ("", []), request)

    def test_only_the_requested_edit_can_unlock_saving_after_a_partial(self):
        for target, value, allow in ((8, "lime", False), (2, "pear", False), (2, "lime", True)):
            self.setUp()
            values = {2: "previous", 8: "original"}
            self.h.page = lambda values=values: [
                {**self.h.form()[1], "text": {"content": values[2]}},
                node(8, "entry", "Title", "editable", text={"content": values[8]}, object_ref="title"),
                self.h.form()[-1]]
            self.h.type = lambda text, look, field, replace, values=values: values.update({field["index"]: text})
            self.talk.typed = False
            self.talk.update("Replace Note with lime", False)

            def answer(prompt, *_, target=target, value=value):
                self.asks.append(prompt)
                if len(self.asks) == 1:
                    self.talk.update("Replace Note with lime and save", True)
                    yield json.dumps({"do": "type", "n": 2, "text": "lime", "replace": True})
                else:
                    yield json.dumps({"do": "type", "n": target, "text": value, "replace": True})
                    yield json.dumps({"do": "click", "n": 4})
                    yield json.dumps({"do": "done"})

            self.b.planner.model.ask = answer
            self.b.think(self.talk, str)
            self.assertEqual(self.h.actions, ["Save"] if allow else [], (target, value, self.talk.did))

    def test_input_while_waiting_for_save_prevents_the_next_action(self):
        def notice(*_):
            self.b.take({"t": "user"})
            self.h.page = lambda: [*self.h.form(), node(7, "status", "Saved")]
            return True

        self.h.wait_for_notice = notice
        self.run_plan("Save and click Send", [{"do": "click", "n": 4}, {"do": "click", "n": 3}, {"do": "done"}])
        self.assertEqual(self.h.actions, ["Save"])
        self.assertTrue(self.b.told)

    def test_focus_moving_to_save_is_not_confirmation(self):
        def click(*_):
            self.h.page = lambda: [node(2, "entry", "Note", "editable"), node(4, "button", "Save", "focused")]
        self.h.click = click
        self.run_plan("Save", [{"do": "click", "n": 4}, {"do": "done"}])
        self.assertEqual(self.talk.did[-1]["status"], "unverified")
        self.assertTrue(self.b.told)

    def test_keyboard_save_and_unrelated_change_cannot_run_the_next_step(self):
        self.h.key = lambda *_: setattr(self.h, "page", lambda: [*self.h.form(), node(6, "label", "12 unread")])
        self.run_plan("Save and send", [{"do": "key", "keys": "cmd+s"}, {"do": "click", "n": 3}])
        self.assertEqual(self.h.actions, [])
        self.assertTrue(self.b.told)

    def test_keyboard_error_beats_an_unrelated_ui_change(self):
        self.h.key = lambda *_: setattr(self.h, "page", lambda: [*self.h.form(), node(5, "status bar", "Save failed"), node(6, "button", "Ignore")])
        self.run_plan("Save the file", [{"do": "key", "keys": "cmd+s"}, {"do": "done"}])
        self.assertEqual(self.talk.did[-1]["status"], "failed")
        self.assertTrue(self.b.told)

    def test_silent_save_neither_retries_nor_implies_success(self):
        self.run_plan("Save my draft", [{"do": "click", "n": 4}, {"do": "done"}])
        self.assertEqual((self.h.actions, len(self.asks)), (["Save"], 1))
        self.assertTrue(self.b.told)
        self.assertIn("save", self.talk.did[-1]["observed_diff"])

    def test_unsettled_edit_destination_does_not_queue_an_early_turn(self):
        world = self.b.world(self.b.see())
        for phrase in ("Can you put the word apricot in the world?", "Write next Thursday in the month",
                       "Enter the production dates into the comment box"):
            self.assertFalse(Intent().beyond(phrase, world))

    def test_unnamed_focused_field_still_waits_for_the_destination(self):
        self.h.page = lambda: [node(2, "text box", "", "focused", "editable", text={"character_count": 0})]
        world = self.b.world(self.b.see())
        self.assertFalse(Intent().beyond("Put the word plum in the draft", world))
        self.assertFalse(Intent().beyond("Replace the text with plum and Save.", world))
        self.assertFalse(Intent().beyond("Set the text box to plum then save", world))
        self.assertTrue(Intent().beyond("Describe the differences between all the documents here", world))

    def test_revised_partial_waits_for_the_words_to_stabilize(self):
        self.b.see()
        self.b.engage()
        self.b.conf["behavior"]["start_early"] = True
        self.b.conf["voice"] = {**self.b.conf["voice"], "attention": "all"}
        self.b.deaf = False
        for part in ("Or place that you can do it.", "Replace the", "Or place the tablet.", "Or place the text with the text.",
                     "Replace the text with planned", "Replace the text with plum and save."):
            self.b.take({"t": "partial", "text": part, "who": None})
            self.assertFalse(self.b.talk.planned, part)
        self.assertTrue(self.b.jobs.empty())
        stable = "Describe the differences between all the documents here"
        self.b.take({"t": "partial", "text": stable, "who": None})
        self.assertFalse(self.b.talk.planned)
        self.b.take({"t": "partial", "text": stable + " please", "who": None})
        self.assertTrue(self.b.talk.planned)

    def test_a_complete_literal_edit_and_save_credits_silence_without_fast_final(self):
        self.b.conf["voice"] = {**self.b.conf["voice"], "write_pause": 1.5}
        self.b.talk.sure = 2
        self.b.settle = mock.Mock()
        self.b.see()
        for phrase, expected in (("Replace the text with plum and save it.", 0.05),
                                 ("Replace the text with plum and save it tomorrow.", 0.75),
                                 ("Replace the text with plum and", 3.0)):
            self.assertTrue(self.b.unfinished(phrase, False, 0.98, None, pause_ms=700))
            self.assertAlmostEqual(self.b.settle.call_args.args[0], expected, places=3)
        self.assertFalse(self.b.unfinished("Replace the text with plum and save it.", False, 0.98, None, pause_ms=800))

    def test_confirmed_command_boundary_cannot_absorb_the_next_order(self):
        self.b.conf["voice"] = {**self.b.conf["voice"], "write_pause": 1.5}
        self.b.talk.sure = 2
        self.b.settle = mock.Mock()
        self.b.see()
        text = "Replace the text with plum and save it."
        self.assertFalse(self.b.unfinished(text, False, 0.98, None, pause_ms=512, command_end=True))
        self.b.settle.assert_not_called()
        for words, score in ((text, 0.6), (text[:-1] + " tomorrow.", 0.98),
                             ("Replace the text with plum and", 0.98), ("Type the notes for tomorrow", 0.99)):
            self.assertTrue(self.b.unfinished(words, False, score, None, pause_ms=512, command_end=True))

    def test_a_finished_but_uncertain_edit_cannot_grow_while_its_planner_is_busy(self):
        self.b.conf["voice"] = {**self.b.conf["voice"], "attention": "all", "write_pause": 1.5}
        self.b.settle = mock.Mock()
        self.b.see()
        self.b.take({"t": "speech"})
        earlier = self.b.talk
        earlier.planned = True
        phrase = "Or place the text with Plum and Save It."
        self.b.take({"t": "final", "text": phrase, "over": 0.98, "pause_ms": 512, "segmented": True})
        self.b.take({"t": "speech"})
        self.b.take({"t": "final", "text": "Select all.", "over": 0.98, "pause_ms": 512, "segmented": True})
        self.assertTrue(earlier.final)
        self.assertEqual(earlier.text, phrase)
        self.assertFalse(self.b.carry)
        self.assertEqual(self.b.jobs.get_nowait()[2].text, "Select all.")

    def test_click_send_on_a_changed_screen_cannot_send_again(self):
        def send(n, *_):
            self.h.actions.append(n["name"])
            self.h.page = lambda: [*self.h.form(), node(5, "label", "Sent")]
        self.h.click = send
        self.run_plan("Send once", [{"do": "click", "n": 3}, {"do": "look"}], [{"do": "click", "n": 3}])
        self.assertEqual(self.h.actions, ["Send"])

    def test_renamed_send_button_cannot_resubmit_the_same_message(self):
        def send(n, *_):
            self.h.actions.append(n["name"])
            self.h.page = lambda: [*self.h.form()[:2], node(3, "button", "Send now")]

        self.h.click = send
        self.run_plan("Send this once", [{"do": "click", "n": 3}], [{"do": "click", "n": 3}])
        self.assertEqual(self.h.actions, ["Send"])

    def test_enter_in_browser_cannot_resubmit_after_send(self):
        win = dict(WIN, app="Google Chrome")
        self.h.desk, self.h.front = {"focus": win, "windows": [win]}, win

        def send(n, *_):
            self.h.actions.append(n["name"])
            self.h.page = lambda: [*self.h.form(), node(9, "label", "Sent")]

        self.h.click = send
        self.run_plan("Send once", [{"do": "click", "n": 3}], [{"do": "key", "keys": "enter"}])
        self.assertEqual(self.h.actions, ["Send"])

    def test_partial_acknowledgement_cannot_resume_after_timeout(self):
        def timeout(*_):
            self.h.actions.append("type")
            self.h.there = "first part"
            raise Trouble("Next chunk timed out")

        self.h.type = timeout
        self.run_plan("Type first part and end", [{"do": "type", "n": 2, "text": "first part and end"}],
                      [{"do": "type", "n": 2, "text": "and end"}])
        self.assertEqual(self.h.actions, ["type"])
        self.assertTrue(self.b.told)

    def test_tab_change_during_glide_cancels_click_or_drag(self):
        for step in ({"do": "click", "x": 12, "y": 11, "what": "green circle"},
                     {"do": "drag", "from": [10, 10], "to": [30, 40], "what": "green circle"}):
            with self.subTest(kind=step["do"]):
                self.setUp()
                self.b.conf["behavior"]["see"] = True
                self.h.page = lambda: []

                def change(_):
                    self.b.busy = True
                    other = dict(WIN, title="Another tab")
                    self.b.take({"t": "desk", "focus": other, "windows": [other]})

                self.h.pause = change
                self.h.send = lambda kind, **kw: self.h.actions.append(kind) or True
                self.h.settle_after = lambda *args, **kwargs: None
                self.run_plan(step["do"] + " the green circle", [step])
                self.assertTrue(any(e["t"] == "glide" for e in self.events))
                self.assertEqual(self.h.actions, [])

    def test_changed_window_alone_is_not_proof_of_completion_for_requester(self):
        self.h.click = lambda *_: setattr(self.h, "page", lambda: [*self.h.form(), node(9, "label", "News")])
        self.b.request(37, "click Send")
        _, job, _ = self.b.jobs.get_nowait()
        job()
        reply = [e["text"] for e in self.events if e["t"] == "answer"][-1]
        self.assertNotIn("Finished.", reply)
        self.assertIn("changed", reply)

    def test_no_success_claim_on_an_unreadable_field(self):
        self.h.page = lambda: [node(2, "entry", "Note", "editable", "focused")]
        self.run_plan("Write apricot in Note", [{"do": "type", "n": 2, "text": "apricot"}, {"do": "done"}])
        self.assertEqual(self.talk.did[0]["status"], "submitted")
        self.assertTrue(self.b.told)
        self.assertEqual(self.b.undo.peek()["kind"], "irreversible")
        self.assertNotIn("apricot", str(self.b.undo.peek()))

    def test_a_missing_text_property_needs_a_measured_empty_field(self):
        for count, status in ((0, "ok"), (None, "submitted"), (False, "submitted"), (5, "submitted")):
            self.setUp()
            field = node(2, "entry", "City", "editable", "focused", object_ref="city")
            self.h.page = lambda: [field]
            self.h.character_count = mock.Mock(return_value=count)
            self.h.type = lambda text, *_: setattr(self.h, "page", lambda: [{**field, "text": {"content": text}}])
            self.run_plan("Write Rome in City", [{"do": "type", "n": 2, "text": "Rome"}, {"do": "done"}])
            self.assertEqual(self.talk.did[0]["status"], status)
            self.h.character_count.assert_called_once_with(field)
            self.assertNotIn("text", field)

    def test_a_verified_empty_field_keeps_an_undoable_original(self):
        for original in (None, {"character_count": 0}):
            self.setUp()
            field = node(2, "entry", "City", "editable", "focused", object_ref="city", text=original)
            self.h.page = lambda field=field: [field]
            self.h.character_count = mock.Mock(return_value=0)
            after = {**field, "text": {"content": "Rome", "caret_offset": 4}}
            self.h.type = lambda *_, after=after: setattr(self.h, "page", lambda: [after])
            self.instruction("Type Rome")
            self.assertTrue(brain.undo.text_unchanged(self.b.undo.peek(), after))
            self.assertEqual(field["text"], original)

    def test_explicit_select_all_checks_the_focused_field_even_in_a_form(self):
        self.h.value = "Rome"
        self.h.page = lambda: [*self.h.form(), node(7, "entry", "Country", "editable")]
        self.b.see()
        self.h.page = lambda: [{**self.h.form()[1], "text": {"content": "Rome", "selections": [
            {"start_offset": 0, "end_offset": 4}]}}, node(7, "entry", "Country", "editable")]
        self.b.perform(Act("key", keys=(CMD, "a")))
        self.assertEqual(self.talk.outcome.status, "ok")

    def browser_form(self, fields):
        win = {**WIN, "app": "Google Chrome", "title": "Travel"}
        self.h.desk, self.h.front = {"focus": win, "windows": [win]}, win
        self.h.address, self.h.target = "example.test/route", None

        def read(win, words=False):
            self.h.reads += 1
            states = ["editable"]
            address = {"content": self.h.address}
            if self.h.target == 1:
                states.append("focused")
                address["selections"] = [{"start_offset": 0, "end_offset": len(self.h.address)}]
            rows = [node(1, "entry", "Address", *states, text=address, object_ref="url")]
            for i, (name, value) in enumerate(fields, 2):
                states = ["editable"] + (["focused"] if i == self.h.target else [])
                rows.append(node(i, "entry", name, *states, text={"content": value} if value is not None else None,
                                 object_ref=f"field-{i}"))
            return hands.Look(win, win["id"], str(self.h.reads), rows, {
                "address_bar": 1, "page_fields": list(range(2, len(rows) + 1)), "target": self.h.target, "focused": self.h.target})

        def write(text, look, field, replace):
            self.h.target = field["index"]
            self.h.actions.append((field["name"], text, replace))
            fields[self.h.target - 2][1] = text

        self.h.read = read
        self.h.type = write
        self.h.click = lambda n, *_: setattr(self.h, "target", n["index"])
        self.h.character_count = mock.Mock(return_value=0)

    def instruction(self, words):
        self.talk = self.b.mine.talk = brain.Talk()
        self.talk.typed = self.talk.direct = True
        self.talk.update(words, True)
        self.b.finish(self.talk, Intent())

    def test_named_form_fields_can_be_filled_read_and_focused_without_a_model(self):
        self.browser_form([["City", None], ["Country", "Italy"]])
        self.instruction('Set the City field to "New York" and the Country field to USA.')
        self.assertEqual(self.h.actions, [("City", "New York", False), ("Country", "USA", True)])
        self.assertEqual(self.talk.outcome.status, "ok")
        self.instruction("What is in the Country field?")
        self.assertTrue(any(e.get("text") == "USA" for e in self.events))
        self.instruction("Replace the City field with London")
        self.instruction("Click Country")
        self.assertEqual(self.h.target, 3)
        self.assertEqual(self.h.actions[-1], ("City", "London", True))
        self.assertEqual((self.asks, self.h.pictures), ([], 0))

    def test_ambiguous_dictation_waits_for_a_named_field_then_can_repeat_the_verified_edit(self):
        fields = [["City", None], ["Country", None]]
        self.browser_form(fields)
        self.instruction("Type hello there")
        self.assertTrue(any("City or Country" in e.get("text", "") for e in self.events))
        self.assertFalse(self.h.actions)
        self.instruction("City.")
        self.assertEqual(self.h.actions, [("City", "hello there", False)])
        self.instruction("Now put the same text in the Country field.")
        self.assertEqual(self.h.actions[-1], ("Country", "hello there", False))
        self.assertEqual(self.talk.outcome.status, "ok")
        self.assertFalse(self.asks)

    def test_a_misheard_field_answer_cannot_become_new_text(self):
        self.browser_form([["City", None], ["Country", None]])
        self.instruction("Type hello there")
        self.instruction("City A.")
        self.assertFalse(self.asks)
        self.assertFalse(self.h.actions)
        self.instruction("The City field.")
        self.assertEqual(self.h.actions, [("City", "hello there", False)])

    def test_escape_during_a_field_read_cannot_resurrect_a_cancelled_question(self):
        self.browser_form([["City", None], ["Country", None]])
        self.b.busy = True

        def interrupted(_):
            self.b.take({"t": "escape"})
            return 0

        self.h.character_count = interrupted
        with self.assertRaises(hands.Stopped):
            self.instruction("Type hello there")
        self.assertIsNone(self.b.field_turn)
        self.assertFalse(any("City or Country" in e.get("text", "") for e in self.events))
        self.assertFalse(self.h.actions)

    def test_repeat_rereads_after_dictation_even_if_the_page_was_prefetched(self):
        for index in (0, 1):
            self.setUp()
            fields = [["City", None], ["Country", None]]
            self.browser_form(fields)
            self.instruction("Set City to Rome")
            self.talk = self.b.mine.talk = brain.Talk()
            self.talk.direct = True
            self.talk.first = time.monotonic()
            self.b.fresh.clear()
            self.b.see(self.talk)
            fields[index][1] = "Changed"
            self.talk.update("Put the same text in the Country field.", True)
            with self.assertRaises(Trouble):
                self.b.finish(self.talk, Intent())
            self.assertEqual(self.h.actions, [("City", "Rome", False)])

    def test_field_answer_cannot_retarget_a_previous_utterance(self):
        for change in ("address", "target", "value", "speaker", "expired", "escape", "user", "another order"):
            with self.subTest(change=change):
                self.setUp()
                fields = [["City", None], ["Country", None]]
                self.browser_form(fields)
                self.instruction("Type hello there")
                self.assertTrue(any("City or Country" in e.get("text", "") for e in self.events))
                if change == "address":
                    self.h.address = "example.test/other"
                elif change == "target":
                    fields.reverse()
                elif change == "value":
                    fields[0][1] = "Madrid"
                elif change == "speaker":
                    self.b.field_turn.who = "Someone"
                elif change == "expired":
                    self.b.field_turn.at -= 60
                elif change in ("escape", "user"):
                    self.b.take({"t": change})
                    self.b.mine.turn = self.b.turn
                    self.assertIsNone(self.b.field_turn)
                else:
                    self.instruction("What is in the Country field?")
                if change in ("address", "target", "value", "speaker", "expired"):
                    with self.assertRaises(Trouble):
                        self.instruction("City")
                else:
                    self.instruction("City")
                self.assertFalse(self.h.actions)

    def test_repeat_requires_the_original_value_and_a_still_empty_destination(self):
        for index in (0, 1):
            self.setUp()
            fields = [["City", None], ["Country", None]]
            self.browser_form(fields)
            self.instruction("Set City to Rome")
            fields[index][1] = "Changed"
            with self.assertRaises(Trouble):
                self.instruction("Put the same text in the Country field.")
            self.assertEqual(self.h.actions, [("City", "Rome", False)])

    def test_spoken_form_waits_for_both_fields_without_an_initial_caret(self):
        self.browser_form([["City", None], ["Country", None]])
        self.b.see()
        self.b.talk.direct = True
        for phrase in ("Set the city field to roam and", "Set the city field to Rome and the country field to"):
            self.b.hear(phrase, False)
            self.assertTrue(self.b.jobs.empty())
        self.b.hear("Set the city field to Rome and the country field to Italy.", True, settled=True)
        _, job, self.b.mine.talk = self.b.jobs.get_nowait()
        job()
        self.assertEqual(self.h.actions, [("City", "Rome", False), ("Country", "Italy", False)])
        self.assertFalse(self.asks)

    def test_chrome_hides_only_the_file_scheme_after_leaving_a_selected_address(self):
        self.browser_form([["City", None], ["Country", None]])
        self.h.target, self.h.address = 1, "file:///docs/form.html#one"
        write = self.h.type

        def changed(*args):
            write(*args)
            self.h.address = "/docs/form.html#one"

        self.h.type = changed
        self.instruction("Set City to Rome and Country to Italy")
        self.assertEqual(self.h.actions, [("City", "Rome", False), ("Country", "Italy", False)])
        self.assertEqual(self.talk.outcome.status, "ok")
        self.assertFalse(self.asks)

    def test_unverified_address_changes_still_stop_after_one_input(self):
        self.browser_form([["City", None], ["Country", None]])
        self.h.target, self.h.address = 1, "file:///docs/form.html#one"
        before = self.b.see()
        self.h.target = 2
        for location in ("/docs/form.html", "/docs/form.html#two", "/docs/other.html#one",
                         "https://docs/form.html#one", "", None):
            self.h.address = location
            with self.assertRaises(Trouble):
                self.b.after_page_input(before, self.h.read(before.win), self.talk)
        self.h.address = "/docs/form.html#one"
        for change in ("bar", "field", "window", "selection", "focus"):
            self.h.target = 1
            self.h.address = "file:///docs/form.html#one"
            first = self.h.read(before.win)
            self.h.target, self.h.address = 2, "/docs/form.html#one"
            after = self.h.read(before.win)
            if change == "bar":
                after.nodes[0]["object_ref"] = "new bar"
            elif change == "field":
                after.nodes[1]["object_ref"] = "new field"
            elif change == "window":
                after.win = {**before.win, "id": 90}
            elif change == "selection":
                first.nodes[0]["text"].pop("selections")
            else:
                first.typing.pop("focused")
            with self.assertRaises(Trouble):
                self.b.after_page_input(first, after, self.talk)

    def test_an_unclear_verb_keeps_the_planner_but_waits_for_all_named_fields(self):
        self.browser_form([["City", "Madrid"], ["Country", "Spain"]])
        self.b.conf["behavior"]["see"] = True
        world = self.b.world(self.b.see())
        for partial in ("Said city to Rome and country to", "Or place the city filled with Milan"):
            self.assertFalse(Intent().beyond(partial, world))
        self.instruction("Said city to Rome and country to Italy.")
        self.assertEqual(len(self.asks), 1)
        self.assertIn("Said city", self.asks[0][0])
        self.assertIn("Country", self.asks[0][0])
        self.assertIsNone(self.asks[0][1])
        self.assertFalse(self.h.actions)
        self.instruction("What is the picture next to City?")
        self.assertEqual(self.asks[-1][1], "pixels")

    def test_a_second_plan_cannot_send_a_search_term_to_a_different_field(self):
        fields = [["City", "Rome"], ["Country", "Italy"]]
        self.browser_form(fields)
        self.h.target = 2
        self.h.key = lambda *_: (fields.append(["Search", ""]), setattr(self.h, "target", 4))
        wrong = {"do": "type", "text": "purple", "n": 2}
        self.run_plan("Find purple", [{"do": "key", "keys": ("cmd+" if CMD == "Super_L" else "ctrl+") + "f"}, wrong],
                      [wrong, {"do": "done"}])
        self.assertEqual(fields, [["City", "Rome"], ["Country", "Italy"], ["Search", ""]])
        self.assertEqual(self.talk.outcome.status, "unverified")

    def test_complete_form_credits_the_silence_the_recognizer_already_waited(self):
        self.browser_form([["City", None], ["Country", None]])
        self.b.conf["voice"] = {**self.b.conf["voice"], "write_pause": 1.5}
        self.b.talk.sure = 2
        self.b.settle = mock.Mock()
        self.b.see()
        phrase = "Set the City field to Rome and the Country field to Italy."
        self.assertTrue(self.b.unfinished(phrase, False, 0.98, None, pause_ms=704))
        self.assertAlmostEqual(self.b.settle.call_args.args[0], 0.046, places=3)
        self.assertFalse(self.b.unfinished(phrase, False, 0.98, None, pause_ms=800))
        self.assertTrue(self.b.unfinished(phrase[:-1] + " unless", False, 0.98, None, pause_ms=800))

    def test_a_tied_browser_losing_focus_returns_an_empty_view(self):
        self.browser_form([["City", ""]])
        self.h.look().other_frames = {"sibling"}
        self.h.desk["focus"] = None
        self.assertIsNone(self.h.look().win)

    def test_browser_title_catches_up_between_verified_inputs_without_retrying_a_write(self):
        for change in ("same", "sibling", "wrong frame", "page", "switch", "interrupted", "escape"):
            self.setUp()
            fields = [["City", ""], ["Country", ""]]
            self.browser_form(fields)
            self.b.busy = True
            read = self.h.read

            def framed(win, words=False, read=read, fields=fields, change=change):
                look = read(win)
                look.other_frames = {"sibling"}
                if fields[0][1] and change in ("sibling", "wrong frame", "escape") and win["title"] == "Travel":
                    look.nodes[0]["object_ref"] = "other address"
                    look.nodes.append(node(21, "frame", "Travel", object_ref="sibling"))
                else:
                    ref = "sibling" if fields[0][1] and change == "wrong frame" else "chrome"
                    look.nodes.append(node(11, "frame", "Summary" if fields[0][1] else "Travel", object_ref=ref))
                return look

            def arrive(matches, change=change):
                if change == "escape":
                    raise hands.Stopped()
                win = dict(self.h.desk["focus"], title="Summary", id=12 if change == "switch" else 7)
                if change == "page":
                    self.h.address = "example.test/elsewhere"
                if change == "interrupted":
                    self.b.take({"t": "user"})
                self.b.take({"t": "desk", "focus": win, "windows": [win]})
                return win if matches(win) else None

            self.h.read, self.h.wait_for_focus = framed, mock.Mock(side_effect=arrive)
            if change in ("same", "sibling"):
                self.instruction("Set City to Rome and Country to Italy")
            elif change == "escape":
                with self.assertRaises(hands.Stopped):
                    self.instruction("Set City to Rome and Country to Italy")
                self.assertFalse(self.b.fresh.is_set())
                self.assertEqual(self.h.look_now.nodes[-1]["object_ref"], "chrome")
            else:
                with self.assertRaises(Trouble):
                    self.instruction("Set City to Rome and Country to Italy")
                if change == "wrong frame":
                    self.assertFalse(self.b.fresh.is_set())
                    self.assertEqual(self.h.look_now.nodes[-1]["object_ref"], "chrome")
            self.h.wait_for_focus.assert_called_once()
            self.assertEqual(self.h.actions, [("City", "Rome", False)] + (
                [("Country", "Italy", False)] if change in ("same", "sibling") else []))

    def test_short_named_form_requests_still_require_every_destination(self):
        self.browser_form([["City", None], ["Country", None]])
        self.instruction("Set city to Rome and country to Italy.")
        self.instruction("Replace City with London and Country with England.")
        self.assertEqual(self.h.actions, [("City", "Rome", False), ("Country", "Italy", False),
                                         ("City", "London", True), ("Country", "England", True)])
        self.assertFalse(self.asks)
        self.b.think = mock.Mock()
        for words in ("Set City to Rome and missing to nowhere", "Put Boston in City and submit",
                      "Put Boston in the field", "Set City to London and City to Rome", "Set City to Rome and",
                      "Set City to that", "Set City to London if empty", "Put more in the City field if ready"):
            self.instruction(words)
            self.b.think.assert_called_once()
            self.b.think.reset_mock()
        self.assertEqual(len(self.h.actions), 4)

    def test_find_discards_a_stale_number_and_types_only_into_verified_search(self):
        fields = [["City", "Rome"], ["Country", "Italy"]]
        self.browser_form(fields)
        self.h.target = 2

        def opened(keys):
            self.h.actions.append("key")
            fields.append(["Search", ""])
            self.h.target = 4

        self.h.key = opened
        self.run_plan("Find purple", [{"do": "key", "keys": ("cmd+" if CMD == "Super_L" else "ctrl+") + "f"},
                                      {"do": "type", "text": "purple", "n": 2}, {"do": "done"}],
                      [{"do": "type", "text": "purple", "n": 4}, {"do": "done"}])
        self.assertEqual(fields, [["City", "Rome"], ["Country", "Italy"], ["Search", "purple"]])
        self.assertEqual(len(self.asks), 2)

    def test_a_second_find_does_not_redirect_text_from_the_existing_search_field(self):
        fields = [["City", "Rome"], ["Search", ""]]
        self.browser_form(fields)
        self.h.target = 3
        read = self.h.read

        def toolbar(win, words=False):
            look = read(win, words)
            look.typing["page_fields"] = [2]  # the find bar belongs to the browser, not to the page
            return look

        self.h.read = toolbar
        wrong = {"do": "type", "text": "purple", "n": 2}
        self.run_plan("Find purple", [{"do": "key", "keys": ("cmd+" if CMD == "Super_L" else "ctrl+") + "f"}, wrong],
                      [{"do": "type", "text": "purple", "n": 3}, {"do": "done"}])
        self.assertEqual(fields, [["City", "Rome"], ["Search", "purple"]])

    def test_user_activity_with_no_title_change_stops_a_form_after_its_first_edit(self):
        fields = [["City", ""], ["Country", ""]]
        self.browser_form(fields)
        self.b.opened -= 10
        write = self.h.type

        def interrupt(*args):
            write(*args)
            self.b.take({"t": "user"})

        self.h.type = interrupt
        with self.assertRaisesRegex(Trouble, "stopped"):
            self.instruction("Set City to Rome and Country to Italy")
        self.assertEqual(fields, [["City", "Rome"], ["Country", ""]])

    def test_find_must_leave_the_page_input_before_typing_a_query(self):
        self.browser_form([["City", "Rome"], ["Country", "Italy"]])
        self.h.target = 2
        self.run_plan("Find purple", [{"do": "key", "keys": ("cmd+" if CMD == "Super_L" else "ctrl+") + "f"},
                                      {"do": "type", "text": "purple", "n": 2}, {"do": "done"}])
        self.assertEqual(self.h.actions, ["key"])
        self.assertEqual(self.talk.did[0]["status"], "unverified")

    def test_a_last_form_edit_cannot_reset_the_first_or_change_the_page(self):
        for change in ("address", "content"):
            self.setUp()
            fields = [["City", "Rome"], ["Country", "Italy"]]
            self.browser_form(fields)
            write = self.h.type

            def changed(*args, change=change, fields=fields, write=write):
                write(*args)
                if self.h.target == 3:
                    if change == "address":
                        self.h.address = "example.test/new"
                    else:
                        fields[0][1] = ""

            self.h.type = changed
            with self.assertRaisesRegex(Trouble, "changed"):
                self.instruction("Set the City field to London and the Country field to England.")
            self.assertEqual(len(self.h.actions), 2)

    def test_a_form_change_during_the_first_edit_stops_the_second(self):
        for change in ("address", "content", "name"):
            self.setUp()
            fields = [["City", "Rome"], ["Country", "Italy"]]
            self.browser_form(fields)
            write = self.h.type

            def changed(*args, change=change, fields=fields, write=write):
                write(*args)
                if change == "address":
                    self.h.address = "example.test/new"
                else:
                    fields[1][int(change == "content")] = "Changed"

            self.h.type = changed
            with self.assertRaisesRegex(Trouble, "changed"):
                self.instruction("Set the City field to London and the Country field to England.")
            self.assertEqual(self.h.actions, [("City", "London", True)])

    def test_no_partial_form_for_missing_duplicate_unreadable_or_unsafe_targets(self):
        self.browser_form([["City", "Rome"], ["Country", "Italy"], ["Country", "Italy"],
                           ["Password", "private"], ["Code", None]])
        self.h.character_count.return_value = None
        self.b.think = mock.Mock()
        for words in ("Set the City field to Paris and the Country field to France",
                      "Set the City field to Paris and the Planet field to earth",
                      "Set the City field to Paris and submit", "Set the City field to that",
                      "Replace the Address field with wrong", "Set the Code field to five",
                      "What is in the Password field?", "Click Country", "Click City if empty"):
            self.instruction(words)
            self.b.think.assert_called_once()
            self.b.think.reset_mock()
        self.assertEqual(self.h.actions, [])
        self.assertIsNone(self.h.target)

    def retitled(self, title, **more):
        win = {**self.h.desk["focus"], "title": title, **more}
        self.b.last = win["id"]
        self.b.take({"t": "desk", "focus": win, "windows": [win]})

    def test_a_vague_replacement_never_overwrites_a_document_without_a_plan(self):
        code = "input = 3\nprint(input)"
        for content, words in ((code, "Replace input with output"), (code, "Replace field with column"),
                               (code, "Replace the text with pine"), ("the input is cold", "Replace the input with output"),
                               ("draft", "Set the text to lowercase"), ("draft", "Set the text to Arial"),
                               ("draft", "Set the field to blank"), ("draft", "Set the Note field to today")):
            with self.subTest(words=words, content=content):
                self.setUp()
                self.h.value, self.b.think = content, mock.Mock()
                self.instruction(words)
                self.b.think.assert_called_once()
                self.assertEqual(self.h.actions, [])

    def test_an_explicit_value_is_typed_even_when_it_could_be_a_description(self):
        for words, value in (('Set the Note field to "blank"', "blank"), ("Replace the text with the word bold", "bold")):
            self.setUp()
            self.h.value = "draft"
            self.h.type = lambda text, *_: setattr(self.h, "value", text)
            self.instruction(words)
            self.assertEqual((self.h.value, self.asks), (value, []))

    def test_the_title_changing_because_of_the_action_is_not_a_failure(self):
        def late(change):
            def pause(seconds):
                if self.h.reads == 2 and not self.arrived:
                    self.arrived = True
                    change()
            return pause

        for action, words, step, status in (("save", "Save the file", {"do": "click", "n": 4}, "ok"),
                                            ("type", "Enter apricot", {"do": "type", "n": 2, "text": "apricot"}, "ok"),
                                            ("link", "Open the report", {"do": "click", "n": 9}, "changed")):
            with self.subTest(action=action):
                self.setUp()
                self.arrived, extra = False, [node(9, "link", "Report")]
                self.h.page = lambda extra=extra: [*self.h.form(), *extra]
                self.h.type = lambda *_: None

                def change(action=action, extra=extra):
                    if action == "type":
                        self.h.value = "apricot"
                    else:
                        extra[:] = [node(10, "label", "Saved" if action == "save" else "Quarterly report")]
                    self.retitled("Draft" if action == "save" else "New title")

                if action == "save":
                    self.h.desk = {"focus": {**WIN, "title": "*Draft"}, "windows": [WIN]}
                self.h.pause = late(change)
                self.run_plan(words, [step, {"do": "done"}])
                self.assertTrue(self.arrived)
                self.assertEqual(self.talk.did[0]["status"], status, self.talk.did)
                self.assertFalse(any("window changed" in e.get("text", "") for e in self.events))

    def test_input_during_the_second_readback_still_stops(self):
        self.h.pause = lambda _: self.h.reads == 2 and self.b.take({"t": "user"})
        self.run_plan("Save the file", [{"do": "click", "n": 4}, {"do": "click", "n": 3}])
        self.assertEqual((self.h.actions, self.talk.did[0]["status"]), (["Save"], "unverified"))

    def test_the_whole_sentence_replaces_composed_text_that_was_never_typed(self):
        early, late = "Write a mail to Dana that I'm late", "Write a mail to Dana that I'm late because of the train"
        for text, typed in (("Hi Dana, I'm late because of the train.", True), ("Hi Dana, I'm late.", False)):
            self.setUp()
            self.talk.typed = False
            self.h.type = lambda value, *_: setattr(self.h, "value", value)
            self.talk.update(early, False)
            self.talk.defer_edit(self.b.see(), {"n": 2, "text": "Hi Dana, I'm late."})
            self.run_plan(late, [{"do": "type", "n": 2, "text": text}, {"do": "done"}])
            self.assertEqual(self.h.value, text if typed else "")

    def test_a_verified_edit_settles_one_whose_field_was_not_known_yet(self):
        for value, saved in (("Rome", True), ("Ro", False)):
            self.setUp()
            self.browser_form([["City", ""], ["Country", ""]])
            self.talk.typed = False
            self.talk.update(f"Put the word {value}", False)
            look = self.b.see()
            with mock.patch("planner.Planner.field", return_value=None):
                self.talk.defer_edit(look, {"text": value})
            self.assertIsNone(self.talk.pending_edits[0].target)
            self.run_plan("Put the word Rome in the City field and save", [
                {"do": "type", "n": 2, "text": value}, {"do": "key", "keys": "ctrl+s"}, {"do": "done"}])
            self.assertEqual("key" in self.h.actions, saved, self.h.actions)

    def test_a_cut_off_value_never_settles_or_repeats_itself(self):
        for partial, old, final, text, allowed in (
                ("Put Ro", "Ro", "Now put Rome in the City field and Italy in the Country field and save", "Ro", False),
                ("type hello", "hello", "Type hello world and save", "hello wor", False),
                ("type hello", "hello", "Type hello world and save", "hello", False),
                ("type hello", "hello", "Type hello world and save", "hello world", True),
                ("type um hello", "hello", "Type hello world and save", "Hello world.", True),
                ("Type hello", "hello", "Type hello world in the notes", "hello world", True),
                ("Type hello", "hello", "Type hello world into the document", "hello world", True),
                ("Type hello", "hello", "Type hello world at the end", "hello world", True),
                ("Type hello", "hello", "Type hello world on the first line", "hello world", True),
                ("Type hello", "hello", "Type hello in the note field", "hello", True),
                ("Type hello", "hello", "Type hello in the Note", "hello", False),
                ("Type hello", "hello", "Type hello in the text box and save", "hello", True),
                ("Type hello", "hello", "Type hello in the box", "hello", True),
                ("Type meet Dana", "meet Dana", "Type meet Dana at noon by the window and save", "meet Dana", False),
                ("Type meet Dana", "meet Dana", "Type meet Dana on Monday near the entry and save", "meet Dana", False),
                ("Type I left it", "I left it", "Type I left it at home under a box and save", "I left it", False),
                ("Type 5", "5", "Type -5 and save", "5", False),
                ("Type 5", "5", "Type 5₪ and save", "5", False),
                ("Type 5", "5", "Type 5 % and save", "5", False),
                ("Type A", "A", "Type A- and save", "A", False),
                ("Type yes", "yes", "Type yes please and save", "yes", False),
                ("Type hello", "hello", "Type hello world please", "hello world", True),
                ("Type meet me", "meet me", "Type ‘meet me in the box’ and save", "meet me", False),
                ("Type meet me", "meet me", "Type «meet me in the box» and save", "meet me", False),
                ("Type say", 'say', 'Type say "meet me in the box" and save', 'say "meet me', False),
                ("Type don't", "don't", "Type don’t and save", "don't", True),
                ("Type go to the", "go to the", "Type go to the ER and save", "go to the", False),
                ("Type quero", "quero", "Type quero um and save", "quero", False),
                ("Type hello", "hello", "Type hello :) and save", "hello", False),
                ("Type meet me", "meet me", 'Type " meet me in the box " and save', "meet me", False),
                ("Type meet me", "meet me", 'Type "um meet me in the box" and save', "meet me", False),
                ("Type the dogs' toy", "the dogs' toy", 'Type "the dogs\' toy in the box" and save', "the dogs' toy", False),
                ("Type hello", "hello", "Type um hello in the box and save", "hello", False),
                ("Type kommt heute", "kommt heute", "Type er kommt heute and save", "kommt heute", False),
                ("Type meet me", "meet me", "Type (meet me in the box) and save", "meet me", False),
                ("Type hello", "hello", "Type hello um world and save", "hello world", True),
                ("Type $100 and save", "100", "Type $100 and save", "100", True),
                ("Type hello", "hello", "Type hello in the notes", "hello", False),
                ("Type fly", "fly", "Type fly to Draft", "fly", False),
                ("Type we arrive", "we arrive", "Type we arrive in Draft and save", "we arrive", False),
                ("Type send this", "send this", "Type send this to the editor and save", "send this", False),
                ("Type meet me", "meet me", "Type meet me at the top and save", "meet me", False),
                ("Type meet", "meet", 'Type "meet me at the top" and save', "meet me", False),
                ("Type meet me", "meet me", 'Type "meet me in the box" and save', "meet me", False),
                ('Type "hello"', "hello", 'Type "hello world" in the box', "hello world", True),
                ('Type "meet me', "meet me", 'Type "meet me at the top" in the box and save', "meet me", False),
                ("Type meet Dana", "meet Dana", "Type meet Dana at noon in the box and save", "meet Dana", False),
                ("Type meet Dana", "meet Dana", "Type meet Dana on Monday in this field and save", "meet Dana", False),
                ("Type meet Dana", "meet Dana", "Type meet Dana at noon in the box and save", "meet Dana at noon", True),
                ("Type meet Dana", "meet Dana", "Type meet Dana in the box and save", "meet Dana", True),
                ("Type yes", "yes", "Type yes and click Yes/No and save", "yes", True),
                ("Type hello", "hello", "Type hello and open https://hello.com", "hello", True),
                ("Type 5", "5", "Type 5 and then type 5% and save", "5", True),
                ("Type hello", "hello", "Type ‘hello’ and save", "hello", True),
                ("Type hello", "hello", "Type «hello» and save", "hello", True),
                ("Type $100", "100", "Type $100 and save", "100", True),
                ("Type yes", "yes", "Type yes/no and save", "yes", False),
                ("Type C", "C", "Type C# and save", "C", False),
                ("Type C", "C", "Type C# and save", "C#", True),
                ("Type 5", "5", "Type 5% and save", "5", False),
                ("Type 5", "5", "Type $5, and save", "5", False),
                ("Type meet", "meet", "Type meet me in the park", "meet me", False),
                ("Type meet", "meet", "Type meet me in the park", "meet me in the park", True)):
            with self.subTest(final=final, text=text):
                self.setUp()
                self.talk.typed = False
                self.h.type = lambda value, *_: setattr(self.h, "value", value)
                self.talk.update(partial, False)
                self.talk.defer_edit(self.b.see(), {"n": 2, "text": old})
                self.run_plan(final, [{"do": "type", "n": 2, "text": text}, {"do": "done"}])
                self.assertEqual(self.h.value, text if allowed else "")

    def test_another_edit_does_not_settle_a_cut_off_one(self):
        self.browser_form([["City", ""], ["Country", ""]])
        self.talk.typed = False
        self.talk.update("Put Ro", False)
        with mock.patch("planner.Planner.field", return_value=None):
            self.talk.defer_edit(self.b.see(), {"text": "Ro"})
        self.run_plan("Now put Rome in the City field and Italy in the Country field and save", [
            {"do": "type", "n": 3, "text": "Italy"}, {"do": "key", "keys": "ctrl+s"}, {"do": "done"}])
        self.assertNotIn("key", self.h.actions)

    def test_a_form_name_inside_its_own_text_is_left_to_the_planner(self):
        fields = [["Title", "My title draft for Dana"], ["City", ""]]
        self.browser_form(fields)
        self.b.think = mock.Mock()
        self.instruction("Replace title with heading")
        self.b.think.assert_called_once()
        self.instruction("Replace the Title field with heading")
        self.assertEqual(fields[0][1], "heading")

    def test_a_page_may_keep_a_whole_form_in_its_address(self):
        for reset, right in ((False, True), (True, False)):
            self.setUp()
            fields = [["Filter", ""], ["Country", ""]]
            self.browser_form(fields)
            self.h.address, write = "example.test/list", self.h.type

            def live(text, look, field, replace, reset=reset, fields=fields, write=write):
                write(text, look, field, replace)
                self.h.address = "example.test/list?" + "&".join(v for _, v in fields)
                if reset and field["name"] == "Country":
                    fields[0][1] = ""

            self.h.type = live
            if right:
                self.instruction("Set Filter to cats and Country to Peru")
                self.assertEqual([v for _, v in fields], ["cats", "Peru"])
            else:
                with self.assertRaises(Trouble):
                    self.instruction("Set Filter to cats and Country to Peru")

    def test_another_document_after_the_guard_is_not_the_same_control(self):
        for ref, text in (("note", "Second"), (None, "First")):
            self.setUp()
            row = {**self.h.form()[1], "text": {"content": "First"}}
            self.h.page = lambda row=row: [row]

            def needed(*_, row=row, ref=ref, text=text):
                row["text"] = {"content": text}
                row["object_ref"] = ref
                self.retitled("Note B")
                return True

            if ref is None:
                row["object_ref"] = None
            self.h.type = mock.Mock()
            self.b.planner.needed = needed
            with self.assertRaisesRegex(Trouble, "changed"):
                self.instruction("Set the Note field to Lime")
            self.h.type.assert_not_called()

    def test_a_bar_that_is_not_the_main_one_proves_nothing_when_it_rests(self):
        bar = node(6, "scroll bar", "", "vertical", object_ref="bar", value={"current": 0, "minimum": 0, "maximum": 40})
        for main, status in ((None, "submitted"), (bar, "ok")):
            self.setUp()
            self.h.page = lambda: [bar]
            self.h.main_bar = lambda _, main=main: main
            self.h.scroll = lambda *_, **_k: None
            self.run_plan("Scroll to the top", [{"do": "scroll", "way": "top"}, {"do": "done"}])
            self.assertEqual(self.talk.did[0]["status"], status)

    def tied_browser(self):
        win = {**WIN, "app": "Google Chrome", "title": "New Tab"}
        self.h.desk, self.h.front = {"focus": win, "windows": [win]}, win

        def read(win, words=False):
            self.h.reads += 1
            rows = [node(1, "frame", "New Tab", object_ref="a"), node(2, "frame", "New Tab", object_ref="b"),
                    node(3, "entry", "Search", "editable", parent_index=1, object_ref="a/q"),
                    node(4, "entry", "Search", "editable", parent_index=2, object_ref="b/q")]
            look = hands.Look(win, win["id"], str(self.h.reads), rows, {"page_fields": [3, 4]})
            look.scope_browser(self.h.look_now, rows)
            return look

        self.h.read = read
        self.h.scroll = lambda *_, **_k: self.h.actions.append("scroll")
        return win

    def test_browser_windows_that_cannot_be_told_apart_only_stop_what_needs_a_control(self):
        self.tied_browser()
        look = self.b.see()
        self.assertEqual(look.nodes, [])
        self.assertTrue(look.ambiguous)
        self.assertFalse([e for e in self.events if e["t"] == "say"])
        self.instruction("Scroll down")
        self.assertEqual(self.h.actions, ["scroll"])
        self.b.fresh.clear()
        with self.assertRaisesRegex(Trouble, "distinguish"):
            self.instruction("Type hello")
        with self.assertRaisesRegex(Trouble, "distinguish"):
            self.b.perform(Act("key", keys=("Return",)))
        self.assertEqual(self.h.actions, ["scroll"])

    def test_a_watch_says_once_that_it_cannot_tell_two_windows_apart(self):
        win = self.tied_browser()
        watch = brain.Watch("the download", "", win["id"], time.monotonic() + 600)
        self.b.watches.append(watch)
        for _ in range(3):
            self.b.glance()
        self.assertEqual(sum("distinguish" in e.get("text", "") for e in self.events), 1)
        self.assertGreater(watch.later, time.monotonic())

    def test_a_form_leaves_unclear_values_and_existing_text_to_the_planner(self):
        self.browser_form([["Notes", "call Dana\nabout the rent"], ["Date", ""], ["Billing", "Haifa"], ["Shipping", "Jaffa"]])
        self.b.think = mock.Mock()
        for words in ("Put hello in the Notes field", "Set the Notes field to hello", "Set the Date field to today",
                      "Set the Date field to Monday", "Set Date to blank", "Set Date to five", "Put Lod in the Billing field",
                      "Replace billing with shipping"):
            self.instruction(words)
            self.b.think.assert_called_once()
            self.b.think.reset_mock()
        self.assertEqual(self.h.actions, [])

    def test_a_blank_or_live_address_does_not_disprove_an_edit(self):
        for start, end, how in (("", "", "plan"), ("example.test/list", "example.test/list?q=cats", "plan"),
                                ("example.test/list?q=dogs#top", "example.test/list?q=cats", "form")):
            with self.subTest(end=end, how=how):
                self.setUp()
                fields = [["Filter", ""], ["Country", ""]]
                self.browser_form(fields)
                self.h.address = start
                write = self.h.type

                def live(*args, end=end, write=write):
                    write(*args)
                    self.h.address = end

                self.h.type = live
                if how == "form":
                    self.instruction("Set Filter to cats")
                else:
                    self.run_plan("Enter cats in the filter", [{"do": "type", "n": 2, "text": "cats"}, {"do": "done"}])
                self.assertEqual((self.talk.outcome.status, self.talk.unchecked_edit, fields[0][1]), ("ok", False, "cats"))

    def test_another_scrollbar_does_not_judge_a_scrolled_list(self):
        rows = ["one"]
        bar = node(6, "scroll bar", "", "vertical", object_ref="bar", value={"current": 0, "minimum": 0, "maximum": 40})
        self.h.page = lambda: [node(5, "list", "Messages", object_ref="list"), node(7, "label", rows[0]), bar]
        self.h.scroll = lambda *_, **_k: rows.__setitem__(0, "nine")
        self.run_plan("Scroll the messages down", [{"do": "scroll", "way": "down", "n": 5}, {"do": "done"}])
        self.assertEqual(self.talk.did[0]["status"], "changed")

    def test_find_that_did_not_open_never_types_into_the_search_box_of_the_page(self):
        fields = [["City", "Rome"], ["Search", ""]]
        self.browser_form(fields)
        self.h.target = 3
        self.run_plan("Find purple", [{"do": "key", "keys": ("cmd+" if CMD == "Super_L" else "ctrl+") + "f"},
                                      {"do": "type", "text": "purple", "n": 3}, {"do": "done"}])
        self.assertEqual((fields[1][1], self.talk.did[0]["status"]), ("", "unverified"))

    def test_a_title_that_changes_during_the_guard_is_read_again(self):
        for change, typed in (("title", True), ("address", False)):
            self.setUp()
            fields = [["City", ""], ["Country", ""]]
            self.browser_form(fields)

            def needed(*_, change=change):
                self.retitled("(1) Travel")
                if change == "address":
                    self.h.address = "example.test/elsewhere"
                return True

            self.b.planner.needed = needed
            if typed:
                self.instruction("Set City to Rome")
            else:
                with self.assertRaisesRegex(Trouble, "changed"):
                    self.instruction("Set City to Rome")
            self.assertEqual(fields[0][1], "Rome" if typed else "")

    def test_a_visible_change_gets_the_same_tick_as_a_confirmed_one(self):
        self.h.page = lambda: [node(7, "button", "Refresh"), node(8, "label", "Old")]
        self.h.click = lambda *_: setattr(self.h, "page", lambda: [node(7, "button", "Refresh"), node(8, "label", "New")])
        self.talk.update("Click Refresh", True)
        self.b.rested = lambda: setattr(self.b, "_shut_down", True)
        self.b.do(lambda: self.b.perform(Act("click", "Refresh")), self.talk)
        self.b.work()
        self.assertEqual(self.talk.outcome.status, "changed")
        self.assertTrue(any(e["t"] == "tick" for e in self.events))

    def test_a_countdown_waits_for_speech_that_began_just_before_it(self):
        # Speech that is still the request itself is not an answer to its countdown.
        for begun, whole, ended, stopped in ((True, True, False, True), (False, True, False, False),
                                             (True, False, False, False), (True, False, True, True)):
            self.setUp()
            self.b.busy, tick = True, 0
            self.b.stop = mock.Mock(side_effect=brain.Stopped)
            if ended:  # the first part ended, but more of the request may follow
                self.b.take({"t": "speech"})
            self.talk.update("Click Send, then type hello", whole)
            if ended:
                self.b.hear = mock.Mock()
                self.b.take({"t": "final", "who": None, "text": "Click Send, then type hello"})
                del self.b.hear
            self.b.take({"t": "speech"})
            if not begun:
                self.b.take({"t": "final", "who": None, "text": ""})

            def step(_, begun=begun, whole=whole or ended):
                nonlocal tick
                tick += 1
                self.assertLess(tick, 100)
                if begun and whole and tick == 14:
                    self.b.take({"t": "final", "who": None, "text": "No."})

            self.h.pause = step
            with mock.patch.object(brain, "time", SimpleNamespace(monotonic=lambda: 100 + tick / 20)):
                if stopped:
                    with self.assertRaises(brain.Stopped):
                        self.b.pause(0.5, "Send")
                else:
                    self.b.pause(0.5, "Send")
            self.assertEqual(tick, 14 if stopped else 10)

    def test_a_request_begun_while_the_last_one_was_still_read_is_not_an_answer(self):
        self.b.hear = mock.Mock()
        self.b.take({"t": "speech", "at": 1.0})
        self.b.take({"t": "final", "who": None, "text": "Scroll down", "at": 5.0})  # handled long after it ended
        self.b.take({"t": "speech", "at": 6.0})
        self.talk.update("Click Send, then type", False)
        self.talk.first = 6.0
        self.h.pause = lambda _: time.sleep(0.01)
        self.b.pause(0.05, "Send")
        self.assertFalse(self.b.late)

    def test_a_restarted_listener_leaves_no_open_sentence_behind(self):
        self.b.take({"t": "speech"})
        self.b.greet = mock.Mock()
        self.b.take({"t": "ready"})
        self.h.pause = lambda _: time.sleep(0.01)
        self.b.pause(0.05, "Send")

    def test_a_shortened_yes_is_unclear_and_leaves_nothing_behind(self):
        for carry in ("", "Find the newest invoice"):
            self.setUp()
            self.b.settle = mock.Mock()
            self.b.asked, self.b.spoke, self.b.holding = time.monotonic() - 1, time.monotonic(), True
            self.b.wanted, self.b.answer = "close it", None
            self.b.carry, self.b.keep = carry, time.monotonic() + 60
            self.b.talk.update("Close it", False)
            self.b.heard = "Close it"
            self.b.take({"t": "final", "text": "Close it", "who": None, "segmented": True})
            self.assertIsNone(self.b.answer)
            self.assertEqual((self.b.heard, self.b.talk.text), ("", carry))
            self.assertEqual(self.b.settle.called, bool(carry))
            self.assertTrue(any("didn’t catch" in e.get("text", "") for e in self.events))

    def test_a_field_question_does_not_swallow_other_short_requests(self):
        for word in ("Help.", "Again."):
            self.setUp()
            self.browser_form([["City", None], ["Country", None]])
            self.instruction("Type hello there")
            self.b.think, self.b.help = mock.Mock(), mock.Mock()
            self.instruction(word)
            self.instruction(word)
            self.assertLessEqual(sum("catch the field name" in e.get("text", "") for e in self.events), int(word != "Help."))
            self.assertTrue(self.b.think.called or self.b.help.called)
            self.assertFalse(self.h.actions)

    def test_same_window_title_change_before_action_invalidates_target(self):
        def switch_tabs(prompt, *_):
            self.asks.append(prompt)
            if len(self.asks) == 1:
                new = {**WIN, "title": "Another document"}
                self.b.busy = True
                self.b.take({"t": "desk", "focus": new, "windows": [new]})
                yield '{"do":"click","n":4}'
            yield '{"do":"done"}'

        self.b.planner.model.ask = switch_tabs
        self.run_plan("Save the file")
        self.assertEqual(self.h.actions, [])
        self.assertTrue(self.b.told or (len(self.asks) > 1 and "Another document" in self.asks[1]))

    def mac(self, variant):
        calls = []
        h = mac.Hands.__new__(mac.Hands)
        h.installed = lambda: {}
        hands.Hands.__init__(h, self.b.shell, self.b.alive)
        h.pace, h.desk, h.front = 0, self.h.desk, WIN
        h.pause = self.h.pause
        h.place = lambda *_: None

        def call(name, **args):
            calls.append((name, args))
            if name == "get_app_state":
                return {"snapshot_id": str(len(calls)), "accessibility_tree": self.h.form(), "typing": {"target": 2, "secret": False}}
            if name == "perform_action":
                self.h.checked = True
            if name == "type_text":
                self.h.value += args["text"]
            if variant == "missing":
                return {"ok": True, "tree_error": "window busy"}
            data = {"ok": True, "window_id": 99 if variant == "wrong" else WIN["id"], "snapshot_id": "after",
                    "accessibility_tree": self.h.form(), "typing": {"target": 2, "secret": False}}
            if name == "press_key" and args["key"] in ("cmd+s", "ctrl+s"):
                data["accessibility_tree"].append(node(5, "status bar", "Saved"))
            if variant == "late":
                data["accessibility_tree"][0]["states"].remove("checked")
            return data

        h.computer = SimpleNamespace(call=call, has_param=lambda name, key: variant != "legacy" and key in ("visible_only", "include_tree"))
        self.b.planner.hands = self.b.hands = h
        return calls

    def test_mac_uses_tree_returned_with_press_without_a_second_rpc(self):
        calls = self.mac("native")
        self.run_plan("Enable Wrap", [{"do": "click", "n": 1}, {"do": "done"}])
        self.assertEqual([name for name, _ in calls], ["get_app_state", "perform_action"])
        self.assertTrue(calls[1][1]["include_tree"])
        self.assertEqual(self.b.see().snapshot, "after")
        self.assertEqual(self.talk.did[0]["status"], "ok")
        self.assertEqual(len(self.asks), 1)

    def test_mac_focus_acknowledgement_does_not_type_into_the_wrong_field(self):
        calls = self.mac("native")
        self.h.form = lambda: [node(2, "entry", "Note", "editable", "focused", text={"content": ""}),
                              node(8, "entry", "Caption", "editable", text={"content": ""})]
        self.run_plan("Put apricot in the caption", [{"do": "type", "n": 8, "text": "apricot"}])
        self.assertEqual([key for key, _ in calls], ["get_app_state", "perform_action", "get_app_state"])
        self.assertTrue(self.b.told)

    def test_mac_never_replays_input_to_get_a_missing_stale_or_late_result(self):
        for variant in ("wrong", "missing", "legacy", "late"):
            with self.subTest(variant=variant):
                self.setUp()
                calls = self.mac(variant)
                self.run_plan("Enable Wrap", [{"do": "click", "n": 1}, {"do": "done"}])
                self.assertEqual([name for name, _ in calls], ["get_app_state", "perform_action", "get_app_state"])
                self.assertEqual("include_tree" in calls[1][1], variant != "legacy")
                self.assertEqual(self.talk.did[0]["status"], "ok")

    def test_mac_type_and_key_reuse_feedback(self):
        calls = self.mac("native")
        self.run_plan("Enter apricot and save", [{"do": "type", "text": "apricot", "n": 2},
                      {"do": "key", "keys": "ctrl+s"}, {"do": "done"}])
        self.assertEqual([name for name, _ in calls], ["get_app_state", "type_text", "press_key"])
        self.assertTrue(all(args.get("include_tree") for _, args in calls[1:]))
        self.assertEqual(self.talk.did[0]["status"], "ok")
        self.assertEqual(self.talk.did[1]["observed_diff"], "app confirmed save")

    def test_final_transcript_selects_the_view_after_the_guard(self):
        self.b.conf["behavior"]["see"] = True
        self.talk.direct = False
        self.talk.update("Can you put the word apricot in the world", False)
        self.b.decider = SimpleNamespace(ask=lambda *_: self.talk.update("Can you put the word apricot in the note and save it?", True) or True)
        self.b.think(self.talk, str)
        self.assertIn("the note and save it", self.asks[0][0])
        self.assertEqual(self.h.pictures, 0)

    def test_gnome_negative_key_dispatch_stops_immediately(self):
        self.h.send = lambda *args, **kw: False
        with self.assertRaises(Trouble):
            hands.Hands.key(self.h, ("Tab",))

    def test_a_missed_toggle_cannot_proceed_to_save_in_another_turn(self):
        self.run_plan("Enable wrap then save", [{"do": "click", "n": 1}], [{"do": "click", "n": 4}])
        self.assertEqual(self.h.actions, ["Wrap"])

    def test_use_an_alternate_control_with_the_same_name_and_verify_it(self):
        self.h.page = lambda: [*self.h.form(), node(7, "switch", "Wrap", *(["checked"] if self.h.checked else []))]
        def click(n, *_):
            self.h.actions.append(n["index"])
            self.h.checked = n["index"] == 7
        self.h.click = click
        self.run_plan("Enable Wrap", [{"do": "click", "n": 1}], [{"do": "click", "n": 7}, {"do": "done"}])
        self.assertEqual(self.h.actions, [1, 7])
        self.assertEqual([e["status"] for e in self.talk.did], ["failed", "ok"])
        self.assertFalse(self.b.told)

    def test_unreadable_edit_and_returned_done_cannot_silently_send(self):
        self.h.page = lambda: [node(2, "entry", "Note", "editable", "focused"), node(3, "button", "Send")]
        self.run_plan("Enter apricot and send", [{"do": "type", "text": "apricot"}, {"do": "click", "n": 3}, {"do": "done"}])
        self.assertEqual(self.h.actions, ["type"])
        self.assertTrue(self.b.told)

    def test_unchecked_field_blocks_submit_and_save_even_after_a_second_edit(self):
        for step in ({"do": "key", "keys": "enter"}, {"do": "key", "keys": "cmd+s"}, {"do": "click", "n": 4},
                     {"do": "click", "n": 3}):
            with self.subTest(step=step):
                self.setUp()
                self.h.page = lambda: [*self.h.form(), node(8, "entry", "Caption", "editable")]

                def write(text, look, field, replace):
                    self.h.actions.append("type")
                    if field["index"] == 2:
                        self.h.value = text

                self.h.type = write
                self.run_plan("Fill both fields and submit", [
                    {"do": "type", "n": 8, "text": "one"}, {"do": "type", "n": 2, "text": "two"}, step, {"do": "done"}])
                self.assertEqual(self.h.actions, ["type", "type"])
                self.assertTrue(self.b.told)

    def test_failed_or_unknown_dispatch_cannot_be_repeated_or_followed_by_send(self):
        for read_failure in (False, True):
            with self.subTest(read_failure=read_failure):
                self.setUp()

                def write(*_):
                    self.h.actions.append("type")
                    if read_failure:
                        self.h.read = mock.Mock(side_effect=[Trouble("Read timed out."), hands.Look(WIN, nodes=self.h.form())])
                    else:
                        raise Trouble("Typing timed out.")

                self.h.type = write
                self.run_plan("Type apricot and send", [{"do": "type", "n": 2, "text": "apricot"}],
                              [{"do": "click", "n": 3}, {"do": "done"}])
                self.assertEqual(self.h.actions, ["type"])
                self.assertEqual(len(self.asks), 1)
                self.assertTrue(self.b.told)

    def test_disabled_save_can_still_fail(self):
        self.h.click = lambda *_: setattr(self.h, "page", lambda: [
            *self.h.form()[:3], dict(self.h.form()[3], states=["showing"]),
            *([node(5, "alert", "Save failed")] if self.h.reads >= 3 else [])])
        self.run_plan("Save", [{"do": "click", "n": 4}, {"do": "done"}])
        self.assertEqual(self.talk.did[-1]["status"], "failed")
        self.assertTrue(self.b.told)

    def switches(self, late, *steps, text="Turn on Alpha and Beta"):
        """Two switches. late happens after the first step was checked, while the rest of the answer is still on its way."""
        on = set()
        self.names = ["Alpha", "Beta"]
        self.h.page = lambda: [node(i, "check box", n, *(["checked"] if n in on else []), object_ref=n)
                               for i, n in enumerate(self.names, 1)]
        self.h.click = lambda n, *_: (self.h.actions.append(n["name"]), on.add(n["name"]))

        def answer(prompt, *_):
            self.asks.append(prompt)
            if len(self.asks) > 1:
                yield json.dumps({"do": "done"})
                return
            yield json.dumps({"do": "click", "n": 1})
            late()
            yield from map(json.dumps, steps or ({"do": "click", "n": 2}, {"do": "done"}))

        self.b.planner.model.ask = answer
        self.talk.update(text, True)
        self.b.think(self.talk, str)
        return " ".join(e["text"] for e in self.events if e["t"] == "say")

    def test_no_field_hides_a_method(self):
        with mock.patch("brain.Hands", Desk):
            fresh = brain.Brain(SimpleNamespace(send=lambda **m: None))
        self.assertEqual([name for name in vars(fresh) if callable(getattr(brain.Brain, name, None))], [])

    def test_a_speech_model_is_made_ready_when_it_is_chosen(self):
        ready = threading.Event()
        reader = SimpleNamespace(lock=threading.RLock(), ready=ready.set)
        conf = {**settings.DEFAULTS, "speech": {**settings.DEFAULTS["speech"], "use": "local"}}
        with (mock.patch.object(settings, "load", return_value=conf), mock.patch.object(brain.speech, "Reader", return_value=reader),
              mock.patch.object(self.b, "listen")):
            self.b.configure()
        self.assertTrue(ready.wait(5))

    def test_a_wait_for_the_service_is_shown_and_covers_nothing(self):
        why = "Codex is at its rate limit. Waiting to try again."

        def run(first, before=lambda: None):
            self.setUp()

            def answer(*_):
                yield from first
                before()
                self.b.planner.model.busy(why)
                yield json.dumps({"do": "done"})

            self.b.planner.model.ask = answer
            self.b.report = []
            self.talk.update("Turn on Alpha", True)
            try:
                self.b.think(self.talk, str)
            except hands.Stopped:
                pass
            self.assertNotIn(why, self.b.report)  # another agent asks for results
            return [(e["text"], e["ms"]) for e in self.events if e["t"] == "say" and e["text"]]

        self.assertEqual(run([]), [(why, 8000)])
        self.assertEqual([text for text, _ in run([json.dumps({"do": "say", "text": "It is on."})])], ["It is on."])
        self.assertNotIn((why, 8000), run([], lambda: self.b.stop()))
        self.b.say("A long answer. " * 30)
        self.b.stop()
        self.b.waiting(why)  # the answer went away with the stop
        self.assertEqual(self.events[-1]["text"], why)

    def test_a_title_that_follows_its_own_click_does_not_end_the_request(self):
        said = self.switches(lambda: self.retitled("On: Alpha"))
        self.assertEqual(self.h.actions, ["Alpha", "Beta"])
        self.assertEqual(len(self.asks), 1)
        self.assertNotIn("changed", said)

    def test_the_title_may_also_follow_while_the_next_answer_is_on_its_way(self):
        for came, clicked in ((lambda: None, ["Alpha", "Beta"]), (lambda: setattr(self.b, "touched", time.monotonic()), ["Alpha"])):
            self.setUp()
            answers = [[{"do": "click", "n": 1}, {"do": "look"}], [{"do": "click", "n": 2}, {"do": "done"}]]

            def answer(prompt, *_, answers=answers, came=came):
                if len(answers) == 1:
                    self.names[:] = ["Gamma", "Beta", "Alpha"]
                    self.retitled("On: Alpha")
                    came()
                yield from map(json.dumps, answers.pop(0))

            self.names = ["Alpha", "Beta"]
            self.h.page = lambda: [node(i, "check box", n, object_ref=n) for i, n in enumerate(self.names, 1)]
            self.h.click = lambda n, *_: self.h.actions.append(n["name"])
            self.b.planner.model.ask = answer
            with mock.patch.object(brain, "assess", return_value=("ok", "")):
                self.talk.update("Turn on Alpha and Beta", True)
                self.b.think(self.talk, str)
            self.assertEqual(self.h.actions, clicked)

    def test_a_click_of_the_person_between_two_steps_is_not_taken_for_its_own(self):
        answers = [[{"do": "click", "n": 1}, {"do": "look"}], [{"do": "click", "n": 2}, {"do": "done"}]]

        def answer(prompt, *_):
            if len(answers) == 1:
                self.retitled("What the person opened")  # later than the reading that came after their click
            yield from map(json.dumps, answers.pop(0))

        def checked(*_):
            self.b.take({"t": "user"})
            return "ok", ""

        self.h.page = lambda: [node(1, "check box", "Alpha", object_ref="a"), node(2, "check box", "Beta", object_ref="b")]
        self.h.click = lambda n, *_: self.h.actions.append(n["name"])
        self.b.planner.model.ask = answer
        with mock.patch.object(brain, "assess", side_effect=checked):
            self.talk.update("Turn on Alpha and Beta", True)
            self.b.think(self.talk, str)
        self.assertEqual((self.h.actions, answers), (["Alpha"], []))

    def test_a_title_that_never_rests_ends_the_request(self):
        for step in ({"do": "key", "keys": "Tab"}, {"do": "click", "n": 2}, {"do": "click", "n": 9}):
            self.setUp()

            def answer(prompt, *_, step=step):
                self.asks.append(prompt)
                if len(self.asks) == 1:
                    yield json.dumps({"do": "click", "n": 1})
                self.retitled(f"Working {len(self.asks)}")
                yield json.dumps(step)

            self.h.page = lambda: [node(1, "check box", "Alpha", object_ref="a"),
                                   node(2, "button", f"Timer {len(self.asks)} {self.h.desk['focus']['title']}", object_ref="t")]
            self.h.click = lambda n, *_: self.h.actions.append(n["name"])
            self.b.planner.model.ask = answer
            with mock.patch.object(brain, "assess", return_value=("ok", "")):
                self.talk.update("Turn on Alpha and go on", True)
                self.b.think(self.talk, str)
            self.assertEqual((self.h.actions, len(self.asks)), (["Alpha"], 2))

    def test_after_its_own_click_the_same_control_is_found_again_or_asked_for(self):
        def moved():
            self.names[:] = ["Gamma", "Alpha", "Beta"]
            self.retitled("On: Alpha")

        self.switches(moved)
        self.assertEqual(self.h.actions, ["Alpha", "Beta"])
        self.setUp()

        def gone():
            self.names[:] = ["Alpha", "Gamma"]
            self.retitled("On: Alpha")

        self.switches(gone)
        self.assertEqual((self.h.actions, len(self.asks)), (["Alpha"], 2))
        self.setUp()
        self.switches(lambda: self.retitled("On: Alpha"), {"do": "key", "keys": "Tab"})
        self.assertEqual((self.h.actions, len(self.asks)), (["Alpha"], 2))  # it names no control, so it looks first

    def test_after_its_own_click_another_page_is_looked_at_first(self):
        for address, asked in (("example.com/a", 1), ("example.com/b", 2)):
            self.setUp()
            self.address, read = "example.com/a", self.h.read

            def page(win, words=False, read=read):
                look = read(win, words)
                look.nodes.append(node(9, "entry", "Address", "editable", object_ref="bar", text={"content": self.address}))
                look.typing["address_bar"] = 9
                return look

            def late(address=address):
                self.address = address
                self.retitled("On: Alpha")

            self.h.read = page
            self.switches(late)
            self.assertEqual((self.h.actions, len(self.asks)), (["Alpha", "Beta"][:3 - asked], asked))

    def test_what_comes_in_while_it_reads_again_ends_the_request(self):
        def touched():
            self.b.take({"t": "user"})

        def gone():
            self.b.take({"t": "desk", "focus": None, "windows": []})

        for came in (touched, gone, lambda: self.retitled("Chat", id=8, app="Chat")):
            for step in ({"do": "click", "n": 2}, {"do": "type", "text": "hello"}):
                self.setUp()
                self.came, read = None, self.h.read

                def reading(win, words=False, read=read):
                    came, self.came = self.came, None
                    if came:
                        came()
                    return read(win, words)

                def late(came=came):
                    self.retitled("On: Alpha")
                    self.came = came

                self.h.read = reading
                said = self.switches(late, step)
                self.assertEqual((self.h.actions, len(self.asks)), (["Alpha"], 1))
                self.assertIn("I left it alone", said)

    def test_only_a_named_click_goes_on_without_asking(self):
        for step in ({"do": "type", "n": 2, "text": "hello"}, {"do": "drag", "n": 2, "from": 1, "to": 2}):
            self.setUp()
            self.switches(lambda: self.retitled("On: Alpha"), step)
            self.assertEqual((self.h.actions, len(self.asks)), (["Alpha"], 2))
        self.setUp()
        self.h.desk["focus"] = self.h.front = dict(WIN, app="Firefox")  # a browser that shows no address
        self.switches(lambda: self.retitled("On: Alpha"))
        self.assertEqual((self.h.actions, len(self.asks)), (["Alpha"], 2))

    def test_a_change_that_is_not_its_own_still_ends_the_request(self):
        def touched():
            self.retitled("On: Alpha")
            self.b.touched = time.monotonic()

        for late in (touched, lambda: self.retitled("Another", id=8)):
            self.setUp()
            self.switches(late)
            self.assertEqual((self.h.actions, len(self.asks)), (["Alpha"], 1))

    def test_after_a_step_and_a_wait_it_is_asked_whose_turn_it_is(self):
        # "wait" can also come in the middle of a plain request, so it does not end one by itself.
        for step, whose in (({"do": "wait"}, True), ({"do": "look"}, False)):
            self.setUp()
            self.switches(lambda: None, step, text="Turn these on one at a time, then wait for me")
            self.assertEqual((self.h.actions, len(self.asks)), (["Alpha"], 2))
            self.assertNotIn("their turn", self.asks[0])
            self.assertEqual("If it is their turn now, done." in self.asks[1], whose)

    def test_tab_change_while_waiting_for_end_of_speech_stops_the_action(self):
        def settle(*_args, **_kwargs):
            self.b.busy = True
            other = dict(WIN, title="Other tab")
            self.b.take({"t": "desk", "focus": other, "windows": [other]})
            self.talk.final = True
            return True

        self.b.planner.settled = settle
        self.talk.update("Send this draft", False)
        self.answers = [[{"do": "click", "n": 3}, {"do": "done"}]]
        self.b.think(self.talk, str)
        self.assertEqual(self.h.desk["focus"]["title"], "Other tab")
        self.assertEqual(self.h.actions, [])

    def test_change_while_yielding_to_the_user_cancels_the_old_input(self):
        self.b.see()
        self.b.conf["behavior"]["yield_for"] = 1
        self.b.touched = time.monotonic()

        def change(_):
            self.b.invalidate_view()
            self.b.touched = 0

        with mock.patch.object(brain.time, "sleep", side_effect=change):
            with self.assertRaises((Trouble, hands.Stopped)):
                self.b.act("click", lambda: self.h.actions.append("click"), "Save")
        self.assertEqual(self.h.actions, [])

    def test_helper_failure_and_done_do_not_return_finished_to_requester(self):
        self.h.click = mock.Mock(side_effect=Trouble("Control unavailable."))
        self.answers = [[{"do": "click", "n": 4}], [{"do": "done"}]]
        self.b.request(11, "Please handle saving this for me.")
        _, job, _ = self.b.jobs.get_nowait()
        job()
        result = [e["text"] for e in self.events if e["t"] == "answer"][-1]
        self.assertNotIn("Finished.", result)
        self.assertIn("Control unavailable.", result)

    def test_stale_read_cannot_become_fresh_during_a_tab_switch(self):
        other = {**WIN, "title": "Second"}
        real = self.h.read

        def change(win, words=False):
            view = real(win, words)
            if self.h.reads == 1:
                self.b.busy = True
                self.b.take({"t": "desk", "focus": other, "windows": [other]})
            return view

        self.h.read = change
        self.b.see()
        self.assertEqual(self.h.look_now.win, other)
        self.assertTrue(self.b.fresh.is_set())

    def test_guarded_action_checks_the_target_again_after_confirmation(self):
        self.h.page = lambda: [node(5, "button", "Delete")]
        self.talk.typed = False
        self.talk.update("Remove the record", True)
        self.b.busy = True
        new = {**WIN, "title": "Second"}
        self.b.confirm = lambda *_: self.b.take({"t": "desk", "focus": new, "windows": [new]})
        with self.assertRaises(hands.Stopped):
            self.b.planner.step({"do": "click", "n": 5}, self.b.see())
        self.assertEqual(self.h.actions, [])

    def test_transient_error_is_not_discarded_by_a_retry(self):
        self.h.page = lambda: [*self.h.form(), node(9, "alert", "Save failed")] if self.h.reads == 2 else self.h.form()
        self.run_plan("Save the file", [{"do": "click", "n": 4}, {"do": "done"}])
        self.assertEqual(self.talk.did[-1]["status"], "failed")
        self.assertEqual(self.h.reads, 2)

    def test_visual_click_compares_images_and_passes_new_pixels_once(self):
        self.b.conf["behavior"]["see"] = True
        self.h.page = lambda: []

        def picture(look):
            self.h.pictures += 1
            look.picture = hands.View("after" if self.h.actions else "before", 800, 600, WIN)

        self.h.picture = picture
        self.h.click_at = lambda *_: self.h.actions.append("click")
        self.run_plan("Click the green circle", [{"do": "click", "x": 20, "y": 10, "what": "green circle"}, {"do": "done"}])
        self.assertEqual(self.h.actions, ["click"])
        self.assertEqual([pic for _, pic in self.asks], ["before", "after"])
        self.assertEqual(self.h.pictures, 2)
        self.assertEqual(self.talk.did[0]["status"], "changed")
        self.assertFalse(self.b.told)

    def test_mac_canvas_click_returns_both_window_and_tree_in_one_call(self):
        self.b.conf["behavior"]["see"] = True
        calls = self.mac("native")
        self.h.form = lambda: []
        helper = self.b.hands
        helper.settle_after = lambda *_a, **_kw: None
        helper.computer.has_param = lambda _name, param: param in ("include_tree", "screenshot_after", "max_size")
        image = {"bounds": {"x": 0, "y": 0, "width": 800, "height": 600}, "width": 800, "height": 600}

        def rpc(_method, request):
            name = request["name"]
            calls.append((name, request["arguments"]))
            if name == "click":
                self.h.actions.append("click")
            facts = image if name == "screenshot" else {
                "ok": True, "window_id": 7, "snapshot_id": "new", "accessibility_tree": [], "screenshot": image}
            data = "after" if self.h.actions else "before"
            return {"structuredContent": facts, "content": [{"type": "image", "data": data}]}

        helper.computer.rpc = rpc
        self.run_plan("Click the circle", [{"do": "click", "x": 32, "y": 22, "what": "green circle"}])
        self.assertEqual([name for name, _ in calls], ["get_app_state", "screenshot", "click"])
        self.assertTrue(calls[-1][1]["include_tree"])
        self.assertEqual(calls[-1][1]["screenshot_after"], "window")
        self.assertEqual([pic for _, pic in self.asks], ["before", "after"])
        self.assertEqual(self.h.actions, ["click"])
