"""Unit tests for sound.py, people.py, and ears.py (capture timestamps, bounded queue, SF-15, <0.8s enrolled speaker)."""

import io
import json
import math
import os
import struct
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "softfall"))


def _install_voice_shims():
    """Install lightweight stdlib shims ONLY when voice-venv packages are absent (e.g. system python3.12)."""
    try:
        import numpy as np  # noqa: F401
    except ImportError:
        np = types.ModuleType("numpy")
        np._softfall_shim = True
        np.float32 = float
        np.float64 = float

        class Arr:
            def __init__(self, data, shape=None):
                if isinstance(data, Arr):
                    self._data = list(data._data)
                    self.shape = data.shape
                elif shape is not None:
                    self._data = list(data)
                    self.shape = tuple(shape)
                elif isinstance(data, (list, tuple)) and data and isinstance(data[0], (list, tuple, Arr)):
                    rows = [r._data if isinstance(r, Arr) else list(r) for r in data]
                    self.shape = (len(rows), len(rows[0]) if rows else 0)
                    self._data = [x for r in rows for x in r]
                else:
                    self._data = list(data)
                    self.shape = (len(self._data),)

            def __len__(self):
                return self.shape[0]

            def __iter__(self):
                if len(self.shape) == 1:
                    return iter(self._data)
                stride = 1
                for d in self.shape[1:]:
                    stride *= d
                return (Arr(self._data[i * stride : (i + 1) * stride], self.shape[1:]) for i in range(self.shape[0]))

            def _binop(self, other, fn):
                if isinstance(other, Arr):
                    if self.shape == other.shape:
                        return Arr([fn(a, b) for a, b in zip(self._data, other._data)], self.shape)
                    if len(self.shape) == 2 and len(other.shape) == 2:
                        r = max(self.shape[0], other.shape[0])
                        c = max(self.shape[1], other.shape[1])
                        out = []
                        for i in range(r):
                            si = 0 if self.shape[0] == 1 else i
                            oi = 0 if other.shape[0] == 1 else i
                            for j in range(c):
                                sj = 0 if self.shape[1] == 1 else j
                                oj = 0 if other.shape[1] == 1 else j
                                out.append(fn(self._data[si * self.shape[1] + sj], other._data[oi * other.shape[1] + oj]))
                        return Arr(out, (r, c))
                    if len(self.shape) == 2 and len(other.shape) == 1 and self.shape[1] == other.shape[0]:
                        r, c = self.shape
                        return Arr([fn(self._data[i * c + j], other._data[j]) for i in range(r) for j in range(c)], (r, c))
                return Arr([fn(a, other) for a in self._data], self.shape)

            def __add__(self, o): return self._binop(o, lambda a, b: a + b)
            def __radd__(self, o): return self._binop(o, lambda a, b: b + a)
            def __sub__(self, o): return self._binop(o, lambda a, b: a - b)
            def __rsub__(self, o): return self._binop(o, lambda a, b: b - a)
            def __mul__(self, o): return self._binop(o, lambda a, b: a * b)
            def __rmul__(self, o): return self._binop(o, lambda a, b: b * a)
            def __truediv__(self, o): return self._binop(o, lambda a, b: a / b)
            def __rtruediv__(self, o): return self._binop(o, lambda a, b: b / a)
            def __pow__(self, o): return self._binop(o, lambda a, b: a ** b)
            def __lt__(self, o): return self._binop(o, lambda a, b: a < b)
            def __le__(self, o): return self._binop(o, lambda a, b: a <= b)
            def __gt__(self, o): return self._binop(o, lambda a, b: a > b)
            def __ge__(self, o): return self._binop(o, lambda a, b: a >= b)

            def __matmul__(self, o):
                if len(self.shape) == 1 and len(o.shape) == 1:
                    return sum(a * b for a, b in zip(self._data, o._data))
                r, k = self.shape
                k2, c = o.shape
                assert k == k2
                out = [0.0] * (r * c)
                for i in range(r):
                    base = i * k
                    nz = [(m, self._data[base + m]) for m in range(k) if self._data[base + m] != 0.0]
                    if not nz:
                        continue
                    for j in range(c):
                        s = 0.0
                        for m, a in nz:
                            b = o._data[m * c + j]
                            if b != 0.0:
                                s += a * b
                        out[i * c + j] = s
                return Arr(out, (r, c))

            @property
            def T(self):
                r, c = self.shape
                out = [0.0] * (r * c)
                for i in range(r):
                    for j in range(c):
                        out[j * r + i] = self._data[i * c + j]
                return Arr(out, (c, r))

            def astype(self, _dtype):
                return Arr(self._data, self.shape)

            def clip(self, lo, hi):
                return Arr([min(hi, max(lo, x)) for x in self._data], self.shape)

            def tobytes(self):
                return struct.pack(f"<{len(self._data)}h", *(int(x) for x in self._data))

            def mean(self):
                return sum(self._data) / len(self._data) if self._data else 0.0

            def var(self):
                m = self.mean()
                return sum((x - m) ** 2 for x in self._data) / len(self._data) if self._data else 0.0

            def max(self):
                return max(self._data)

            def reshape(self, *dims):
                if dims == (-1,):
                    return Arr(self._data, (len(self._data),))
                return Arr(self._data, dims)

            def __getitem__(self, idx):
                if idx is None:
                    return Arr(self._data, (1,) + self.shape)
                if isinstance(idx, tuple):
                    if len(self.shape) == 1 and len(idx) == 2 and idx[1] is None:
                        sl = self._data[idx[0]] if isinstance(idx[0], slice) else [self._data[idx[0]]]
                        return Arr(sl, (len(sl), 1))
                    if len(self.shape) == 2 and len(idx) == 2:
                        r, c = self.shape
                        i, j = idx
                        return self._data[i * c + j]
                if len(self.shape) == 1:
                    if isinstance(idx, slice):
                        return Arr(self._data[idx])
                    return self._data[idx]
                if len(self.shape) == 2:
                    r, c = self.shape
                    if isinstance(idx, slice):
                        rows = range(*idx.indices(r))
                        out = []
                        for i in rows:
                            out.extend(self._data[i * c : (i + 1) * c])
                        return Arr(out, (len(rows), c))
                    return Arr(self._data[idx * c : (idx + 1) * c], (c,))
                raise IndexError(idx)

            def tolist(self):
                if len(self.shape) == 1:
                    return list(self._data)
                r, c = self.shape
                return [self._data[i * c : (i + 1) * c] for i in range(r)]

        np.ndarray = Arr
        np.array = lambda x, dtype=None: x if isinstance(x, Arr) else Arr(x)
        np.asarray = np.array
        np.zeros = lambda n, dtype=None: Arr([0.0] * (n if isinstance(n, int) else n[0] * n[1]), (n,) if isinstance(n, int) else n)
        np.full = lambda n, v, dtype=None: Arr([float(v)] * n)
        np.arange = lambda a, b=None, step=1: Arr([float(a + i * step) for i in range(int(math.ceil(((b - a) if b is not None else a) / step)))]) if b is not None else Arr([float(i) for i in range(int(a))])
        np.linspace = lambda a, b, n: Arr([float(a) + (float(b) - float(a)) * i / (n - 1) for i in range(n)])
        np.concatenate = lambda parts: Arr([x for p in parts for x in (p._data if isinstance(p, Arr) else p)])
        np.frombuffer = lambda buf, dtype="<i2": Arr(list(struct.unpack(f"<{len(buf) // 2}h", buf)))
        np.sqrt = lambda x: Arr([math.sqrt(v) for v in x._data], x.shape) if isinstance(x, Arr) else math.sqrt(x)
        np.mean = lambda x: x.mean() if isinstance(x, Arr) else (sum(x) / len(x) if x else 0.0)
        np.log10 = lambda x: Arr([math.log10(v) for v in x._data], x.shape) if isinstance(x, Arr) else math.log10(x)
        np.log = lambda x: Arr([math.log(v) for v in x._data], x.shape) if isinstance(x, Arr) else math.log(x)
        np.exp = lambda x: Arr([math.exp(v) for v in x._data], x.shape) if isinstance(x, Arr) else math.exp(x)
        np.abs = lambda x: Arr([abs(v) for v in x._data], x.shape) if isinstance(x, Arr) else abs(x)
        np.flatnonzero = lambda x: [i for i, v in enumerate(x) if v]
        np.array_equal = lambda x, y: x.tolist() == y.tolist()
        np.maximum = lambda a, b: (a._binop(b, max) if isinstance(a, Arr) else (b._binop(a, max) if isinstance(b, Arr) else max(a, b)))
        np.minimum = lambda a, b: (a._binop(b, min) if isinstance(a, Arr) else (b._binop(a, min) if isinstance(b, Arr) else min(a, b)))
        np.where = lambda cond, a, b: Arr([av if c else bv for c, av, bv in zip(cond._data, a._data, b._data)], cond.shape) if isinstance(cond, Arr) else (a if cond else b)
        np.hanning = lambda n: Arr([0.5 - 0.5 * math.cos(2 * math.pi * i / (n - 1)) for i in range(n)])
        np.interp = lambda xs, xp, fp: Arr([fp._data[min(len(fp._data) - 1, max(0, int(x)))] for x in xs._data])

        def _pad(arr, pad_width, mode="constant"):
            data = arr._data
            left, right = (pad_width, pad_width) if isinstance(pad_width, int) else pad_width
            if mode == "reflect":
                pre = [data[i] for i in range(left, 0, -1)]
                post = [data[len(data) - 2 - i] for i in range(right)]
                return Arr(pre + data + post)
            return Arr([0.0] * left + data + [0.0] * right)

        np.pad = _pad

        def _save(f, arr):
            f.write(json.dumps(arr._data if isinstance(arr, Arr) else list(arr)).encode("utf-8"))

        def _load(path_or_f):
            raw = Path(path_or_f).read_bytes() if isinstance(path_or_f, (str, Path)) else path_or_f.read()
            return Arr(json.loads(raw.decode("utf-8")))

        np.save = _save
        np.load = _load

        linalg = types.SimpleNamespace(norm=lambda v: math.sqrt(sum(x * x for x in (v._data if isinstance(v, Arr) else v))))
        np.linalg = linalg

        def _sliding_window_view(arr, window):
            d = arr._data
            n = len(d) - window + 1

            class _View:
                def __getitem__(self, sl):
                    idxs = range(*sl.indices(n))
                    rows = [d[i : i + window] for i in idxs]
                    return Arr([x for r in rows for x in r], (len(rows), window))

            return _View()

        np.lib = types.SimpleNamespace(stride_tricks=types.SimpleNamespace(sliding_window_view=_sliding_window_view))

        def _rfft_2d(mat, axis=1):
            r, n = mat.shape
            k_max = n // 2 + 1
            out = [0j] * (r * k_max)
            # 20x20 Cooley-Tukey when n == 400; direct DFT otherwise.
            if n == 400:
                import cmath

                n1, n2 = 20, 20
                w1 = [[cmath.exp(-2j * math.pi * j * k / n1) for j in range(n1)] for k in range(n1)]
                tw = [[cmath.exp(-2j * math.pi * m * k / n) for k in range(n2)] for m in range(n1)]
                for row in range(r):
                    base = row * n
                    vals = mat._data[base : base + n]
                    if not any(vals):
                        continue
                    # First stage: 20 DFTs of length 20
                    stage = [[0j] * n2 for _ in range(n1)]
                    for p in range(n1):
                        for k2 in range(n2):
                            s = 0j
                            row_w = w1[k2]
                            for j in range(n2):
                                v = vals[j * n1 + p]
                                if v:
                                    s += v * row_w[j]
                            stage[p][k2] = s * tw[p][k2]
                    # Second stage: combine for k = k1 * 20 + k2 < 201
                    out_base = row * k_max
                    for k in range(k_max):
                        k1, k2 = divmod(k, n2)
                        row_w = w1[k1]
                        s = 0j
                        for p in range(n1):
                            s += stage[p][k2] * row_w[p]
                        out[out_base + k] = s
                return Arr(out, (r, k_max))
            import cmath

            for row in range(r):
                base = row * n
                vals = mat._data[base : base + n]
                if not any(vals):
                    continue
                for k in range(k_max):
                    s = 0j
                    for t, v in enumerate(vals):
                        if v:
                            s += v * cmath.exp(-2j * math.pi * k * t / n)
                    out[row * k_max + k] = s
            return Arr(out, (r, k_max))

        np.fft = types.SimpleNamespace(rfft=_rfft_2d)
        sys.modules["numpy"] = np

    for name in ("onnxruntime", "onnx_asr", "sherpa_onnx"):
        if name not in sys.modules:
            try:
                __import__(name)
            except ImportError:
                mod = types.ModuleType(name)
                if name == "onnxruntime":
                    mod.SessionOptions = lambda: types.SimpleNamespace(intra_op_num_threads=1, add_session_config_entry=mock.Mock())
                    mod.InferenceSession = mock.MagicMock()
                elif name == "onnx_asr":
                    mod.load_model = mock.MagicMock()
                elif name == "sherpa_onnx":
                    mod.VadModelConfig = lambda: types.SimpleNamespace(silero_vad=types.SimpleNamespace())
                    mod.VoiceActivityDetector = mock.MagicMock()
                    mod.SpeakerEmbeddingExtractorConfig = lambda **kw: types.SimpleNamespace(**kw)
                    mod.SpeakerEmbeddingExtractor = mock.MagicMock()
                sys.modules[name] = mod


