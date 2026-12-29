"""Settings, keys, both API shapes and what may run before the sentence ends, against stand-ins."""

import gc
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
import unittest.mock
import urllib.error
import warnings
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "softfall"))
import computer
import doctor
import gate
import models
import settings
from hands import Look
from planner import Planner, Talk, describe, meant

STEPS = ['{"do":"open",', '"app":"files"}\n{"do":', '"done"}']


class Stand(BaseHTTPRequestHandler):
    seen, blind, busy, why = [], False, False, ""

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.seen.append((self.path, dict(self.headers), body))
        if self.path.startswith("/moved"):
            self.send_response(302)
            self.send_header("Location", "/v1/chat/completions")
            self.end_headers()
            return
        if self.busy:
            self.send_response(429)
            self.end_headers()
            self.wfile.write(b"insufficient_quota")
            return
        if self.blind and "image" in json.dumps(body["messages"]):
            self.send_response(400)
            self.end_headers()
            self.wfile.write(self.why.encode())
            return
        self.send_response(200)
        self.end_headers()
        for text in STEPS:
            e = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}} if "/messages" in self.path else {"choices": [{"delta": {"content": text}}]}
            self.wfile.write(b"data: " + json.dumps(e).encode() + b"\n\n")
        if not self.path.startswith("/cut"):
            self.wfile.write(b'data: {"type": "message_stop"}\n\n' if "/messages" in self.path else b"data: [DONE]\n\n")

    def log_message(self, *_):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        settings.path = Path(self.dir.name) / "settings.toml"


class Apis(Base):
    def setUp(self):
        super().setUp()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Stand)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        Stand.seen, Stand.blind, Stand.busy = [], False, False
        os.environ["SOFTFALL_TEST_KEY"] = "not-a-real-key"

    def model(self, name, base="/v1"):
        conf = {**settings.load(), "planner": name}
        conf[name] = {**conf[name], "url": f"http://127.0.0.1:{self.server.server_port}{base}", "key_env": "SOFTFALL_TEST_KEY", "model": "some"}
        return models.connect(conf, "rules")

    def ask(self, model, picture=None):
        return [json.loads(x)["do"] for x in model.ask("hello", lambda: None, picture)]

    def test_openai(self):
        m = self.model("openai")
        self.assertEqual(self.ask(m, "cGlj"), ["open", "done"])
        self.assertEqual(self.ask(m), ["open", "done"])
        (path, head, body), (_, _, second) = Stand.seen
        self.assertEqual((path, head["Authorization"]), ("/v1/chat/completions", "Bearer not-a-real-key"))
        self.assertEqual(body["messages"][1]["content"][1]["image_url"]["url"], "data:image/jpeg;base64,cGlj")
        self.assertEqual([x["role"] for x in second["messages"]], ["system", "user", "assistant", "user"])

    def test_anthropic(self):
        m = self.model("anthropic")
        self.assertEqual(self.ask(m, "cGlj"), ["open", "done"])
        self.assertEqual(self.ask(m), ["open", "done"])
        (path, head, body), (_, _, second) = Stand.seen
        self.assertEqual((path, {k.lower(): v for k, v in head.items()}["x-api-key"], body["system"][0]["text"]), ("/v1/messages", "not-a-real-key", "rules"))
        self.assertEqual(body["messages"][0]["content"][1]["source"]["data"], "cGlj")
        self.assertEqual([x["role"] for x in second["messages"]], ["user", "assistant", "user"])

    def test_an_answer_that_breaks_off_is_not_a_whole_one(self):
        with self.assertRaisesRegex(models.Trouble, "broke off"):
            self.ask(self.model("openai", "/cut"))

    def test_a_model_without_eyes_still_answers(self):
        Stand.blind = True
        m = self.model("local")
        self.assertEqual(self.ask(m, "cGlj"), ["open", "done"])
        self.assertEqual(self.ask(m, "cGlj"), ["open", "done"])
        self.assertEqual(len(Stand.seen), 3)

    def test_only_a_model_that_says_so_is_remembered_as_blind(self):
        Stand.blind = True
        for Stand.why, blind in (
            ("this model does not support image input", True),
            ("image input is not supported - hint: provide the mmproj", True),
            ("No endpoints found that support image input", True),
            ("At most 0 image(s) may be provided, see --limit-mm-per-prompt", True),
            ("image_url is only supported by certain models", True),
            ("some-model is not a multimodal model", True),
            ("image too large", False),
            ("failed to load image", False),
            ("You uploaded an unsupported image", False),
            ("internal error", False),
        ):
            m = self.model("local")
            self.assertEqual(self.ask(m, "cGlj"), ["open", "done"])
            self.assertEqual((m.blind, m.reads_only), (True, blind), Stand.why)

    def test_a_busy_model_keeps_its_eyes(self):
        m, Stand.busy = self.model("local"), True
        with self.assertRaisesRegex(models.Trouble, "insufficient_quota"):
            self.ask(m, "cGlj")
        self.assertFalse(m.blind)
        self.assertEqual(len(Stand.seen), 1)

    def test_the_key_does_not_follow_a_redirect(self):
        with self.assertRaises(models.Trouble):
            self.ask(self.model("openai", "/moved"))
        self.assertEqual(len(Stand.seen), 1)

    def test_no_key_over_plain_http(self):
        m = self.model("openai")
        m.conf["url"] = "http://example.com/v1"
        with self.assertRaisesRegex(models.Trouble, "https"):
            self.ask(m)

    def test_uppercase_https_allows_key(self):
        m = self.model("openai")
        m.conf["url"] = "HTTPS://api.openai.com/v1"
        self.assertEqual(m.headers()["Authorization"], "Bearer not-a-real-key")
        m.conf["url"] = "HTTP://api.openai.com/v1"
        with self.assertRaisesRegex(models.Trouble, "https"):
            m.headers()
        seen = []
        with unittest.mock.patch.object(models, "look", side_effect=lambda url, secret="": seen.append((url, secret)) or {"name": "A", "url": url, "model": "m", "locked": False, "models": ["m"]}):
            models.serving({**settings.DEFAULTS["local"], "url": "HTTPS://example.com/v1", "model": "m"}, "tok")
            models.serving({**settings.DEFAULTS["local"], "url": "HTTP://example.com/v1", "model": "m"}, "tok")
        self.assertEqual(seen, [("HTTPS://example.com/v1", "tok"), ("HTTP://example.com/v1", "")])


