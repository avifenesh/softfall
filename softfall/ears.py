"""Hear on this machine: speech in, words out while they are still being said.

Runs in the voice environment. Nothing is written to disk and nothing leaves the computer from here.
With "keep" each finished sentence comes with its sound, so the brain can have another model read it again.
"""

import json
import os
import platform
import re
import select
import subprocess
import sys
import tempfile
import time
from collections import deque
from pathlib import Path

import numpy as np
import onnx_asr
import sherpa_onnx as sherpa

import intent
import settings
import sound as audio_in
import speech as reader
import turn as turn_mod
from people import LEAST, People, VadLevel
from sound import RATE
from turn import EOT_MIN_SILENCE_MS, EOT_POLL_MS, Turn

STEP = 0.2  # seconds of new speech between two readings, more when reading is slow
MAX_SPEECH = 25
MIN_PAUSE_RMS = 0.004
STEADY = 20  # frames, about 0.6 s, whose quietest one is the level of the room
ACTIVE_WINDOW = 6.0  # seconds of active audio decoded before sliding commit
WINDOW_OVERLAP = 0.5  # seconds of overlap retained across sliding window commits
MAX_DECODE_SAMPLES = int((ACTIVE_WINDOW + WINDOW_OVERLAP) * RATE)
AGREE_GUARD = 2  # trailing words held back until agreed across consecutive windows
BACKENDS = ("nemo-conformer-tdt", "moonshine-v2", "apple-speech")
_TOKEN_STRIP = re.compile(r"[^\w']+")
_SHORT_REPLY = re.compile(r"(?:yeah|yes|yep|yup|yea|ya|now|note|nob|night)[.!?]*", re.I)
_YES_REPLY = re.compile(r"yes[.!?]*", re.I)
_UNCERTAIN_YES = re.compile(r"(?:yeah?|ya|yep|yup)[.!?]*", re.I)
_CLIPPED_NO = re.compile(r"oh[.!?]*", re.I)
_NEGATIVE_REPLY = re.compile(r"(?:no|nope|nah)[.!?]*", re.I)


def emit(kind, at=None, **more):
    print(json.dumps({"t": kind, "at": time.monotonic() if at is None else at, **more}), flush=True)


def recorder(microphone):
    """Record from the start into a bounded queue with capture-time timestamps, so what is said while the models load is not lost."""
    return audio_in.recorder(microphone, maxsize=audio_in.QUEUE_MAX, stamped=True)


def preferred_providers():
    """On macOS arm64, probe CoreMLExecutionProvider (ANE) before CPUExecutionProvider."""
    return turn_mod.preferred_providers()


def _uses_coreml(providers):
    return any((p[0] if isinstance(p, tuple) else p) == "CoreMLExecutionProvider" for p in providers)


def _norm_token(tok):
    return _TOKEN_STRIP.sub("", tok.lower())


def _common_prefix_len(a, b):
    n = min(len(a), len(b))
    i = 0
    while i < n and _norm_token(a[i]) == _norm_token(b[i]):
        i += 1
    return i


_DENSE_CHAR = re.compile(r"[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\U00020000-\U0003ffff]")
_ASR_TOKEN_RE = re.compile(
    r"[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\U00020000-\U0003ffff]|[^\s\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\U00020000-\U0003ffff]+"
)


def _tokenize_asr(text):
    """Split spaced words on whitespace and dense CJK/Japanese/Thai scripts into individual characters."""
    if not text:
        return []
    return _ASR_TOKEN_RE.findall(text)


def _join_asr(tokens):
    """Join ASR tokens without adding spaces between adjacent dense-script characters."""
    if not tokens:
        return ""
    parts = [tokens[0]]
    for prev, cur in zip(tokens, tokens[1:]):
        if _DENSE_CHAR.fullmatch(prev[-1]) and _DENSE_CHAR.fullmatch(cur[0]):
            parts.append(cur)
        else:
            parts.append(" " + cur)
    return "".join(parts)


_NOISE_TOKENS = frozenset({"uh", "um", "uhh", "umm", "er", "erm", "hm", "hmm", "ah", "mm"})


def _merge_overlap(committed, tail, max_overlap=20):
    """Merge newly decoded tail tokens onto committed prefix without boundary duplication or loss."""
    if not committed:
        return list(tail)
    if not tail:
        return list(committed)
    c_slice = committed[-max_overlap:]
    c_norm = [_norm_token(t) for t in c_slice]
    t_norm = [_norm_token(t) for t in tail]
    best = None  # (overlap_len, -skip, skip)
    max_skip = min(2, len(tail))
    for skip in range(max_skip):
        limit = min(len(c_norm), len(t_norm) - skip)
        for k in range(limit, 0, -1):
            if c_norm[-k:] == t_norm[skip : skip + k]:
                if skip > 0:
                    # Only discard 1 leading token if it is a clipped suffix of the preceding committed word
                    # or a short hesitation/noise token before a multi-word overlap.
                    clipped = len(c_norm) > k and t_norm[0] and len(t_norm[0]) < len(c_norm[-k - 1]) and c_norm[-k - 1].endswith(t_norm[0])
                    filler = k >= 2 and t_norm[0] in _NOISE_TOKENS
                    if not (skip == 1 and (clipped or filler)):
                        continue
                score = (k, -skip, skip)
                if best is None or score > best:
                    best = score
                break
    if best is None:
        return list(committed) + list(tail)
    k, _, skip = best
    return list(committed) + list(tail[skip + k :])


