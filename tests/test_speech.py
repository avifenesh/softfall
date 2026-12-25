"""Another speech model: what it gets, what it never gets, and what happens when it is slow, silent or wrong."""

import base64
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "softfall"))

import models
import settings
import speech
import test_brain
from models import Trouble

SOUND = base64.b64encode(b"RIFF a recording").decode()


def conf(**more):
    return {**settings.DEFAULTS, "speech": {**settings.DEFAULTS["speech"], **more}}


class Service(unittest.TestCase):
    def setUp(self):
        self.got, self.answer = [], b'{"text": " Write to Dana. "}'
        test = self

        class Server(BaseHTTPRequestHandler):
            def do_POST(self):
                test.got.append((self.path, dict(self.headers), self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(test.answer)

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}/v1"

    def test_a_recording_goes_out_as_a_file(self):
        with mock.patch.object(settings, "found_key", lambda _: ("not-a-real-key", "keyring")):
            words, _ = speech.attempt(conf(use="openai", url=self.url, model="ears", language="en"), SOUND)
        path, headers, body = self.got[0]
        self.assertEqual((words, path, headers["Authorization"]), ("Write to Dana.", "/v1/audio/transcriptions", "Bearer not-a-real-key"))
        self.assertIn("multipart/form-data; boundary=", headers["Content-Type"])
        for part in (b'name="model"\r\n\r\nears\r\n', b'name="language"\r\n\r\nen\r\n', b'filename="speech.wav"', b"\r\n\r\nRIFF a recording\r\n--"):
            self.assertIn(part, body)

    def test_what_is_wrong_is_said(self):
        with self.assertRaisesRegex(Trouble, "No speech model is chosen"):
            speech.attempt(conf(use="openai", url=self.url), SOUND)
        self.answer = b"<html>"
        with self.assertRaisesRegex(Trouble, "no words"):
            speech.attempt(conf(use="openai", url=self.url, model="ears"), SOUND)

    def test_a_known_service_has_a_model(self):
        self.assertEqual([speech.model(conf(url=url)["speech"]) for url, _ in settings.SPEECHES.values()], [m for _, m in settings.SPEECHES.values()])

    def test_an_answer_is_not_taken_for_the_words(self):
        self.assertEqual(speech.sane('"Search for Alan Turing."', "search for alan touring"), "Search for Alan Turing.")
        self.assertEqual(speech.sane("Alan Turing was a British mathematician who is seen as the father of computer science and much else, born in 1912.", "who was alan turing"), "")
        self.assertEqual(speech.sane("", "scroll down"), "")


class Login(unittest.TestCase):
    def test_only_a_model_that_takes_sound(self):
        chat = object.__new__(speech.ChatGPT)
        chat.conf, chat.listed = {"model": ""}, [{"model": "a", "inputModalities": ["text"]}, {"model": "b", "inputModalities": ["text", "audio"]}]
        self.assertEqual(chat.pick(["a", "b"]), "b")
        chat.listed.pop()
        with self.assertRaisesRegex(Trouble, "takes sound"):
            chat.pick(["a"])


class Reading(test_brain.Words):
    """The brain with another speech model behind it."""

    def setUp(self):
        super().setUp()
        self.b.conf = {**self.b.conf, "speech": conf(use="openai", wait=1.0)["speech"], "voice": {**self.b.conf["voice"], "follow": 0}}
        self.sent, self.words, self.hold = [], "", threading.Event()
        self.hold.set()

        def read(sound, alive):
            self.sent.append(sound)
            while not self.hold.wait(0.01):
                alive()
            if isinstance(self.words, Exception):
                raise self.words
            return self.words

        self.b.reader = mock.Mock(read=read, lock=threading.Lock())

    def final(self, text, who=None):
        for e in ({"t": "speech"}, {"t": "partial", "text": text, "who": who}, {"t": "final", "text": text, "who": who, "over": 1.0, "sound": SOUND}):
            self.b.events.put(e)

    def quiet(self):
        time.sleep(0.25)
        self.assertEqual(self.sent, [])

    def test_its_words_count(self):
        self.words = "Write to Dana that the meeting is on Friday."
        self.final("Softfall, write to Donna that the meeting is on Friday.")
        self.until(lambda: self.asked)
        self.assertIn("Dana", self.asked[0])
        self.assertNotIn("Donna", self.asked[0])

    def test_other_talk_and_strangers_stay_here(self):
        self.final("So yesterday we went to the beach and it was lovely.")
        self.final("Softfall, write to Dana that the meeting is on Friday.", who="")
        self.quiet()

    def test_plain_orders_do_not_wait_for_it(self):
        self.b.hands.scroll = lambda *a, **k: None
        self.final("Scroll down.")
        self.quiet()

    def test_slow_or_broken_falls_back(self):
        self.hold.clear()
        self.final("Softfall, write to Dana that the meeting is on Friday.")
        self.until(lambda: self.asked)
        self.assertIn("Dana that the meeting", self.asked[0])
        self.hold.set()
        self.words = Trouble("No key.")
        self.final("Softfall, write to Omer that the meeting is on Monday.")
        self.until(lambda: len(self.asked) > 1)
        self.assertIn("Omer", self.asked[1])

    def test_a_stop_does_not_wait(self):
        self.hold.clear()
        self.final("Softfall, write to Dana that the meeting is on Friday.")
        self.until(lambda: self.sent)
        self.final("Stop.")
        self.until(lambda: self.b.unread is None)
        self.hold.set()
        time.sleep(0.2)
        self.assertEqual(self.asked, [])

    def test_what_follows_waits_its_turn(self):
        self.hold.clear()
        self.final("Softfall, write to Dana that the meeting is on Friday.")
        self.until(lambda: self.sent)
        self.final("Softfall, explain what this page is about.")
        time.sleep(0.1)
        self.assertEqual(len(self.sent), 1)
        self.hold.set()
        self.until(lambda: "explain" in " ".join(self.asked))
        said = " ".join(self.asked)
        self.assertLess(said.index("the meeting is on Friday"), said.index("explain what this page"))


class Auto(unittest.TestCase):
    """Which model is taken when nobody chose one."""

    def pick(self, programs, servers=()):
        with mock.patch("shutil.which", lambda name: name if name in programs else None), mock.patch.object(models, "servers", lambda: list(servers)):
            got = models.picked(settings.DEFAULTS)
        return got["planner"], got["harness"]["command"]

    def test_the_first_that_is_here(self):
        server = {"model": "qwen:8b", "name": "Ollama"}
        self.assertEqual(self.pick(["codex", "claude", "qwen"], [server])[0], "claude")
        self.assertEqual(self.pick(["pi", "qwen"], [server])[0], "pi")
        self.assertEqual(self.pick(["qwen"], [server])[0], "local")
        self.assertEqual(self.pick(["qwen"], [{**server, "model": ""}]), ("harness", ["qwen", "--acp"]))
        self.assertEqual(self.pick([])[0], "auto")

    def test_a_key_that_lies_around_is_only_offered(self):
        with mock.patch.dict("os.environ", {"OPENAI_API_KEY": "not-a-real-key"}):
            self.assertEqual(self.pick([])[0], "auto")
            self.assertIn(["OpenAI", "openai", "OPENAI_API_KEY"], settings.found_keys())
        with mock.patch.object(models, "picked", lambda conf: conf), self.assertRaisesRegex(Trouble, "no model on this computer"):
            models.make(settings.DEFAULTS, "")


class Explained(unittest.TestCase):
    """The settings file that explains itself."""

    def test_every_setting_is_explained(self):
        names = {k for k, v in settings.DEFAULTS.items()} | {f"{t}.{k}" for t, v in settings.DEFAULTS.items() if isinstance(v, dict) for k in v}
        self.assertEqual(names, set(settings.NOTES))

    def test_the_document_is_the_one_it_prints(self):
        self.assertEqual((Path(settings.__file__).resolve().parents[1] / "docs/settings.toml").read_text(), settings.template())


for name in [n for n in dir(test_brain.Words) if n.startswith("test_")]:
    if name not in vars(Reading):
        setattr(Reading, name, None)  # they run in test_brain

if __name__ == "__main__":
    unittest.main()