class File(Base):
    def test_a_comment_behind_a_value_stays(self):
        settings.path.write_text('[voice]\npause = 0.8  # Dana needs longer\nmodel = "a # b"\n')
        settings.save("voice.pause", 0.6)
        self.assertIn("pause = 0.6  # Dana needs longer", settings.path.read_text())

    def test_a_value_of_several_lines(self):
        settings.path.write_text('[behavior]\ninstructions = """\nCall me Avi.\n[pace = 3]\n# not a comment\n"""  # mine\nhold_words = [\n  "merge",  # work\n]\npace = "fast"\n\n[orb]\ncaptions = false\n')
        settings.save("behavior.pace", "balanced")
        settings.save("behavior.hold", 5.0)
        self.assertIn("[pace = 3]", settings.load()["behavior"]["instructions"])
        settings.save("behavior.instructions", "Short answers.\n[please]")
        settings.save("behavior.hold_words", ["deploy"])
        got = settings.load()
        self.assertEqual((got["behavior"]["instructions"], got["behavior"]["hold_words"], got["behavior"]["pace"], got["behavior"]["hold"], got["orb"]["captions"]), ("Short answers.\n[please]", ["deploy"], "balanced", 5.0, False))
        self.assertIn("# mine", settings.path.read_text())

    def test_odd_characters_do_not_block_the_next_save(self):
        for odd in ("\u2028", "\x85", "\x7f", "\x0c", "\r"):
            settings.save("behavior.instructions", f"one{odd}two")
            settings.save("behavior.pace", "fast")
            self.assertEqual(settings.load()["behavior"]["instructions"], f"one{odd}two")

    def test_the_file_keeps_its_rights_and_its_place(self):
        real = settings.path.with_name("elsewhere.toml")
        real.write_text("")
        real.chmod(0o600)
        settings.path.symlink_to(real)
        settings.save("behavior.pace", "fast")
        self.assertTrue(settings.path.is_symlink())
        self.assertEqual((real.stat().st_mode & 0o777, settings.load()["behavior"]["pace"]), (0o600, "fast"))

    def test_change_keeps_the_rest(self):
        settings.path.write_text('# mine\nplanner = "local"  # at home\n\n[local]\n# the big one\nmodel = "a"\n\n[voice]\npause = 0.4\n')
        settings.save("local.model", 'b "x"')
        settings.save("planner", "codex")
        settings.save("local.url", "http://127.0.0.1:1/v1")
        settings.save("orb.position", "bottom")
        settings.save("behavior.hold_words", ["merge", "ship it"])
        got = settings.load()
        self.assertEqual((got["planner"], got["local"]["model"], got["local"]["url"]), ("codex", 'b "x"', "http://127.0.0.1:1/v1"))
        self.assertEqual((got["voice"]["pause"], got["orb"]["position"], got["behavior"]["hold_words"]), (0.4, "bottom", ["merge", "ship it"]))
        with self.assertRaisesRegex(settings.Wrong, "safe word"):
            settings.save("behavior.safe_word", "Yeah.")
        for word in ("Stop", "Hold on.", "Basta", "espera", "Ne"):  # they end a question
            with self.assertRaises(settings.Wrong):
                settings.save("behavior.safe_word", word)
        self.assertEqual(settings.load()["behavior"]["safe_word"], "")
        settings.save("behavior.safe_word", "blue whale")
        self.assertEqual(settings.load()["behavior"]["safe_word"], "blue whale")
        self.assertIn("# mine", settings.path.read_text())
        self.assertIn("# the big one", settings.path.read_text())

    def test_first_change_makes_the_file(self):
        settings.save("voice.pause", 0.7)
        settings.save("planner", "pi")
        self.assertEqual((settings.load()["voice"]["pause"], settings.load()["planner"]), (0.7, "pi"))

    def test_mistakes_are_named(self):
        for text, word in (('planner = "clade"', "planner"), ("[voice]\npause = true", "voice.pause"), ("[voice]\npuase = 1", "puase"), ("oops", "settings.toml")):
            settings.path.write_text(text)
            with self.assertRaisesRegex(settings.Wrong, word):
                settings.load()

    def test_every_setting_refuses_what_it_cannot_use(self):
        names = [(t, k) for t, v in settings.DEFAULTS.items() if isinstance(v, dict) for k in v] + [("", "planner")]
        for table, key in names:
            name = f"{table}.{key}".strip(".")
            default = settings.DEFAULTS[table][key] if table else settings.DEFAULTS[key]
            settings.save(name, default)  # what it starts with is always fine
            wrong = [None, [1]] + ([True, "1"] if isinstance(default, (int, float)) and not isinstance(default, bool) else ["yes"] if isinstance(default, (bool, list, dict)) else [3])
            if name in settings.RANGES:
                low, high = settings.RANGES[name]
                settings.save(name, low)
                settings.save(name, high)
                wrong += [low - 0.01, high + 1, float("nan")]
            if name in settings.CHOICES:
                for each in settings.CHOICES[name]:
                    settings.save(name, each)
                wrong += ["nonsense"]
            if key == "url":
                wrong += ["example.com", "ftp://example.com", "https://", "http://a b"]
            for value in wrong:
                before = settings.path.read_text()
                with self.subTest(name=name, value=value), self.assertRaises(settings.Wrong):
                    settings.save(name, value)
                self.assertEqual(settings.path.read_text(), before)
        settings.load()

    def test_what_the_windows_offer_is_allowed(self):
        """Every slider and every list in both windows stays inside what the settings take."""
        root = Path(settings.__file__).resolve().parents[1]
        found = re.findall(r'self\.scale\("([\w.]+)", ([\d.]+), ([\d.]+)', (root / "softfall/window.py").read_text())
        mac = re.findall(r'name: "([\w.]+)", range: ([\d.]+)\.\.\.([\d.]+)', (root / "mac/Sources/Settings.swift").read_text())
        self.assertEqual({n for n, _, _ in found}, set(settings.RANGES))
        self.assertEqual(sorted(found), sorted(mac))
        for name, low, high in found:
            least, most = settings.RANGES[name]
            self.assertTrue(least <= float(low) < float(high) <= most, name)

    def test_start_over_keeps_the_old_file(self):
        settings.save("planner", "pi")
        settings.reset()
        self.assertEqual(settings.load(), settings.DEFAULTS)
        self.assertIn("pi", settings.path.with_suffix(".toml.old").read_text())

    def test_punctuation_only_safe_word_is_rejected(self):
        for bad in ("!!!", "...", "   ", "---", "'''", "+++", "___", ",.?!"):
            with self.subTest(bad=bad), self.assertRaisesRegex(settings.Wrong, "safe word"):
                settings.save("behavior.safe_word", bad)
            settings.path.write_text(f'[behavior]\nsafe_word = {json.dumps(bad)}\n')
            with self.subTest(load=bad), self.assertRaisesRegex(settings.Wrong, "safe word"):
                settings.load()
        settings.path.write_text('[behavior]\nsafe_word = "שלום"\n')
        self.assertEqual(settings.load()["behavior"]["safe_word"], "שלום")

    def test_found_key_requires_zero_exit(self):
        bad_cmd = [sys.executable, "-c", "print('login expired'); raise SystemExit(1)"]
        ok_cmd = [sys.executable, "-c", "print('secret-token')"]
        conf = {**settings.DEFAULTS["openai"], "key_cmd": bad_cmd}
        self.assertEqual(settings.found_key(conf), ("", "key_cmd"))
        self.assertEqual(settings.key(conf), "")
        self.assertEqual(settings.found_key({**conf, "key_cmd": ok_cmd}), ("secret-token", "key_cmd"))
        # Keyring CLI non-zero exit with stdout must not be treated as a key.
        fake = subprocess.CompletedProcess(["security"], 1, stdout="err: item not found\n", stderr="")
        with unittest.mock.patch("subprocess.run", return_value=fake), unittest.mock.patch.dict("os.environ", {}, clear=False):
            os.environ.pop("OPENAI_API_KEY", None)
            self.assertEqual(settings.found_key(settings.DEFAULTS["openai"]), ("", ""))

    def test_address_and_save_key_reject_unsafe_hosts(self):
        for bad in ('https://x"-a"y/v1', "https://x'y/v1", r"https://x\y/v1", "https://a b/v1", "https://a\nb/v1", "https://a\x00b/v1"):
            with self.subTest(bad=bad):
                self.assertFalse(settings.address(bad))
                with unittest.mock.patch("subprocess.run") as run:
                    for mac in (True, False):
                        with unittest.mock.patch.object(settings, "MAC", mac):
                            self.assertFalse(settings.save_key({"url": bad}, "tok"))
                    run.assert_not_called()
        for ok in ("HTTPS://api.openai.com/v1", "https://api.openai.com/v1", "http://[::1]:8080/v1"):
            self.assertTrue(settings.address(ok), ok)
        with unittest.mock.patch.object(settings, "MAC", True), unittest.mock.patch("subprocess.run") as run:
            self.assertFalse(settings.save_key({"url": "https://api.openai.com/v1"}, "tok\x00bad"))
            run.assert_not_called()

    def test_save_replaces_subtables_and_dotted_keys(self):
        settings.path.write_text(
            '[local]\nmodel = "x"\n\n[local.extra]\ntemperature = 0\n\n'
            '[local.extra.chat_template_kwargs]\nenable_thinking = false\n\n'
            '# How it listens.\n[voice]\npause = 0.4\n'
        )
        settings.save("local.extra", {"temperature": 0.5})
        got = settings.load()
        self.assertEqual(got["local"]["extra"], {"temperature": 0.5})
        self.assertEqual((got["local"]["model"], got["voice"]["pause"]), ("x", 0.4))
        self.assertIn("# How it listens.", settings.path.read_text())

        # Subtable without an explicit parent [local] header.
        settings.path.write_text('[local.extra]\ntemperature = 0\n')
        settings.save("local.extra", {"temperature": 0.2})
        self.assertEqual(settings.load()["local"]["extra"], {"temperature": 0.2})

        # Dotted keys inside [openai] and settings.move() over [openai.extra].
        settings.path.write_text('[openai]\nurl = "https://api.openai.com/v1"\nextra.temperature = 0\nextra.top_p = 0.9\n')
        settings.save("openai.extra", {"temperature": 0.3})
        self.assertEqual(settings.load()["openai"]["extra"], {"temperature": 0.3})

        settings.path.write_text('[openai]\nurl = "https://api.openai.com/v1"\n\n[openai.extra]\ntemperature = 0\n')
        settings.move("openai", settings.APIS["Groq"])
        got = settings.load()
        self.assertEqual((got["openai"]["url"], got["openai"]["extra"]), (settings.APIS["Groq"], {}))