def _chunk_total(chunks_or_audio):
    if isinstance(chunks_or_audio, (list, tuple)):
        return sum(len(c) for c in chunks_or_audio)
    return len(chunks_or_audio)


def _slice_chunks(chunks_or_audio, start=0, end=None):
    """Extract [start:end] from a list of 1D arrays or a single array in O(window) time."""
    if not isinstance(chunks_or_audio, (list, tuple)):
        return chunks_or_audio[start:end]
    out = []
    pos = 0
    for chunk in chunks_or_audio:
        n = len(chunk)
        c_end = pos + n
        if c_end > start and (end is None or pos < end):
            lo = max(0, start - pos)
            hi = n if end is None else min(n, end - pos)
            if hi > lo:
                out.append(chunk[lo:hi])
        pos = c_end
        if end is not None and pos >= end:
            break
    if not out:
        return np.zeros(0, np.float32)
    return out[0] if len(out) == 1 else np.concatenate(out)


def _voiced_split_offset(audio, ratio, frame_len=512, floor=0.008):
    """Map a token-commit ratio [0, 1] onto voiced audio samples so silence does not overshoot speech."""
    n = len(audio)
    if n == 0:
        return 0
    voiced = []
    for i in range(0, n, frame_len):
        chunk = audio[i : i + frame_len]
        if len(chunk) and float(np.sqrt(np.mean(chunk * chunk))) >= floor:
            voiced.append(min(n, i + len(chunk)))
    if not voiced:
        return int(n * ratio)
    idx = min(len(voiced) - 1, max(0, int(round(ratio * len(voiced))) - 1))
    return voiced[idx]


