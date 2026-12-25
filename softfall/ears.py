"""Hear on this machine: speech in, words out while they are still being said.

Runs in the voice environment. Nothing is written to disk and nothing leaves the computer from here.
With "keep" each finished sentence comes with its sound, so the brain can have another model read it again.
"""

import json
import queue
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import onnx_asr
import onnxruntime
import sherpa_onnx as sherpa

import settings
import speech as reader
from people import People
from sound import RATE, frames
from turn import Turn

STEP = 0.2  # seconds of new speech between two readings, more when reading is slow


def emit(kind, **more):
    print(json.dumps({"t": kind, "at": time.monotonic(), **more}), flush=True)


def recorder(microphone):
    """Record from the start, so what is said while the models load is not lost."""
    heard, over = queue.Queue(), []

    def job():
        try:
            for frame in frames(microphone):
                heard.put(frame)
        finally:
            heard.put(over)

    def out():
        while (frame := heard.get()) is not over:
            yield frame

    threading.Thread(target=job, daemon=True).start()
    return out()


def main(model, microphone, pause, threads, match, speaker, people, keep=False, **_):
    if not Path(model).is_dir():
        emit("error", text=f"There is no voice model {Path(model).name} on this machine. Click the orb to type.")
        return
    sound = recorder(microphone)
    vad = sherpa.VadModelConfig()
    vad.silero_vad.model = str(settings.model("vad/silero_vad.onnx"))
    vad.silero_vad.min_silence_duration = pause
    vad.silero_vad.min_speech_duration = 0.12
    vad.silero_vad.max_speech_duration = 25
    vad = sherpa.VoiceActivityDetector(vad, buffer_size_in_seconds=40)
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = int(threads)
    model = Path(model)
    small = any(model.glob("encoder*.int8.onnx"))
    if small and not any(model.glob("decoder*.int8.onnx")):
        # Some models ship a small encoder with a full decoder. The loader wants both under one kind of name.
        both = tempfile.TemporaryDirectory()  # lives as long as main()
        for f in model.iterdir():
            Path(both.name, f.name.replace("model.onnx", "model.int8.onnx") if f.name.startswith("decoder") else f.name).symlink_to(f)
        model = Path(both.name)
    asr = onnx_asr.load_model(
        "nemo-conformer-tdt",
        path=str(model),
        quantization="int8" if small else None,
        providers=["CPUExecutionProvider"],
        sess_options=options,
    )
    asr.recognize(np.zeros(RATE, dtype=np.float32))  # warm up before the first word
    quiet = np.zeros(int(0.3 * RATE), np.float32)

    def read(parts):
        """The words in it. Now and then the model finds none in a short sentence, and silence around it helps."""
        sound = np.concatenate(parts)
        return asr.recognize(sound).strip() or asr.recognize(np.concatenate([quiet, sound, quiet])).strip()

    people, turn = People(speaker, people, match), Turn()
    emit("ready")
    before, speech, heard, talking, text, name, step = np.zeros(0, np.float32), [], 0, False, "", None, STEP
    for n, frame in enumerate(sound):
        if n % 2 == 0:
            loud = 20 * np.log10(max(float(np.sqrt(np.mean(frame**2))), 1e-5))
            emit("level", v=round(max(0.0, min(1.0, (loud + 52) / 34)), 2))
        vad.accept_waveform(frame)
        if vad.is_speech_detected():
            if not talking:
                talking, speech, heard, text, step = True, [before], 0, "", STEP
                people.reload()
                name = None if not people.known else ""  # None: nobody is enrolled, so everybody may speak
                emit("speech")
            speech.append(frame)
            heard += len(frame)
            if heard >= step * RATE:
                heard, began = 0, time.monotonic()
                text = asr.recognize(np.concatenate(speech)).strip() or text
                step = max(STEP, 2 * (time.monotonic() - began))  # a long sentence takes longer to read, and must not fall behind
                if name == "":
                    name = people.who(np.concatenate(speech[1:]))
                if text:
                    emit("partial", text=text, who=name)
        before = np.concatenate([before, frame])[-int(0.35 * RATE) :]
        while not vad.empty():
            vad.pop()
            # A reading that began after the last word has it all, so there is nothing to read again.
            text = (heard < (pause - 0.1) * RATE and text) or (speech and read(speech)) or text
            if name == "" and speech:
                name = people.who(np.concatenate(speech[1:]))
            over = turn.done(np.concatenate(speech)) if speech and text else None
            more = {"sound": reader.sound(np.concatenate(speech))} if keep and speech and text and name != "" else {}  # a stranger's stays here
            talking, speech = False, []
            emit("final", text=text, who=name, over=over, **more)


if __name__ == "__main__":
    sys.exit(main(**json.loads(sys.argv[1])))