class Early(unittest.TestCase):
    look = SimpleNamespace(nodes=[{"index": 1, "name": "Save"}, {"index": 2, "name": "Send"}, {"index": 3, "text": {"content": "milk"}}, {"index": 4, "text": {"content": "a\nb"}}])

    def test_only_safe_steps_run_before_the_sentence_ends(self):
        for step, said, want in (
            ({"do": "open", "app": "files"}, "open my files and", True),
            ({"do": "click", "n": 1}, "please save it and then", True),
            ({"do": "click", "n": 1}, "put it in the box and", False),
            ({"do": "click", "n": 2}, "send it to", False),
            ({"do": "click", "x": 5, "y": 5, "what": "Delete"}, "delete the last one and", False),
            ({"do": "type", "text": "bread"}, "write bread", False),
            ({"do": "type", "text": "bread"}, "write bread in the box and", True),
            ({"do": "type", "text": "bread", "n": 3, "replace": True}, "write bread in the box and", True),
            ({"do": "type", "text": "bread", "n": 4, "replace": True}, "write bread in the box and", False),
            ({"do": "type", "text": "bread", "replace": True}, "write bread in the box and", False),
            ({"do": "type", "text": "Dear Dana, I"}, "write to Dana about friday and then", False),
            ({"do": "key", "keys": "enter"}, "press enter and then", False),
            ({"do": "url", "url": "x.com"}, "go to x.com and then", False),
            ({"do": "url", "url": "x.com"}, "go to x.com, then write Dana", True),
            ({"do": "url", "url": "https://www.github.com/"}, "please open GitHub and then search for cats", True),
            ({"do": "url", "url": "https://bbc.co.uk"}, "Go to bbc dot co dot uk, and scroll down", True),
            ({"do": "url", "url": "x.com"}, "write to Dana, then go to x.com", False),
            # Guessed from half a word, and then it was another one.
            ({"do": "url", "url": "https://git-scm.com"}, "go to github.com, then search for cats", False),
            ({"do": "url", "url": "amazon.com"}, "go to amazon.de and search for cats", False),
            ({"do": "url", "url": "https://new.com"}, "open the calculator and then go to new", False),
            ({"do": "url", "url": "x.com"}, "don't open x.com, go to y.com", False),
            ({"do": "url", "url": "x.com"}, "go to x.com. no wait, go to y.com", False),
            ({"do": "url", "url": "x.com"}, "when the download is finished go to x.com and click download", False),
            ({"do": "url", "url": "example.com"}, "type visit example.com and select a plan", False),
            ({"do": "url", "url": "example.com"}, "write an email to Dana saying please, visit example.com, and check the prices", False),
            ({"do": "url", "url": "en.wikipedia.org/wiki/Cat"}, "open wikipedia and search for cats", False),
            ({"do": "url", "url": "https://duckduckgo.com?q=ca"}, "open duckduckgo and search for ca", False),
            ({"do": "url", "url": "https://github.com@evil.example"}, "go to github and search for cats", False),
            ({"do": "url", "url": "https://[bad"}, "go to github and search for cats", False),
        ):
            self.assertEqual(Planner.early(step, self.look, said), want, (step, said))

    def test_words_stay_in_a_crowded_window(self):
        nodes = [{"index": 0, "role": "label", "name": "Download finished"}] + [{"index": i, "role": "button", "name": f"Button {i}"} for i in range(1, 400)]
        seen = describe(Look({"id": 1, "title": "Page", "app": "Browser"}, nodes=nodes), {"windows": []})
        self.assertIn("Download finished", seen)
        self.assertEqual(seen.count(" button "), 139)
        nodes += [{"index": i, "role": "label", "name": f"Text {i}"} for i in range(400, 500)]
        nodes += [{"index": 500, "role": "button", "name": "Here", "states": ["focused", "showing"]}, {"index": 501, "role": "label", "name": "Ready"}]
        seen = describe(Look({"id": 1, "title": "Page", "app": "Browser"}, nodes=nodes), {"windows": []})
        for name in ("Download finished", "Here", "Ready"):
            self.assertIn(name, seen)

    def test_a_model_without_pictures_gets_the_words_of_the_page(self):
        hands = SimpleNamespace(alive=lambda: None, apps={}, desk={"windows": []}, pause=lambda _: None, words=False)
        hands.picture = lambda look: setattr(look, "picture", SimpleNamespace(data="x", w=1, h=1))
        asked = []

        def see():
            return Look({"id": 1, "title": "Page", "app": "Browser"}, nodes=[{"index": 1, "role": "label", "name": "Page text"}] * hands.words)

        conf = {"planner": "local", "local": {"model": "a"}, "behavior": {"see": True, "instructions": ""}}
        brain = SimpleNamespace(conf=conf, log=lambda *_, **__: None, see=see, lit=lambda *_, **__: None, preview=lambda _: None, fresh=threading.Event(), say=self.fail, steps=[])
        planner = Planner(hands, brain)
        made = lambda *_: SimpleNamespace(blind=False, reads_only=False, up=lambda: True, close=lambda: None, ask=lambda text, *_: asked.append(text) or ['{"do":"done"}'])
        with unittest.mock.patch("planner.connect", made):
            planner.connect()
            for _ in range(3):
                talk = Talk()
                talk.direct = True
                talk.update("What does it say", True)
                planner.run(talk, str, see())
                planner.model.blind = planner.model.reads_only = planner.model.blind or len(asked) == 1
            conf["local"] = {"model": "b"}
            planner.connect()
            planner.connect()
        self.assertEqual(["Page text" in text for text in asked], [False, True, True])
        self.assertFalse(planner.model.blind)

    def test_held_steps_run_only_if_the_sentence_ended_there(self):
        planner = Planner(SimpleNamespace(alive=lambda: None), None)
        talk = Talk()
        talk.update("Write bread", False)
        threading.Timer(0.1, talk.update, ("Write bread", True)).start()
        self.assertTrue(planner.settled(talk, str, "write bread."))
        talk = Talk()
        talk.update("Write bread", False)
        threading.Timer(0.1, talk.update, ("Write bread and butter", True)).start()
        self.assertFalse(planner.settled(talk, str, "write bread"))


    def planned(self, answers, focus="Calculator", conf=None, role="text box", pops=None):
        """What the planner did, and what it was asked, when the model gives these answers in turn."""
        did, asked, answers = [], [], iter(answers)
        desk = {"windows": [], "focus": {"id": 1, "title": "Notes", "app": "Notes"}}
        
        def look():
            if pops and pops[0] == 1 and did:
                pops[1](desk)  # while it reads the window that opened
            return Look(desk["focus"], nodes=[{"index": 5, "role": role, "name": desk["focus"]["title"]}])
        brain = SimpleNamespace(conf={"behavior": {"see": False, "instructions": ""}, **(conf or {})}, log=lambda *_, **__: None, see=look, lit=lambda *_, **__: None, preview=lambda _: None, fresh=threading.Event(), say=self.fail, steps=[])
        hands = SimpleNamespace(alive=lambda: None, apps={"calculator": "calc"}, desk=desk, pause=lambda _: None, desk_app=lambda w: {"Calculator": "calc"}.get(w.get("app")))
        planner = Planner(hands, brain)

        def step(step, _, *, canvas=False):
            did.append(step["do"])
            if step["do"] == "open":
                desk["focus"] = {"id": 2, "title": focus, "app": focus}
            elif pops and step["do"] == "type":
                pops[1](desk)

        planner.step, planner.model = step, SimpleNamespace(ask=lambda text, *_: asked.append(text) or next(answers))
        talk = Talk()
        talk.update("Work out 2 times 3 on the calculator", True)
        planner.steps(talk, str, look())
        return did, asked

    def test_a_look_ahead_takes_nothing_from_the_answer(self):
        model = models.Model("local", {}, "")
        model.send, model.read = (lambda *_: None), (lambda e: e or None)
        for e in ("one\ntw", "o\nthree\n"):
            model.events.put(e)
        answer = model.ask("", lambda: None)
        self.assertEqual((next(answer), model.peek(), model.peek()), ("one", ["two", "three"], ["two", "three"]))
        model.events.put(models.Trouble("broke off"))
        self.assertEqual(model.peek(), ["two", "three"])
        self.assertEqual((next(answer), next(answer)), ("two", "three"))
        with self.assertRaises(models.Trouble):
            next(answer)

    def test_keys_may_follow_an_app_that_opened(self):
        did, asked = self.planned([['{"do":"open","app":"calculator"}', '{"do":"type","text":"2*3"}', '{"do":"key","keys":"enter"}', '{"do":"done"}']])
        self.assertEqual((did, len(asked)), (["open", "type", "key"], 1))

    def test_nothing_is_typed_into_another_window(self):
        did, asked = self.planned([['{"do":"open","app":"calculator"}', '{"do":"type","text":"2*3"}'], ['{"do":"done"}']], focus="Update found")
        self.assertEqual((did, len(asked)), (["open"], 2))

    def test_old_control_numbers_end_with_the_old_window(self):
        for step in ('{"do":"type","text":"2*3","n":5}', '{"do":"type","text":"2*3","replace":true}', '{"do":"click","n":5}', '{"do":"click","n":99,"what":"Go"}', '{"do":"click","x":3,"y":4,"what":"Go"}'):
            did, asked = self.planned([['{"do":"open","app":"calculator"}', step], ['{"do":"done"}']])
            self.assertEqual((did, len(asked)), (["open"], 2))

    def test_a_window_that_pops_up_gets_no_keys(self):
        def popped(desk):
            desk["focus"] = {"id": 3, "title": "Update found", "app": "Updater"}

        steps = ['{"do":"open","app":"calculator"}', '{"do":"type","text":"2*3"}', '{"do":"key","keys":"enter"}']
        for looks, want in ((1, ["open"]), (2, ["open", "type"])):
            did, asked = self.planned([steps, ['{"do":"done"}']], pops=(looks, popped))
            self.assertEqual((did, len(asked)), (want, 2))

    def test_an_app_that_only_shows_its_frame_gets_no_keys(self):
        did, asked = self.planned([['{"do":"open","app":"calculator"}', '{"do":"type","text":"2*3"}'], ['{"do":"done"}']], role="frame")
        self.assertEqual((did, len(asked)), (["open"], 2))

    def test_a_word_about_opening_does_not_end_the_request(self):
        did, asked = self.planned([['{"do":"open","app":"calculator"}', '{"do":"say","text":"Opening it."}'], ['{"do":"click","n":5}', '{"do":"done"}']])
        self.assertEqual((did, len(asked)), (["open", "say", "click"], 2))

    def test_an_app_that_opened_is_looked_at_when_nothing_follows(self):
        did, asked = self.planned([['{"do":"open","app":"calculator"}'], ['{"do":"done"}']])
        self.assertEqual(len(asked), 2)

    def test_it_thinks_only_when_the_settings_ask_for_it(self):
        for effort, extra, quick in (("low", {}, True), ("", {}, True), ("high", {}, False), ("", {"chat_template_kwargs": {"enable_thinking": True}}, False), ("", {"thinking": {"type": "enabled"}}, False), ("", {"reasoning_effort": "high"}, False),
                                     ("", {"chat_template_kwargs": {"enable_thinking": False}}, True), ("", {"reasoning_effort": "none"}, True), ("", {"thinking": {"type": "disabled"}}, True)):
            _, asked = self.planned([['{"do":"done"}']], conf={"planner": "openai", "openai": {"effort": effort, "extra": extra}})
            self.assertEqual("without thinking" in asked[0], quick)

    def test_a_pause_is_short_when_the_words_are_enough(self):
        enough = []
        planner = Planner(SimpleNamespace(alive=lambda: None), SimpleNamespace(enough=enough.append))
        for words, whole, unaware, told, back in (("Work out 2 times 3", True, False, 1, True), ("Write that I am late", True, False, 0, True), ("Work out 2 times 3", False, True, 0, False)):
            enough.clear()
            talk = Talk()
            talk.update(words, False)
            talk.paused = True
            threading.Timer(0.15, talk.update, (words, True)).start()
            self.assertEqual(planner.settled(talk, str, words, unaware=unaware, whole=whole), back)
            self.assertEqual(len(enough), told)

    def test_a_click_goes_by_the_name_when_the_number_is_its_neighbour(self):
        rows = [(7, "link", "Dana Levi, 3 unread messages"), (8, "list item", ""), (9, "label", "Archive"), (12, "button", "Send message"), (34, "button", "Preferences"), (35, "button", "Download report"), (36, "button", "Delete"), (37, "button", "Delete"), (40, "link", "Dana Levi"), (41, "button", "Tom"), (60, "menu", "Send")]
        look = Look({"id": 1}, nodes=[{"index": i, "role": role, "name": name, **({"text": {"content": "Tom"}} if i == 8 else {})} for i, role, name in rows])
        for n, what, want in ((34, "Download report", 35), (35, "Download report", 35), (37, "Delete", 37), (34, "Delete", 34), (34, None, 34), (7, "Dana Levi", 7), (8, "Tom", 8), (12, "Send", 12), (35, "Tom", 35), (8, "Archive", 8), (99, "Delete", 99), (99, "Preferences", 99), (None, "Preferences", None)):
            self.assertEqual(meant({"n": n, "what": what}, look), want, (n, what))

    def test_every_look_is_a_new_one(self):
        asked, looks = [], iter(range(1, 9))

        def see():
            return Look({"id": 1, "title": f"Page {next(looks)}", "app": "Browser"})

        def ask(text, _alive, _picture):
            asked.append(text)
            return ['{"do":"done"}' if "Page 3" in text else '{"do":"look"}'] if len(asked) < 6 else ['{"do":"done"}']

        brain = SimpleNamespace(conf={"behavior": {"see": False, "instructions": ""}}, log=lambda *_, **__: None, see=see, lit=lambda *_, **__: None, preview=lambda _: None, fresh=threading.Event(), say=self.fail, steps=[])
        planner = Planner(SimpleNamespace(alive=lambda: None, apps={}, desk={"windows": []}, pause=lambda _: None), brain)
        planner.model = SimpleNamespace(ask=ask)
        talk = Talk()
        talk.update("Scroll down once it has loaded", True)
        planner.steps(talk, str, see())
        self.assertEqual(len(asked), 3)


    def test_the_same_step_without_effect_ends(self):
        look, did, said = Look({"id": 1, "title": "Page", "app": "Browser"}), [], []
        brain = SimpleNamespace(conf={"behavior": {"see": False, "instructions": ""}}, log=lambda *_, **__: None, see=lambda: look, lit=lambda *_, **__: None, preview=lambda _: None, fresh=threading.Event(), say=said.append, steps=[])
        planner = Planner(SimpleNamespace(alive=lambda: None, apps={}, desk={"windows": []}, pause=lambda _: None), brain)
        planner.model = SimpleNamespace(ask=lambda *_: ['{"do":"key","keys":"tab"}'])
        planner.step = lambda step, _, **_opts: did.append(step)
        talk = Talk()
        talk.update("Go on", True)
        planner.steps(talk, str, look)
        self.assertEqual(len(did), 3)
        self.assertIn("stopped", said[0])