class StreamingDecoder:
    """Sliding-window + LocalAgreement-2 incremental ASR decoder with O(1) bounded active tail."""

    def __init__(self, asr, max_window=ACTIVE_WINDOW, overlap=WINDOW_OVERLAP, guard_words=AGREE_GUARD):
        self.asr = asr
        self.quiet = np.zeros(int(0.3 * RATE), np.float32)
        self.max_window_samples = int(max_window * RATE)
        self.overlap_samples = int(overlap * RATE)
        self.hard_cap_samples = self.max_window_samples + self.overlap_samples
        self.guard_words = max(0, int(guard_words))
        self.reset()

    def reset(self):
        self.committed = []
        self.last_reply = None
        self.window_start = 0
        self.prev_tail = []
        self.agreed_tail = []

    @property
    def stable_text(self):
        return _join_asr(self.committed + self.agreed_tail)

    def _recognize(self, slice_audio, pad_fallback=False):
        if len(slice_audio) == 0:
            return ""
        text = self.asr.recognize(slice_audio).strip()
        if not text and pad_fallback:
            text = self.asr.recognize(np.concatenate([self.quiet, slice_audio, self.quiet])).strip()
        return text

    def heard_no(self, speech):
        """Recheck a clipped reply without touching the streaming transcript."""
        if self.committed or getattr(self.asr, "name", "") == "apple-speech" or not 0 < _chunk_total(speech) <= 2 * RATE:
            return False
        return bool(_NEGATIVE_REPLY.fullmatch(self._recognize(np.concatenate(speech))))

    @staticmethod
    def _active(audio):
        magnitude = np.abs(audio)
        # At end of turn the last frame supplies a local noise estimate. Keep the
        # threshold relative to the word for quiet microphones.
        noise = float(np.sqrt(np.mean(audio[-audio_in.FRAME:] ** 2)))
        peak = float(magnitude.max())
        return np.flatnonzero(magnitude > max(peak * 0.01, 5 * noise)), peak

    def check_selection(self, speech, text):
        """Recheck a short selection with two different amounts of real background."""
        if (self.committed or getattr(self.asr, "name", "") != "nemo-conformer-tdt"
                or not re.fullmatch(r"select (?!all\b)[\w-]+[.!]?", text, re.I)
                or intent.HANGING.search(text) or not 0 < _chunk_total(speech) <= 2 * RATE):
            return text
        audio = np.concatenate(speech)
        active, _ = self._active(audio)
        if not len(active):
            return text
        # Do not guess a selection from a sound-alike label. Both reads must
        # independently recover the shortcut, never an arbitrary new target.
        first_length = 0
        for margin in (RATE // 50, RATE // 5):
            cut = audio[max(0, active[0] - margin) : active[-1] + 1 + margin]
            if len(cut) == first_length:
                return text
            again = self._recognize(np.concatenate([self.quiet, cut, self.quiet]))
            if not re.fullmatch(r"select all[.!]?", again, re.I):
                return text
            first_length = len(cut)
        return again

    def check_reply(self, speech, text):
        """Check a possible one-word yes against the speech alone. A second reading can veto, never grant."""
        if self.committed or not _SHORT_REPLY.fullmatch(text):
            return text
        if getattr(self.asr, "name", "") == "apple-speech" or not 0 < _chunk_total(speech) <= 2 * RATE:
            return text
        audio = np.concatenate(speech)
        active, peak = self._active(audio)
        if not len(active) or active[-1] - active[0] >= LEAST:
            return text
        # VAD starts at a frame boundary. Give short replies the same context regardless of that alignment.
        margin = RATE // 50
        word = audio[max(0, active[0] - margin) : active[-1] + 1 + margin]
        # Parakeet can hear a brief "no" as "yeah", even with clean margins.
        speeds = (1.0,)
        if getattr(self.asr, "name", "") == "nemo-conformer-tdt" and not re.fullmatch(r"(?:yes|note)[.!?]*", text, re.I):
            now = bool(re.fullmatch(r"now[.!?]*", text, re.I))
            if not now:
                speeds = (0.95, 0.65)
            if peak < 1 / 64:
                # Normalize only the veto reading. Keep the original samples
                # for transcription, speaker matching and any affirmative reply.
                word = word / peak
                if now:
                    speeds = (1.0, 0.65)
        # A quiet correction still gets a full read. If the cropped word is identical
        # at pause and end of turn, the veto need not go through the decoder twice.
        if self.last_reply is None or speeds != self.last_reply[1] or not np.array_equal(word, self.last_reply[0]):
            # A large stretch can turn a real yes into a no. Use it only if
            # a slight speed change still leaves the word unclear in noise.
            for speed in speeds:
                sample = word if speed == 1 else np.interp(np.arange(0, len(word), speed), np.arange(len(word)), word).astype(np.float32)
                again = self._recognize(np.concatenate([self.quiet, sample, self.quiet]))
                if _YES_REPLY.fullmatch(again) or (again and not _SHORT_REPLY.fullmatch(again)):
                    break
            self.last_reply = word, speeds, bool(_NEGATIVE_REPLY.fullmatch(again))
        return "No." if self.last_reply[2] else text

    def _commit_and_slide(self, tail_audio, tail_tokens, window_end):
        merged = _merge_overlap(self.committed, tail_tokens)
        new_tokens = merged[len(self.committed) :]
        if self.prev_tail:
            prev_merged = _merge_overlap(self.committed, self.prev_tail)
            prev_new = prev_merged[len(self.committed) :]
            agreed = _common_prefix_len(prev_new, new_tokens)
        else:
            agreed = 0

        # Check if the trailing 1.0s of the window is silent; if so, agreed trailing words are safe to commit too.
        tail_check = tail_audio[-min(len(tail_audio), RATE) :]
        trailing_silent = len(tail_check) > 0 and float(np.sqrt(np.mean(tail_check * tail_check))) < 0.008
        hold = 0 if (trailing_silent and agreed > 0) else self.guard_words
        commit_n = max(0, min(agreed, len(new_tokens) - hold))
        safe_prefix = max(0, len(new_tokens) - self.guard_words)
        if safe_prefix > 0 and commit_n < max(1, (safe_prefix + 1) // 2):
            # Forced slide at max window: commit stable prefix up to guard_words so words are never slid past uncommitted.
            commit_n = safe_prefix
        elif commit_n == 0 and new_tokens:
            # Slow speech with <= guard_words tokens in a full window: commit finished prefix before sliding.
            commit_n = len(new_tokens) if trailing_silent else max(1, len(new_tokens) - 1)
        if commit_n > 0:
            self.committed.extend(new_tokens[:commit_n])

        if tail_tokens:
            uncommitted_tail = len(merged) - len(self.committed)
            covered = max(0, len(tail_tokens) - uncommitted_tail)
            ratio = min(0.75, covered / len(tail_tokens))
        else:
            ratio = 0.5
        commit_rel = _voiced_split_offset(tail_audio, ratio)
        commit_sample = self.window_start + commit_rel
        min_advance = max(int(1.5 * RATE), self.overlap_samples)
        # Never slide past the committed voiced point minus overlap, unless needed to guarantee forward progress.
        target_start = commit_sample - self.overlap_samples
        if target_start < self.window_start + min_advance:
            # If voiced speech sits early in the window and we already committed all of it, advance safely.
            if len(merged) == len(self.committed):
                target_start = max(target_start, self.window_start + min_advance)
            else:
                target_start = max(self.window_start + self.overlap_samples, target_start)
        max_start = max(self.window_start, window_end - self.overlap_samples)
        self.window_start = min(max_start, max(self.window_start, target_start))
        if (window_end - self.window_start) >= self.max_window_samples:
            # Guarantee strict bounded window even on degenerate non-advancing inputs.
            self.window_start = min(max_start, self.window_start + min_advance)
        self.prev_tail = []
        self.agreed_tail = []

    def update(self, chunks_or_audio, is_final=False):
        """Decode only the bounded active tail (<=6.5s) and merge with committed prefix."""
        total = _chunk_total(chunks_or_audio)
        if total == 0:
            return _join_asr(self.committed)

        # Catch up in bounded <=6.0s chunks if active audio jumped past the hard cap.
        while total - self.window_start > self.hard_cap_samples:
            chunk_end = self.window_start + self.max_window_samples
            chunk_audio = _slice_chunks(chunks_or_audio, self.window_start, chunk_end)
            chunk_text = self._recognize(chunk_audio, pad_fallback=False)
            self._commit_and_slide(chunk_audio, _tokenize_asr(chunk_text), chunk_end)

        tail_audio = _slice_chunks(chunks_or_audio, self.window_start, total)
        tail_text = self._recognize(tail_audio, pad_fallback=is_final)
        tail_tokens = _tokenize_asr(tail_text)
        merged = _merge_overlap(self.committed, tail_tokens)

        if self.prev_tail:
            prev_merged = _merge_overlap(self.committed, self.prev_tail)
            lcp = _common_prefix_len(prev_merged, merged)
            stable_n = max(len(self.committed), min(lcp, len(merged) - self.guard_words))
            self.agreed_tail = merged[len(self.committed) : stable_n]
        else:
            self.agreed_tail = []

        if not is_final and (total - self.window_start) >= self.max_window_samples:
            self._commit_and_slide(tail_audio, tail_tokens, total)
        elif not is_final:
            self.prev_tail = tail_tokens

        # An empty decode has no uncommitted words. A preview must never turn
        # into a final command or confirmation just because the final was blank.
        return _join_asr(merged).strip()


class AsrBackend:
    """Pluggable local ASR backend interface."""

    name = ""

    def __init__(self, providers=None):
        self.providers = list(providers) if providers else []

    def recognize(self, audio):
        raise NotImplementedError

    def close(self):
        pass


class OnnxAsrBackend(AsrBackend):
    """Local ONNX ASR backend supporting nemo-conformer-tdt and moonshine-v2 with CoreML ANE probing."""

    def __init__(self, model_path, threads, backend="nemo-conformer-tdt", providers=None):
        super().__init__(providers=providers)
        self.name = backend
        self.model_path = Path(model_path)
        self.threads = int(threads)
        self._tmpdir = None
        self._model = None
        self._load(providers)

    def _prepare_dir(self):
        model = self.model_path
        small = any(model.glob("encoder*.int8.onnx"))
        if self.name == "nemo-conformer-tdt" and small and not any(model.glob("decoder*.int8.onnx")):
            # Some models ship a small encoder with a full decoder. The loader wants both under one kind of name.
            self._tmpdir = tempfile.TemporaryDirectory()
            for f in model.iterdir():
                target_name = f.name.replace("model.onnx", "model.int8.onnx") if f.name.startswith("decoder") else f.name
                Path(self._tmpdir.name, target_name).symlink_to(f)
            model = Path(self._tmpdir.name)
        return model, small

    def _load_one(self, model_dir, small, prov):
        options = turn_mod.session_options(self.threads)
        if self.name == "moonshine-v2":
            # onnx-asr resolves custom/local config.json when model=None or explicit model name.
            try:
                loaded = onnx_asr.load_model(
                    "moonshine-v2",
                    path=str(model_dir),
                    quantization="int8" if small else None,
                    providers=prov,
                    sess_options=options,
                )
            except Exception:
                loaded = onnx_asr.load_model(
                    None,
                    path=str(model_dir),
                    quantization="int8" if small else None,
                    providers=prov,
                    sess_options=options,
                )
        else:
            loaded = onnx_asr.load_model(
                self.name,
                path=str(model_dir),
                quantization="int8" if small else None,
                providers=prov,
                sess_options=options,
            )
        warm = loaded.recognize(np.zeros(RATE, dtype=np.float32))
        if not isinstance(warm, str):
            raise ValueError(f"unexpected warmup result: {type(warm).__name__}")
        return loaded

    def _load(self, providers):
        model_dir, small = self._prepare_dir()
        primary = list(providers) if providers is not None else preferred_providers()
        candidates = [primary]
        if _uses_coreml(primary):
            candidates.append(["CPUExecutionProvider"])
        for cand in candidates:
            try:
                self._model = self._load_one(model_dir, small, cand)
                self.providers = list(cand)
                return
            except Exception:
                self._model = None
                self.providers = []
                if cand == candidates[-1]:
                    self.close()
                    raise

    def recognize(self, audio):
        return self._model.recognize(audio)

    def close(self):
        if self._tmpdir is not None:
            self._tmpdir.cleanup()
            self._tmpdir = None


class AppleSpeechBackend(AsrBackend):
    """Optional macOS 26+ SpeechAnalyzer/SpeechTranscriber backend via Softfall --speech."""

    name = "apple-speech"

    def __init__(self, app_path=None, locale="", microphone=""):
        super().__init__(providers=["SpeechAnalyzer"])
        self.app_path = str(app_path or os.getenv("SOFTFALL_APP") or "")
        self.locale = locale or ""
        self.microphone = microphone or ""

    @staticmethod
    def macos_major():
        if sys.platform != "darwin":
            return 0
        ver = platform.mac_ver()[0]
        try:
            return int(ver.split(".")[0]) if ver else 0
        except ValueError:
            return 0

    @classmethod
    def is_available(cls, app_path=None, locale=""):
        if sys.platform != "darwin" or cls.macos_major() < 26:
            return False
        app = str(app_path or os.getenv("SOFTFALL_APP") or "")
        if not app or not Path(app).exists():
            return False
        cmd = [app, "--speech", "--check"]
        if locale:
            cmd.extend(["--locale", locale])
        try:
            res = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=3.0)
            return res.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def recognize(self, audio):
        """Run one utterance through Softfall --speech --stdin and return the transcribed text."""
        if not self.app_path:
            raise RuntimeError("Softfall app path is not set for apple-speech backend.")
        cmd = [self.app_path, "--speech", "--stdin"]
        if self.locale:
            cmd.extend(["--locale", self.locale])
        pcm = (np.asarray(audio, np.float32).clip(-1.0, 1.0) * 32767.0).astype(np.int16 if hasattr(np, "int16") else int).tobytes()
        proc = subprocess.run(cmd, input=pcm, check=False, capture_output=True, timeout=10.0)
        if proc.returncode != 0:
            raise RuntimeError(f"Softfall --speech exited with status {proc.returncode}")
        final_parts = []
        last_partial = ""
        for raw_line in proc.stdout.decode("utf-8", errors="replace").splitlines():
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                msg = json.loads(raw_line)
            except ValueError:
                continue
            kind = msg.get("t")
            txt = (msg.get("text") or "").strip()
            if kind == "final" and txt:
                final_parts.append(txt)
                last_partial = ""
            elif kind == "partial" and txt:
                last_partial = txt
        return " ".join(final_parts).strip() or last_partial

    def stream(self, microphone=None, locale=None):
        """Stream JSONL {t:'partial'|'final', text, at} events directly from Softfall --speech."""
        if not self.app_path:
            raise RuntimeError("Softfall app path is not set for apple-speech backend.")
        cmd = [self.app_path, "--speech"]
        mic = self.microphone if microphone is None else microphone
        loc = self.locale if locale is None else locale
        if mic:
            cmd.extend(["--mic", mic])
        if loc:
            cmd.extend(["--locale", loc])
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) as proc:
            try:
                for line in proc.stdout:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        yield json.loads(line)
                    except ValueError:
                        continue
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    proc.kill()