_install_voice_shims()

import numpy as np  # noqa: E402
import ears  # noqa: E402
import people  # noqa: E402
import sound  # noqa: E402


class FakeVad:
    """Deterministic scriptable VAD for unit tests."""

    def __init__(self, script):
        # script: list of (is_speech_detected: bool, pop_count: int) per accepted frame
        self.script = list(script)
        self.idx = 0
        self.speaking = False
        self.queued = 0

    def accept_waveform(self, _frame):
        if self.idx < len(self.script):
            self.speaking, pops = self.script[self.idx]
            self.queued += pops
            self.idx += 1
        else:
            self.speaking = False

    def is_speech_detected(self):
        return self.speaking

    def empty(self):
        return self.queued <= 0

    def pop(self):
        self.queued -= 1


class SoundQueueAndTimestampsTests(unittest.TestCase):
    def test_frame_queue_drops_oldest_safely_when_full(self):
        fq = sound.FrameQueue(maxsize=250)
        for i in range(300):
            fq.put(i)
        self.assertEqual(fq.qsize(), 250)
        self.assertEqual(fq.dropped, 50)
        got = [fq.get(timeout=0.5) for _ in range(250)]
        self.assertEqual(got, list(range(50, 300)))

    def test_frames_stamps_capture_time_before_consumer_reads(self):
        raw_frame = struct.pack(f"<{sound.FRAME}h", *([1000] * sound.FRAME))
        buf = io.BytesIO(raw_frame * 3)

        class FakeProc:
            stdout = buf

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def terminate(self):
                pass

        times = iter([100.0, 100.032, 100.064])
        with mock.patch.dict("os.environ", {"SOFTFALL_WAV": "", "SOFTFALL_APP": "/bin/true"}, clear=False), \
             mock.patch.object(sound.subprocess, "Popen", return_value=FakeProc()), \
             mock.patch.object(sound.time, "monotonic", side_effect=lambda: next(times)):
            stamped = list(sound.frames("", stamped=True))
        self.assertEqual(len(stamped), 3)
        self.assertEqual([at for _, at in stamped], [100.0, 100.032, 100.064])
        self.assertEqual(len(stamped[0][0]), sound.FRAME)

        # Default stamped=False stays backward compatible yielding raw frames.
        buf2 = io.BytesIO(raw_frame * 2)
        FakeProc.stdout = buf2
        with mock.patch.dict("os.environ", {"SOFTFALL_WAV": "", "SOFTFALL_APP": "/bin/true"}, clear=False), \
             mock.patch.object(sound.subprocess, "Popen", return_value=FakeProc()):
            plain = list(sound.frames(""))
        self.assertEqual(len(plain), 2)
        self.assertNotIsInstance(plain[0], tuple)
        self.assertEqual(len(plain[0]), sound.FRAME)

    def test_recorder_bounded_queue_drops_oldest_and_exits_cleanly(self):
        released = threading.Event()

        def fake_frames(_mic, stamped=True):
            for i in range(10):
                yield (np.full(sound.FRAME, float(i), np.float32), 10.0 + i * 0.032)
            released.set()

        with mock.patch.object(sound, "frames", fake_frames):
            rec = sound.recorder("", maxsize=4, stamped=True)
            self.assertTrue(released.wait(2.0))
            time.sleep(0.02)
            items = list(rec)
        # Queue size 4 + EOF sentinel causes oldest frames to drop safely without blocking.
        self.assertLessEqual(len(items), 4)
        self.assertGreaterEqual(len(items), 1)
        # Last frame captured is preserved with its original capture timestamp.
        self.assertAlmostEqual(items[-1][1], 10.0 + 9 * 0.032, places=6)


