"""Who is speaking. A voice print stays in a file on this machine and is only compared here.

Run as a program it learns a voice: people.py MODEL MICROPHONE FILE
"""

import json
import sys
from pathlib import Path

import numpy as np
import sherpa_onnx as sherpa

from sound import RATE, frames

LEAST = int(0.8 * RATE)  # less speech than this says too little about a voice
ENOUGH = 12 * RATE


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
        return v / np.linalg.norm(v)

    def who(self, audio):
        """A name, or "" for a stranger or too little speech."""
        if len(audio) < LEAST:
            return ""
        v = self.print(audio[-6 * RATE :])
        name, score = max(((n, float(v @ k)) for n, k in self.known.items()), key=lambda x: x[1])
        return name if score > self.match else ""


def learn(model, microphone, file):
    speech, quiet = [], 0.0
    for n, frame in enumerate(frames(microphone)):
        loud = 20 * np.log10(max(float(np.sqrt(np.mean(frame**2))), 1e-5))
        quiet = loud if n == 0 else min(quiet + 0.02, loud)
        if loud > max(quiet + 9, -52):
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