def detect_backend(model, requested="auto"):
    """Resolve requested or model-inferred local ASR backend name."""
    req = (requested or "auto").strip().lower()
    aliases = {
        "nemo": "nemo-conformer-tdt",
        "parakeet": "nemo-conformer-tdt",
        "phonon": "nemo-conformer-tdt",
        "nemo-conformer-tdt": "nemo-conformer-tdt",
        "moonshine": "moonshine-v2",
        "moonshine-v2": "moonshine-v2",
        "apple": "apple-speech",
        "apple-speech": "apple-speech",
        "speechanalyzer": "apple-speech",
    }
    if req in aliases:
        return aliases[req]
    model_str = str(model or "").strip()
    path = Path(model_str) if model_str else None
    if model_str.lower() in ("apple", "apple-speech") or (path is not None and path.name.lower() in ("apple", "apple-speech")):
        return "apple-speech"
    if path is not None:
        if "moonshine" in path.name.lower():
            return "moonshine-v2"
        cfg = path / "config.json"
        if cfg.is_file():
            try:
                data = json.loads(cfg.read_text(encoding="utf-8"))
                mtype = str(data.get("model_type") or data.get("arch") or "").lower()
                if "moonshine" in mtype:
                    return "moonshine-v2"
            except (OSError, ValueError):
                pass
    return "nemo-conformer-tdt"


