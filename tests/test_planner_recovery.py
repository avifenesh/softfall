"""Tests for verified multi-step planning, cycle detection, ranking, Set-of-Marks, and ModelPool."""

import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "softfall"))

import models
import settings
from hands import Look, View
from models import Trouble
from planner import (
    Planner,
    Talk,
    describe,
    diff_looks,
    format_journal,
    interactive_count,
    maybe_annotate,
    snapshot_summary,
    ui_state_hash,
)

WIN = {"id": 1, "title": "Workspace", "app": "Code", "x": 0, "y": 0, "w": 1200, "h": 800}


def _make_harness(looks_fn, answers, *, see_enabled=False, annotator=None, annotator_attr="annotate"):
    asked = []
    sent_pics = []
    said = []
    actions = []
    steps_log = []
    answers_q = list(answers)

    class FakeHands:
        def __init__(self):
            self.alive = lambda: None
            self.apps = {"calculator": "calc"}
            self.desk = {"focus": WIN, "windows": [WIN]}
            self.front = WIN
            self.words = False
            self.there = ""
            self.tick = lambda: None
            if annotator is not None:
                setattr(self, annotator_attr, annotator)

        def pause(self, _s):
            pass

        def picture(self, look):
            if look.picture is None:
                look.picture = View("raw-pic", 800, 600, {"x": 0, "y": 0, "w": 1200, "h": 800})

        def click(self, node, look, *_):
            actions.append(("click", node["index"], node.get("name", "")))

        def click_at(self, look, x, y, *_):
            actions.append(("click_at", x, y))

        def key(self, keys):
            actions.append(("key", keys))

        def scroll(self, way, **_):
            actions.append(("scroll", way))

        def type(self, text, *_):
            actions.append(("type", text))

        def place(self, node, look):
            box = node.get("at") or node.get("bounds")
            if not isinstance(box, dict):
                return None
            return {
                "x": box.get("x", 0),
                "y": box.get("y", 0),
                "w": box.get("w", box.get("width", 0)),
                "h": box.get("h", box.get("height", 0)),
            }

        def on_screen(self, look, x, y):
            return x, y

        def title(self, app):
            return app

    hands = FakeHands()

    def act(kind, fn, what="", unsure=False, at=None, *, meta=None):
        fn()

    def see():
        return looks_fn()

    conf = {
        **settings.DEFAULTS,
        "planner": "local",
        "behavior": {**settings.DEFAULTS["behavior"], "see": see_enabled, "instructions": ""},
    }
    brain = SimpleNamespace(
        conf=conf,
        steps=steps_log,
        fresh=threading.Event(),
        act=act,
        say=said.append,
        engage=lambda: None,
        lit=lambda *_, **__: None,
        preview=lambda _: None,
        log=lambda *_, **__: None,
        see=see,
        held=lambda _: None,
        accepted=lambda: None,
        enough=lambda _: None,
        decider=SimpleNamespace(ask=lambda *_, **__: True),
        mine=SimpleNamespace(talk=Talk()),
    )

    def ask_fn(prompt, alive, picture):
        asked.append(prompt)
        sent_pics.append(picture)
        nxt = answers_q.pop(0) if answers_q else ['{"do":"done"}']
        yield from nxt() if callable(nxt) else nxt

    p = Planner(hands, brain)
    p.connect = lambda: None
    p.model = SimpleNamespace(ask=ask_fn, up=lambda: True, close=lambda: None)
    return p, hands, brain, asked, sent_pics, said, actions


class TestSpokenFollowUp(unittest.TestCase):
    def test_conversation_is_not_dictation_after_a_command(self):
        phrase = "I told him we would be there around 6, and then we can get something to eat."
        for prefix, output, expected in (("Yeah, so ", phrase, []), ("Yeso ", "Yes, so " + phrase, []), ("Type ", phrase, [("type", phrase)])):
            with self.subTest(prefix=prefix):
                def page():
                    return Look(WIN, 1, 1, [], None)

                answer = ['{"do":"type","text":"' + output + '"}', '{"do":"done"}']
                planner, _, brain, _, _, _, actions = _make_harness(page, [answer])
                talk = brain.mine.talk
                talk.direct = True
                talk.update(prefix + phrase, True)
                planner.run(talk, str, page())
                self.assertEqual(actions, expected)


