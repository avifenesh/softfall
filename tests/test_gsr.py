"""Tests for local-first GSR dictation cleanup and app-aware formatting."""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "softfall"))

import gsr


class AppKind(unittest.TestCase):
    def test_classifies_terminal_apps(self):
        for app in ("Terminal", "iTerm2", "Ghostty", "Alacritty", "Kitty", "WezTerm", "Konsole", "Ptyxis", "Warp"):
            self.assertEqual(gsr.app_kind(app), "terminal", app)

    def test_classifies_code_editors_and_web_ides(self):
        for app in ("Visual Studio Code", "Code", "Cursor", "Zed", "Xcode", "PyCharm", "IntelliJ IDEA", "Neovim", "Sublime Text"):
            self.assertEqual(gsr.app_kind(app), "code", app)
        self.assertEqual(gsr.app_kind("Google Chrome", "sample-repo - github.dev"), "code")
        self.assertEqual(gsr.app_kind("Firefox", "Notebook - Jupyter"), "code")

    def test_classifies_mail_apps_and_webmail(self):
        for app in ("Mail", "Thunderbird", "Outlook", "Mimestream", "Spark", "Fastmail"):
            self.assertEqual(gsr.app_kind(app), "mail", app)
        self.assertEqual(gsr.app_kind("Google Chrome", "Inbox (4) - user@example.com - Gmail"), "mail")
        self.assertEqual(gsr.app_kind("Safari", "Proton Mail"), "mail")

    def test_classifies_chat_apps_and_webchat(self):
        for app in ("Messages", "Slack", "Discord", "WhatsApp", "Telegram", "Signal"):
            self.assertEqual(gsr.app_kind(app), "chat", app)
        self.assertEqual(gsr.app_kind("Google Chrome", "Slack | #engineering"), "chat")
        self.assertEqual(gsr.app_kind("Firefox", "WhatsApp Web"), "chat")

    def test_defaults_to_prose(self):
        for app, title in (("Notes", "Ideas"), ("Obsidian", "Daily"), ("Safari", "Wikipedia"), ("", ""), (None, None)):
            self.assertEqual(gsr.app_kind(app, title), "prose")


