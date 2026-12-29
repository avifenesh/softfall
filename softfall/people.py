"""Who is speaking. A voice print stays in a file on this machine and is only compared here.

Run as a program it learns a voice: people.py MODEL MICROPHONE FILE
"""

import json
import sys
from pathlib import Path

import numpy as np
import sherpa_onnx as sherpa

import settings
from sound import RATE, frames

LEAST = int(0.8 * RATE)  # less speech than this says too little about a voice
ENOUGH = 12 * RATE


class VadLevel:
    """Lift quiet microphones for speech detection only, including during enrollment."""

    def __init__(self):
        self.peak = 0.0

    def gain(self, frame):
        # Release over about half a second, but react to a loud onset in
        # this frame. Only lift peaks below -30 dBFS, by at most 18 dB.
        self.peak = max(self.peak * 0.94, float(np.abs(frame).max()))
        target = 1 / 32
        return max(1.0, target / max(self.peak, target / 8))


class People:
    def __init__(self, model, folder, match):
        self.folder, self.match, self.model, self.stamp, self.known = Path(folder), match, model, None, {}
        self.net = None

    def reload(self):
        """Pick up voices that were added, removed or recorded again since the last sentence."""
        files = sorted(self.folder.glob("*.npy"))
        stamp = [(f, at.st_mtime_ns, at.st_ino) for f, at in ((f, f.stat()) for f in files)]
        if stamp != self.stamp:
            self.stamp = stamp
            self.known = {f.stem: np.load(f) for f in files}

    def print(self, audio):
        self.net = self.net or sherpa.SpeakerEmbeddingExtractor(sherpa.SpeakerEmbeddingExtractorConfig(model=self.model, num_threads=2))
        stream = self.net.create_stream()
        stream.accept_waveform(RATE, audio)
        stream.input_finished()
        v = np.array(self.net.compute(stream))
        norm = float(np.linalg.norm(v))
        return v / norm if norm > 0 else v

    def who(self, audio):
        """A name, "?" when there is too little speech to tell, "" for a stranger, or None when nobody is enrolled."""
        if not self.known:
            return None
        if len(audio) < LEAST:
            return "?"

        def closest(clip):
            v = self.print(clip)
            return max(((n, float(v @ k)) for n, k in self.known.items()), key=lambda x: x[1])

        audio = audio[-6 * RATE :]
        name, score = closest(audio)
        if self.match < score < settings.DEFAULTS["voice"]["match"] and len(audio) > LEAST:
            # At lenient settings, silence around a short reply can tip a borderline
            # match. Check the loudest speech window too, without fishing for a pass.
            energy = np.concatenate(([0.0], np.cumsum(audio * audio, dtype=np.float64)))
            start = int(np.argmax(energy[LEAST:] - energy[:-LEAST]))
            other, second = closest(audio[start : start + LEAST])
            if other != name:
                return ""
            score = (score + second) / 2
        return name if score > self.match else ""


def _make_vad():
    """Build a Silero VAD detector when the model is present; otherwise return None to fall back to RMS."""
    try:
        import settings

        vad_path = Path(settings.model("vad/silero_vad.onnx"))
        if not vad_path.exists():
            return None
        cfg = sherpa.VadModelConfig()
        cfg.silero_vad.model = str(vad_path)
        cfg.silero_vad.min_silence_duration = 0.25
        cfg.silero_vad.min_speech_duration = 0.1
        cfg.silero_vad.max_speech_duration = 30
        return sherpa.VoiceActivityDetector(cfg, buffer_size_in_seconds=40)
    except Exception:
        return None


def learn(model, microphone, file):
    vad = _make_vad()
    level = VadLevel()
    speech, quiet = [], 0.0
    for n, frame in enumerate(frames(microphone)):
        if vad is not None:
            vad.accept_waveform(frame * level.gain(frame))
            is_speech = bool(vad.is_speech_detected())
            while not vad.empty():
                vad.pop()
        else:
            loud = 20 * np.log10(max(float(np.sqrt(np.mean(frame**2))), 1e-5))
            quiet = loud if n == 0 else min(quiet + 0.02, loud)
            is_speech = loud > max(quiet + 9, -52)
        if is_speech:
            speech.append(frame)
        got = sum(map(len, speech))
        if n % 4 == 0:
            print(json.dumps({"done": min(1, got / ENOUGH)}), flush=True)
        if got >= ENOUGH:
            break
    Path(file).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    new = Path(file).with_suffix(".new")
    with open(new, "wb") as f:
        np.save(f, People(model, "", 0).print(np.concatenate(speech)))
    new.replace(file)  # whoever reads it meanwhile gets the old voice or the new one, never half of it


if __name__ == "__main__":
    learn(*sys.argv[1:])