class TestSemanticCycleDetection(unittest.TestCase):
    def test_ui_state_hash_ignores_clocks_timers_and_percentages(self):
        look1 = Look(
            {**WIN, "title": "Build 14:01:02 - 42%"},
            1,
            1,
            [
                {"index": 1, "role": "label", "name": "14:01:02"},
                {"index": 2, "role": "label", "name": "Elapsed 12 seconds"},
                {"index": 3, "role": "label", "name": "Downloading 42.5% (12.4 MB/s)"},
                {"index": 4, "role": "button", "name": "Retry", "bounds": {"x": 100, "y": 200, "width": 80, "height": 30}, "states": ["showing", "focused"]},
            ],
        )
        look2 = Look(
            {**WIN, "title": "Build 14:01:09 - 47%"},
            1,
            2,
            [
                {"index": 1, "role": "label", "name": "14:01:09"},
                {"index": 2, "role": "label", "name": "Elapsed 19 seconds"},
                {"index": 3, "role": "label", "name": "Downloading 47.0% (18.9 MB/s)"},
                {"index": 4, "role": "button", "name": "Retry", "bounds": {"x": 101, "y": 200, "width": 80, "height": 30}, "states": ["showing", "focused"]},
            ],
        )
        self.assertEqual(ui_state_hash(look1), ui_state_hash(look2))

    def test_ui_state_hash_changes_on_legitimate_page_change(self):
        page1 = Look(
            WIN,
            1,
            1,
            [
                {"index": 1, "role": "heading", "name": "Page 1 of 5"},
                {"index": 2, "role": "button", "name": "Next", "bounds": {"x": 500, "y": 400, "width": 80, "height": 30}},
            ],
        )
        page2 = Look(
            WIN,
            1,
            2,
            [
                {"index": 1, "role": "heading", "name": "Page 2 of 5"},
                {"index": 2, "role": "button", "name": "Next", "bounds": {"x": 500, "y": 400, "width": 80, "height": 30}},
            ],
        )
        self.assertNotEqual(ui_state_hash(page1), ui_state_hash(page2))

    def test_dynamic_clock_does_not_defeat_cycle_detection(self):
        tick = [0]

        def next_look():
            tick[0] += 1
            return Look(
                WIN,
                1,
                tick[0],
                [
                    {"index": 1, "role": "label", "name": f"14:00:{tick[0]:02d}"},
                    {"index": 2, "role": "label", "name": f"Progress {tick[0] * 3}%"},
                    {"index": 3, "role": "button", "name": "Stuck Button", "bounds": {"x": 10, "y": 10, "width": 90, "height": 30}},
                ],
            )

        answers = [['{"do":"click","n":3,"what":"Stuck Button"}']] * 15
        p, _, _, asked, _, said, actions = _make_harness(next_look, answers)
        talk = Talk()
        talk.direct = True
        talk.update("click stuck button", True)
        p.run(talk, str, next_look())
        self.assertEqual(said, ["I stopped. The same step keeps changing nothing."])
        self.assertEqual(len(actions), 3)
        self.assertLess(len(asked), 6)

    def test_legitimate_pagination_not_aborted_by_cycle_detection(self):
        page = [1]

        def next_look():
            cur = page[0]
            return Look(
                WIN,
                1,
                cur,
                [
                    {"index": 1, "role": "heading", "name": f"Page {cur} of 6"},
                    {"index": 2, "role": "button", "name": "Next", "bounds": {"x": 10, "y": 10, "width": 80, "height": 30}},
                ],
            )

        answers = [['{"do":"click","n":2,"what":"Next"}']] * 5 + [['{"do":"done"}']]
        p, hands, _, _, _, said, actions = _make_harness(next_look, answers)
        orig_click = hands.click

        def advancing_click(node, look, *args):
            orig_click(node, look, *args)
            page[0] += 1

        hands.click = advancing_click
        talk = Talk()
        talk.direct = True
        talk.update("go to page 6", True)
        p.run(talk, str, next_look())
        self.assertEqual(said, [])
        self.assertEqual(len(actions), 5)


