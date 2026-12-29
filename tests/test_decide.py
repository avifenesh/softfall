"""Pass or hold, against stand-ins and a server of our own."""

import http.server
import json
import queue
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "softfall"))
import brain
import decide
import gate
import models
import settings
from hands import Look
from intent import Intent
from models import Trouble
from planner import Planner, Talk


def conf(**mine):
    return {**settings.DEFAULTS, "planner": "claude", **{k: v for k, v in mine.items() if k != "decider"}, "decider": {**settings.DEFAULTS["decider"], **mine.get("decider", {})}}


class Choosing(unittest.TestCase):
    def test_the_cheapest_of_the_same_account_is_the_default(self):
        self.assertEqual(decide.chosen(conf()), ("claude", {"command": [], "model": "haiku", "effort": "low"}))
        self.assertEqual(decide.chosen(conf(decider={"use": "same"})), decide.chosen(conf()))
        self.assertEqual(decide.chosen(conf(planner="openai"))[1]["model"], settings.DEFAULTS["openai"]["model"])
        # At another address nobody knows what is cheap, so it stays with the model that is set.
        other = {**settings.DEFAULTS["openai"], "url": "https://example.com/v1", "model": "big"}
        self.assertEqual(decide.chosen(conf(planner="openai", openai=other))[1]["model"], "big")

    def test_any_endpoint_and_off(self):
        self.assertIsNone(decide.chosen(conf(decider={"use": "off"})))
        planner = {**settings.DEFAULTS["openai"], "key_env": "PLANNER_KEY", "extra": {"a": 1}}
        name, got = decide.chosen(conf(openai=planner, decider={"use": "openai", "url": "http://127.0.0.1:9/v1", "model": "tiny"}))
        self.assertEqual((name, got["url"], got["model"], got["key_env"], got["extra"]), ("openai", "http://127.0.0.1:9/v1", "tiny", "", {}))

    def test_a_wrong_choice_is_told(self):
        with tempfile.TemporaryDirectory() as d:
            was, settings.path = settings.path, Path(d) / "s.toml"
            try:
                settings.path.write_text('[decider]\nuse = "nobody"\n')
                self.assertRaisesRegex(settings.Wrong, "decider.use", settings.load)
            finally:
                settings.path = was


