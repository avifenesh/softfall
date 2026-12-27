"""Another speech model: what it gets, what it never gets, and what happens when it is slow, silent or wrong."""

import base64
import contextlib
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
import doctor
import models
import planner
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
        self.assertNotIn(b'name="prompt"', body)

    def test_hints_are_passed_and_bounded_for_transcriptions(self):
        # 50 terms exceeds both 32-term and 240-char limits
        many_hints = ["Softfall", "pytest", "softfall", "SpeechAnalyzer\n", *[f"LongIdentifierName{i:03d}" for i in range(50)]]
        formatted = speech.format_hints(many_hints)
        terms = [t.strip() for t in formatted.split(",") if t.strip()]
        self.assertLessEqual(len(terms), 32)
        self.assertLessEqual(len(formatted), 240)
        self.assertNotIn("\n", formatted)
        self.assertEqual(terms[:3], ["Softfall", "pytest", "SpeechAnalyzer"])

        # Short-term list strictly enforces <=32 terms even when total chars < 240
        short_many = [f"t{i}" for i in range(60)]
        formatted_short = speech.format_hints(short_many)
        self.assertEqual(len(formatted_short.split(", ")), 32)
        self.assertLessEqual(len(formatted_short), 240)

        # OpenAI / Groq / Mistral compatible /audio/transcriptions receives bounded prompt via reread & transcribe
        with mock.patch.object(settings, "found_key", lambda _: ("not-a-real-key", "keyring")):
            reader = speech.Reader(conf(use="openai", url=self.url, model="whisper-large-v3-turbo", language="en"))
            try:
                got1 = reader.reread(SOUND, lambda: None, hints=many_hints)
                got2 = reader.transcribe(SOUND, lambda: None, hints=["Softfall", "pytest"])
            finally:
                reader.close()
            got3 = speech.transcribe(conf(use="openai", url=self.url, model="voxtral-mini-transcribe-3-1"), SOUND, hints=["Softfall", "Omer"])
        self.assertEqual((got1, got2, got3), ("Write to Dana.", "Write to Dana.", "Write to Dana."))
        self.assertEqual(len(self.got), 3)
        self.assertIn(f'name="prompt"\r\n\r\n{formatted}\r\n'.encode(), self.got[0][2])
        self.assertIn(b'name="prompt"\r\n\r\nSoftfall, pytest\r\n', self.got[1][2])
        self.assertIn(b'name="prompt"\r\n\r\nSoftfall, Omer\r\n', self.got[2][2])

    def test_agent_audio_rereads_receive_bounded_hints(self):
        seen_messages = []
        fake_agent = mock.Mock(up=lambda: True)

        def fake_ask(message, alive, audio):
            seen_messages.append(message)
            yield "Run pytest on Softfall."

        fake_agent.ask.side_effect = fake_ask
        reader = speech.Reader(conf(use="codex", model="audio-model", language="en"))
        many_hints = ["Softfall", "pytest", *[f"ExtraSymbol{i:03d}" for i in range(50)]]
        with mock.patch.object(speech, "make", return_value=fake_agent):
            out1 = reader.reread(SOUND, lambda: None, hints=many_hints)
            out2 = reader.transcribe(SOUND, lambda: None, hints=None)
            reader.close()
        self.assertEqual((out1, out2), ("Run pytest on Softfall.", "Run pytest on Softfall."))
        self.assertIn("Possible terms on screen: ", seen_messages[0])
        hint_part = seen_messages[0].split("Possible terms on screen: ", 1)[1].rstrip(".")
        self.assertLessEqual(len(hint_part), 240)
        self.assertLessEqual(len(hint_part.split(", ")), 32)
        self.assertIn("Softfall", hint_part)
        self.assertNotIn("Possible terms on screen:", seen_messages[1])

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

    def test_typing_or_drop_discards_pending_unread_sentence(self):
        # Typed override discards the pending unread spoken sentence and runs the typed request.
        self.asked.clear()
        self.sent.clear()
        self.busy_with_a_reading()
        self.b.events.put({"t": "text", "text": "Explain what this page is about."})
        self.until(lambda: "Explain" in " ".join(self.asked))
        self.hold.set()
        time.sleep(0.15)
        self.assertNotIn("Friday", " ".join(self.asked))

        # drop() discards pending unread speech rather than executing it.
        self.asked.clear()
        self.sent.clear()
        self.busy_with_a_reading()
        self.b.drop()
        self.hold.set()
        time.sleep(0.15)
        self.assertEqual(self.asked, [])