class TestPlannerRecoveryAndJournal(unittest.TestCase):
    def test_40_round_cap_terminates_cleanly(self):
        step_num = [0]

        def next_look():
            step_num[0] += 1
            return Look(WIN, 1, step_num[0], [{"index": 1, "role": "label", "name": f"Step {step_num[0]}"}])

        answers = [['{"do":"look"}']] * 50
        p, _, _, asked, _, said, _ = _make_harness(next_look, answers)
        talk = Talk()
        talk.direct = True
        talk.update("keep checking until ready", True)
        p.run(talk, str, next_look())
        self.assertEqual(len(asked), 40)
        self.assertEqual(said, ["I stopped. That was taking too many steps."])

    def test_malformed_json_recovery_and_structured_journal(self):
        state = [0]

        def next_look():
            if state[0] == 0:
                return Look(WIN, 1, 1, [{"index": 2, "role": "button", "name": "Save"}])
            return Look({**WIN, "title": "Workspace - Saved"}, 1, 2, [{"index": 2, "role": "button", "name": "Save"}, {"index": 3, "role": "label", "name": "Saved"}])

        answers = [
            # Round 1: stray prose + failing step (missing control #99)
            ["Sure, I will click that now:", '{"do":"click","n":99,"what":"Missing"}'],
            # Round 2: recovers and clicks real control #2
            ['{"do":"click","n":2,"what":"Save"}'],
            # Round 3: finishes
            ['{"do":"done"}'],
        ]
        p, hands, _, asked, _, said, actions = _make_harness(next_look, answers)
        orig_click = hands.click

        def mark_saved(node, look, *args):
            orig_click(node, look, *args)
            state[0] = 1

        hands.click = mark_saved
        talk = Talk()
        talk.direct = True
        talk.update("save the file", True)
        p.run(talk, str, next_look())

        self.assertEqual(said, [])
        self.assertEqual(actions, [("click", 2, "Save")])
        self.assertEqual(len(p.did), 2)
        self.assertIsInstance(p.did[0], dict)
        self.assertEqual(p.did[0]["status"], "failed")
        self.assertEqual(p.did[0]["window_id"], 1)
        self.assertEqual(p.did[1]["status"], "ok")
        self.assertIn("title -> Workspace - Saved", p.did[1]["observed_diff"])
        # Follow-up prompts saw both failed and ok structured journal entries.
        self.assertIn("[failed:", asked[1])
        self.assertIn("[ok: title -> Workspace - Saved]", asked[2])

    def test_pure_malformed_response_raises_trouble(self):
        look0 = Look(WIN, 1, 1, [{"index": 1, "role": "button", "name": "OK"}])
        p, _, _, _, _, _, _ = _make_harness(lambda: look0, [["not json at all"]])
        talk = Talk()
        talk.direct = True
        talk.update("do something", True)
        with self.assertRaises(Trouble) as ctx:
            p.run(talk, str, look0)
        self.assertIn("not json at all", str(ctx.exception))

    def test_say_recorded_in_brain_steps_for_followups(self):
        look0 = Look(WIN, 1, 1, [{"index": 1, "role": "label", "name": "Total: 42"}])
        answers = [
            ['{"do":"say","text":"The total is 42."}'],
            ['{"do":"done"}'],
        ]
        p, _, brain, asked, _, said, _ = _make_harness(lambda: look0, answers)
        t1 = Talk()
        t1.direct = True
        t1.update("what is the total", True)
        p.run(t1, str, look0)
        self.assertEqual(said, ["The total is 42."])
        self.assertTrue(any("Said: The total is 42." in what for _, what, _ in brain.steps))

        t2 = Talk()
        t2.direct = True
        t2.update("repeat that", True)
        p.run(t2, str, look0)
        self.assertIn("Said: The total is 42.", asked[-1])

    def test_format_journal_handles_legacy_and_structured(self):
        out = format_journal([
            '{"do":"key","keys":"ctrl+b"}',
            {"step": '{"do":"click","n":3}', "status": "ok", "observed_diff": "title -> Done", "window_id": 1},
            {"step": '{"do":"click","n":9}', "status": "failed", "observed_diff": "That control is gone.", "window_id": 1},
        ])
        self.assertIn('{"do":"key","keys":"ctrl+b"}', out)
        self.assertIn('{"do":"click","n":3} [ok: title -> Done]', out)
        self.assertIn('{"do":"click","n":9} [failed: That control is gone.]', out)

    def test_diff_looks_reports_window_title_focus_and_controls(self):
        l1 = Look(WIN, 1, 1, [{"index": 1, "role": "button", "name": "A", "states": ["showing", "focused"]}])
        s1 = snapshot_summary(l1)
        self.assertEqual(diff_looks(s1, l1), "no visible change")
        l2 = Look(WIN, 1, 2, [
            {"index": 1, "role": "button", "name": "A", "states": ["showing"]},
            {"index": 2, "role": "button", "name": "B", "states": ["showing", "focused"]},
        ])
        d = diff_looks(s1, l2)
        self.assertIn("focus -> B", d)
        self.assertIn("+1/-0 controls", d)
        l3 = Look({**WIN, "id": 9, "title": "Other"}, 9, 3, [])
        self.assertEqual(diff_looks(s1, l3), "window -> Other")


