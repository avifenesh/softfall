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

import brain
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
        for no in ("I'm sorry, but I can't transcribe this audio.", "There is no speech in the recording.", "I’m unable to process audio."):
            self.assertEqual(speech.sane(no, "Reply to Omer."), "")
        self.assertEqual(speech.sane("I can't open the audio settings.", "I can't open the audio settings"), "I can't open the audio settings.")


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


    # ---- an answer to what is on screen does not wait, and an old yes answers nothing

    def busy_with_a_reading(self):
        self.hold.clear()
        self.final("Softfall, write to Dana that the meeting is on Friday.")
        self.until(lambda: self.sent)

    def step(self, job):
        """One step of a request, on a thread of its own, and how it ended."""
        ended = []

        def run():
            self.b.mine.turn, self.b.mine.talk = self.b.turn, brain.Talk()
            try:
                job()
                ended.append("done")
            except brain.Stopped:
                ended.append("stopped")

        threading.Thread(target=run, daemon=True).start()
        self.until(lambda: self.b.holding)
        return ended

    def test_a_no_cancels_while_a_sentence_is_read(self):
        for no in ("No.", "Wait.", "No, don't send it.", "Don't send it."):
            self.sent.clear()
            self.busy_with_a_reading()
            ended = self.step(lambda: self.b.pause(0.6, "Clicking Send"))
            self.final(no)
            self.until(lambda ended=ended: ended)
            self.assertEqual(ended, ["stopped"], no)
            self.assertEqual(len(self.sent), 1)  # and the no itself went nowhere
            self.hold.set()

    def test_a_yes_from_before_the_question_answers_nothing(self):
        self.b.conf = {**self.b.conf, "behavior": {**self.b.conf["behavior"], "ask_for": 2.0}}
        self.busy_with_a_reading()
        before = time.monotonic()
        for e in ({"t": "speech", "at": before}, {"t": "final", "text": "Yes, do it.", "who": None, "over": 1.0, "sound": SOUND}):
            self.b.events.put(e)
        time.sleep(0.05)
        ended = self.step(lambda: self.b.confirm("Click Delete in Editor?", "yes, do it"))
        self.hold.set()
        self.until(lambda: ended)
        self.assertEqual(ended, ["stopped"])

    def test_a_yes_to_the_question_does_not_wait(self):
        self.busy_with_a_reading()
        ended = self.step(lambda: self.b.confirm("Click Delete in Editor?", "yes, do it"))
        self.final("Yes, do it.")
        self.until(lambda: ended, 0.8)
        self.assertEqual(ended, ["done"])
        self.hold.set()

    # ---- what stays on this computer

    def test_other_talk_stays_after_a_pause_too(self):
        self.b.conf = {**self.b.conf, "voice": {**self.b.conf["voice"], "write_pause": 0.5}}
        for attention in ("smart", "name"):
            self.b.conf = {**self.b.conf, "voice": {**self.b.conf["voice"], "attention": attention}}
            self.final("So yesterday she told me that the")
            self.final("doctor said it was nothing.")
            self.quiet()
            time.sleep(1)

    def test_a_plain_order_after_a_request_stays(self):
        self.b.conf = {**self.b.conf, "voice": {**self.b.conf["voice"], "write_pause": 0.6}}
        self.b.hands.scroll = lambda *a, **k: None
        self.final("Softfall, explain what this page is about.")
        self.until(lambda: self.sent)
        time.sleep(0.05)
        self.final("Scroll down.")
        time.sleep(0.3)
        self.assertEqual(len(self.sent), 1)

    # ---- no sentence gets lost

    def test_what_is_done_already_is_not_done_again(self):
        self.b.hands.apps = {"calculator": "calc"}
        opened = []
        self.b.perform = lambda act: opened.append(act.arg)
        for words, want in (("Open the calculator, then write to Dana that the meeting is on Friday.", "Dana"), ("Open a calculation, then write to Dana that the meeting is on Friday.", "Donna")):
            opened.clear()
            self.asked.clear()
            self.sent.clear()
            self.words = words
            heard = "Open the calculator, then write to Donna that the meeting is on Friday."
            self.b.events.put({"t": "speech"})
            for part in ("Open the calculator, then", "Open the calculator, then write to", heard):
                self.b.events.put({"t": "partial", "text": part, "who": None})
            self.b.events.put({"t": "final", "text": heard, "who": None, "over": 1.0, "sound": SOUND})
            self.until(lambda: self.asked)
            self.assertEqual((opened, len(self.sent)), (["calc"], 1))
            self.assertIn(want, self.asked[0])

    def test_a_sentence_that_begins_with_stop_ends_nothing(self):
        self.busy_with_a_reading()
        for e in ({"t": "speech"}, {"t": "partial", "text": "Stop", "who": None}, {"t": "partial", "text": "Stop the timer", "who": None}, {"t": "final", "text": "Stop the timer in the clock app.", "who": None, "over": 1.0}):
            self.b.events.put(e)
        time.sleep(0.1)
        self.hold.set()
        self.until(lambda: "Friday" in " ".join(self.asked) and "timer" in " ".join(self.asked))

    def test_the_name_spelled_another_way_is_still_the_name(self):
        for attention in ("smart", "name"):
            for pause in (0, 0.2):
                self.asked.clear()
                self.b.conf = {**self.b.conf, "voice": {**self.b.conf["voice"], "attention": attention, "write_pause": pause}}
                self.words = "Softball, write to Dana that the meeting is on Friday."
                self.final("Softfall, write to Donna that the meeting is on Friday.")
                self.until(lambda: self.asked)
                self.assertIn("Dana", self.asked[0])

    def test_typing_or_a_new_setting_does_not_lose_a_sentence(self):
        for then in (lambda: self.b.events.put({"t": "text", "text": "Explain what this page is about."}), self.b.drop):
            self.asked.clear()
            self.sent.clear()
            self.busy_with_a_reading()
            then()
            self.until(lambda: "Friday" in " ".join(self.asked))
            self.hold.set()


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

    def test_a_program_without_a_login_is_passed_over(self):
        self.addCleanup(models.known.clear)
        models.known.update(claude=(False, time.monotonic()), codex=(True, time.monotonic()))
        self.assertEqual(self.pick(["claude", "codex"])[0], "codex")
        self.assertEqual(self.pick(["claude", "pi"])[0], "pi")
        self.assertEqual(self.pick(["claude"], [{"model": "qwen:8b", "name": "Ollama"}])[0], "local")
        self.assertEqual(self.pick(["claude"])[0], "claude")  # which then says that nobody is logged in

    def test_a_server_that_stopped_is_replaced(self):
        with mock.patch("shutil.which", lambda name: name if name == "qwen" else None), mock.patch.object(models, "servers", lambda: list(here)):
            here = [{"model": "qwen:8b", "name": "Ollama"}]
            conf = models.picked(settings.DEFAULTS)
            self.assertEqual((conf["planner"], models.again(conf)["planner"]), ("local", "local"))
            here.clear()
            self.assertEqual((models.again(conf)["planner"], models.again(conf)["harness"]["command"]), ("harness", ["qwen", "--acp"]))
            here.append({"model": "qwen:8b", "name": "Ollama"})
            self.assertEqual((models.again(models.again(conf))["planner"], models.again(conf)["harness"]["command"]), ("local", []))
            changed = models.kept({**settings.DEFAULTS, "orb": {"position": "top"}}, conf)
            self.assertEqual((changed["planner"], changed["orb"]["position"]), ("local", "top"))  # without looking again
        chosen = {**settings.DEFAULTS, "planner": "codex"}
        self.assertIs(models.kept(chosen, conf), chosen)
        self.assertIs(models.again(chosen), chosen)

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