class CleanLocal(unittest.TestCase):
    def test_removes_hesitation_fillers_and_stutters(self):
        self.assertEqual(
            gsr.clean("Um, I think, uh, we should ship tomorrow.", kind="prose"),
            "I think we should ship tomorrow.",
        )
        self.assertEqual(
            gsr.clean("er, I I want to check the, the file.", kind="prose"),
            "I want to check the file.",
        )
        self.assertEqual(
            gsr.clean("uhh let's go to to the office", kind="chat"),
            "let's go to the office",
        )
        # Legitimate grammatical doubles remain intact
        self.assertEqual(
            gsr.clean("I knew that that had had an effect.", kind="prose"),
            "I knew that that had had an effect.",
        )

    def test_resolves_inline_self_corrections(self):
        cases = [
            ("meet Thursday, no wait, Friday", "meet Friday"),
            ("Let's meet on Thursday, no wait, on Friday.", "Let's meet on Friday."),
            ("Send it at 3pm, actually make that 4pm.", "Send it at 4pm."),
            ("Book for 3 pm, actually make that 4 pm.", "Book for 4 pm."),
            ("Email Bob, I mean Alice, about the launch.", "Email Alice, about the launch."),
            ("Email Bob Smith, I mean Alice Jones.", "Email Alice Jones."),
            ("We need 5, sorry, 10 servers.", "We need 10 servers."),
            ("Tell him I'm late, scratch that, I'll call him later.", "I'll call him later."),
            ("meet Tuesday, no wait, Thursday, actually make that Friday", "meet Friday"),
        ]
        for raw, expected in cases:
            self.assertEqual(gsr.clean(raw, kind="prose"), expected, raw)

    def test_does_not_corrupt_ordinary_sentences(self):
        cases = [
            "I actually like this approach.",
            "I am sorry about that.",
            "Can you make that bigger?",
            "Please wait a minute.",
        ]
        for sentence in cases:
            self.assertEqual(gsr.clean(sentence, kind="prose"), sentence)

    def test_applies_lexicon_snap_when_hints_provided(self):
        hints = ["Softfall", "pytest", "load_user_words", "SpeechAnalyzer", "UnrelatedSymbol999"]
        self.assertEqual(
            gsr.clean("um, run pie test on load user words in soft fall", kind="terminal", hints=hints),
            "run pytest on load_user_words in Softfall",
        )
        self.assertEqual(
            gsr.clean("The weather is nice today.", kind="prose", hints=hints),
            "The weather is nice today.",
        )

    def test_app_kind_formatting_code_terminal_chat_mail(self):
        # Code preserves symbols and identifier casing
        self.assertEqual(
            gsr.clean("um load_user_words(path) -> list[str]", kind="code"),
            "load_user_words(path) -> list[str]",
        )
        # Terminal strips stray trailing period but preserves real dots like `git add .` / `cd ..`
        self.assertEqual(gsr.clean("pytest tests/test_gsr.py.", kind="terminal"), "pytest tests/test_gsr.py")
        self.assertEqual(gsr.clean("git add .", kind="terminal"), "git add .")
        self.assertEqual(gsr.clean("cd ..", kind="terminal"), "cd ..")

        # Chat strips trailing lone period on short messages, keeps ? ! ... and multi-sentence
        self.assertEqual(gsr.clean("Sounds good.", kind="chat"), "Sounds good")
        self.assertEqual(gsr.clean("Are you free?", kind="chat"), "Are you free?")
        self.assertEqual(gsr.clean("Sounds great!", kind="chat"), "Sounds great!")
        self.assertEqual(gsr.clean("Wait...", kind="chat"), "Wait...")
        self.assertEqual(gsr.clean("Sounds good. See you soon.", kind="chat"), "Sounds good. See you soon.")

        # Mail cleans paragraph breaks around greeting, body, and sign-off
        raw_mail = "Hi Dana,\nlet's meet Thursday, no wait, Friday.\n\n\n\nBest,\nSam"
        self.assertEqual(
            gsr.clean(raw_mail, kind="mail"),
            "Hi Dana,\n\nLet's meet Friday.\n\nBest,\nSam",
        )


class ModelPolishHook(unittest.TestCase):
    def test_optional_byom_model_ask_interface_receives_bounded_hints(self):
        seen_prompts = []

        class FakeModel:
            def ask(self, prompt, alive):
                seen_prompts.append(prompt)
                yield "Let's test Softfall with pytest."

        huge_hints = [f"SymbolName{i:03d}" for i in range(60)]
        out = gsr.clean("um let's test soft fall with pie test", kind="prose", hints=["Softfall", "pytest", *huge_hints], model=FakeModel())
        self.assertEqual(out, "Let's test Softfall with pytest.")
        self.assertEqual(len(seen_prompts), 1)
        self.assertIn("App kind: prose", seen_prompts[0])
        self.assertIn("Softfall", seen_prompts[0])
        self.assertIn("pytest", seen_prompts[0])
        # Hint line stays strictly <= 240 chars
        terms_line = next(line for line in seen_prompts[0].splitlines() if line.startswith("Terms: "))
        self.assertLessEqual(len(terms_line.removeprefix("Terms: ")), 240)

    def test_callable_model_and_fallbacks(self):
        self.assertEqual(gsr.clean("hello world", kind="chat", model=lambda _p: '"Hello world"'), "Hello world")
        self.assertEqual(gsr.clean("hello world", kind="chat", model=lambda _p: "```\nHello world\n```"), "Hello world")
        # Refusal, empty output, runaway expansion, or exception falls back safely to local pass
        self.assertEqual(gsr.clean("um hello world.", kind="chat", model=lambda _p: "I'm sorry, I cannot assist with this text."), "hello world")
        self.assertEqual(gsr.clean("um hello world.", kind="chat", model=lambda _p: ""), "hello world")
        self.assertEqual(gsr.clean("hello world", kind="chat", model=lambda _p: "word " * 50), "hello world")
        failing = mock.Mock(side_effect=RuntimeError("offline"))
        self.assertEqual(gsr.clean("um hello world.", kind="chat", model=failing), "hello world")


if __name__ == "__main__":
    unittest.main()