class TestIntentRankedDescribe(unittest.TestCase):
    def test_300_node_ide_spoken_target_survives_truncation(self):
        nodes = [
            {"index": i, "role": "button", "name": f"Action {i}", "bounds": {"x": 10, "y": i * 2, "width": 60, "height": 20}}
            for i in range(1, 290)
        ]
        nodes.append({"index": 290, "role": "button", "name": "Refactor Symbol", "bounds": {"x": 800, "y": 600, "width": 120, "height": 28}})
        nodes.append({"index": 291, "role": "button", "name": "Focused Input", "states": ["showing", "focused"], "bounds": {"x": 400, "y": 300, "width": 100, "height": 28}})
        look = Look(WIN, 1, 1, nodes)

        blind_desc = describe(look, {"windows": []}, limit=140)
        self.assertNotIn("Refactor Symbol", blind_desc)
        self.assertIn("Focused Input", blind_desc)

        ranked_desc = describe(look, {"windows": []}, limit=140, query="please click Refactor Symbol")
        self.assertIn("Refactor Symbol", ranked_desc)
        self.assertIn("Focused Input", ranked_desc)

    def test_cursor_proximity_ranks_nearby_controls_above_distant(self):
        nodes = [
            {"index": i, "role": "button", "name": f"Far {i}", "bounds": {"x": 0, "y": 0, "width": 20, "height": 20}}
            for i in range(1, 200)
        ]
        nodes.append({"index": 205, "role": "button", "name": "Near Pointer", "bounds": {"x": 890, "y": 590, "width": 40, "height": 20}})
        look = Look(WIN, 1, 1, nodes)

        desc = describe(look, {"windows": []}, limit=50, cursor=(900, 600))
        self.assertIn("Near Pointer", desc)