def load_asr(model, threads, backend="auto", microphone="", language="", providers=None, app_path=None):
    """Instantiate the selected local ASR backend with safe fallback to local ONNX when Apple Speech is unavailable."""
    chosen = detect_backend(model, backend)
    if chosen == "apple-speech":
        if AppleSpeechBackend.is_available(app_path=app_path, locale=language):
            return AppleSpeechBackend(app_path=app_path, locale=language, microphone=microphone)
        if model and Path(model).is_dir():
            chosen = detect_backend(model, "auto")
            if chosen == "apple-speech":
                chosen = "nemo-conformer-tdt"
        else:
            raise RuntimeError("Apple SpeechAnalyzer is unavailable on this macOS version and no local ONNX model is installed.")
    return OnnxAsrBackend(model, threads, backend=chosen, providers=providers)


def _preroll_speech(before, step=256, floor=0.005):
    """Keep the trailing speech portion of pre-roll, trimming leading silence."""
    if len(before) == 0:
        return before
    for i in range(0, len(before), step):
        chunk = before[i : i + step]
        if float(np.sqrt(np.mean(chunk**2))) >= floor:
            return before[i:]
    return before[:0]


def _speaker_audio(speech, silence=0, final=False):
    """Keep the onset. Score a short word once, with its natural recorded margins at the end."""
    if not speech:
        return np.zeros(0, np.float32)
    size = _chunk_total(speech)
    end = max(len(speech[0]), size - silence)
    start = len(speech[0]) - len(_preroll_speech(speech[0]))
    if final and end - start < LEAST:
        start, end = 0, min(size, end + LEAST)
    return _slice_chunks(speech, max(start, end - 6 * RATE), end)