class Found(unittest.TestCase):
    """Softfall says which models are here. Which one gets your words is never its own choice."""

    def setUp(self):
        models.known.update(claude=(False, time.monotonic()), codex=(True, time.monotonic()))
        self.addCleanup(models.known.clear)

    @contextlib.contextmanager
    def here(self, programs, servers=()):
        with mock.patch("shutil.which", lambda name: name if name in programs else None), mock.patch.object(models, "servers", lambda: list(servers)):
            yield

    def around(self, programs, servers=(), **conf):
        with self.here(programs, servers):
            return models.around({**settings.DEFAULTS, **conf})

    def test_it_names_what_can_answer(self):
        server = {"model": "qwen:8b", "name": "Ollama"}
        self.assertEqual(self.around(["claude", "codex", "pi", "qwen"], [server], planner="local"), ["Codex", "Pi", "Qwen Code"])  # nobody is logged in to Claude Code
        self.assertEqual(self.around(["codex", "claude"], [server], planner="codex"), ["Ollama"])
        self.assertEqual(self.around(["codex"], [{**server, "model": ""}], planner="codex"), [])
        self.assertEqual([models.both(x) for x in (["Codex", "Pi", "Ollama"], ["Codex"], [])], ["Codex, Pi and Ollama", "Codex", ""])

    def test_a_command_of_its_own_has_its_own_login(self):
        mine = {**settings.DEFAULTS, "claude": {**settings.DEFAULTS["claude"], "command": ["my-claude"]}}
        with self.here(["claude", "codex", "my-claude"]), mock.patch.object(doctor, "file", lambda: (mine, None)):
            self.assertEqual((doctor.loggedout(), models.around({**mine, "planner": "codex"})), ([], ["Claude Code"]))
        with self.here(["claude", "codex"]), mock.patch.object(doctor, "file", lambda: (settings.DEFAULTS, None)):
            self.assertEqual(doctor.loggedout(), ["claude"])

    def test_nothing_is_taken_in_place_of_your_choice(self):
        """Your model cannot answer and another is here: it says so, and the other one is not asked."""
        def silent(*_):
            raise Trouble("Claude Code stopped.")
            yield

        gone, out = Trouble("Claude Code isn’t installed."), mock.Mock(blind=False, reads_only=False, ask=silent, up=lambda: True)
        for came, says in ((gone, "isn’t installed. Codex and Ollama are here too. You can choose one in settings."), (out, "stopped. Codex and Ollama are here too.")):
            started, one = [], planner.Planner(mock.Mock(), mock.Mock(conf=settings.DEFAULTS))

            def connect(conf, _, came=came, started=started):
                started.append(conf["planner"])
                if isinstance(came, Trouble):
                    raise came
                return came

            with self.here(["claude", "codex"], [{"model": "qwen:8b", "name": "Ollama"}]), mock.patch.object(planner, "connect", connect), self.subTest(says):
                one.connect()
                with self.assertRaisesRegex(Trouble, says):
                    if one.model:
                        list(one.answer("open the calculator", None))
                    else:
                        one.run(None, None, None)
                self.assertEqual(set(started), {"claude"})

    def test_a_long_list_says_how_many_more(self):
        for there, says in ((["A", "B", "C"], "A, B and C are here too"), (["A", "B", "C", "D"], "A, B and 2 more are here too"), (["A"], "A is here too")):
            with mock.patch.object(planner, "around", lambda conf, there=there: there):
                self.assertIn(says, str(planner.Planner(mock.Mock(), mock.Mock(conf=settings.DEFAULTS)).told(Trouble("It is gone."))))

    def test_a_key_that_lies_around_is_only_offered(self):
        with mock.patch.dict("os.environ", {"OPENAI_API_KEY": "not-a-real-key"}):
            self.assertIn(["OpenAI", "openai", "OPENAI_API_KEY"], settings.found_keys())
            self.assertEqual(self.around([]), [])

    def test_automatic_from_an_older_file_keeps_the_rest(self):
        got = settings.parse('planner = "auto"\n[behavior]\nsafe_word = "marmalade"\n')
        self.assertEqual((got["planner"], got["behavior"]["safe_word"]), ("claude", "marmalade"))
        with self.assertRaises(settings.Wrong):
            settings.check("planner", "claude", "auto")


