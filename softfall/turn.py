"""Has the speaker finished, or only paused? Judged from how the voice sounds, not from the words.

Smart Turn v3 (Whisper features, 9 MB) listens to the last eight seconds. A voice that stays up or
stretches the last word goes on; one that falls is done.
"""

import math
import os
import platform
import sys

import numpy as np
import onnxruntime

import settings
from sound import RATE

MODEL = settings.model("turn/smart-turn-v3.2-cpu.onnx")
SPAN = 8 * RATE
EOT_MIN_SILENCE_MS = 250
EOT_POLL_MS = 100
IMPERATIVE_MAX_VOICED_MS = 2500
IMPERATIVE_OVER_THRESHOLD = 0.72


def session_options(threads):
    """The recognizer and turn detector run different graphs in sequence."""
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = threads
    if sys.platform.startswith("linux"):
        # Each graph has its own pool. Idle workers otherwise compete with
        # the next graph and the desktop, even between short audio frames.
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        options.add_session_config_entry("session.inter_op.allow_spinning", "0")
    try:
        options.log_severity_level = 3
    except AttributeError:
        pass
    return options


def preferred_providers():
    """Prefer CoreML (Neural Engine) on macOS arm64 when available, with CPU fallback."""
    force = os.getenv("SOFTFALL_ORT_PROVIDER", "").strip().lower()
    if force == "cpu" or os.getenv("SOFTFALL_NO_COREML") == "1":
        return ["CPUExecutionProvider"]
    if sys.platform == "darwin" and platform.machine() == "arm64":
        get_avail = getattr(onnxruntime, "get_available_providers", None)
        avail = list(get_avail()) if callable(get_avail) else []
        if "CoreMLExecutionProvider" in avail:
            return [
                ("CoreMLExecutionProvider", {"MLComputeUnits": "CPUAndNeuralEngine"}),
                "CPUExecutionProvider",
            ]
    return ["CPUExecutionProvider"]


def mel_filters():
    """Whisper's 80 mel bands over 201 frequencies (Slaney scale)."""
    def mel(f):
        return np.where(f < 1000, f * 3 / 200, 15 + np.log(np.maximum(f, 1e-9) / 1000) * 27 / np.log(6.4))

    def hertz(m):
        return np.where(m < 15, m * 200 / 3, 1000 * np.exp((m - 15) * np.log(6.4) / 27))

    edge = hertz(np.linspace(mel(np.float64(0)), mel(np.float64(RATE / 2)), 82))
    at = np.linspace(0, RATE / 2, 201)
    up = (at[None] - edge[:-2, None]) / (edge[1:-1] - edge[:-2])[:, None]
    down = (edge[2:, None] - at[None]) / (edge[2:] - edge[1:-1])[:, None]
    return np.maximum(0, np.minimum(up, down)) * (2 / (edge[2:] - edge[:-2]))[:, None]