def _eval_turn(turn, audio, pause_ms):
    """Evaluate dual-mode EoT on either a full Turn object or a lightweight mock with only .done()."""
    if hasattr(turn, "evaluate") and callable(turn.evaluate):
        return turn.evaluate(audio, pause_ms=pause_ms)
    over = turn.done(audio)
    cue = turn_mod.prosody(audio, pause_ms=pause_ms)
    fast_final = bool(
        over is not None
        and over >= turn_mod.IMPERATIVE_OVER_THRESHOLD
        and pause_ms >= EOT_MIN_SILENCE_MS
        and cue["mode"] == "imperative"
    )
    return {
        "over": over,
        "pause_ms": round(float(pause_ms)),
        "prosody": {**cue, "fast_final": fast_final},
    }


def _command_pause(text):
    """Only a complete instruction can use the turn score to end a VAD segment."""
    words = intent.bare(text)
    if (intent.HANGING.search(text) or intent.dangles(text) or intent.WHERE_ONLY.fullmatch(words)
            or text.rstrip().endswith("?")):
        return False
    # Open dictation, confirmations and arbitrary button names keep the full
    # detector tail. Restrict the shortcut to instructions with a definite end.
    if intent.close_target(text) or re.fullmatch(
            r"select [\w-]+|(?:press |hit )?(?:esc(?:ape)?|(?:ctrl|control|command) [af])|"
            r"scroll (?:up|down|to (?:the )?(?:top|bottom))|type [\w-]+|save(?: it)?", words):
        return True
    clauses = intent.split(text)
    return bool(len(clauses) == 2 and intent.norm(clauses[-1]) in ("save", "save it", "click save")
                and re.fullmatch(r"(?:type|.+ (?:text|field|entry|box|input) (?:with|to)) .+", intent.bare(clauses[0])))


def reply_mode(fd):
    """Read the latest prompt state from the brain's pipe only at a possible early endpoint."""
    active = False

    def confirming():
        nonlocal active
        try:
            while select.select([fd], [], [], 0)[0]:
                data = os.read(fd, 4096)
                if not data:
                    return True
                active = data[-1:] != b"0"
        except (ValueError, OSError):
            return True
        return active

    return confirming