class Here(Base):
    """Servers on this machine, found by asking the usual ports."""

    def serve(self, name, listed, loaded=(), status=200):
        seen = []

        class Server(BaseHTTPRequestHandler):
            def do_GET(self):
                out = {"/v1/models": {"data": [{"id": m, "owned_by": name} for m in listed] or None}, "/api/ps": {"models": [{"name": m} for m in loaded]}}.get(self.path)
                self.answer(status if out else 404, json.dumps(out).encode())

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append(body)
                self.answer(200, b'data: {"choices":[{"delta":{"content":"pass"}}]}\n\ndata: [DONE]\n\n')

            def answer(self, code, body):
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        models.PORTS[server.server_port] = "A server"
        return f"http://127.0.0.1:{server.server_port}/v1", seen

    def setUp(self):
        super().setUp()
        keep = dict(models.PORTS)
        self.addCleanup(lambda: (models.PORTS.clear(), models.PORTS.update(keep)))
        models.PORTS.clear()
        models.PORTS[1] = "Nothing"

    def local(self, **more):
        conf = settings.load()
        return {**conf, "planner": "local", "local": {**conf["local"], **more}}

    def test_nothing_runs(self):
        with self.assertRaisesRegex(models.Trouble, "No model server runs"):
            list(models.connect(self.local(), "").ask("hello", lambda: None))

    def test_model_discovery_closes_error_responses(self):
        url = "http://127.0.0.1:11434/v1"
        for status in (401, 404):
            body = io.BytesIO()
            error = urllib.error.HTTPError(url, status, "Unavailable", {}, body)
            self.addCleanup(error.close)
            # A second request checks which model is already loaded.
            catalog = io.BytesIO(b'{"data":[{"id":"small","owned_by":"library"}]}')
            replies = [error] if status == 401 else [catalog, error]
            with unittest.mock.patch.object(models.near, "open", side_effect=replies):
                found = models.look(url)
            self.assertEqual(found["locked"], status == 401)
            self.assertTrue(body.closed)

    def test_found_with_the_model_that_is_loaded(self):
        self.serve("vllm", [], status=401)
        url, seen = self.serve("library", ["nomic-embed-text:latest", "big:cloud", "gemma:4b", "qwen:8b"], ["qwen:8b"])
        locked, found = models.servers()
        self.assertTrue(locked["locked"])
        self.assertEqual((found["name"], found["url"], found["model"], found["models"]), ("Ollama", url, "qwen:8b", ["big:cloud", "gemma:4b", "qwen:8b"]))
        self.assertEqual(list(models.connect(self.local(), "").ask("hello", lambda: None)), ["pass"])
        self.assertEqual((seen[0]["model"], seen[0]["reasoning_effort"]), ("qwen:8b", "none"))
        self.assertEqual(list(models.connect(self.local(model="gemma:4b"), "").ask("hello", lambda: None)), ["pass"])
        self.assertEqual(seen[1]["model"], "gemma:4b")
        os.environ["SOFTFALL_TEST_KEY"] = "not-a-real-key"
        found = models.make(self.local(key_env="SOFTFALL_TEST_KEY"), "")
        found.find()
        self.assertNotIn("Authorization", found.headers())
        self.assertTrue(models.has({"models": ["qwen:latest"]}, "qwen"))
        self.assertEqual(doctor.account("Model", "local", self.local(url=url, model="gone")["local"])["state"], doctor.BAD)
        self.assertEqual(doctor.account("Model", "local", self.local(url=locked["url"], model="x")["local"])["state"], doctor.BAD)
        with self.assertRaisesRegex(models.Trouble, "has other"):
            list(models.connect(self.local(model="other"), "").ask("hello", lambda: None))
        self.assertIn("qwen:8b in Ollama", doctor.account("Model", "local", settings.DEFAULTS["local"])["text"])

    def test_a_cloud_model_is_never_picked_alone(self):
        self.serve("library", ["big:cloud"])
        with self.assertRaises(models.Trouble):
            models.serving(settings.DEFAULTS["local"])

    def test_another_service_starts_without_a_model(self):
        settings.save("openai.key_env", "OPENAI_API_KEY")
        settings.save("openai.extra", {"service_tier": "flex"})
        settings.move("openai", settings.APIS["Groq"])
        self.assertEqual((settings.load()["openai"]["key_env"], settings.load()["openai"]["extra"]), ("", {}))
        self.assertEqual((settings.load()["openai"]["url"], settings.load()["openai"]["model"]), (settings.APIS["Groq"], ""))
        with self.assertRaisesRegex(models.Trouble, "No model is chosen for api.groq.com"):
            list(models.connect({**settings.load(), "planner": "openai"}, "").ask("hello", lambda: None))
        settings.move("openai", settings.APIS["OpenAI"])
        self.assertEqual(settings.load()["openai"]["model"], settings.DEFAULTS["openai"]["model"])