def prosody(audio, pause_ms=0.0):
    """Lightweight acoustic cadence cues over the active speech tail for dual-mode EoT."""
    pause_ms = max(0.0, float(pause_ms))
    n = len(audio)
    if n == 0:
        return {"voiced_ms": 0, "energy_slope": 0.0, "falling": False, "mode": "dictation"}
    pause_samples = min(n, int(pause_ms * RATE / 1000.0))
    voiced = audio[: n - pause_samples] if n > pause_samples else audio
    frame_len = int(0.02 * RATE)  # 20ms frames
    if len(voiced) < frame_len:
        voiced_ms = round(len(voiced) * 1000.0 / RATE)
        return {
            "voiced_ms": voiced_ms,
            "energy_slope": 0.0,
            "falling": False,
            "mode": "imperative" if 0 < voiced_ms <= IMPERATIVE_MAX_VOICED_MS and pause_ms >= EOT_MIN_SILENCE_MS else "dictation",
        }
    energies = []
    for i in range(0, len(voiced) - frame_len + 1, frame_len):
        chunk = voiced[i : i + frame_len]
        energies.append(float(np.sqrt(np.mean(chunk * chunk))))
    peak = max(energies) if energies else 0.0
    floor = max(0.004, peak * 0.12)
    voiced_frames = [e for e in energies if e >= floor]
    voiced_ms = len(voiced_frames) * 20
    # Compare final 250ms (12 frames) vs preceding 500ms (25 frames) of voiced energy.
    tail_frames = voiced_frames[-12:] if voiced_frames else energies[-12:]
    prev_frames = voiced_frames[-37:-12] if len(voiced_frames) > 12 else voiced_frames[: max(1, len(voiced_frames) // 2)]
    tail_rms = sum(tail_frames) / len(tail_frames) if tail_frames else 1e-5
    prev_rms = sum(prev_frames) / len(prev_frames) if prev_frames else tail_rms
    energy_slope = round(20.0 * math.log10(max(tail_rms, 1e-5) / max(prev_rms, 1e-5)), 2)
    falling = energy_slope <= -1.5
    short_cmd = 0 < voiced_ms <= IMPERATIVE_MAX_VOICED_MS
    mode = "imperative" if (short_cmd and pause_ms >= EOT_MIN_SILENCE_MS and (falling or voiced_ms <= 1200)) else "dictation"
    return {
        "voiced_ms": voiced_ms,
        "energy_slope": energy_slope,
        "falling": falling,
        "mode": mode,
    }


def _uses_coreml(providers):
    return any((p[0] if isinstance(p, tuple) else p) == "CoreMLExecutionProvider" for p in providers)


class Turn:
    def __init__(self, providers=None):
        self.model = None
        self.providers = []
        self.filters = None
        self.window = None
        if MODEL.exists():
            self.filters, self.window = mel_filters(), np.hanning(401)[:-1]
            primary = list(providers) if providers is not None else preferred_providers()
            candidates = [primary]
            if _uses_coreml(primary):
                candidates.append(["CPUExecutionProvider"])
            for cand in candidates:
                try:
                    options = session_options(2)
                    self.model = onnxruntime.InferenceSession(str(MODEL), options, providers=cand)
                    warm = self.done(np.zeros(RATE, np.float32))
                    if warm is None or not math.isfinite(warm) or not (0.0 <= warm <= 1.0):
                        raise ValueError(f"invalid warmup output: {warm!r}")
                    self.providers = list(cand)
                    break
                except Exception:
                    self.model = None
                    self.providers = []
                    if cand == candidates[-1]:
                        raise

    def done(self, audio):
        """The chance that the speaker is finished, from 0 to 1. None without the model."""
        if not self.model:
            return None
        audio = np.asarray(audio[-SPAN:], np.float64)
        audio = (audio - audio.mean()) / np.sqrt(audio.var() + 1e-7)
        wave = np.pad(np.pad(audio, (0, SPAN - len(audio))), 200, mode="reflect")
        parts = np.lib.stride_tricks.sliding_window_view(wave, 400)[::160][:800] * self.window
        power = np.abs(np.fft.rfft(parts, axis=1)) ** 2
        logs = np.log10(np.maximum(self.filters @ power.T, 1e-10))
        logs = (np.maximum(logs, logs.max() - 8) + 4) / 4
        return float(self.model.run(None, {"input_features": logs[None].astype(np.float32)})[0].reshape(-1)[0])

    def evaluate(self, audio, pause_ms=0.0):
        """Dual-mode end-of-turn assessment combining Smart Turn probability, pause duration, and prosody."""
        over = self.done(audio)
        cue = prosody(audio, pause_ms=pause_ms)
        fast_final = bool(
            over is not None
            and over >= IMPERATIVE_OVER_THRESHOLD
            and pause_ms >= EOT_MIN_SILENCE_MS
            and cue["mode"] == "imperative"
        )
        return {
            "over": over,
            "pause_ms": round(float(pause_ms)),
            "prosody": {**cue, "fast_final": fast_final},
        }