def listen(sound, vad, asr, people, turn, pause, keep=False, follow=60.0, emit=emit, grace=None, confirming=None):
    grace_window = (float(follow) if follow and follow > 0 else 15.0) if grace is None else float(grace)
    last_who, last_who_at = "", 0.0
    decoder = StreamingDecoder(asr)

    def resolve(who, at):
        if who == "?":
            if last_who and last_who in people.known and (at - last_who_at) <= grace_window:
                return last_who
            return ""
        return who

    def turn_tail(parts):
        total = _chunk_total(parts)
        return _slice_chunks(parts, max(0, total - turn_mod.SPAN), total)

    def identify(final=False):
        nonlocal name, scored_until
        if name not in ("?", ""):
            return
        voiced_until = _chunk_total(speech) - trailing
        if name == "" and voiced_until - scored_until < LEAST:
            # A mismatch needs a fresh sample. Polling nearly identical audio until
            # one score crosses the threshold can turn a stranger into a match.
            return
        name = people.who(_speaker_audio(speech, trailing, final=final))
        scored_until = voiced_until

    emit("ready")
    level = VadLevel()
    recent = deque(maxlen=STEADY)
    audible = False
    before, speech, heard, talking, text, name, step = np.zeros(0, np.float32), [], 0, False, "", None, STEP
    silence_samples, last_eot_ms, peak_rms, loudest = 0, 0, 0.0, 0.0
    trailing, scored_until, unread_sound = 0, 0, False
    decoded, heard_yes = "", False
    quiet_samples, endpoint = 0, ""
    for n, item in enumerate(sound):
        if isinstance(item, tuple):
            frame, frame_at = item
        else:
            frame, frame_at = item, time.monotonic()
        raw = rms = float(np.sqrt(np.mean(frame**2)))
        recent.append(raw)
        gain = level.gain(frame)
        # A word can begin between meter updates or below the meter's range.
        # Signal the first audible frame at the detector's minimum pause floor.
        active = rms * gain >= MIN_PAUSE_RMS
        if n % 2 == 0 or active and not audible:
            loud = 20 * np.log10(max(rms, 1e-5))
            emit("level", at=frame_at, v=round(max(0.0, min(1.0, (loud + 52) / 34)), 2), audible=active)
        audible = active
        quiet_samples = 0 if active else quiet_samples + len(frame)
        flushed = False
        vad.accept_waveform(frame * gain)
        rms *= gain  # pause detection must hear the same quiet syllables as the VAD
        if vad.is_speech_detected():
            if not talking:
                talking, speech, heard, text, step = True, [before], 0, "", STEP
                silence_samples, last_eot_ms, peak_rms, loudest = 0, 0, 0.0, 0.0
                scored_until, unread_sound = 0, False
                decoded, heard_yes = "", False
                decoder.reset()
                people.reload()
                if last_who and last_who not in people.known:
                    last_who, last_who_at = "", 0.0
                name = None if not people.known else "?"  # None: nobody is enrolled, so everybody may speak
                emit("speech", at=frame_at)
            speech.append(frame)
            heard += len(frame)
            unread_sound = unread_sound or rms > 0
            if rms >= 0.008:
                peak_rms = max(peak_rms * 0.98, rms)
            sil_floor = min(0.012, max(MIN_PAUSE_RMS, peak_rms * 0.15)) if peak_rms > 0 else 0.008
            loudest = max(loudest, raw)
            # The lift for a quiet voice also lifts the room after it. A level
            # that stays far below the voice, without a rise, is the room.
            room = raw < loudest * 0.15 and raw <= 2 * min(recent)
            if (rms < sil_floor or room) and len(speech) > 1:
                silence_samples += len(frame)
            else:
                silence_samples, last_eot_ms = 0, 0
            trailing = silence_samples  # only frames that are in speech
        elif talking:
            silence_samples += len(frame)

        if talking and len(speech) > 1:
            pause_ms = round(silence_samples * 1000.0 / RATE)
            poll = vad.empty() and pause_ms >= EOT_MIN_SILENCE_MS and (not last_eot_ms or pause_ms - last_eot_ms >= EOT_POLL_MS)
            # Once the last word has been read with trailing context, only the turn and speaker
            # checks need to run. New speech clears last_eot_ms, including after an internal pause.
            read = not last_eot_ms and (heard >= step * RATE or poll and (heard or not text))
            if read:
                heard, unread_sound, began = 0, False, time.monotonic()
                decoded = decoder.update(speech, is_final=False)
                text = decoded or text  # keep the preview steady between readings
                if decoded and not _UNCERTAIN_YES.fullmatch(decoded):
                    heard_yes = bool(_YES_REPLY.fullmatch(decoded))
                step = max(STEP, 2 * (time.monotonic() - began))
            if read or poll:
                if poll and not last_eot_ms and decoded:
                    text = decoder.check_reply(speech, text)
                    text = decoder.check_selection(speech, text)
                elif poll and 0 < last_eot_ms < EOT_MIN_SILENCE_MS + EOT_POLL_MS and _CLIPPED_NO.fullmatch(text):
                    # A lost initial consonant can leave "oh". Preserve the next
                    # ordinary pause reading for a refusal only.
                    if decoder.heard_no(speech):
                        text = "No."
                identify()
                if name and name != "?":
                    last_who, last_who_at = name, frame_at
                # "No" can still grow into "note" before the first pause.
                if text and (poll or not (_SHORT_REPLY.fullmatch(text) or _NEGATIVE_REPLY.fullmatch(text))):
                    extra = {"pause_ms": pause_ms} if pause_ms else {}
                    if poll:
                        extra = _eval_turn(turn, turn_tail(speech), pause_ms)
                        # The detector can keep a finished command open well past
                        # the configured pause and swallow the next request. Two
                        # confident polls must agree within the same quiet stretch.
                        agreed = last_eot_ms and endpoint == text
                        confident = (extra.get("over") or 0) >= 0.85 or (extra.get("prosody") or {}).get("fast_final")
                        endpoint = text if confident else ""
                        if (agreed and endpoint and decoded and name not in ("", "?")
                                and pause_ms + (EOT_POLL_MS / 2 if pause <= settings.DEFAULTS["voice"]["pause"] else 0) >= pause * 1000
                                and quiet_samples >= settings.SPEECH_PRE_ROLL * RATE
                                and hasattr(vad, "flush") and hasattr(vad, "reset") and _command_pause(text)
                                and not (confirming and confirming())):
                            vad.flush()
                            flushed = True
                        last_eot_ms = pause_ms
                        remaining = max(0, pause - pause_ms / 1000)
                        if remaining <= settings.DEFAULTS["voice"]["pause"] and (extra.get("prosody") or {}).get("fast_final"):
                            # A quiet tail can still need a final decode after the
                            # VAD closes. Allow one reading interval for it. The
                            # final transcript or resumed speech ends the wait.
                            extra["final_due"] = time.monotonic() + remaining + EOT_POLL_MS / 1000 + len(frame) / RATE + STEP
                    if silence_samples >= STEP * RATE:
                        extra["quiet"] = True  # a full reading interval, even without a turn score
                    emit("partial", at=frame_at, text=text, who="" if name == "?" else name, **extra)

        before = np.concatenate([before, frame])[-int(settings.SPEECH_PRE_ROLL * RATE) :]
        while not vad.empty():
            vad.pop()
            if flushed:
                # Flush enqueues the segment. Reset also releases the detector's
                # recurrent state so the next silent frame cannot start a copy.
                vad.reset()
            speech_len = sum(len(s) for s in speech[1:])
            forced = bool(vad.is_speech_detected()) or speech_len >= (MAX_SPEECH - 0.5) * RATE
            if forced or not last_eot_ms or unread_sound or not decoded:
                # Only digital silence is safe to discard. A quiet correction after
                # a loud word can be below the pause threshold and still change a yes.
                previous = text
                audio = speech
                # With a noisy tail, Parakeet can lose the first syllable on the
                # final read. Give a complete short command 20 ms of silence at
                # each edge without dropping quiet samples or shifting a window.
                margin = RATE // 50
                if (flushed and not forced and unread_sound and not decoder.window_start and not decoder.committed
                        and getattr(asr, "name", "") == "nemo-conformer-tdt"
                        and _chunk_total(speech) + 2 * margin <= decoder.hard_cap_samples):
                    edge = decoder.quiet[:margin]
                    audio = [edge, *speech, edge]
                text = decoder.update(audio, is_final=True) if audio else ""
                if _NEGATIVE_REPLY.fullmatch(previous) and (not text or last_eot_ms and (_SHORT_REPLY.fullmatch(text) or _CLIPPED_NO.fullmatch(text))):
                    text = previous  # more room noise in this pause cannot grant permission
                elif not forced and speech and text:
                    text = decoder.check_reply(speech, text)
                    text = decoder.check_selection(speech, text)
            elif heard_yes and _UNCERTAIN_YES.fullmatch(text):
                # A clear "yes" can wobble to "yeah" at the first pause. Require the
                # original, full recording to agree. Neither an early nor a slowed
                # reading can approve anything on its own.
                final = decoder.update(speech, is_final=True)
                if _YES_REPLY.fullmatch(final) or _NEGATIVE_REPLY.fullmatch(final):
                    text = decoder.check_reply(speech, final)
            if speech:
                identify(final=True)
            if name and name != "?":
                last_who, last_who_at = name, frame_at
            elif name == "":
                last_who, last_who_at = "", 0.0
            who = resolve(name, frame_at)
            pause_ms = 0 if forced else round(silence_samples * 1000.0 / RATE)
            if speech and text:
                eot = _eval_turn(turn, turn_tail(speech), pause_ms)
                over, prosody_meta = eot["over"], eot["prosody"]
            else:
                over, prosody_meta = None, None
            more = {"sound": reader.sound(np.concatenate(speech))} if keep and speech and text and who != "" else {}  # a stranger's stays here
            if flushed:
                more["segmented"] = True
                more["command_end"] = text == endpoint and (over or 0) >= 0.85
            final_text = text
            talking, speech, heard, text = False, [], 0, ""
            silence_samples, last_eot_ms, peak_rms = 0, 0, 0.0
            decoder.reset()
            if forced:
                before = np.zeros(0, np.float32)
            emit("final", at=frame_at, text=final_text, who=who, over=over, pause_ms=pause_ms, prosody=prosody_meta, **more)


