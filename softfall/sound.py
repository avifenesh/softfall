"""Microphone frames, or a WAV played at real speed for tests.

Run as a program it shows for a few seconds how loud a microphone is: sound.py MICROPHONE
"""

import json
import os
import queue
import subprocess
import sys
import threading
import time
import wave

import numpy as np

RATE = 16000
FRAME = 512
QUEUE_MAX = 250  # ~8 s of 32 ms frames; bounds memory if the consumer stalls


class FrameQueue:
    """Bounded FIFO queue that drops the oldest item instead of blocking when full."""

    def __init__(self, maxsize=QUEUE_MAX):
        self.maxsize = maxsize
        self._q = queue.Queue(maxsize=maxsize)
        self._lock = threading.Lock()
        self.dropped = 0

    def put(self, item):
        with self._lock:
            while True:
                try:
                    self._q.put_nowait(item)
                    return
                except queue.Full:
                    try:
                        self._q.get_nowait()
                        self.dropped += 1
                    except queue.Empty:
                        pass

    def get(self, timeout=None):
        return self._q.get(timeout=timeout)

    def qsize(self):
        return self._q.qsize()


def frames(microphone="", stamped=False):
    path = os.getenv("SOFTFALL_WAV")
    if path:
        yield from recorded(path, stamped=stamped)
        return
    if sys.platform == "darwin":
        mic = [os.environ["SOFTFALL_APP"], "--mic", microphone]  # the app holds the permission
    else:
        mic = ["pw-record", "--raw", "--format=s16", "--channels=1", f"--rate={RATE}", "--latency=32ms", *(["--target", microphone] if microphone else []), "-"]
    with subprocess.Popen(mic, stdout=subprocess.PIPE) as rec:
        try:
            while len(buf := rec.stdout.read(FRAME * 2)) == FRAME * 2:
                captured_at = time.monotonic()
                frame = np.frombuffer(buf, "<i2").astype(np.float32) / 32768
                yield (frame, captured_at) if stamped else frame
        finally:
            rec.terminate()
            if hasattr(rec, "wait"):
                try:
                    rec.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    if hasattr(rec, "kill"):
                        rec.kill()


def recorder(microphone="", maxsize=QUEUE_MAX, stamped=True):
    """Record from the start into a bounded queue with capture-time timestamps, dropping oldest frames on overflow."""
    heard, over = FrameQueue(maxsize=maxsize), object()

    def job():
        try:
            for item in frames(microphone, stamped=stamped):
                heard.put(item)
        finally:
            heard.put(over)

    def out():
        while (item := heard.get()) is not over:
            yield item

    threading.Thread(target=job, daemon=True).start()
    return out()


def recorded(path, stamped=False):
    """Wait for the file named in SOFTFALL_WAV, play it with silence around it, repeat for the next one."""
    start, n = time.monotonic(), 0
    while True:
        audio = np.zeros(FRAME, np.float32)
        if os.path.exists(path):
            with wave.open(path) as w:
                raw = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32768
                if w.getframerate() != RATE:
                    at = np.arange(0, len(raw), w.getframerate() / RATE)
                    raw = np.interp(at, np.arange(len(raw)), raw).astype(np.float32)
            os.unlink(path)
            audio = np.concatenate([raw, np.zeros(FRAME - len(raw) % FRAME, np.float32)])
        for i in range(0, len(audio), FRAME):
            n += FRAME
            time.sleep(max(0, start + n / RATE - time.monotonic()))
            captured_at = time.monotonic()
            chunk = audio[i : i + FRAME]
            yield (chunk, captured_at) if stamped else chunk


def level(microphone, seconds=8):
    """How loud it is, from 0 to 1, eight times a second."""
    loud = 0.0
    for n, frame in enumerate(frames(microphone)):
        loud = max(loud, float(np.sqrt(np.mean(frame**2))))
        if n % 4 == 3:
            print(json.dumps({"done": round(min(1, max(0, (20 * np.log10(max(loud, 1e-5)) + 60) / 50)), 3)}), flush=True)
            loud = 0.0
        if n * FRAME > seconds * RATE:
            break


if __name__ == "__main__":
    level(sys.argv[1] if len(sys.argv) > 1 else "")