class ReaderLifecycle(unittest.TestCase):
    """Closing a Reader synchronizes with in-flight make() and read()."""

    def test_close_sets_closed_and_blocks_future_use(self):
        made = mock.Mock(up=lambda: True)
        with mock.patch.object(speech, "make", return_value=made) as factory:
            reader = speech.Reader(conf(use="openai", model="ears"))
            with reader.lock:  # re-entrant with Brain.reading()'s lock usage
                reader.ready()
            self.assertIs(reader.model, made)
            reader.close()
            self.assertTrue(reader.closed)
            self.assertIsNone(reader.model)
            made.close.assert_called_once()
            with self.assertRaises(Trouble):
                reader.ready()
            with self.assertRaises(Trouble):
                reader.read(SOUND, lambda: None)
            self.assertEqual(factory.call_count, 1)

    def test_close_during_inflight_make_cleans_up_immediately(self):
        in_make, release, made = threading.Event(), threading.Event(), mock.Mock(up=lambda: True)

        def slow_make(_):
            in_make.set()
            release.wait(5)
            return made

        reader = speech.Reader(conf(use="openai", model="ears"))
        errors = []
        with mock.patch.object(speech, "make", side_effect=slow_make):
            def run_read():
                try:
                    reader.read(SOUND, lambda: None)
                except Exception as err:
                    errors.append(err)

            t_read = threading.Thread(target=run_read)
            t_read.start()
            self.assertTrue(in_make.wait(5))
            t_close = threading.Thread(target=reader.close)
            t_close.start()
            end = time.monotonic() + 2
            while not reader.closed and time.monotonic() < end:
                time.sleep(0.005)
            self.assertTrue(reader.closed)
            release.set()
            t_read.join(5)
            t_close.join(5)
        self.assertFalse(t_read.is_alive())
        self.assertFalse(t_close.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], Trouble)
        made.close.assert_called_once()
        self.assertIsNone(reader.model)

    def test_close_waits_for_inflight_read_without_attribute_error(self):
        in_ask, release = threading.Event(), threading.Event()
        made = mock.Mock(up=lambda: True)

        def slow_ask(*_):
            in_ask.set()
            release.wait(5)
            yield "hello world"

        made.ask.side_effect = slow_ask
        reader = speech.Reader(conf(use="openai", model="ears"))
        out = []
        with mock.patch.object(speech, "make", return_value=made):
            t_read = threading.Thread(target=lambda: out.append(reader.read(SOUND, lambda: None)))
            t_read.start()
            self.assertTrue(in_ask.wait(5))
            t_close = threading.Thread(target=reader.close)
            t_close.start()
            time.sleep(0.05)
            # While ask() is running under reader.lock, close() must not null reader.model.
            self.assertIs(reader.model, made)
            release.set()
            t_read.join(5)
            t_close.join(5)
        self.assertEqual(out, ["hello world"])
        self.assertTrue(reader.closed)
        self.assertIsNone(reader.model)
        made.close.assert_called_once()

    def test_failed_read_drops_model_without_permanently_closing_reader(self):
        first = mock.Mock(up=lambda: True)
        first.ask.side_effect = Trouble("timeout")
        second = mock.Mock(up=lambda: True)
        second.ask.return_value = iter(["recovered"])
        reader = speech.Reader(conf(use="openai", model="ears"))
        with mock.patch.object(speech, "make", side_effect=[first, second]):
            with self.assertRaisesRegex(Trouble, "timeout"):
                reader.read(SOUND, lambda: None)
            self.assertFalse(reader.closed)
            self.assertIsNone(reader.model)
            first.close.assert_called_once()
            self.assertEqual(reader.read(SOUND, lambda: None), "recovered")
            reader.close()
            second.close.assert_called_once()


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
