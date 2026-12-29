"""Unit tests for turn.py (Whisper Slaney mel filterbank and Smart Turn v3 inference wrapper)."""

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "softfall"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Reuse the stdlib fallback shim when voice-venv packages are absent (no-op when real numpy is installed).
import test_ears  # noqa: E402

test_ears._install_voice_shims()

import numpy as np  # noqa: E402
import turn  # noqa: E402
from sound import RATE  # noqa: E402


class MelFilterTests(unittest.TestCase):
    def test_mel_filters_shape_non_negative_and_monotonic_peaks(self):
        filters = turn.mel_filters()
        self.assertEqual(filters.shape, (80, 201))
        rows = filters.tolist()
        peaks = []
        for row in rows:
            self.assertEqual(len(row), 201)
            self.assertTrue(all(v >= 0.0 and v == v for v in row))  # non-negative, not NaN
            self.assertGreater(sum(row), 0.0)
            peaks.append(max(range(len(row)), key=row.__getitem__))
        # Peak frequency bins must increase non-decreasingly across the 80 mel bands,
        # starting near DC and reaching near Nyquist (bin 200).
        for prev, nxt in zip(peaks, peaks[1:]):
            self.assertGreaterEqual(nxt, prev)
        self.assertLess(peaks[0], 5)
        self.assertGreater(peaks[-1], 185)


