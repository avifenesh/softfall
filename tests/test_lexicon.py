"""Tests for local screen-context lexicon extraction, acoustic retrieval, and snapping."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "softfall"))

import hands
import lexicon
import settings


class UserWords(unittest.TestCase):
    def test_load_user_words_ignores_comments_blanks_and_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            words_file = Path(tmp) / "words.txt"
            words_file.write_text(
                "# Personal glossary\n\n  Softfall  \n# another comment\npytest\nsoftfall\nSpeechAnalyzer\n   \n",
                encoding="utf-8",
            )
            self.assertEqual(lexicon.load_user_words(words_file), ["Softfall", "pytest", "SpeechAnalyzer"])

    def test_load_user_words_missing_file_returns_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(lexicon.load_user_words(Path(tmp) / "missing.txt"), [])

    def test_load_user_words_defaults_to_settings_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "words.txt").write_text("AcmeCorp\n# skip\nCobalt\n", encoding="utf-8")
            with mock.patch.object(settings, "home", home):
                self.assertEqual(lexicon.load_user_words(), ["AcmeCorp", "Cobalt"])


class Extract(unittest.TestCase):
    def test_safe_against_none_and_malformed_inputs(self):
        self.assertEqual(lexicon.extract(None), [])
        self.assertEqual(lexicon.extract(None, desk=None, user_words=None), [])
        weird_look = hands.Look(None, nodes=[{"role": "button", "name": None, "text": None}, {"role": "label"}])
        self.assertEqual(lexicon.extract(weird_look, desk={"focus": None, "windows": [None]}), [])

    def test_extracts_entities_from_nodes_desk_and_user_words(self):
        nodes = [
            {"index": 1, "role": "page tab", "name": "test_lexicon.py — Softfall"},
            {"index": 2, "role": "push button", "name": "Fine tuning (Ctrl+S)"},
            {"index": 3, "role": "text", "name": "Recipient", "text": {"content": "To: dana.cohen@acme.com about SpeechAnalyzer and load_user_words in settings.toml"}},
            {"index": 4, "role": "list item", "name": "Alan Turing"},
            {"index": 5, "role": "heading", "name": "ONNX Runtime"},
            {"index": 6, "role": "password text", "name": "Password", "text": {"content": "SuperSecretPass99"}},
            {"index": 7, "role": "text", "name": "Enter PIN", "text": {"content": "SecretPinToken"}},
        ]
        win = {"id": 1, "app": "Visual Studio Code", "title": "lexicon.py - sample-repo - Visual Studio Code"}
        look = hands.Look(win, wid=1, nodes=nodes)
        desk = {"focus": win, "windows": [win, {"id": 2, "app": "Slack", "title": "Omer Levi | Slack"}]}

        got = lexicon.extract(look, desk=desk, user_words=["Softfall", "pytest"])
        got_set = set(got)
        for expected in (
            "Softfall",
            "pytest",
            "dana.cohen@acme.com",
            "SpeechAnalyzer",
            "load_user_words",
            "settings.toml",
            "test_lexicon.py",
            "lexicon.py",
            "Fine tuning",
            "Alan Turing",
            "Omer Levi",
            "ONNX",
            "sample-repo",
        ):
            self.assertIn(expected, got_set, f"Missing expected candidate: {expected}")

        # Password fields must never leak into the lexicon
        self.assertNotIn("SuperSecretPass99", got_set)
        self.assertNotIn("SecretPinToken", got_set)
        # Deduplicated case-insensitively with user_words casing winning
        self.assertEqual(sum(1 for x in got if x.casefold() == "softfall"), 1)
        self.assertEqual(got[0], "Softfall")


class SelectAndSnap(unittest.TestCase):
    def _build_large_pool(self) -> list[str]:
        pool: list[str] = [
            "Softfall",
            "pytest",
            "PyTorch",
            "SpeechAnalyzer",
            "load_user_words",
            "dana@acme.com",
            "settings.toml",
            "Kubernetes",
            "Dana",
            "Claude",
            "Alan Turing",
            "FastAPI",
        ]
        prefixes = ["Alpha", "Beta", "Gamma", "Delta", "Omega", "Nova", "Vortex", "Prism", "Quantum", "Zenith"]
        suffixes = ["Service", "Manager", "Worker", "Engine", "Router", "Parser", "Client", "Buffer", "Broker", "Codec"]
        idx = 0
        while len(pool) < 2000:
            p = prefixes[idx % len(prefixes)]
            s = suffixes[(idx // len(prefixes)) % len(suffixes)]
            kind = idx % 4
            if kind == 0:
                pool.append(f"{p}{s}{idx:04d}")
            elif kind == 1:
                pool.append(f"{p.lower()}_{s.lower()}_{idx:04d}")
            elif kind == 2:
                pool.append(f"{p.lower()}-{s.lower()}-{idx:04d}.py")
            else:
                pool.append(f"user{idx:04d}@{p.lower()}corp.example")
            idx += 1
        self.assertEqual(len(pool), 2000)
        return pool

    def test_two_thousand_term_pool_selects_bounded_hits_with_zero_false_flips(self):
        pool = self._build_large_pool()

        # Relevant utterances find the intended terms within limit=32
        hits = lexicon.select("open soft fall and run pie test on load user words in settings dot toml", pool, limit=32)
        self.assertLessEqual(len(hits), 32)
        for want in ("Softfall", "pytest", "load_user_words", "settings.toml"):
            self.assertIn(want, hits)

        # Unrelated ordinary sentences must yield 0 false flips across all 2,000 candidates
        unrelated = [
            "The weather is nice today and I want some coffee.",
            "Please schedule the meeting for tomorrow morning.",
            "The quick brown fox jumps over the lazy dog.",
            "We are done with lunch and going home now.",
            "I think we should take a short break before dinner.",
        ]
        for sentence in unrelated:
            selected = lexicon.select(sentence, pool, limit=32)
            self.assertEqual(selected, [], f"False flip on {sentence!r}: {selected}")
            self.assertEqual(lexicon.snap(sentence, pool[:50]), sentence)

    def test_select_respects_limit_and_handles_edge_inputs(self):
        self.assertEqual(lexicon.select("", ["Softfall"]), [])
        self.assertEqual(lexicon.select("softfall", []), [])
        self.assertEqual(lexicon.select("softfall", ["Softfall"], limit=0), [])
        many = ["Softfall" if i == 0 else f"term{i:02d}" for i in range(50)]
        transcript = " ".join(many)
        selected = lexicon.select(transcript, many, limit=10)
        self.assertEqual(len(selected), 10)

    def test_phonetic_selection_handles_asr_splits_and_near_homophones(self):
        cands = ["Softfall", "pytest", "PyTorch", "Kubernetes", "Dana", "Claude", "Alan Turing", "SpeechAnalyzer"]
        self.assertIn("PyTorch", lexicon.select("train it with pie torch", cands))
        self.assertIn("Kubernetes", lexicon.select("deploy to kuber net ease", cands))
        self.assertIn("Dana", lexicon.select("write to Donna", cands))
        self.assertIn("Claude", lexicon.select("ask Claud to review", cands))
        self.assertIn("Alan Turing", lexicon.select("search for Alan Touring", cands))
        self.assertIn("SpeechAnalyzer", lexicon.select("enable speech analyzer", cands))

    def test_snap_conservative_deterministic_replacements(self):
        matched = ["Softfall", "pytest", "PyTorch", "SpeechAnalyzer", "load_user_words", "dana@acme.com", "settings.toml"]
        self.assertEqual(
            lexicon.snap("open soft fall and run pie test!", matched),
            "open Softfall and run pytest!",
        )
        self.assertEqual(
            lexicon.snap("check load user words in settings dot toml", matched),
            "check load_user_words in settings.toml",
        )
        self.assertEqual(
            lexicon.snap("email dana at acme dot com about speech analyzer", matched),
            "email dana@acme.com about SpeechAnalyzer",
        )
        self.assertEqual(
            lexicon.snap("use pie torch here", matched),
            "use PyTorch here",
        )

    def test_snap_does_not_cross_punctuation_or_falsely_flip_common_words(self):
        self.assertEqual(lexicon.snap("soft. fall", ["Softfall"]), "soft. fall")
        self.assertEqual(lexicon.snap("soft, fall", ["Softfall"]), "soft, fall")
        self.assertEqual(lexicon.snap("play soft ball today", ["Softfall"]), "play soft ball today")
        self.assertEqual(lexicon.snap("we are done here", ["Dana"]), "we are done here")
        self.assertEqual(lexicon.snap("Settings opened", ["settings"]), "Settings opened")


if __name__ == "__main__":
    unittest.main()