class TestSetOfMarksHook(unittest.TestCase):
    def test_withdrawn_words_during_the_model_reply_cancel_held_and_early_steps(self):
        for step in ('{"do":"key","keys":"ctrl+a"}', '{"do":"scroll","way":"down"}'):
            with self.subTest(step=step):
                look = Look(WIN, 1, "s1", [])
                talk = Talk()
                talk.direct = True
                talk.update("Open Mail then select everything in the view", False)

                def answer():
                    talk.update("Open Mail", True)
                    return [step, '{"do":"done"}']

                p, _, _, prompts, _, _, actions = _make_harness(lambda: look, [answer])
                p.run(talk, lambda words: words.removeprefix("Open Mail").strip(), look)
                self.assertFalse(actions)
                self.assertEqual(len(prompts), 1)

    def test_a_temporarily_empty_remainder_does_not_abandon_the_turn(self):
        look = Look(WIN, 1, "s1", [])
        p, hands, _, prompts, _, _, _ = _make_harness(lambda: look, [['{"do":"done"}']])
        talk = Talk()
        talk.direct = True
        talk.update("Open Mail then find the message from David", False)
        p.needed = lambda *_: talk.update("Open Mail", False) or True
        calls = []

        def tick():
            calls.append(True)
            if len(calls) > 1:
                talk.update("Open Mail then find the message from Dana", True)

        hands.alive = tick
        p.run(talk, lambda words: words.removeprefix("Open Mail").strip(), look)
        self.assertEqual(len(prompts), 1)
        self.assertIn("message from Dana", prompts[0])
        self.assertNotIn("David", prompts[0])

    def test_failed_native_annotation_falls_back_to_one_plain_capture(self):
        import mac

        look = Look(WIN, 1, "s1", [{"index": 41, "role": "button", "name": "Archive"}])
        p, hands, _, prompts, pics, _, _ = _make_harness(lambda: look, [['{"do":"done"}']], see_enabled=True)
        calls = []

        def rpc(method, params):
            calls.append(bool(params["arguments"].get("annotate")))
            if calls[-1]:
                raise KeyError("no marked picture")
            return {"content": [{"type": "image", "data": "plain"}],
                    "structuredContent": {"width": 800, "height": 600, "bounds": {"x": 0, "y": 0, "width": 800, "height": 600}}}

        helper = mac.Hands.__new__(mac.Hands)
        helper.computer = SimpleNamespace(has_param=lambda *_: True, rpc=rpc)
        hands.picture, hands.annotate = helper.picture, helper.annotate
        talk = Talk()
        talk.direct = True
        talk.update("Where is Archive?", True)
        p.run(talk, str, look)
        self.assertEqual(calls, [True, False])
        self.assertEqual(pics, ["plain"])
        self.assertIn('41 button "Archive"', prompts[0])

    def test_native_annotations_take_one_capture_and_keep_the_accessibility_ids(self):
        import mac

        look = Look(WIN, 1, "s1", [{"index": 41, "role": "button", "name": "Archive", "states": ["showing", "sensitive"]}])
        p, hands, _, prompts, pics, _, _ = _make_harness(lambda: look, [['{"do":"done"}']], see_enabled=True)
        calls = []

        def rpc(method, params):
            calls.append(params["arguments"])
            return {"content": [{"type": "image", "data": "marked"}],
                    "structuredContent": {"width": 800, "height": 600, "bounds": {"x": 0, "y": 0, "width": 800, "height": 600}}}

        helper = mac.Hands.__new__(mac.Hands)
        helper.computer = SimpleNamespace(has_param=lambda t, a: (t, a) == ("screenshot", "annotate"), rpc=rpc)
        hands.picture, hands.annotate = helper.picture, helper.annotate
        talk = Talk()
        talk.direct = True
        talk.update("Where is Archive?", True)
        p.run(talk, str, look)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0]["annotate"])
        self.assertEqual(pics, ["marked"])
        self.assertIn('41 button "Archive"', prompts[0])

    def test_text_only_planner_reads_controls_without_capturing_the_window(self):
        look = Look(WIN, 1, "s1", [{"index": 13, "role": "button", "name": "Preview"}])
        p, hands, _, prompts, pics, _, _ = _make_harness(lambda: look, [['{"do":"done"}']], see_enabled=True)
        hands.picture = mock.Mock(wraps=hands.picture)
        p.model.blind = True
        talk = Talk()
        talk.direct = True
        talk.update("Where is Preview?", True)
        p.run(talk, str, look)
        hands.picture.assert_not_called()
        self.assertEqual(pics, [None])
        self.assertIn('13 button "Preview"', prompts[0])

    def test_sparse_nodes_trigger_annotate_before_vlm(self):
        annotated_calls = []

        def annotate(look):
            annotated_calls.append(look.win["id"])
            return View("annotated-som-png", 800, 600, {"x": 0, "y": 0, "w": 1200, "h": 800})

        sparse_look = Look(WIN, 1, 1, [{"index": 1, "role": "button", "name": "Canvas"}])
        self.assertLess(interactive_count(sparse_look), 8)
        p, _, _, asked, sent_pics, _, _ = _make_harness(lambda: sparse_look, [['{"do":"done"}']], see_enabled=True, annotator=annotate)
        talk = Talk()
        talk.direct = True
        talk.update("click the red icon", True)
        p.run(talk, str, sparse_look)

        self.assertEqual(annotated_calls, [1])
        self.assertEqual(sent_pics, ["annotated-som-png"])
        self.assertIn("Set-of-Marks", asked[0])

    def test_dense_nodes_skip_som_until_click_misses(self):
        som_calls = []

        def som(look):
            som_calls.append(len(look.nodes))
            look.picture = View("som-retry-png", 800, 600, {"x": 0, "y": 0, "w": 1200, "h": 800})
            return True

        dense_nodes = [{"index": i, "role": "button", "name": f"Btn {i}"} for i in range(1, 15)]
        dense_look = lambda: Look(WIN, 1, 1, dense_nodes)
        answers = [
            ['{"do":"click","n":2,"what":"Btn 2"}'],  # succeeds with no UI change -> missed click
            ['{"do":"done"}'],
        ]
        p, _, _, asked, sent_pics, _, _ = _make_harness(dense_look, answers, see_enabled=True, annotator=som, annotator_attr="som")
        talk = Talk()
        talk.direct = True
        talk.update("click Btn 2", True)
        p.run(talk, str, dense_look())

        # Round 1: dense & no missed click -> raw screenshot. Round 2: click caused no visible change -> SoM triggered!
        self.assertEqual(len(som_calls), 1)
        self.assertEqual(sent_pics, ["raw-pic", "som-retry-png"])
        self.assertNotIn("Set-of-Marks", asked[0])
        self.assertIn("Set-of-Marks", asked[1])

    def test_maybe_annotate_handles_missing_or_failing_annotator(self):
        look = Look(WIN, 1, 1, [])
        look.picture = View("raw", 100, 100, {"x": 0, "y": 0, "w": 100, "h": 100})
        self.assertFalse(maybe_annotate(look, SimpleNamespace()))
        self.assertFalse(maybe_annotate(look, SimpleNamespace(annotate=lambda _: (_ for _ in ()).throw(RuntimeError("boom")))))

    def test_chrome_only_canvas_skips_som_and_no_visible_change_tag(self):
        som_calls = []
        chrome_nodes = [
            {"index": 1, "role": "push button", "name": "Minimize", "bounds": {"x": 740, "y": 8, "width": 24, "height": 24}},
            {"index": 2, "role": "push button", "name": "Maximize", "bounds": {"x": 770, "y": 8, "width": 24, "height": 24}},
            {"index": 3, "role": "push button", "name": "Close", "bounds": {"x": 800, "y": 8, "width": 24, "height": 24}},
        ]
        canvas_look = lambda: Look({"id": 7, "title": "Blind", "app": "io.softfall.Blind", "x": 0, "y": 0, "w": 840, "h": 520}, 1, 1, chrome_nodes)
        answers = [
            ['{"do":"click","x":170,"y":200,"what":"green circle"}', '{"do":"done"}'],
            ['{"do":"done"}'],
        ]
        p, _, _, asked, _, _, _ = _make_harness(canvas_look, answers, see_enabled=True, annotator=lambda look: som_calls.append(look) or True)
        talk = Talk()
        talk.direct = True
        talk.update("Click the green circle", True)
        p.run(talk, str, canvas_look())
        self.assertEqual(som_calls, [])
        self.assertGreaterEqual(len(asked), 2)
        self.assertNotIn("no visible change", asked[1])

    def test_deferred_early_step_notifies_next_round(self):
        nodes = [{"index": 1, "role": "text", "name": "Country", "states": ["editable"], "bounds": {"x": 10, "y": 80, "width": 200, "height": 30}}]
        look_fn = lambda: Look(WIN, 1, 1, nodes)
        answers = [
            ['{"do":"type","text":"hello there","n":1}'],
            ['{"do":"type","text":"hello there","n":1}', '{"do":"done"}'],
        ]
        p, _, _, asked, _, _, _ = _make_harness(look_fn, answers)
        talk = Talk()
        talk.direct = True
        talk.update("Now put the same text in the", False)

        def fake_settled(t, _left, _base, *_args, **_kw):
            if not t.final:
                t.update("Now put the same text in the country field.", True)
                return False
            return True

        p.settled = fake_settled
        p.run(talk, str, look_fn())
        self.assertGreaterEqual(len(asked), 2)
        self.assertIn("No steps have been run yet", asked[1])