class TurnInferenceTests(unittest.TestCase):
    def test_endpoint_worker_sleeps_between_polls_on_linux(self):
        options = mock.Mock()
        with mock.patch.object(turn.sys, "platform", "linux"), mock.patch.object(turn, "MODEL") as path, \
             mock.patch.object(turn.onnxruntime, "SessionOptions", return_value=options), \
             mock.patch.object(turn.onnxruntime, "InferenceSession"), mock.patch.object(turn.Turn, "done", return_value=0.5):
            path.exists.return_value = True
            t = turn.Turn(providers=["CPUExecutionProvider"])
            self.assertIsNotNone(t.model)
            self.assertEqual(options.intra_op_num_threads, 2)
            options.add_session_config_entry.assert_any_call("session.intra_op.allow_spinning", "0")

    def test_turn_without_model_returns_none(self):
        fake_path = types.SimpleNamespace(exists=lambda: False)
        with mock.patch.object(turn, "MODEL", fake_path):
            t = turn.Turn()
        self.assertIsNone(t.model)
        self.assertIsNone(t.done(np.zeros(RATE, np.float32)))

    def test_turn_with_mocked_session_shapes_truncation_and_padding(self):
        calls = []

        class FakeSession:
            def __init__(self, path, options, providers=None):
                self.path = path
                self.options = options
                self.providers = providers

            def run(self, _outputs, inputs):
                feat = inputs["input_features"]
                calls.append((feat.shape, feat))
                return [np.array([[0.87]], np.float32)]

        fake_path = types.SimpleNamespace(exists=lambda: True, __str__=lambda self: "/fake/smart-turn.onnx")
        with mock.patch.object(turn, "MODEL", fake_path), \
             mock.patch.object(turn.onnxruntime, "InferenceSession", FakeSession):
            t = turn.Turn(providers=["CPUExecutionProvider"])

        self.assertIsNotNone(t.model)
        self.assertEqual(t.model.providers, ["CPUExecutionProvider"])
        self.assertEqual(t.model.options.intra_op_num_threads, 2)
        # Warmup ran during __init__ with expected (1, 80, 800) feature tensor.
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], (1, 80, 800))

        # Short audio (0.5s) is zero-padded to 8s and produces (1, 80, 800).
        short_audio = np.array([0.1 * ((i % 16) - 8) / 8.0 for i in range(RATE // 2)], np.float32)
        prob_short = t.done(short_audio)
        self.assertAlmostEqual(prob_short, 0.87, places=5)
        self.assertEqual(calls[-1][0], (1, 80, 800))

        # Long audio (>8s, 10s) is truncated to the last SPAN (8s) and produces (1, 80, 800).
        long_audio = np.zeros(10 * RATE, np.float32)
        prob_long = t.done(long_audio)
        self.assertAlmostEqual(prob_long, 0.87, places=5)
        self.assertEqual(calls[-1][0], (1, 80, 800))

        # Constant/zero audio produces finite log-mel features (no NaN/Inf).
        feat_vals = calls[-1][1].reshape(-1).tolist()
        self.assertTrue(all(v == v and abs(v) < 1e6 for v in feat_vals))

    def test_coreml_probe_on_macos_arm64_and_warmup_fallback_to_cpu(self):
        # 1) preferred_providers chooses CoreML (ANE) on macOS arm64 when available.
        with mock.patch.object(turn.sys, "platform", "darwin"), \
             mock.patch.object(turn.platform, "machine", return_value="arm64"), \
             mock.patch.dict("os.environ", {"SOFTFALL_NO_COREML": "", "SOFTFALL_ORT_PROVIDER": ""}, clear=False), \
             mock.patch.object(turn.onnxruntime, "get_available_providers", create=True, return_value=["CoreMLExecutionProvider", "CPUExecutionProvider"]):
            provs = turn.preferred_providers()
        self.assertEqual(provs[0][0], "CoreMLExecutionProvider")
        self.assertEqual(provs[0][1]["MLComputeUnits"], "CPUAndNeuralEngine")
        self.assertEqual(provs[1], "CPUExecutionProvider")

        # Non-macOS falls back to CPUExecutionProvider.
        with mock.patch.object(turn.sys, "platform", "linux"), \
             mock.patch.object(turn.platform, "machine", return_value="x86_64"):
            self.assertEqual(turn.preferred_providers(), ["CPUExecutionProvider"])

        # 2) CoreML returning NaN on warmup falls back safely to CPUExecutionProvider.
        attempted = []

        class FlakyCoreMLSession:
            def __init__(self, _path, _options, providers=None):
                self.providers = list(providers or [])
                attempted.append(self.providers)

            def run(self, _outputs, _inputs):
                if self.providers and isinstance(self.providers[0], tuple) and self.providers[0][0] == "CoreMLExecutionProvider":
                    return [np.array([[float("nan")]], np.float32)]
                return [np.array([[0.82]], np.float32)]

        fake_path = types.SimpleNamespace(exists=lambda: True, __str__=lambda self: "/fake/smart-turn.onnx")
        with mock.patch.object(turn, "MODEL", fake_path), \
             mock.patch.object(turn.sys, "platform", "darwin"), \
             mock.patch.object(turn.platform, "machine", return_value="arm64"), \
             mock.patch.dict("os.environ", {"SOFTFALL_NO_COREML": "", "SOFTFALL_ORT_PROVIDER": ""}, clear=False), \
             mock.patch.object(turn.onnxruntime, "get_available_providers", create=True, return_value=["CoreMLExecutionProvider", "CPUExecutionProvider"]), \
             mock.patch.object(turn.onnxruntime, "InferenceSession", FlakyCoreMLSession):
            t = turn.Turn()
        self.assertEqual(len(attempted), 2)
        self.assertEqual(t.providers, ["CPUExecutionProvider"])
        self.assertAlmostEqual(t.done(np.zeros(RATE, np.float32)), 0.82, places=5)

    def test_dual_mode_prosody_and_evaluate(self):
        class StubSession:
            def __init__(self, _path, _options, providers=None):
                self.providers = providers

            def run(self, _outputs, _inputs):
                return [np.array([[0.88]], np.float32)]

        fake_path = types.SimpleNamespace(exists=lambda: True, __str__=lambda self: "/fake/smart-turn.onnx")
        with mock.patch.object(turn, "MODEL", fake_path), \
             mock.patch.object(turn.onnxruntime, "InferenceSession", StubSession):
            t = turn.Turn(providers=["CPUExecutionProvider"])

        # Short imperative with falling cadence + 260ms trailing silence -> fast_final=True.
        imp_audio = np.concatenate([
            np.full(int(0.55 * RATE), 0.25, np.float32),
            np.full(int(0.25 * RATE), 0.08, np.float32),
            np.zeros(int(0.26 * RATE), np.float32),
        ])
        res_imp = t.evaluate(imp_audio, pause_ms=260)
        self.assertAlmostEqual(res_imp["over"], 0.88, places=5)
        self.assertEqual(res_imp["pause_ms"], 260)
        self.assertEqual(res_imp["prosody"]["mode"], "imperative")
        self.assertTrue(res_imp["prosody"]["falling"])
        self.assertTrue(res_imp["prosody"]["fast_final"])

        # Too-short pause (100ms < 250ms) does NOT trigger fast_final.
        res_early = t.evaluate(imp_audio, pause_ms=100)
        self.assertFalse(res_early["prosody"]["fast_final"])

        # Longer dictation (3.5s) -> dictation mode, fast_final=False even with high over.
        dict_audio = np.concatenate([
            np.full(int(3.5 * RATE), 0.2, np.float32),
            np.zeros(int(0.3 * RATE), np.float32),
        ])
        res_dict = t.evaluate(dict_audio, pause_ms=300)
        self.assertEqual(res_dict["prosody"]["mode"], "dictation")
        self.assertFalse(res_dict["prosody"]["fast_final"])

        # Empty audio handled cleanly.
        empty_cue = turn.prosody(np.zeros(0, np.float32), pause_ms=0)
        self.assertEqual(empty_cue["voiced_ms"], 0)
        self.assertEqual(empty_cue["mode"], "dictation")


if __name__ == "__main__":
    unittest.main()
