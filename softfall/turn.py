"""Has the speaker finished, or only paused? Judged from how the voice sounds, not from the words.

Smart Turn v3 (Whisper features, 9 MB) listens to the last eight seconds. A voice that stays up or
stretches the last word goes on; one that falls is done.
"""

import numpy as np
import onnxruntime

import settings
from sound import RATE

MODEL = settings.model("turn/smart-turn-v3.2-cpu.onnx")
SPAN = 8 * RATE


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


class Turn:
    def __init__(self):
        self.model = None
        if MODEL.exists():
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = 2
            self.model = onnxruntime.InferenceSession(str(MODEL), options, providers=["CPUExecutionProvider"])
            self.filters, self.window = mel_filters(), np.hanning(401)[:-1]
            self.done(np.zeros(RATE, np.float32))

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