class TestModelPoolIntegration(unittest.TestCase):
    def test_planner_uses_model_pool_when_available_and_closes_cleanly(self):
        events = []

        class FakeModel:
            def __init__(self, idx):
                self.idx = idx
                self.blind = False
                self.reads_only = False

            def up(self):
                return True

            def close(self):
                events.append(("close", self.idx))

        class FakePool:
            def __init__(self, factory):
                self.factory = factory
                self.n = 0
                events.append("pool_init")

            def acquire(self):
                self.n += 1
                events.append(("acquire", self.n))
                return FakeModel(self.n)

            def discard(self, m):
                events.append(("discard", m.idx))

            def close(self):
                events.append("pool_close")

        conf = {**settings.DEFAULTS, "planner": "claude"}
        brain = SimpleNamespace(conf=conf)
        hands = SimpleNamespace()
        p = Planner(hands, brain)
        with mock.patch.object(models, "ModelPool", FakePool, create=True):
            p.connect()
            first = p.model
            self.assertEqual(first.idx, 1)
            # Rotate -> 0ms standby acquire, old discarded via pool.
            p.connect()
            second = p.model
            self.assertEqual(second.idx, 2)
            # Switch planner -> old pool closed, new pool created.
            conf["planner"] = "codex"
            p.connect()
            third = p.model
            self.assertEqual(third.idx, 1)
            p.close()

        self.assertIn("pool_init", events)
        self.assertIn(("discard", 1), events)
        self.assertIn(("discard", 2), events)
        self.assertIn("pool_close", events)


class TestSpeculativeEarlyGuard(unittest.TestCase):
    def test_speculative_early_only_permits_open_and_scroll(self):
        look = Look(WIN, 1, 1, [{"index": 1, "role": "button", "name": "Next", "bounds": {"x": 0, "y": 0, "width": 50, "height": 20}}])
        self.assertTrue(Planner.early({"do": "open", "app": "calculator"}, look, "open calculator and add", speculative=True))
        self.assertTrue(Planner.early({"do": "scroll", "way": "down"}, look, "scroll down and read", speculative=True))
        self.assertFalse(Planner.early({"do": "click", "n": 1, "what": "Next"}, look, "click next and continue", speculative=True))
        self.assertFalse(Planner.early({"do": "type", "text": "hello world"}, look, "type hello world and more words here", speculative=True))
        self.assertFalse(Planner.early({"do": "key", "keys": "ctrl+s"}, look, "save it now", speculative=True))
        self.assertFalse(Planner.early({"do": "url", "url": "example.com"}, look, "go to example.com and search", speculative=True))


if __name__ == "__main__":
    unittest.main()