class Meant(unittest.TestCase):
    def test_requests_and_other_talk(self):
        for text in ("Open the calculator.", "scroll down", "press control z", "Put the word banana in the practice window and save it."):
            self.assertEqual(gate.for_me(text, "smart", False), 2, text)
        for text in ("yeah I told him we'd be there at six", "so did you see the game last night", "I opened the calculator yesterday and it crashed"):
            self.assertEqual(gate.for_me(text, "smart", True), 0, text)

    def test_name_only(self):
        self.assertEqual(gate.for_me("open the calculator", "name", False), 0)
        self.assertEqual(gate.for_me("Soft fall, open the calculator", "name", False), 2)
        for heard in ("Hey Softville, scroll down.", "Softful, open the calculator", "What can you do, softfall?"):
            self.assertEqual(gate.for_me(heard, "name", False), 2, heard)
        for other in ("install the software", "they play softball", "a soft voice", "the hem needs a soft fold", "it was a soft fall", "that is a soft fault, right"):
            self.assertFalse(gate.NAME.search(other), other)
        self.assertEqual(gate.named("Close off the full screen"), "Close off the full screen")
        self.assertEqual([gate.named(x) for x in ("Close off fall.", "Mutes off fall.", "Soft Fall, go on")], ["Close Softfall.", "Mute Softfall.", "Softfall, go on"])