def main(model, microphone, pause, threads, match, speaker, people, keep=False, follow=60.0, backend="auto", language="", **_):
    chosen = detect_backend(model, backend)
    if chosen != "apple-speech" and not Path(model).is_dir():
        emit("error", text=f"There is no voice model {Path(model).name} on this machine. Click the orb to type.")
        return
    if chosen == "apple-speech" and not AppleSpeechBackend.is_available(locale=language) and not Path(model).is_dir():
        emit("error", text="Apple SpeechAnalyzer is not available here and no local voice model is installed. Click the orb to type.")
        return
    sound = recorder(microphone)
    vad = sherpa.VadModelConfig()
    vad.silero_vad.model = str(settings.model("vad/silero_vad.onnx"))
    vad.silero_vad.min_silence_duration = pause
    vad.silero_vad.min_speech_duration = 0.12
    vad.silero_vad.max_speech_duration = MAX_SPEECH
    vad = sherpa.VoiceActivityDetector(vad, buffer_size_in_seconds=40)
    asr = load_asr(model, threads, backend=chosen, microphone=microphone, language=language)
    try:
        listen(sound, vad, asr, People(speaker, people, match), Turn(), pause, keep=keep, follow=follow,
               confirming=reply_mode(sys.stdin.fileno()) if __name__ == "__main__" else None)
    finally:
        asr.close()


if __name__ == "__main__":
    sys.exit(main(**json.loads(sys.argv[1])))