class PeopleTests(unittest.TestCase):
    @unittest.skipIf(getattr(np, "_softfall_shim", False), "needs NumPy signal processing")
    def test_lenient_filter_requires_the_same_voice_on_a_marginal_match(self):
        p = people.People("speaker.onnx", "", match=0.11)
        p.known = {"Dana": np.array([1.0, 0.0]), "Sam": np.array([0.0, 1.0])}
        quiet = np.zeros(people.LEAST // 2, np.float32)
        word = np.full(people.LEAST, 0.2, np.float32)
        audio = np.concatenate([quiet, word, quiet])
        marginal = np.array([0.16, 0.0])
        other = np.array([0.14, 0.85])
        p.print = mock.Mock(side_effect=[marginal, other])
        self.assertEqual(p.who(audio), "")
        np.testing.assert_array_equal(p.print.call_args.args[0], word)
        p.print = mock.Mock(side_effect=[marginal, np.array([0.04, 0.0])])
        self.assertEqual(p.who(audio), "")
        p.print = mock.Mock(side_effect=[marginal, np.array([0.10, 0.0])])
        self.assertEqual(p.who(audio), "Dana")
        for vector, expected in ((other, "Sam"), (np.array([0.09, 0.0]), "")):
            p.print = mock.Mock(return_value=vector)
            self.assertEqual(p.who(audio), expected)
            p.print.assert_called_once()
        p.print = mock.Mock(return_value=marginal)
        self.assertEqual(p.who(word), "Dana")
        p.print.assert_called_once()

    def test_who_distinguishes_too_short_stranger_and_enrolled(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = people.People("speaker.onnx", tmp, match=0.5)
            # Nobody enrolled -> None.
            self.assertIsNone(p.who(np.zeros(people.LEAST, np.float32)))

            # Enrolled voice present.
            p.known = {"Dana": np.array([1.0, 0.0], np.float32)}
            # Too short (< 0.8s) -> "?", NOT "".
            self.assertEqual(p.who(np.zeros(people.LEAST - 1, np.float32)), "?")

            # Enrolled match (>= 0.8s) -> "Dana".
            p.print = lambda _audio: np.array([0.9, 0.435], np.float32)
            self.assertEqual(p.who(np.zeros(people.LEAST, np.float32)), "Dana")

            # Stranger (>= 0.8s, score <= match) -> "".
            p.print = lambda _audio: np.array([0.1, 0.99], np.float32)
            self.assertEqual(p.who(np.zeros(people.LEAST, np.float32)), "")

    def test_learn_uses_silero_vad_when_available_and_falls_back_to_rms(self):
        loud_frame = np.full(sound.FRAME, 0.5, np.float32)
        quiet_frame = np.zeros(sound.FRAME, np.float32)
        # 1) Silero VAD path: only frames where VAD detects speech are kept.
        vad = FakeVad([(False, 0), (True, 0), (True, 1), (True, 0)])
        seen_audio = []

        class StubPeople(people.People):
            def print(self, audio):
                seen_audio.append(len(audio))
                return np.array([1.0, 0.0], np.float32)

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "Dana.npy"
            with mock.patch.object(people, "ENOUGH", sound.FRAME * 2), \
                 mock.patch.object(people, "_make_vad", return_value=vad), \
                 mock.patch.object(people, "frames", return_value=iter([loud_frame, loud_frame, loud_frame, loud_frame])), \
                 mock.patch.object(people, "People", StubPeople), \
                 mock.patch("sys.stdout", io.StringIO()):
                people.learn("speaker.onnx", "", str(target))
            self.assertTrue(target.exists())
            self.assertEqual(seen_audio, [sound.FRAME * 2])
            self.assertTrue(vad.empty())

        # 2) RMS fallback path when Silero VAD is unavailable (_make_vad returns None).
        seen_audio.clear()
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "Dana.npy"
            with mock.patch.object(people, "ENOUGH", sound.FRAME * 2), \
                 mock.patch.object(people, "_make_vad", return_value=None), \
                 mock.patch.object(people, "frames", return_value=iter([quiet_frame, loud_frame, loud_frame])), \
                 mock.patch.object(people, "People", StubPeople), \
                 mock.patch("sys.stdout", io.StringIO()):
                people.learn("speaker.onnx", "", str(target))
            self.assertTrue(target.exists())
            self.assertEqual(seen_audio, [sound.FRAME * 2])


class EarsListenTests(unittest.TestCase):
    def test_low_onsets_reach_the_detector_with_bounded_gain(self):
        level = people.VadLevel()
        self.assertAlmostEqual(level.gain(np.full(sound.FRAME, 0.01, np.float32)) * 0.01, 1 / 32)
        self.assertEqual(level.gain(np.full(sound.FRAME, 0.4, np.float32)), 1)
        self.assertEqual(people.VadLevel().gain(np.zeros(sound.FRAME, np.float32)), 8)

    def test_quiet_parakeet_veto_leaves_the_original_and_positive_reading_alone(self):
        quiet = np.zeros(10 * sound.FRAME, np.float32)
        word = np.full(8 * sound.FRAME, 0.01, np.float32)
        backend = types.SimpleNamespace(name="nemo-conformer-tdt", recognize=mock.Mock())
        decoder = ears.StreamingDecoder(backend)
        for first in ("Yeah.", "Now."):
            backend.recognize.side_effect = ["Now.", "No."]
            self.assertEqual(decoder.check_reply([quiet, word, quiet], first), "No.")
            self.assertAlmostEqual(float(np.abs(backend.recognize.call_args.args[0]).max()), 1)
        self.assertEqual(backend.recognize.call_count, 4)
        self.assertAlmostEqual(float(word[0]), 0.01)
        backend.recognize.side_effect = ["Yes.", "Yes."]
        self.assertEqual(decoder.check_reply([quiet, word, quiet], "Yes."), "Yes.")
        self.assertAlmostEqual(float(np.abs(backend.recognize.call_args.args[0]).max()), 0.01)
        self.assertEqual(decoder.check_reply([quiet, word, quiet], "Yeah."), "Yeah.")

    def test_a_partial_syllable_in_note_does_not_veto_a_pending_action(self):
        quiet, word = np.zeros(sound.FRAME, np.float32), np.full(sound.FRAME, 0.1, np.float32)
        frames = [quiet] * 12 + [word] * 12 + [quiet] * 23
        script = [(False, 0)] * 12 + [(True, 0)] * 34 + [(False, 1)]
        everyone = types.SimpleNamespace(known={}, reload=lambda: None)

        def recognize(audio):
            return "No." if len(audio) < int(0.35 * sound.RATE) + 13 * sound.FRAME else "Note."

        events = self._run_listen(frames, script, recognize, everyone)
        self.assertEqual(events[-1]["text"], "Note.")
        self.assertFalse(any(e.get("text") == "No." for e in events))

    def test_quiet_onset_reaches_the_countdown_before_vad_declares_speech(self):
        quiet, word = np.zeros(sound.FRAME, np.float32), np.full(sound.FRAME, 0.002, np.float32)
        everyone = types.SimpleNamespace(known={}, reload=lambda: None)
        for offset in (6, 7):
            frames = [(f, i * 0.032) for i, f in enumerate([quiet] * offset + [word] * 4)]
            events = self._run_listen(frames, [(False, 0)] * len(frames), lambda _: "", everyone)
            levels = [e["at"] for e in events if e["t"] == "level" and (e["v"] or e.get("audible"))]
            self.assertEqual(levels[:1], [offset * 0.032])

    def test_quiet_speech_reaches_detector_without_changing_asr_or_voice_print(self):
        quiet, loud = (np.full(sound.FRAME, v, np.float32) for v in (0.002, 0.7))
        seen, heard, scored = [], [], []

        class Detector(FakeVad):
            def accept_waveform(self, frame):
                seen.append(float(frame[0]))
                super().accept_waveform(frame)

        vad = Detector([(True, 0)] * 32 + [(False, 1)] + [(False, 0)] * 2)
        speaker = types.SimpleNamespace(known={"Dana": True}, reload=lambda: None,
                                        who=lambda a: "?" if len(a) < people.LEAST else scored.append(float(a[-1])) or "Dana")
        asr = types.SimpleNamespace(recognize=lambda a: heard.append(float(a[-1])) or "word")
        turn = types.SimpleNamespace(done=lambda _: 0.9)
        ears.listen([quiet] * 33 + [loud, quiet], vad, asr, speaker, turn, 0.55, emit=lambda *a, **kw: None)
        self.assertGreater(seen[0], 0.008)
        self.assertAlmostEqual(seen[-2], 0.7)
        self.assertAlmostEqual(seen[-1], 0.002)
        self.assertTrue(heard and scored)
        for sample in heard + scored:
            self.assertAlmostEqual(sample, 0.002)

    def test_quiet_speech_over_a_steady_background_remains_audible_during_countdown(self):
        floor, word = (np.full(sound.FRAME, v, np.float32) for v in (0.001, 0.002))
        everyone = types.SimpleNamespace(known={}, reload=lambda: None)
        events = self._run_listen([floor] * 16 + [word] * 2, [(False, 0)] * 18, lambda _: "", everyone)
        last = [e for e in events if e["t"] == "level"][-1]
        self.assertTrue(last["v"] or last.get("audible"))

    def test_a_very_quiet_no_may_still_sound_like_now_at_normal_speed(self):
        quiet, word = np.zeros(12 * sound.FRAME, np.float32), np.full(8 * sound.FRAME, 0.004, np.float32)
        model = types.SimpleNamespace(name="nemo-conformer-tdt", recognize=lambda x: "No." if len(x) > 16000 else "Now.")
        self.assertEqual(ears.StreamingDecoder(model).check_reply([quiet, word, quiet], "Now."), "No.")

    def test_an_empty_final_cannot_grant_a_partial_or_veto_only_yes(self):
        quiet, word, noise = (np.full(sound.FRAME, v, np.float32) for v in (0., 0.1, 0.002))
        script = [(False, 0)] * 12 + [(True, 0)] * 31 + [(False, 1)]
        everyone = types.SimpleNamespace(known={}, reload=lambda: None)
        before = int(0.35 * sound.RATE)
        first, veto = before + 7 * sound.FRAME, before + 21 * sound.FRAME
        for early, tail in (("Oh.", noise), ("Yes.", noise), ("Close it.", noise), ("Yes.", quiet)):
            with self.subTest(early=early, rms=tail[0]):
                frames = [quiet] * 12 + [word] * 9 + [quiet] * 12 + [tail] + [quiet] * 10

                def recognize(audio):
                    if early == "Oh.":
                        return "Oh." if len(audio) < veto else "Yes." if len(audio) == veto else ""
                    return early if len(audio) == first else ""

                events = self._run_listen(frames, script, recognize, everyone)
                self.assertEqual(events[-1]["t"], "final")
                self.assertEqual(events[-1]["text"], "")

    def test_a_clipped_oh_only_gets_one_more_chance_to_cancel(self):
        quiet, word = np.zeros(sound.FRAME, np.float32), np.full(sound.FRAME, 0.1, np.float32)
        frames = [quiet] * 12 + [word] * 9 + [quiet] * 23
        script = [(False, 0)] * 12 + [(True, 0)] * 31 + [(False, 1)]
        everyone = types.SimpleNamespace(known={}, reload=lambda: None)
        for later, expected in (("No.", "No."), ("Oh.", "Oh."), ("Yes.", "Oh.")):
            calls = []

            def recognize(audio):
                calls.append(len(audio))
                return later if len(audio) >= int(0.35 * sound.RATE) + 21 * sound.FRAME else "Oh."

            events = self._run_listen(frames, script, recognize, everyone)
            self.assertEqual(events[-1]["text"], expected)
            self.assertEqual(len([x for x in calls if x >= int(0.35 * sound.RATE) + 21 * sound.FRAME]), 1)

    def test_conflicting_yes_needs_an_independent_final_yes(self):
        quiet, word = np.zeros(sound.FRAME, np.float32), np.full(sound.FRAME, 0.1, np.float32)
        frames = [quiet] * 12 + [word] * 12 + [quiet] * 23
        script = [(False, 0)] * 12 + [(True, 0)] * 34 + [(False, 1)]
        everyone = types.SimpleNamespace(known={}, reload=lambda: None)
        full = int(0.35 * sound.RATE) + 34 * sound.FRAME
        centered = 12 * sound.FRAME + 640 + 2 * int(0.3 * sound.RATE)
        for early, final, check, expected in (
            ("Yes.", "Yes.", "Yes.", "Yes."),
            ("Yes.", "Yeah.", "Yes.", "Yeah."),
            ("Yes.", "No.", "Yes.", "No."),
            ("Yeah.", "Yes.", "Yes.", "Yeah."),
            ("Yes.", "Yes.", "No.", "No."),
        ):
            with self.subTest(early=early, final=final, check=check):
                def recognize(audio):
                    if len(audio) == full:
                        return final
                    if len(audio) == centered:
                        return check
                    return early if len(audio) <= int(0.35 * sound.RATE) + 14 * sound.FRAME else "Yeah."

                events = self._run_listen(frames, script, recognize, everyone)
                self.assertEqual(events[-1]["text"], expected)
                self.assertFalse(any(e.get("text") == "Yes." and e["t"] != "final" for e in events))

    def test_faint_room_noise_cannot_overturn_a_checked_no_during_the_same_pause(self):
        quiet, word, noise = (np.full(sound.FRAME, v, np.float32) for v in (0., 0.1, 0.002))
        frames = [quiet] * 12 + [word] * 9 + [quiet] * 10 + [noise] * 5 + [quiet] * 7
        script = [(False, 0)] * 12 + [(True, 0)] * 30 + [(False, 1)]
        checked = []

        def recognize(audio):
            if len(audio) == 9 * sound.FRAME + 640 + 2 * int(0.3 * sound.RATE):
                checked.append(True)
                return "No."
            return "Yes." if checked else "Yeah."

        events = self._run_listen(frames, script, recognize, types.SimpleNamespace(known={}, reload=lambda: None))
        self.assertEqual(events[-1]["text"], "No.")
        self.assertEqual(len(checked), 1)

    def test_quiet_correction_after_an_apparent_pause_reaches_the_final(self):
        quiet, first, last = (np.full(sound.FRAME, v, np.float32) for v in (0., 0.2, 0.003))
        frames = [first] * 10 + [quiet] * 10 + [last] * 9 + [quiet] * 18

        def recognize(audio):
            return "Yes, actually no." if any(0.002 < x < 0.004 for x in audio) else "Yes."

        events = self._run_listen(frames, [(True, 0)] * (len(frames) - 1) + [(False, 1)], recognize,
                                  types.SimpleNamespace(known={}, reload=lambda: None))
        self.assertEqual(events[-1]["text"], "Yes, actually no.")

    def test_word_boundaries_tolerate_a_steady_noise_floor(self):
        noise = np.full(12 * sound.FRAME, 0.002, np.float32)
        word = np.full(9 * sound.FRAME, 0.1, np.float32)
        decoder = ears.StreamingDecoder(types.SimpleNamespace(recognize=lambda _: "No."))
        self.assertEqual(decoder.check_reply([noise, word, noise], "Yes."), "No.")

    def test_parakeet_rechecks_an_isolated_yeah_at_a_slower_rate_but_never_grants_a_yes(self):
        quiet, word = np.zeros(10 * sound.FRAME, np.float32), np.full(10 * sound.FRAME, 0.1, np.float32)
        # A strong stretch can turn an actual yes into a no.
        slower = math.ceil((len(word) + 640) / 0.95) + 2 * int(0.3 * sound.RATE)
        backend = types.SimpleNamespace(name="nemo-conformer-tdt", recognize=lambda x: "No." if len(x) == slower else "Yeah.")
        decoder = ears.StreamingDecoder(backend)
        for reply in ("Yeah.", "Night."):
            self.assertEqual(decoder.check_reply([quiet, word, quiet], reply), "No.", reply)
        self.assertEqual(decoder.check_reply([quiet, word, quiet], "Yes."), "Yes.")
        self.assertEqual(decoder.check_reply([quiet, word, quiet], "Now."), "Now.")
        backend.recognize = lambda _: "Yes."
        self.assertEqual(decoder.check_reply([quiet, word, quiet], "Yeah."), "Yeah.")

    def test_an_ambiguous_parakeet_reply_can_still_veto_in_noise(self):
        quiet, word = np.zeros(10 * sound.FRAME, np.float32), np.full(10 * sound.FRAME, 0.1, np.float32)
        model = types.SimpleNamespace(name="nemo-conformer-tdt", recognize=mock.Mock(side_effect=["Now.", "No."]))
        decoder = ears.StreamingDecoder(model)
        self.assertEqual(decoder.check_reply([quiet, word, quiet], "Yeah."), "No.")
        self.assertEqual(decoder.check_reply([quiet, word, quiet, quiet], "Yeah."), "No.")
        self.assertEqual(model.recognize.call_count, 2)
        # A clearer reading prevents a heavy stretch that can invent a refusal.
        decoder.reset()
        model.recognize = mock.Mock(side_effect=["Yes.", "No."])
        self.assertEqual(decoder.check_reply([quiet, word, quiet], "Yeah."), "Yeah.")
        self.assertEqual(model.recognize.call_count, 1)

    def test_extra_room_noise_does_not_recheck_an_unchanged_word(self):
        background = np.full(13 * sound.FRAME, 0.001, np.float32)
        word = np.full(9 * sound.FRAME, 0.1, np.float32)
        longer = np.full(10 * sound.FRAME, 0.1, np.float32)
        backend = types.SimpleNamespace(recognize=mock.Mock(side_effect=["Yes.", "No.", "Yeah."]))
        decoder = ears.StreamingDecoder(backend)
        self.assertEqual(decoder.check_reply([background, word, background], "Yes."), "Yes.")
        self.assertEqual(decoder.check_reply([background, word, background, background], "Yeah."), "Yeah.")
        self.assertEqual(backend.recognize.call_count, 1)
        self.assertEqual(decoder.check_reply([background, longer, background], "Yeah."), "No.")
        decoder.reset()
        self.assertEqual(decoder.check_reply([background, longer, background], "Yeah."), "Yeah.")
        self.assertEqual(backend.recognize.call_count, 3)

    def test_a_short_reply_is_checked_once_on_centered_speech_and_only_corrected_toward_no(self):
        quiet, word = np.zeros(sound.FRAME, np.float32), np.full(sound.FRAME, 0.1, np.float32)
        frames = [quiet] * 12 + [word] * 12 + [quiet] * 23
        script = [(False, 0)] * 12 + [(True, 0)] * 34 + [(False, 1)]
        nobody = types.SimpleNamespace(known={}, reload=lambda: None)
        for first, second, result in (("Yeah.", "Nah.", "No."), ("Yes.", "No.", "No."), ("Yeah.", "Yeah.", "Yeah."),
                                      ("Yeah.", "Yes.", "Yeah."), ("No.", "Yes.", "No."), ("Type yeah.", "No.", "Type yeah.")):
            checks = []

            def recognize(audio, initial=first, alternate=second):
                if len(audio) == 12 * sound.FRAME + 2 * (int(0.3 * sound.RATE) + 320):
                    checks.append(len(audio))
                    return alternate
                return initial

            events = self._run_listen(frames, script, recognize, nobody)
            self.assertEqual(events[-1]["text"], result, (first, second))
            self.assertEqual(len(checks), int(first in ("Yeah.", "Yes.")))
            if result == "No.":
                self.assertTrue(any(e["t"] == "partial" and e["text"] == result for e in events))
                self.assertFalse(any(e.get("text") in ("Yeah.", "Yes.") for e in events))

    def test_silence_does_not_repeat_asr_and_the_next_word_is_not_lost(self):
        word, quiet = np.full(sound.FRAME, 0.1, np.float32), np.zeros(sound.FRAME, np.float32)
        frames = [word] * 9 + [quiet] * 16 + [word] * 10 + [quiet] * 23
        calls = []

        def recognize(audio):
            calls.append(len(audio))
            return "Close the window." if len(audio) > 25 * sound.FRAME else "Close."

        events = self._run_listen(frames, [(True, 0)] * (len(frames) - 1) + [(False, 1)], recognize,
                                  types.SimpleNamespace(known={}, reload=lambda: None))
        self.assertEqual(events[-1]["text"], "Close the window.")
        self.assertEqual([n for n in calls if 17 * sound.FRAME < n <= 25 * sound.FRAME or n > 43 * sound.FRAME], [])

    def test_speaker_keeps_the_onset_when_silence_pushes_the_body_past_the_minimum(self):
        lead = np.full(5 * sound.FRAME, 0.3, np.float32)
        body = np.full(12 * sound.FRAME, 0.15, np.float32)
        quiet = np.zeros(17 * sound.FRAME, np.float32)
        audio = ears._speaker_audio([lead, body, quiet])
        self.assertAlmostEqual(float(audio[0]), 0.3)
        self.assertGreaterEqual(len(audio), people.LEAST)
        self.assertLessEqual(len(ears._speaker_audio([lead, np.full(7 * sound.RATE, 0.2, np.float32)])), 6 * sound.RATE)

    def test_trailing_silence_cannot_turn_a_stranger_into_the_owner(self):
        voiced = [np.full(sound.FRAME, 0.15, np.float32)] * 40
        quiet = [np.zeros(sound.FRAME, np.float32)] * 23
        lengths = []

        def score(audio):
            if len(audio) < people.LEAST:
                return "?"
            lengths.append(len(audio))
            return "Dana" if len(audio) > len(voiced) * sound.FRAME else ""

        frames = voiced + quiet
        speaker = types.SimpleNamespace(known={"Dana": True}, reload=lambda: None, who=score)
        events = self._run_listen(frames, [(True, 0)] * (len(frames) - 1) + [(False, 1)], lambda _: "open calendar", speaker)
        self.assertTrue(lengths)
        self.assertEqual(events[-1]["who"], "")
        self.assertFalse(any(e.get("who") for e in events))
        self.assertEqual(len(lengths), len(set(lengths)))

    def test_a_failed_match_needs_new_speech_before_another_attempt(self):
        for count, expected in ((42, ""), (68, "Dana")):
            frames = [np.full(sound.FRAME, 0.12, np.float32)] * count + [np.zeros(sound.FRAME, np.float32)]
            attempts = []

            def identify(audio):
                if len(audio) < people.LEAST:
                    return "?"
                attempts.append(len(audio))
                return "" if len(attempts) == 1 else "Dana"

            speaker = types.SimpleNamespace(known={"Dana": True}, reload=lambda: None, who=identify)
            events = self._run_listen(frames, [(True, 0)] * count + [(False, 1)], lambda _: "open calculator", speaker)
            self.assertEqual(events[-1]["who"], expected, count)
            if len(attempts) > 1:
                self.assertGreaterEqual(attempts[1] - attempts[0], people.LEAST)

    def test_short_words_use_the_recorded_margins_only_once_at_the_end(self):
        quiet = np.zeros(5 * sound.FRAME, np.float32)
        lead = np.concatenate([quiet, np.full(4 * sound.FRAME, 0.2, np.float32)])
        word = np.full(12 * sound.FRAME, 0.1, np.float32)
        parts = [lead, word, quiet, quiet]
        self.assertLess(len(ears._speaker_audio(parts, 2 * len(quiet))), people.LEAST)
        self.assertEqual(list(ears._speaker_audio(parts, 2 * len(quiet), final=True)), list(np.concatenate(parts)))
        tail = np.zeros(sound.RATE * 4, np.float32)
        self.assertLessEqual(len(ears._speaker_audio([lead, word, tail], len(tail), final=True)), len(lead) + len(word) + people.LEAST)

    def test_a_quiet_short_no_gets_the_same_second_reading(self):
        for volume in (0.002, 0.1):
            quiet = np.zeros(12 * sound.FRAME, np.float32)
            word = np.full(7 * sound.FRAME, volume, np.float32)
            decoder = ears.StreamingDecoder(types.SimpleNamespace(recognize=lambda _: "Nope."))
            for misheard in ("Yeah.", "Ya.", "Nob.", "Night."):
                self.assertEqual(decoder.check_reply([quiet, word, quiet], misheard), "No.", (volume, misheard))
            self.assertEqual(decoder.check_reply([quiet, quiet], "Yeah."), "Yeah.")

    def _run_listen(self, stream, script, asr_fn, people_obj, pause=0.55, keep=False, follow=60.0, grace=None):
        events = []
        vad = FakeVad(script)
        asr = types.SimpleNamespace(recognize=asr_fn)
        turn = types.SimpleNamespace(done=lambda _audio: 0.9)
        ears.listen(
            stream,
            vad,
            asr,
            people_obj,
            turn,
            pause=pause,
            keep=keep,
            follow=follow,
            emit=lambda kind, at=None, **more: events.append({"t": kind, "at": at, **more}),
            grace=grace,
        )
        return events

    def test_sf15_max_speech_duration_forces_final_decode_and_clears_before(self):
        # Each frame is 512 samples (32ms). With pause=0.55, (pause-0.1)*RATE = 7200 samples (~14 frames).
        # Emit a partial at frame 7 (~0.22s), then 3 more frames (~0.096s < 0.45s) and force VAD pop
        # WHILE vad.is_speech_detected() is still True (max_speech_duration split).
        # Next segment starts immediately on frame 11: before must be cleared so boundary audio is NOT duplicated.
        seg1_frames = [np.full(sound.FRAME, 0.1 + 0.01 * i, np.float32) for i in range(10)]
        seg2_frames = [np.full(sound.FRAME, 0.5 + 0.01 * i, np.float32) for i in range(8)]
        silence = [np.zeros(sound.FRAME, np.float32)]
        stream = [
            *[(f, 100.0 + i * 0.032) for i, f in enumerate(seg1_frames)],
            *[(f, 100.0 + (10 + i) * 0.032) for i, f in enumerate(seg2_frames)],
            (silence[0], 100.0 + 18 * 0.032),
        ]
        script = [
            *[(True, 0)] * 9,
            (True, 1),   # frame 9: max_speech_duration pop while speech is STILL detected
            *[(True, 0)] * 8,
            (False, 1),  # frame 18: normal silence-ended pop for seg2
        ]
        decoded_lengths = []
        decoded_first_vals = []

        def fake_asr(audio):
            n = len(audio)
            decoded_lengths.append(n)
            decoded_first_vals.append(float(audio[0]) if n else 0.0)
            if n == 10 * sound.FRAME:
                return "partial words plus trailing words"
            if n < 10 * sound.FRAME and float(audio[0]) < 0.4:
                return "partial words"
            return "next segment words"

        p = types.SimpleNamespace(known={}, reload=lambda: None, who=lambda _a: None)
        events = self._run_listen(stream, script, fake_asr, p, pause=0.55)
        finals = [e for e in events if e["t"] == "final"]
        self.assertEqual(len(finals), 2)
        # 1) Trailing words after last partial were NOT dropped on forced split.
        self.assertEqual(finals[0]["text"], "partial words plus trailing words")
        # 2) Second segment did NOT duplicate 0.35s boundary audio from seg1 (its audio starts at 0.5, seg2's first frame).
        self.assertEqual(finals[1]["text"], "next segment words")
        seg2_firsts = [v for v in decoded_first_vals if v >= 0.49]
        self.assertTrue(seg2_firsts, decoded_first_vals)
        # Seg2 decoded length is <= 8 frames (no 0.35s / 5600-sample pre-roll duplicated from seg1).
        self.assertLessEqual(decoded_lengths[-1], 8 * sound.FRAME)

    def test_short_utterance_includes_preroll_speech_on_cold_start(self):
        # 10 frames (0.32s) of pre-roll SPEECH before VAD triggers + 16 frames (0.512s) VAD speech = 0.832s >= 0.8s.
        preroll = [np.full(sound.FRAME, 0.2, np.float32) for _ in range(10)]
        voiced = [np.full(sound.FRAME, 0.2, np.float32) for _ in range(16)]
        end_sil = [np.zeros(sound.FRAME, np.float32)]
        stream = [
            *[(f, 10.0 + i * 0.032) for i, f in enumerate(preroll)],
            *[(f, 10.0 + (10 + i) * 0.032) for i, f in enumerate(voiced)],
            (end_sil[0], 10.0 + 26 * 0.032),
        ]
        script = [*[(False, 0)] * 10, *[(True, 0)] * 16, (False, 1)]
        scored_lens = []

        class MockPeople:
            known = {"Dana": np.array([1.0], np.float32)}

            def reload(self):
                pass

            def who(self, audio):
                scored_lens.append(len(audio))
                return "?" if len(audio) < people.LEAST else "Dana"

        events = self._run_listen(stream, script, lambda _a: "open terminal", MockPeople(), pause=0.55)
        finals = [e for e in events if e["t"] == "final"]
        self.assertEqual(len(finals), 1)
        # Body alone was 16*512 = 8192 < 12800, but with pre-roll speech it exceeded LEAST and verified "Dana".
        self.assertGreaterEqual(max(scored_lens), people.LEAST)
        self.assertEqual(finals[0]["who"], "Dana")

    def test_short_confirmations_accepted_within_grace_window_and_rejected_after_expiry_or_stranger(self):
        # Utterance 1 (t=10..11s): 30 frames (~0.96s) -> verified "Dana" at t~11s.
        # Utterance 2 (t=14s, within 60s follow grace): 10 frames (~0.32s < 0.8s) after silent pre-roll -> "close it" -> accepted as "Dana"!
        # Utterance 3 (t=90s, after 60s grace expires): 10 frames (~0.32s < 0.8s) -> rejected as ""!
        # Utterance 4 (t=100..101s): 30 frames -> verified "Dana".
        # Utterance 5 (t=103s, within grace): 30 frames from STRANGER (score fails -> "") -> rejected AND revokes grace!
        # Utterance 6 (t=105s, right after stranger): 10 frames (< 0.8s) -> rejected as "" (grace was revoked)!
        u1 = [(np.full(sound.FRAME, 0.2, np.float32), 10.0 + i * 0.032) for i in range(30)]
        gap1 = [(np.zeros(sound.FRAME, np.float32), 11.0 + i * 0.032) for i in range(12)]
        u2 = [(np.full(sound.FRAME, 0.2, np.float32), 14.0 + i * 0.032) for i in range(10)]
        gap2 = [(np.zeros(sound.FRAME, np.float32), 15.0 + i * 0.032) for i in range(12)]
        u3 = [(np.full(sound.FRAME, 0.2, np.float32), 90.0 + i * 0.032) for i in range(10)]
        gap3 = [(np.zeros(sound.FRAME, np.float32), 91.0 + i * 0.032) for i in range(12)]
        u4 = [(np.full(sound.FRAME, 0.2, np.float32), 100.0 + i * 0.032) for i in range(30)]
        gap4 = [(np.zeros(sound.FRAME, np.float32), 101.0 + i * 0.032) for i in range(12)]
        # Stranger marked with amplitude 0.7
        u5 = [(np.full(sound.FRAME, 0.7, np.float32), 103.0 + i * 0.032) for i in range(30)]
        gap5 = [(np.zeros(sound.FRAME, np.float32), 104.0 + i * 0.032) for i in range(12)]
        u6 = [(np.full(sound.FRAME, 0.7, np.float32), 105.0 + i * 0.032) for i in range(10)]
        gap6 = [(np.zeros(sound.FRAME, np.float32), 106.0)]

        stream = u1 + gap1 + u2 + gap2 + u3 + gap3 + u4 + gap4 + u5 + gap5 + u6 + gap6
        script = (
            [(True, 0)] * 30 + [(False, 1)] + [(False, 0)] * 11
            + [(True, 0)] * 10 + [(False, 1)] + [(False, 0)] * 11
            + [(True, 0)] * 10 + [(False, 1)] + [(False, 0)] * 11
            + [(True, 0)] * 30 + [(False, 1)] + [(False, 0)] * 11
            + [(True, 0)] * 30 + [(False, 1)] + [(False, 0)] * 11
            + [(True, 0)] * 10 + [(False, 1)]
        )

        class MockPeople:
            known = {"Dana": np.array([1.0], np.float32)}

            def reload(self):
                pass

            def who(self, audio):
                if len(audio) < people.LEAST:
                    return "?"
                amp = float(np.sqrt(np.mean(audio**2)))
                return "" if amp > 0.5 else "Dana"

        with mock.patch.object(ears.reader, "sound", return_value="WAV_B64"):
            events = self._run_listen(stream, script, lambda _a: "close it", MockPeople(), pause=0.55, keep=True, follow=60.0)

        finals = [e for e in events if e["t"] == "final"]
        self.assertEqual(len(finals), 6)
        self.assertEqual([f["who"] for f in finals], ["Dana", "Dana", "", "Dana", "", ""])
        # keep=True attaches sound for verified & grace-verified utterances, NEVER for strangers.
        self.assertEqual(["sound" in f for f in finals], [True, True, False, True, False, False])
        # Capture-time timestamps were preserved verbatim on emitted events.
        speeches = [e for e in events if e["t"] == "speech"]
        self.assertAlmostEqual(speeches[0]["at"], 10.0, places=5)
        self.assertAlmostEqual(speeches[1]["at"], 14.0, places=5)
        self.assertAlmostEqual(finals[1]["at"], 15.0, places=5)


class IncrementalStreamingDecoderTests(unittest.TestCase):
    def test_short_selection_needs_matching_audio_readings(self):
        quiet = np.zeros(sound.RATE // 4, np.float32)
        signal = [quiet, np.full(sound.RATE // 2, 0.09, np.float32), quiet]
        for readings, expected in (
            (["Select all.", "Select All"], "Select All"),
            (["Select all.", "Select oil."], "Select oil."),
            (["Select oil."], "Select oil."),
            (["Send it."], "Select oil."),
        ):
            with self.subTest(readings=readings):
                recognize = mock.Mock(side_effect=readings)
                decoder = ears.StreamingDecoder(types.SimpleNamespace(name="nemo-conformer-tdt", recognize=recognize))
                for original in ("Yes.", "Select all.", "Select a file.", "Type Select oil.", "Click send."):
                    self.assertEqual(decoder.check_selection(signal, original), original)
                recognize.assert_not_called()
                self.assertEqual(decoder.check_selection(signal, "Select oil."), expected)
                self.assertEqual(recognize.call_count, len(readings))
                if len(readings) == 2:
                    short, long = [len(c.args[0]) for c in recognize.call_args_list]
                    self.assertLess(short, long)

    @mock.patch.object(ears, "time", types.SimpleNamespace(monotonic=lambda: 0.0))  # a busy machine decodes less often
    def test_synthetic_25s_o1_partial_window_and_boundary_preservation(self):
        # 25.0s continuous utterance (~782 frames of 512 samples) encoding 71 distinct words (one per 0.35s).
        # Each sample encodes its global sample index in its value so the fake time-aligned ASR returns
        # the exact words covered by whatever audio slice ears.listen() passes to asr.recognize().
        total_frames = int(25.0 * sound.RATE / sound.FRAME) + 1  # 782 frames (~25.024s)
        word_span = int(0.35 * sound.RATE)  # 5600 samples per word (~71 words across 25s)
        total_samples = total_frames * sound.FRAME
        expected_words = [f"w{i:02d}" for i in range((total_samples + word_span - 1) // word_span)]

        stream = []
        for f_idx in range(total_frames):
            base = f_idx * sound.FRAME
            # Encode global sample index offset above 0.1 so RMS is clearly voiced (>= 0.1).
            vals = [0.1 + (base + j) * 1e-7 for j in range(sound.FRAME)]
            stream.append((np.array(vals, np.float32), 100.0 + f_idx * (sound.FRAME / sound.RATE)))
        # Add 18 trailing silence frames (~576ms) ending in VAD pop.
        for s_idx in range(18):
            t = 100.0 + (total_frames + s_idx) * (sound.FRAME / sound.RATE)
            stream.append((np.zeros(sound.FRAME, np.float32), t))

        script = [(True, 0)] * total_frames + [(True, 0)] * 17 + [(False, 1)]
        decode_lengths = []

        def time_aligned_asr(audio):
            decode_lengths.append(len(audio))
            # Recover global sample range from encoded voiced samples.
            voiced = np.asarray(audio)
            voiced = voiced[voiced >= 0.099]
            if not len(voiced):
                return ""
            lo, hi = (int(round((v - 0.1) * 1e7)) for v in (voiced.min(), voiced.max()))
            first_w = lo // word_span
            last_w = hi // word_span
            return " ".join(f"w{w:02d}" for w in range(first_w, last_w + 1))

        events = []
        vad = FakeVad(script)
        asr = types.SimpleNamespace(recognize=time_aligned_asr)
        p = types.SimpleNamespace(known={}, reload=lambda: None, who=lambda _a: None)
        turn_stub = types.SimpleNamespace(done=lambda _a: 0.92)
        ears.listen(
            stream,
            vad,
            asr,
            p,
            turn_stub,
            pause=0.55,
            emit=lambda kind, at=None, **more: events.append({"t": kind, "at": at, **more}),
        )

        # 1) O(1) bounded decode window: NO decode call ever exceeded ACTIVE_WINDOW + WINDOW_OVERLAP (6.5s).
        self.assertGreater(len(decode_lengths), 40)
        self.assertLessEqual(max(decode_lengths), ears.MAX_DECODE_SAMPLES)
        # Late partials (last third of 25s) stay bounded <= 6.5s, proving flat O(1) window size.
        late = decode_lengths[len(decode_lengths) // 2 :]
        self.assertLessEqual(max(late), ears.MAX_DECODE_SAMPLES)
        self.assertLess(sum(late) / len(late), ears.ACTIVE_WINDOW * sound.RATE)

        # 2) Boundary preservation: every word w00..wN preserved in order with zero drops and zero duplicates.
        finals = [e for e in events if e["t"] == "final"]
        self.assertEqual(len(finals), 1)
        got_words = finals[0]["text"].split()
        self.assertEqual(got_words, expected_words)

    def test_merge_overlap_handles_clean_overlap_punctuation_and_clipped_fragments(self):
        # Clean multi-word overlap
        self.assertEqual(
            ears._merge_overlap(["the", "quick", "brown", "fox"], ["brown", "fox", "jumps", "high"]),
            ["the", "quick", "brown", "fox", "jumps", "high"],
        )
        # Case and trailing punctuation across seam
        self.assertEqual(
            ears._merge_overlap(["hello", "world."], ["World", "today"]),
            ["hello", "world.", "today"],
        )
        # Clipped single-word suffix fragment ("nal" from "terminal") before 1-word overlap
        self.assertEqual(
            ears._merge_overlap(["open", "terminal", "window"], ["nal", "window", "now"]),
            ["open", "terminal", "window", "now"],
        )
        # Leading noise token before 2-word overlap
        self.assertEqual(
            ears._merge_overlap(["meet", "me", "at", "five"], ["uh", "at", "five", "pm"]),
            ["meet", "me", "at", "five", "pm"],
        )
        # No overlap: keep all words without dropping
        self.assertEqual(
            ears._merge_overlap(["alpha", "beta"], ["gamma", "delta"]),
            ["alpha", "beta", "gamma", "delta"],
        )

    def test_local_agreement_commits_stable_prefix_and_holds_guard_words(self):
        outputs = iter([
            "open the settings",
            "open the settings window",
            "open the settings window now",
        ])
        asr = types.SimpleNamespace(recognize=lambda _a: next(outputs))
        dec = ears.StreamingDecoder(asr, guard_words=2)
        chunk = np.full(sound.RATE, 0.2, np.float32)

        t1 = dec.update(chunk, is_final=False)
        self.assertEqual(t1, "open the settings")
        self.assertEqual(dec.stable_text, "")  # needs 2 consecutive windows for agreement

        t2 = dec.update(np.full(2 * sound.RATE, 0.2, np.float32), is_final=False)
        self.assertEqual(t2, "open the settings window")
        # LCP is ["open", "the", "settings"] (3 words), minus 2 guard words -> "open the" stable.
        self.assertEqual(dec.stable_text, "open the")

        t3 = dec.update(np.full(3 * sound.RATE, 0.2, np.float32), is_final=False)
        self.assertEqual(t3, "open the settings window now")
        self.assertEqual(dec.stable_text, "open the settings")

    def test_voiced_split_preserves_early_words_followed_by_silence_on_slide(self):
        # 2s of speech containing 4 words followed by 4.2s of silence (total 6.2s > ACTIVE_WINDOW).
        voiced = np.full(2 * sound.RATE, 0.2, np.float32)
        silent = np.zeros(int(4.2 * sound.RATE), np.float32)
        audio = np.concatenate([voiced, silent])

        def fake_asr(sl):
            # Returns words only if voiced samples are present in slice.
            if any(v >= 0.1 for v in sl):
                return "save the draft now"
            return ""

        dec = ears.StreamingDecoder(types.SimpleNamespace(recognize=fake_asr))
        # First pass at 5.0s establishes agreement on all 4 words.
        dec.update(audio[: 5 * sound.RATE], is_final=False)
        # Second pass at 6.2s triggers slide; trailing 1s is silent so agreed words are committed before sliding.
        dec.update(audio, is_final=False)
        final_text = dec.update(audio, is_final=True)
        self.assertEqual(final_text, "save the draft now")


class PluggableBackendAndCoreMLTests(unittest.TestCase):
    def test_linux_recognizer_lets_idle_workers_sleep_between_frames(self):
        options = mock.Mock()
        model = types.SimpleNamespace(recognize=lambda _: "ready")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(ears.sys, "platform", "linux"), \
             mock.patch.object(ears.turn_mod.onnxruntime, "SessionOptions", return_value=options), \
             mock.patch.object(ears.onnx_asr, "load_model", return_value=model) as load:
            backend = ears.load_asr(tmp, threads=6, backend="nemo-conformer-tdt", providers=["CPUExecutionProvider"])
            self.addCleanup(backend.close)
            self.assertIs(load.call_args.kwargs["sess_options"], options)
            self.assertEqual(options.intra_op_num_threads, 6)
            options.add_session_config_entry.assert_any_call("session.intra_op.allow_spinning", "0")
            options.add_session_config_entry.assert_any_call("session.inter_op.allow_spinning", "0")

    def test_detect_backend_supports_nemo_moonshine_and_apple_speech(self):
        self.assertEqual(ears.detect_backend("/models/phonon-2", "auto"), "nemo-conformer-tdt")
        self.assertEqual(ears.detect_backend("/models/parakeet-tdt", "nemo-conformer-tdt"), "nemo-conformer-tdt")
        self.assertEqual(ears.detect_backend("/models/moonshine-v2-en", "auto"), "moonshine-v2")
        self.assertEqual(ears.detect_backend("/models/custom", "moonshine-v2"), "moonshine-v2")
        self.assertEqual(ears.detect_backend("apple-speech", "auto"), "apple-speech")
        self.assertEqual(ears.detect_backend("/models/phonon-2", "apple-speech"), "apple-speech")

        with tempfile.TemporaryDirectory() as tmp:
            m = Path(tmp) / "custom-asr"
            m.mkdir()
            (m / "config.json").write_text(json.dumps({"model_type": "moonshine_v2"}))
            self.assertEqual(ears.detect_backend(str(m), "auto"), "moonshine-v2")

    def test_onnx_backend_probes_coreml_on_macos_arm64_and_falls_back_to_cpu(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = Path(tmp) / "phonon-2"
            m.mkdir()
            (m / "config.json").write_text("{}")

            # 1) CoreML succeeds on macOS arm64.
            seen_providers = []

            def fake_load_ok(_name, path=None, quantization=None, providers=None, sess_options=None):
                seen_providers.append(providers)
                return types.SimpleNamespace(recognize=lambda _a: "ok")

            with mock.patch.object(ears.turn_mod.sys, "platform", "darwin"), \
                 mock.patch.object(ears.turn_mod.platform, "machine", return_value="arm64"), \
                 mock.patch.dict("os.environ", {"SOFTFALL_NO_COREML": "", "SOFTFALL_ORT_PROVIDER": ""}, clear=False), \
                 mock.patch.object(ears.turn_mod.onnxruntime, "get_available_providers", create=True, return_value=["CoreMLExecutionProvider", "CPUExecutionProvider"]), \
                 mock.patch.object(ears.onnx_asr, "load_model", side_effect=fake_load_ok):
                backend = ears.load_asr(str(m), threads=4, backend="nemo-conformer-tdt")
                try:
                    self.assertEqual(backend.name, "nemo-conformer-tdt")
                    self.assertEqual(backend.providers[0][0], "CoreMLExecutionProvider")
                    self.assertEqual(backend.providers[0][1]["MLComputeUnits"], "CPUAndNeuralEngine")
                    self.assertEqual(backend.recognize(np.zeros(sound.FRAME, np.float32)), "ok")
                finally:
                    backend.close()

            # 2) CoreML fails warmup -> safely falls back to CPUExecutionProvider.
            seen_providers.clear()

            def fake_load_fail_coreml(_name, path=None, quantization=None, providers=None, sess_options=None):
                seen_providers.append(providers)
                if providers and isinstance(providers[0], tuple) and providers[0][0] == "CoreMLExecutionProvider":
                    return types.SimpleNamespace(recognize=lambda _a: (_ for _ in ()).throw(RuntimeError("ANE warmup failed")))
                return types.SimpleNamespace(recognize=lambda _a: "cpu-ok")

            with mock.patch.object(ears.turn_mod.sys, "platform", "darwin"), \
                 mock.patch.object(ears.turn_mod.platform, "machine", return_value="arm64"), \
                 mock.patch.dict("os.environ", {"SOFTFALL_NO_COREML": "", "SOFTFALL_ORT_PROVIDER": ""}, clear=False), \
                 mock.patch.object(ears.turn_mod.onnxruntime, "get_available_providers", create=True, return_value=["CoreMLExecutionProvider", "CPUExecutionProvider"]), \
                 mock.patch.object(ears.onnx_asr, "load_model", side_effect=fake_load_fail_coreml):
                backend = ears.load_asr(str(m), threads=4, backend="moonshine-v2")
                try:
                    self.assertEqual(len(seen_providers), 2)
                    self.assertEqual(backend.name, "moonshine-v2")
                    self.assertEqual(backend.providers, ["CPUExecutionProvider"])
                    self.assertEqual(backend.recognize(np.zeros(sound.FRAME, np.float32)), "cpu-ok")
                finally:
                    backend.close()

    def test_apple_speech_backend_availability_stream_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_app = Path(tmp) / "Softfall"
            fake_app.write_text("")
            m = Path(tmp) / "phonon-2"
            m.mkdir()
            (m / "config.json").write_text("{}")

            # Older macOS (15.4) -> unavailable -> load_asr falls back cleanly to local ONNX.
            with mock.patch.object(ears.sys, "platform", "darwin"), \
                 mock.patch.object(ears.platform, "mac_ver", return_value=("15.4", ("", "", ""), "arm64")), \
                 mock.patch.object(ears.onnx_asr, "load_model", return_value=types.SimpleNamespace(recognize=lambda _a: "fallback")):
                self.assertFalse(ears.AppleSpeechBackend.is_available(app_path=str(fake_app)))
                backend = ears.load_asr(str(m), threads=2, backend="apple-speech", providers=["CPUExecutionProvider"], app_path=str(fake_app))
                try:
                    self.assertIsInstance(backend, ears.OnnxAsrBackend)
                    self.assertEqual(backend.recognize(np.zeros(sound.FRAME, np.float32)), "fallback")
                finally:
                    backend.close()

            # macOS 26+ with --speech --check exit 0 -> AppleSpeechBackend selected and parses JSONL.
            check_ok = types.SimpleNamespace(returncode=0, stdout='{"t":"ready","available":true}\n', stderr="")
            rec_ok = types.SimpleNamespace(
                returncode=0,
                stdout=b'{"t":"ready","at":1.0}\n{"t":"partial","text":"open","at":1.1}\n{"t":"final","text":"open safari","at":1.3}\n',
                stderr=b"",
            )
            with mock.patch.object(ears.sys, "platform", "darwin"), \
                 mock.patch.object(ears.platform, "mac_ver", return_value=("26.1", ("", "", ""), "arm64")), \
                 mock.patch.object(ears.subprocess, "run", side_effect=[check_ok, rec_ok]):
                backend = ears.load_asr(str(m), threads=2, backend="apple-speech", app_path=str(fake_app))
                self.assertIsInstance(backend, ears.AppleSpeechBackend)
                self.assertEqual(backend.recognize(np.zeros(sound.FRAME, np.float32)), "open safari")


class DelayedVad(FakeVad):
    def flush(self):
        self.queued += 1
        self.speaking = False

    def reset(self):
        self.speaking = False
        self.queued = 0
        self.script.clear()


class DualModeEoTTests(unittest.TestCase):
    def test_reply_pipe_preserves_the_last_prompt_state_and_fails_closed(self):
        read, write = os.pipe()
        with os.fdopen(read, "rb") as reader:
            confirming = ears.reply_mode(reader.fileno())
            with os.fdopen(write, "wb", buffering=0) as writer:
                self.assertFalse(confirming())
                writer.write(b"1")
                self.assertTrue(confirming())
                self.assertTrue(confirming())
                writer.write(b"010")
                self.assertFalse(confirming())
            self.assertTrue(confirming())

    def test_short_command_final_keeps_quiet_corrections_between_silent_margins(self):
        frames = [np.full(sound.FRAME, level, np.float32) for level in [0.14] * 19 + [0.0005] * 17]
        vad = DelayedVad([(True, 0)] * len(frames))
        events, audio = [], []

        def read(samples):
            audio.append(samples)
            return "No." if not vad.speaking else "Replace the text with plum and save it."

        asr = types.SimpleNamespace(name="nemo-conformer-tdt", recognize=read)
        people = types.SimpleNamespace(known={}, reload=lambda: None)
        ears.listen(frames, vad, asr, people, types.SimpleNamespace(done=lambda _: 0.98), 0.55,
                    emit=lambda k, **r: events.append((k, r)))
        self.assertEqual([r["text"] for k, r in events if k == "final"], ["No."])
        margin = sound.RATE // 50
        self.assertTrue(np.all(audio[-1][-margin:] == 0))
        self.assertTrue(np.all(audio[-1][-margin - sound.FRAME:-margin] == np.float32(0.0005)))
        self.assertEqual(np.count_nonzero(audio[-1] == np.float32(0.14)), sound.FRAME * 19)

    def test_a_clear_command_can_end_at_the_pause_while_vad_is_still_holding_it(self):
        loud = np.full(sound.FRAME, 0.14, np.float32)
        quiet = np.zeros(sound.FRAME, np.float32)
        low = np.full(sound.FRAME, 0.006, np.float32)
        for words, score, tail, due in (
                ("Select all.", 0.97, quiet, True),
                ("Select files.", 0.97, quiet, True),
                ("Select the", 0.97, quiet, False),
                ("Or place the text with plum and save it.", 0.98, quiet, True),
                ("Press Ctrl F", 0.94, quiet, True),
                ("Replace the text with plum and save it.", 0.92, quiet, True),
                ("Type maple and save it.", 0.93, quiet, True),
                ("Close this window.", 0.93, quiet, True),
                ("Type maple", 0.94, quiet, True),
                ("Type the notes for the meeting", 0.99, quiet, False),
                ("Send the message", 0.99, quiet, False),
                ("Approve this payment.", 0.99, quiet, False),
                ("Enter the meeting notes", 0.99, quiet, False),
                ("Click send", 0.99, quiet, False),
                ("Select all and delete", 0.99, quiet, False),
                ("Press Ctrl F if", 0.99, quiet, False),
                ("Press Ctrl F and", 0.94, quiet, False),
                ("Close this window.", 0.52, quiet, False),
                ("Close this window.", 0.98, low, False),
                ("Yes.", 0.99, quiet, False),
                ("I like this one.", 0.99, quiet, False)):
            with self.subTest(words=words, score=score, expected=due):
                frames = [loud] * 19 + [tail] * 17
                events = []
                vad = DelayedVad([(True, 0)] * len(frames))
                asr = types.SimpleNamespace(recognize=lambda _, words=words: words)
                people = types.SimpleNamespace(known={}, reload=lambda: None)
                turn = types.SimpleNamespace(done=lambda _, score=score: score)
                ears.listen(frames, vad, asr, people, turn, 0.55, emit=lambda k, **r: events.append((k, r)))
                self.assertEqual([r["text"] for k, r in events if k == "final"], [words] if due else [])
                if due:
                    self.assertGreaterEqual(events[-1][1]["pause_ms"], 500)
                    self.assertTrue(events[-1][1]["command_end"])
                    events.clear()
                    vad = DelayedVad([(True, 0)] * len(frames))
                    ears.listen(frames, vad, asr, people, turn, 1.0, emit=lambda k, **r: events.append((k, r)))
                    self.assertFalse([r for k, r in events if k == "final"])
                    vad = DelayedVad([(True, 0)] * len(frames))
                    ears.listen(frames, vad, asr, people, turn, 0.55, emit=lambda k, **r: events.append((k, r)),
                                confirming=lambda: True)
                    self.assertFalse([r for k, r in events if k == "final"])

    def test_room_noise_after_quiet_speech_does_not_restart_the_pause(self):
        for voice, noise in ((0.03, 0.002), (0.03, 0.001), (0.015, 0.001)):
            frames = [np.full(sound.FRAME, voice, np.float32)] * 20 + [np.full(sound.FRAME, noise, np.float32)] * 23
            events = []
            ears.listen(frames, FakeVad([(True, 0)] * 42 + [(False, 1)]), types.SimpleNamespace(recognize=lambda _: "Click save"),
                        types.SimpleNamespace(known={}, reload=lambda: None), types.SimpleNamespace(done=lambda _: 0.94), 0.55,
                        emit=lambda k, events=events, **r: events.append((k, r)))
            self.assertGreaterEqual(events[-1][1]["pause_ms"], 700, (voice, noise))

    @mock.patch.object(ears, "time", types.SimpleNamespace(monotonic=lambda: 0.0))
    def test_trailing_silence_emits_over_and_pause_ms_at_250ms_before_vad_pop(self):
        # 25 frames (~0.8s) of short imperative speech with falling tail energy,
        # followed by 21 frames (~672ms) of trailing silence while the VAD
        # still holds speech_detected=True, then the final pop.
        loud = [np.full(sound.FRAME, 0.25, np.float32) for _ in range(17)]
        falling_tail = [np.full(sound.FRAME, 0.08, np.float32) for _ in range(8)]
        sil = [np.zeros(sound.FRAME, np.float32) for _ in range(22)]
        frames_all = loud + falling_tail + sil
        stream = [(f, 50.0 + i * (sound.FRAME / sound.RATE)) for i, f in enumerate(frames_all)]
        script = [(True, 0)] * (25 + 21) + [(False, 1)]

        events = []
        vad = FakeVad(script)
        asr = types.SimpleNamespace(recognize=lambda _a: "scroll down")
        p = types.SimpleNamespace(known={}, reload=lambda: None, who=lambda _a: None)
        turn_stub = types.SimpleNamespace(done=lambda _a: 0.91)
        ears.listen(
            stream,
            vad,
            asr,
            p,
            turn_stub,
            pause=0.55,
            emit=lambda kind, at=None, **more: events.append({"t": kind, "at": at, **more}),
        )

        eot_partials = [e for e in events if e["t"] == "partial" and "over" in e]
        self.assertGreaterEqual(len(eot_partials), 2)
        # First EoT partial arrives right around 256ms (>= 250ms, < 300ms) well before the 550ms final pop.
        self.assertGreaterEqual(eot_partials[0]["pause_ms"], 250)
        self.assertLess(eot_partials[0]["pause_ms"], 320)
        self.assertAlmostEqual(eot_partials[0]["over"], 0.91, places=4)
        self.assertEqual(eot_partials[0]["prosody"]["mode"], "imperative")
        self.assertTrue(eot_partials[0]["prosody"]["falling"])
        self.assertTrue(eot_partials[0]["prosody"]["fast_final"])
        # A fast guard can return at the first end signal. A quiet tail
        # can still require a full reading after the VAD closes.
        self.assertIn("final_due", eot_partials[0])
        first = eot_partials[0]
        remaining = 0.55 - first["pause_ms"] / 1000
        self.assertGreaterEqual(first["final_due"], remaining + ears.EOT_POLL_MS / 1000 + ears.STEP)
        self.assertIn("final_due", eot_partials[-1])
        self.assertGreaterEqual(eot_partials[-1]["pause_ms"], 550)

        finals = [e for e in events if e["t"] == "final"]
        self.assertEqual(len(finals), 1)
        self.assertAlmostEqual(finals[0]["over"], 0.91, places=4)
        self.assertGreaterEqual(finals[0]["pause_ms"], 500)
        self.assertEqual(finals[0]["prosody"]["mode"], "imperative")

        # With no turn score, successive polls are still the same pause.
        events.clear()
        ears.listen(stream, FakeVad(script), asr, p, types.SimpleNamespace(done=lambda _: None), pause=0.55,
                    emit=lambda kind, at=None, **more: events.append({"t": kind, **more}))
        unscored = [e for e in events if e["t"] == "partial" and "over" in e]
        self.assertGreaterEqual(len(unscored), 2)
        self.assertTrue(all(e["over"] is None and e.get("quiet") for e in unscored))

    def test_dictation_utterance_reports_dictation_mode_and_holds_smoothly(self):
        # 110 frames (~3.52s) of sustained dictation speech + 12 frames (~384ms) trailing silence + pop.
        voiced = [np.full(sound.FRAME, 0.2, np.float32) for _ in range(110)]
        sil = [np.zeros(sound.FRAME, np.float32) for _ in range(13)]
        stream = [(f, 10.0 + i * (sound.FRAME / sound.RATE)) for i, f in enumerate(voiced + sil)]
        script = [(True, 0)] * (110 + 12) + [(False, 1)]

        events = []
        vad = FakeVad(script)
        asr = types.SimpleNamespace(recognize=lambda _a: "write a detailed note about the release")
        p = types.SimpleNamespace(known={}, reload=lambda: None, who=lambda _a: None)
        turn_stub = types.SimpleNamespace(done=lambda _a: 0.85)
        ears.listen(
            stream,
            vad,
            asr,
            p,
            turn_stub,
            pause=0.55,
            emit=lambda kind, at=None, **more: events.append({"t": kind, "at": at, **more}),
        )

        eot_partials = [e for e in events if e["t"] == "partial" and "over" in e]
        self.assertGreaterEqual(len(eot_partials), 1)
        self.assertEqual(eot_partials[0]["prosody"]["mode"], "dictation")
        self.assertFalse(eot_partials[0]["prosody"]["fast_final"])
        self.assertFalse(any("final_due" in e for e in eot_partials))

        finals = [e for e in events if e["t"] == "final"]
        self.assertEqual(len(finals), 1)
        self.assertEqual(finals[0]["prosody"]["mode"], "dictation")
        self.assertFalse(finals[0]["prosody"]["fast_final"])

    def test_stt01_stt02_stt03_pipe01_regressions(self):
        # STT-01: path ending in apple-speech resolves to apple-speech backend.
        self.assertEqual(
            ears.detect_backend("/Users/test/.local/share/softfall/models/stt/apple-speech", "auto"),
            "apple-speech",
        )
        # STT-03: _merge_overlap must not drop interior words when skip >= 2.
        self.assertEqual(
            ears._merge_overlap(["please", "scroll", "down", "to", "the"], ["end", "and", "to", "the", "bottom"]),
            ["please", "scroll", "down", "to", "the", "end", "and", "to", "the", "bottom"],
        )
        # STT-02: space-less CJK >6s commits prefix without dropping characters.
        cjk_asr = types.SimpleNamespace(recognize=lambda _a: "一二三四五六七八九十甲乙")
        dec = ears.StreamingDecoder(cjk_asr, guard_words=2)
        voiced = np.full(int(6.2 * ears.RATE), 0.2, np.float32)
        dec.update(voiced, is_final=False)
        self.assertGreater(len(dec.committed), 0)
        self.assertTrue("".join(dec.committed).startswith("一二三"))
        # STT-02: partial agreement (agreed == 1) must not slide past uncommitted words 1..3.
        outputs = iter([
            "word0 wobble word2 word3 word4 word5 word6 word7 word8 word9 word10 word11 word12 word13",
            "word0 word1 word2 word3 word4 word5 word6 word7 word8 word9 word10 word11 word12 word13 word14",
        ])
        dec2 = ears.StreamingDecoder(types.SimpleNamespace(recognize=lambda _a: next(outputs)), guard_words=2)
        dec2.update(np.full(int(5.5 * ears.RATE), 0.2, np.float32), is_final=False)
        dec2.update(np.full(int(6.1 * ears.RATE), 0.2, np.float32), is_final=False)
        self.assertIn("word1", dec2.committed)
        self.assertIn("word2", dec2.committed)
        self.assertIn("word3", dec2.committed)
        # PIPE-01: AppleSpeechBackend.stream() uses DEVNULL for stderr (never undrained PIPE).
        src = Path(ears.__file__).read_text()
        self.assertIn("stderr=subprocess.DEVNULL", src)


if __name__ == "__main__":
    unittest.main()