class Processes(Base):
    """Agents and the desktop helper are other programs, which hang, stop and leave things behind."""

    AGENT = """
        import json, os, subprocess, sys, time
        child = subprocess.Popen(["sleep", "60"])
        print("{ not json", flush=True)
        for line in sys.stdin:
            m = json.loads(line)
            if m["method"] == "session/new":
                time.sleep(0.2)
            if m["method"] == "session/prompt":
                new = {"sessionUpdate": "agent_message_chunk", "content": {"text": str(child.pid)}}
                print(json.dumps({"method": "session/update", "params": {"update": new}}), flush=True)
            print(json.dumps({"id": m["id"], "result": {"sessionId": "s"}}), flush=True)
    """
    HELPER = """
        import json, os, sys, time
        for line in sys.stdin:
            m = json.loads(line)
            name = (m.get("params") or {}).get("name")
            if name == "die":
                sys.exit()
            if name == "hang" or name == "type_text" and m["params"]["arguments"]["text"] == "stuck":
                time.sleep(60)
            if name == "type_text":
                time.sleep(0.4)
            if "id" in m:
                print(json.dumps({"id": m["id"], "result": {"structuredContent": {"pid": os.getpid()}}}), flush=True)
    """

    def test_nothing_is_typed_after_a_stop(self):
        class Stop(Exception):
            pass

        def alive():
            raise Stop

        c = computer.Computer(*self.program(self.HELPER))
        self.addCleanup(c.close)
        c.alive = alive
        began = time.monotonic()
        c.call("type_text", text="a part")
        self.assertGreater(time.monotonic() - began, 0.35)  # it waited for the part to end
        proc = c.proc
        with self.assertRaises(Stop):
            c.call("type_text", text="stuck")
        self.assertIsNone(c.proc)
        self.assertFalse(c.ready)
        self.assertIsNotNone(proc.returncode)
        self.assertTrue(proc.stdin.closed)
        self.assertTrue(proc.stdout.closed)
        self.assertLess(time.monotonic() - began, 5)

    def test_a_long_text_goes_in_parts(self):
        text = "one two three " * 30 + "x" * 200 + " שלום\n"
        parts = computer.pieces(text)
        self.assertEqual("".join(parts), text)
        self.assertLessEqual(max(map(len, parts)), 81)

    def program(self, text):
        path = Path(self.dir.name) / "program.py"
        path.write_text(textwrap.dedent(text))
        return [sys.executable, str(path)]

    def test_an_agent_is_ready_early_and_leaves_nothing_behind(self):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            model = models.connect({"planner": "harness", "harness": {"command": self.program(self.AGENT), "model": "", "effort": ""}}, "rules")
            model.warming.join(5)
            child = int("".join(model.ask("hello", lambda: None)))
            self.assertTrue(model.up())
            model.close()
            self.assertIsNotNone(model.proc.returncode)
            self.assertTrue(model.proc.stdin.closed)
            self.assertTrue(model.proc.stdout.closed)
            end = time.monotonic() + 3
            while time.monotonic() < end and self.runs(child):
                time.sleep(0.02)
            self.assertFalse(self.runs(child))
            self.assertFalse(model.up())
            model.close()  # idempotent
            del model
            gc.collect()
        self.assertEqual([w for w in caught if issubclass(w.category, ResourceWarning)], [])

    def test_program_close_fallback_sigkill_on_wait_timeout(self):
        p = object.__new__(models.Program)
        p._closed = False
        p._listener = None
        proc = unittest.mock.Mock(pid=999999, stdin=unittest.mock.Mock(), stdout=unittest.mock.Mock())
        proc.wait.side_effect = [subprocess.TimeoutExpired("x", 1), -9]
        p.proc = proc
        with unittest.mock.patch("os.killpg"):
            p.close()
        proc.kill.assert_called_once()
        self.assertEqual(proc.wait.call_count, 2)
        proc.stdin.close.assert_called_once()
        proc.stdout.close.assert_called_once()

    @staticmethod
    def runs(pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        if not Path("/proc/self/stat").exists():
            return True
        try:
            return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
        except (FileNotFoundError, ProcessLookupError):  # it ended just now
            return False

    def test_the_desktop_helper_is_replaced(self):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            c = computer.Computer(*self.program(self.HELPER))
            try:
                first = c.call("x")["pid"]
                with self.assertRaises(models.Trouble):
                    c.call("die")
                self.assertIsNone(c.proc)
                self.assertFalse(c.ready)
                second = c.call("x")["pid"]
                c.LONGEST = 0.2
                with self.assertRaisesRegex(models.Trouble, "does not answer"):
                    c.call("hang")
                self.assertIsNone(c.proc)
                self.assertFalse(c.ready)
                c.LONGEST = 5
                self.assertEqual(len({first, second, c.call("x")["pid"]}), 3)
            finally:
                c.close()
            del c
            gc.collect()
        self.assertEqual([w for w in caught if issubclass(w.category, ResourceWarning)], [])

    def test_a_stop_does_not_wait_for_the_helper(self):
        c = computer.Computer(*self.program(self.HELPER))
        self.addCleanup(c.close)

        def stopped():
            raise models.Trouble("stopped")

        c.alive = stopped
        with self.assertRaisesRegex(models.Trouble, "stopped"):
            c.call("hang")

    def test_interrupted_initialize_tears_down_and_recovers(self):
        strict_helper = """
            import json, os, sys, time
            initialized = False
            for line in sys.stdin:
                m = json.loads(line)
                method = m.get("method")
                if method == "initialize":
                    time.sleep(0.15)
                    print(json.dumps({"id": m["id"], "result": {"capabilities": {}}}), flush=True)
                elif method == "notifications/initialized":
                    initialized = True
                elif "id" in m:
                    if not initialized:
                        print(json.dumps({"id": m["id"], "error": {"code": -32002, "message": "not initialized"}}), flush=True)
                    else:
                        print(json.dumps({"id": m["id"], "result": {"structuredContent": {"pid": os.getpid()}}}), flush=True)
        """

        class Stop(Exception):
            pass

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            c = computer.Computer(*self.program(strict_helper))
            try:
                self.assertTrue(c.ready)
                c.close()
                self.assertFalse(c.ready)
                self.assertIsNone(c.proc)
                c.alive = lambda: (_ for _ in ()).throw(Stop())
                with self.assertRaises(Stop):
                    c.call("ping")
                self.assertFalse(c.ready)
                self.assertIsNone(c.proc)
                c.alive = lambda: None
                got = c.call("ping")
                self.assertTrue(c.ready)
                self.assertIn("pid", got)
            finally:
                c.close()
            del c
            gc.collect()
        self.assertEqual([w for w in caught if issubclass(w.category, ResourceWarning)], [])

    def test_jsonrpc_error_message_is_preserved(self):
        err_helper = """
            import json, sys
            for line in sys.stdin:
                m = json.loads(line)
                name = (m.get("params") or {}).get("name")
                if m.get("method") == "initialize":
                    print(json.dumps({"id": m["id"], "result": {"capabilities": {}}}), flush=True)
                elif name == "rpc_err":
                    print(json.dumps({"id": m["id"], "error": {"code": -32602, "message": "invalid coordinates"}}), flush=True)
                elif name == "tool_err":
                    print(json.dumps({"id": m["id"], "result": {"isError": True, "content": [{"type": "text", "text": "password field"}]}}), flush=True)
        """
        c = computer.Computer(*self.program(err_helper))
        self.addCleanup(c.close)
        with self.assertRaises(computer.Refused) as rpc_err:
            c.call("rpc_err")
        self.assertEqual(rpc_err.exception.why, "invalid coordinates")
        with self.assertRaises(computer.Refused) as tool_err:
            c.call("tool_err")
        self.assertEqual(tool_err.exception.why, "password field")

    def test_a_missing_helper_is_named(self):
        with self.assertRaisesRegex(models.Trouble, "computer-use-none is missing"):
            computer.Computer("/nowhere/computer-use-none")

    def test_an_agent_is_found_where_its_installer_puts_it(self):
        home = Path(self.dir.name)
        places = {"stand-in-claude": ".local/bin", "stand-in-opencode": ".opencode/bin", "stand-in-bun": ".bun/bin", "stand-in-pi": ".pi/agent/bin"}

        def put(folder, name):
            at = home / folder / name
            at.parent.mkdir(parents=True, exist_ok=True)
            at.touch(mode=0o755)
            return str(at)

        def found():  # as a desktop starts it, with only the folders of the session
            code = "import json, os, shutil, sys, settings; print(json.dumps([[shutil.which(x) for x in sys.argv[1:]], os.environ['PATH'].split(':')]))"
            env = {"HOME": str(home), "PATH": f"{home}/session:/usr/bin:/bin", "PYTHONPATH": str(Path(settings.__file__).parent), "PYTHONDONTWRITEBYTECODE": "1"}
            return json.loads(subprocess.run([sys.executable, "-c", code, *places], env=env, check=True, capture_output=True, text=True, timeout=30).stdout)

        want = [put(folder, name) for name, folder in places.items()]
        got, path = found()
        self.assertEqual(got, want)
        if settings.MAC:
            self.assertIn("/usr/local/bin", path)  # npm's programs, with Node.js from nodejs.org
        # What the session finds by itself is not taken from one of the added folders.
        mine = [put("session", name) for name in list(places)[1:]]
        self.assertEqual(found()[0], [want[0], *mine])


class HttpResilience(Base):
    """Persistent HTTP keep-alive, reconnect on stale socket, multi-line SSE, 200 JSON errors, and cancel-aware retries."""

    def setUp(self):
        super().setUp()
        models._http_pool.close_all()
        self.addCleanup(models._http_pool.close_all)
        os.environ["SOFTFALL_TEST_KEY"] = "not-a-real-key"

    def _start_server(self, handler_cls):
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def _openai(self, port, base="/v1"):
        conf = {**settings.load(), "planner": "openai"}
        conf["openai"] = {**conf["openai"], "url": f"http://127.0.0.1:{port}{base}", "key_env": "SOFTFALL_TEST_KEY", "model": "some"}
        return models.connect(conf, "rules")

    def test_keep_alive_reuses_connection_and_reconnects_on_drop(self):
        peers = []
        drop_next = [False]

        class KeepAliveHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                self.rfile.read(n)
                peers.append(self.client_address)
                if drop_next[0]:
                    drop_next[0] = False
                    self.close_connection = True
                    return  # drops socket abruptly without sending status line -> RemoteDisconnected
                body = b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n'
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        server = self._start_server(KeepAliveHandler)
        m = self._openai(server.server_port)
        self.assertEqual("".join(m.ask("one", lambda: None)), "ok")
        self.assertEqual("".join(m.ask("two", lambda: None)), "ok")
        # Both sequential requests reused the exact same TCP connection (same client peer port).
        self.assertEqual(len(peers), 2)
        self.assertEqual(peers[0], peers[1])

        # Now server drops the pooled keep-alive socket; Http reconnects transparently and succeeds.
        drop_next[0] = True
        self.assertEqual("".join(m.ask("three", lambda: None)), "ok")
        self.assertEqual(len(peers), 4)
        self.assertEqual(peers[2], peers[0])  # attempted reuse of pooled socket first
        self.assertNotEqual(peers[3], peers[0])  # reconnected on fresh socket

    def test_multiline_sse_and_non_sse_200_json_errors(self):
        mode = ["multiline"]

        class SseHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                if mode[0] == "multiline":
                    body = (
                        b": keepalive ping\r\n"
                        b"event: delta\r\n"
                        b'data: {"choices":[{"delta":\r\n'
                        b'data: {"content":"hello "}}]}\r\n'
                        b"\r\n"
                        b'data: {"choices":[{"delta":{"content":"world"},"finish_reason":"stop"}]}\r\n'
                        b"\r\n"
                    )
                    ctype = "text/event-stream"
                elif mode[0] == "json_ctype_error":
                    body = json.dumps({"error": {"message": "upstream overloaded"}}).encode()
                    ctype = "application/json"
                elif mode[0] == "raw_json_error":
                    body = json.dumps({"error": {"message": "silent gateway failure"}}).encode()
                    ctype = "text/event-stream"
                else:
                    body = b'data: {"choices":[{"delta":{"content":"a"}}]}\ndata: {"choices":[{"delta":{"content":"b"}}]}\ndata: [DONE]\n'
                    ctype = "text/event-stream"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        server = self._start_server(SseHandler)
        m = self._openai(server.server_port)
        self.assertEqual("".join(m.ask("hi", lambda: None)), "hello world")

        mode[0] = "adjacent"
        self.assertEqual("".join(m.ask("hi", lambda: None)), "ab")

        mode[0] = "json_ctype_error"
        with self.assertRaisesRegex(models.Trouble, "upstream overloaded"):
            list(m.ask("hi", lambda: None))

        mode[0] = "raw_json_error"
        with self.assertRaisesRegex(models.Trouble, "silent gateway failure"):
            list(m.ask("hi", lambda: None))

    def test_retries_transient_statuses_and_respects_cancel(self):
        statuses = []
        calls = [0]

        class FlakyHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                calls[0] += 1
                code = statuses.pop(0) if statuses else 200
                if code != 200:
                    body = b"temporarily busy"
                    self.send_response(code)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                body = b'data: {"choices":[{"delta":{"content":"recovered"}}]}\n\ndata: [DONE]\n\n'
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        server = self._start_server(FlakyHandler)
        m = self._openai(server.server_port)

        # Succeeds after 2 transient failures (429, 503) -> 3 total attempts.
        statuses[:] = [429, 503]
        calls[0] = 0
        with unittest.mock.patch.object(models.Http, "RETRY_DELAYS", (0.02, 0.04)):
            self.assertEqual("".join(m.ask("hi", lambda: None)), "recovered")
        self.assertEqual(calls[0], 3)

        # Exhausts max 2 retries (3 total attempts) on persistent 529 and raises Trouble.
        statuses[:] = [529, 529, 529, 200]
        calls[0] = 0
        with unittest.mock.patch.object(models.Http, "RETRY_DELAYS", (0.02, 0.04)):
            with self.assertRaisesRegex(models.Trouble, "529"):
                list(m.ask("hi", lambda: None))
        self.assertEqual(calls[0], 3)

        # Cancel-aware via alive(): stops during retry backoff without issuing retry 2.
        class Cancelled(Exception):
            pass

        statuses[:] = [503, 503, 200]
        calls[0] = 0
        cancel_at = time.monotonic() + 0.05

        def alive():
            if time.monotonic() >= cancel_at:
                raise Cancelled()

        began = time.monotonic()
        with unittest.mock.patch.object(models.Http, "RETRY_DELAYS", (0.5, 1.0)):
            with self.assertRaises(Cancelled):
                list(m.ask("hi", alive))
        self.assertLess(time.monotonic() - began, 0.4)
        self.assertEqual(calls[0], 1)


class Ipv6Discovery(Base):
    """Local server discovery probes both 127.0.0.1 and ::1."""

    def setUp(self):
        super().setUp()
        keep = dict(models.PORTS)
        self.addCleanup(lambda: (models.PORTS.clear(), models.PORTS.update(keep)))
        models.PORTS.clear()

    def test_discovers_ipv6_only_local_server(self):
        class V6Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps({"data": [{"id": "qwen-v6", "owned_by": "vllm"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        class IPv6HTTPServer(ThreadingHTTPServer):
            address_family = socket.AF_INET6

        try:
            server = IPv6HTTPServer(("::1", 0), V6Handler)
        except OSError:
            self.skipTest("IPv6 loopback unavailable")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        models.PORTS[server.server_port] = "A server"
        found = models.servers()
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["name"], "vLLM")
        self.assertEqual(found[0]["model"], "qwen-v6")
        self.assertIn("[::1]", found[0]["url"])


class PoolTests(unittest.TestCase):
    """ModelPool 1-deep background pre-warming, non-blocking discard, failure safety, and clean shutdown."""

    def test_prewarms_and_hands_off_immediately_with_background_replacement(self):
        created = []
        warmed = []
        closed = []

        class FakeModel:
            def __init__(self, idx):
                self.idx = idx
                self.is_up = True

            def warm(self):
                warmed.append(self.idx)

            def up(self):
                return self.is_up

            def close(self):
                closed.append(self.idx)
                self.is_up = False

        def factory():
            idx = len(created) + 1
            m = FakeModel(idx)
            created.append(m)
            return m

        pool = models.ModelPool(factory)
        self.addCleanup(pool.close)
        # Wait for initial background pre-warm to finish.
        end = time.monotonic() + 2.0
        while not warmed and time.monotonic() < end:
            time.sleep(0.01)
        self.assertEqual(warmed, [1])

        m1 = pool.acquire()
        self.assertEqual(m1.idx, 1)
        # Replacement #2 is scheduled in background immediately.
        end = time.monotonic() + 2.0
        while len(warmed) < 2 and time.monotonic() < end:
            time.sleep(0.01)
        self.assertEqual(warmed, [1, 2])

        # discard() closes m1 asynchronously without blocking caller.
        close_started = threading.Event()
        release_close = threading.Event()

        def slow_close():
            close_started.set()
            release_close.wait(2.0)
            closed.append(m1.idx)

        m1.close = slow_close
        began = time.monotonic()
        pool.discard(m1)
        self.assertLess(time.monotonic() - began, 0.1)
        self.assertTrue(close_started.wait(1.0))
        release_close.set()

        # acquire() grabs pre-warmed #2 and schedules #3.
        m2 = pool.acquire()
        self.assertEqual(m2.idx, 2)
        end = time.monotonic() + 2.0
        while len(warmed) < 3 and time.monotonic() < end:
            time.sleep(0.01)
        self.assertEqual(warmed, [1, 2, 3])

        # close() shuts down standby #3 and waits for discards cleanly.
        pool.close()
        self.assertIn(1, closed)
        self.assertIn(3, closed)
        pool.close()  # idempotent
        with self.assertRaises(models.Trouble):
            pool.acquire()

    def test_calls_start_when_warm_is_absent_and_recovers_from_factory_failure(self):
        started = []
        fail = [True]

        class StartOnly:
            def start(self):
                started.append(1)

            def close(self):
                pass

        def factory():
            if fail[0]:
                raise models.Trouble("temporary outage")
            return StartOnly()

        pool = models.ModelPool(factory)
        self.addCleanup(pool.close)
        # Background pre-warm failed safely without crashing.
        end = time.monotonic() + 1.0
        while pool._warming and time.monotonic() < end:
            time.sleep(0.01)
        self.assertFalse(pool._warming)
        with self.assertRaisesRegex(models.Trouble, "temporary outage"):
            pool.acquire()

        # Once factory recovers, acquire() succeeds and calls start().
        fail[0] = False
        m = pool.acquire()
        self.assertIsInstance(m, StartOnly)
        self.assertGreaterEqual(len(started), 1)
        pool.close()


if __name__ == "__main__":
    unittest.main()