class Asking(unittest.TestCase):
    def test_a_resettable_guard_only_needs_a_spare_at_rotation(self):
        guard = decide.Decider(SimpleNamespace(conf=conf(), log=lambda *_, **__: None))
        self.addCleanup(guard.close)
        created = []

        def start(*_):
            model = SimpleNamespace(up=lambda: True, ask=lambda *_: ["pass"], forget=mock.Mock(), close=lambda: None)
            created.append(model)
            return model

        with mock.patch.object(decide, "connect", start):
            guard.connect()
            for _ in range(11):
                self.assertTrue(guard.ask("scroll", lambda: None))
            self.assertIsNone(guard.pool._warm_thread)
            self.assertEqual(created, [guard.model])
            self.assertEqual(created[0].forget.call_count, 11)
            self.assertTrue(guard.ask("scroll", lambda: None))
            self.assertIs(guard.model, created[1])
            self.assertEqual(len(created), 2)

    def test_resumed_speech_does_not_make_the_request_wait_for_a_new_guard(self):
        guard = decide.Decider(SimpleNamespace(conf=conf(), log=lambda *_, **__: None))
        self.addCleanup(guard.close)
        created, spare = [], threading.Event()

        def ask(*_):
            self.assertTrue(spare.wait(2))
            raise decide.Stopped

        def start(*_):
            model = SimpleNamespace(up=lambda: True, warm=lambda: None, ask=ask, forget=lambda: None, close=lambda: None,
                                    thread=threading.current_thread())
            created.append(model)
            if len(created) == 2:
                spare.set()
            return model

        with mock.patch.object(decide, "connect", start):
            guard.connect()
            self.assertEqual(len(created), 1)  # nothing extra until a decision is under way
            with self.assertRaises(decide.Stopped):
                guard.ask("find the", lambda: None, preview=True)
        self.assertIs(guard.model, created[1])
        self.assertIsNot(created[1].thread, threading.current_thread())

    def test_planner_only_prepares_a_replacement_while_answering(self):
        planner = Planner(SimpleNamespace(alive=lambda: None), SimpleNamespace(conf=conf()))
        self.addCleanup(planner.close)
        created, ready = [], threading.Event()

        def answer(*_):
            self.assertTrue(ready.wait(2))
            yield "done"

        def start(*_):
            model = SimpleNamespace(up=lambda: True, warm=lambda: None, ask=answer, close=lambda: None)
            created.append(model)
            if len(created) == 2:
                ready.set()
            return model

        with mock.patch.object(models, "make", start):
            planner.connect()
            self.assertIsNone(planner.pool._warm_thread)
            self.assertEqual(created, [planner.model])
            self.assertEqual(list(planner.answer("scroll", None)), ["done"])
            planner.connect()
            self.assertIs(planner.model, created[1])
            self.assertIsNone(planner.pool._warm_thread)
            self.assertEqual(len(created), 2)

    def decider(self, answer):
        said = []
        out = decide.Decider(SimpleNamespace(conf=conf(), log=lambda *_, **__: None, say=said.append))
        out.connect = lambda: None
        out.model = SimpleNamespace(ask=answer, up=lambda: True)
        return out, said

    def test_a_missing_program_is_told_once_not_twice(self):
        """With the planner's own program gone, the planner says it when it is needed. One chosen for this job says it here."""
        def gone(*_):
            raise Trouble("It isn’t installed.")

        for use, count in (("same", 0), ("codex", 1)):
            said = []
            with mock.patch.object(decide, "connect", gone):
                decide.Decider(SimpleNamespace(conf=conf(decider={"use": use}), log=lambda *_, **__: None, say=said.append)).connect()
            self.assertEqual(len(said), count, use)

    def test_words(self):
        for word, want in (("pass", True), ("Hold.", False), ("I cannot say", True)):
            self.assertIs(self.decider(lambda *_, word=word: [word])[0].ask("x", lambda: None), want, word)

    def test_http_guard_drops_the_previous_picture_and_words(self):
        requests = []
        out, _ = self.decider(None)
        model = out.model = models.OpenAI("openai", settings.DEFAULTS["openai"], decide.SYSTEM)
        self.addCleanup(model.close)

        def respond(events, plain, seen, *_):
            requests.append(seen or plain)
            events.put({"choices": [{"delta": {"content": "hold"}}]})
            events.put({"end": True})

        model.fetch = respond
        out.ask("WAIT FOR: Done\n\nPrivate title", lambda: None, "cGlj")
        out.ask("SPEECH SO FAR: open the", lambda: None)
        self.assertEqual(len(requests), 2)
        self.assertIn("Private title", str(requests[0]))
        self.assertNotIn("Private title", str(requests[1]))
        self.assertNotIn("cGlj", str(requests[1]))
        # A single image was too large. The model still accepts smaller ones.
        model.blind = True
        model.reads_only = False
        model.forget()
        out.ask("WAIT FOR: Visible", lambda: None, "c21hbGw=")
        self.assertIn("c21hbGw=", str(requests[-1]))
        model.blind = model.reads_only = True
        model.forget()
        self.assertTrue(model.blind)

    def test_a_broken_one_lets_everything_through_and_says_so_once(self):
        def broken(*_):
            raise Trouble("Not reachable.")

        out, said = self.decider(broken)
        self.assertTrue(out.ask("x", lambda: None) and out.ask("x", lambda: None))
        self.assertEqual(len(said), 1)

    def test_a_key_without_an_address_is_not_sent_to_a_decision_model(self):
        self.assertEqual(decide.chosen(conf(decider={"use": "systemone", "key_env": "OPENAI_API_KEY"}))[1]["key_env"], "")
        self.assertEqual(decide.chosen(conf(decider={"use": "systemone", "url": "https://a.example/v1", "key_env": "A"}))[1]["key_env"], "A")

    def test_a_decision_model_behind_an_address(self):
        got = []

        class Server(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                out = json.dumps({"answers": {"next": {"type": "choice", "choice": "hold"}}}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *_):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        name, mine = decide.chosen(conf(decider={"use": "systemone", "url": f"http://127.0.0.1:{server.server_port}/v1", "model": "small"}))
        model = models.connect({"planner": name, name: mine}, decide.SYSTEM)
        with mock.patch("settings.key", lambda _: ""):
            self.assertEqual([*model.ask("SPEECH SO FAR: open the", lambda: None)], ["hold"])
            self.assertEqual([*model.ask("WAIT FOR: it is done\n\nWorking", lambda: None)], ["hold"])
        server.shutdown()
        server.server_close()
        (path, first), (_, second) = got
        self.assertEqual((path, first["model"], first["state"], second["state"]), ("/v1/systemone", "small", "open the", "Working"))
        self.assertIn("it is done", second["questions"]["next"]["instructions"])

    def test_a_slow_one_is_not_waited_for(self):
        def slow(_, alive, __):
            while True:
                alive()
                time.sleep(0.01)

        self.assertTrue(self.decider(slow)[0].ask("x", lambda: None, longest=0.05))

    def test_sf24_stopped_reconnects_cleanly_without_leaking_open_turn(self):
        from hands import Stopped

        closed, reconnected, said = [], [], []

        class StubModel(models.Model):
            def __init__(self):
                super().__init__("claude", {}, "")

            def send(self, message, picture):
                pass

            def piece(self, alive):
                alive()
                return ""

            def close(self):
                closed.append(self.open_turn)
                self.open_turn = False

        out = decide.Decider(SimpleNamespace(conf=conf(), log=lambda *_, **__: None, say=said.append))
        model = StubModel()
        out.model = model

        def reconnect():
            reconnected.append(1)
            if out.model:
                out.model.close()
                out.model = None

        out.connect = reconnect
        with self.assertRaises(Stopped):
            out.ask("WAIT FOR: done", lambda: (_ for _ in ()).throw(Stopped()))
        self.assertEqual(reconnected, [1])
        self.assertEqual(closed, [True])  # open_turn was True when interrupted and closed cleanly
        self.assertEqual(said, [])  # Stopped is not reported as a broken model


class Speech(unittest.TestCase):
    def test_what_was_held_is_not_told_to_the_planner_later(self):
        planner = Planner(SimpleNamespace(), SimpleNamespace())
        planner.model, fresh = SimpleNamespace(up=lambda: True), []
        planner.connect = lambda: fresh.append(1)
        talk = Talk()
        talk.update("My sister is getting divorced.", True)
        planner.steps = lambda *_: None
        planner.run(talk, str, None)
        self.assertEqual((planner.task.asks, fresh), ({}, []))
        planner.steps = lambda *_: planner.__dict__.update(asked=True)
        planner.run(talk, str, None)
        self.assertEqual((planner.task.asks, fresh), ({}, [1]))  # the planner left it alone
        planner.steps = lambda *_: planner.__dict__.update(asked=True, took=True)
        planner.run(talk, str, None)
        self.assertEqual((len(planner.task.asks), fresh), (1, [1, 1]))

    def plan(self, text, final, words, doubt=True, then=None, direct=False):
        """How often the planner and the deciding model are asked."""
        gated, planned = [], []
        look = Look({"id": 1, "title": "Page", "app": "Browser"}, 1, 1, [], None)

        def decided(text, *_):
            gated.append(text)
            if then:
                talk.update(then, True)
            return words.pop(0)

        brain = SimpleNamespace(conf={"behavior": {"see": False, "instructions": ""}}, log=lambda *_, **__: None, held=lambda _: None, accepted=lambda: None, see=lambda: look, lit=lambda *_, **__: None, preview=lambda _: None, fresh=SimpleNamespace(clear=lambda: None), say=lambda _: None, steps=[], decider=SimpleNamespace(ask=decided))
        planner = Planner(SimpleNamespace(alive=lambda: None, apps={}, desk={"windows": []}, pause=lambda _: None), brain)
        planner.model = SimpleNamespace(ask=lambda text, *_: planned.append(text) or ['{"do":"done"}'])
        talk = Talk()
        talk.update(text, final)
        talk.doubt, talk.direct = doubt, direct
        planner.steps(talk, str, look)
        return gated, planned

    def test_other_talk_never_reaches_the_planner(self):
        gated, planned = self.plan("Yeah, so then he went home.", True, [False])
        self.assertEqual((len(gated), len(planned)), (1, 0))

    def test_a_clear_request_is_not_checked(self):
        gated, planned = self.plan("Open the settings of the page.", True, [], doubt=False)
        self.assertEqual((len(gated), len(planned)), (0, 1))

    def test_clear_final_supersedes_a_slow_partial_check_only_for_a_known_speaker(self):
        finished = "Can you put the word apricot in the note and save it?"
        self.assertTrue(gate.certain(finished, "smart"))
        for who, text, expect in (("known", finished, True), ("", finished, False), ("known", "Can you bring water?", False)):
            talk = Talk()
            talk.doubt = True
            talk.update("Can you put the word apricot in the world?", False)
            waited, accepted = [], []

            def decide_partial(message, alive):
                talk.who = who
                talk.update(text, True)
                alive()
                waited.append(message)
                return False

            brain = SimpleNamespace(conf={"voice": {"attention": "smart"}}, accepted=lambda: accepted.append(1),
                                    log=lambda *a, **kw: None, decider=SimpleNamespace(ask=decide_partial))
            planner = Planner(SimpleNamespace(alive=lambda: None), brain)
            self.assertEqual(planner.needed(talk.text, False, False, talk, []), expect)
            self.assertEqual((bool(waited), bool(accepted)), (not expect, expect))

    def test_half_a_sentence_waits_for_the_rest(self):
        gated, planned = self.plan("Open the", False, [False], doubt=False, then="Open the settings of this page.")
        self.assertEqual((len(gated), len(planned)), (1, 1))
        self.assertIn("settings of this page", planned[0])

    def test_the_planner_gets_corrections_that_arrived_during_the_decision(self):
        final = "Put apricot in the note and save it."
        gated, planned = self.plan("Put apricot in the nose.", False, [True], then=final)
        self.assertEqual((len(gated), len(planned)), (1, 1))
        self.assertIn("The whole request", planned[0])
        self.assertIn(final, planned[0])
        self.assertNotIn("nose", planned[0])

    def test_a_guard_decision_just_before_the_end_uses_the_final_transcript(self):
        for cue, expect_final in (("ending", True), ("updated", True), ("lower", True), ("shorter", True), ("expired", False), ("resumed", False), ("none", False)):
            with self.subTest(cue=cue):
                talk, asked, waits = Talk(), [], []
                talk.update("Put apricot in the nose", False)
                final = "Put apricot in the note and save it."
                rec = brain.Brain.__new__(brain.Brain)
                rec.talk, rec.unread, rec.who = talk, None, None
                rec.busy, rec.holding, rec.conf = True, False, {}

                def hear(text, final, who):
                    talk.who = who
                    talk.update(text, final)

                rec.hear = hear

                def decide(*_):
                    latest = {"t": "partial", "text": final, "who": "known", "quiet": True, "pause_ms": 256, "over": 0.93}
                    if cue != "none":
                        latest["final_due"] = time.monotonic() + (-1 if cue == "expired" else 0.12)
                    rec.take(latest)
                    if cue == "shorter":
                        # Buffered frames can be processed faster than real time.
                        rec.take({**latest, "pause_ms": 512, "final_due": time.monotonic() - 0.01})
                    if cue == "resumed":
                        rec.take({"t": "partial", "text": final + " Then", "who": "known"})
                    return True

                def pause(seconds):
                    waits.append(seconds)
                    if cue in ("updated", "lower") and len(waits) == 1:
                        # A lower score may remove the fast end signal without new speech.
                        poll = {"t": "partial", "text": final, "who": "known", "quiet": True, "pause_ms": 384, "over": 0.68}
                        if cue == "updated":
                            poll.update(over=0.91, final_due=time.monotonic() + 0.09)
                        rec.take(poll)
                        return
                    talk.update(final, True)

                def respond(prompt, *_):
                    asked.append(prompt)
                    talk.update(final, True)
                    return ['{"do":"done"}']

                look = Look({"id": 1, "title": "Note", "app": "Editor"})
                hands = SimpleNamespace(alive=lambda: None, apps={}, desk={"windows": []}, pause=pause)
                host = SimpleNamespace(conf=conf(behavior={"see": False, "instructions": ""}), decider=SimpleNamespace(ask=decide),
                                       accepted=lambda: None, lit=lambda *_, **__: None, log=lambda *_, **__: None, steps=[])
                planner = Planner(hands, host)
                planner.model = SimpleNamespace(ask=respond)
                planner.steps(talk, str, look)
                self.assertEqual(bool(waits), expect_final)
                self.assertEqual("The whole request" in asked[0], expect_final)
                self.assertNotIn("nose", asked[0])
                if expect_final:
                    self.assertEqual(len(asked), 1)
                    self.assertIn(final, asked[0])

    def test_partial_guard_gets_completed_actions_without_typed_text_or_window_changes(self):
        seen = []
        brain = SimpleNamespace(decider=SimpleNamespace(ask=lambda text, *_: seen.append(text) or False))
        planner = Planner(SimpleNamespace(alive=lambda: None), brain)
        did = [{"step": '{"do":"type","text":"Personal draft"}', "status": "ok", "observed_diff": "window -> Dana"},
               {"step": '{"do":"click","what":"Unsent"}', "status": "failed"}]
        planner.needed("then scroll", False, False, Talk(), did)
        self.assertEqual(seen, ["SPEECH SO FAR: then scroll\nDone already: type"])

    def test_said_to_softfall_it_goes_straight_to_the_planner(self):
        gated, planned = self.plan("and a bit lower", True, [], direct=True)
        self.assertEqual((len(gated), len(planned)), (0, 1))
        talk = Talk()
        talk.direct = True
        self.assertTrue(Planner(SimpleNamespace(), SimpleNamespace()).needed("and a bit", False, False, talk, []))

    def hears(self, text, ago, who=None, asked=0.0):
        """What becomes of a finished sentence, that many seconds after the last request."""
        out = brain.Brain.__new__(brain.Brain)
        out.close_target = ""
        jobs = []
        out.__dict__.update(watches=[], glancing=False, yielded=False, turn=0, deaf=False, carry="", keep=0, heard="", whose=None, asked=asked, wanted="", short=False, clear_now=False, stray=False, awaits=False, hears=True, shell=SimpleNamespace(send=lambda **_: None), spoke=0.0, shown="", showing=False, board=threading.Lock(), hush=0.0, took=-1e9, lost=("", 0.0), busy=False, holding=False, jobs=queue.Queue(), intent=Intent(), talk=Talk(), muted=False, vouched=(0, False))
        out.conf, out.acted = conf(), time.monotonic() - ago
        out.unfinished, out.do, out.note = (lambda *_, **__: False), (lambda job, talk: jobs.append(talk)), (lambda *_: None)
        out.hear(text, True, who)
        return jobs

    def test_after_a_request_the_planner_hears_everything_for_a_while(self):
        other = "Yeah, so then he went home."
        self.assertEqual(self.hears(other, 600), [])
        self.assertEqual([(t.direct, t.doubt) for t in self.hears(other, 20)], [(True, False)])
        self.assertEqual(self.hears(other, 20, who=""), [])  # a stranger stays out
        self.assertEqual(self.hears(other, 20, asked=time.monotonic()), [])  # a question on screen stays
        self.assertEqual([(t.direct, t.doubt) for t in self.hears("Softfall, what is this", 600)], [(True, False)])

    def test_certain(self):
        self.assertTrue(gate.certain("Softfall, the thing we said", "smart"))
        self.assertTrue(gate.certain("remember that I use Thunderbird", "smart"))
        self.assertFalse(gate.certain("he told me when he was leaving", "smart"))


if __name__ == "__main__":
    unittest.main()
