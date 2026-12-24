"""Drive Softfall inside tests/desk.sh: open it, play speech at it, and read what it did and when."""

import json
import os
import shutil
import subprocess
import sys
import time
import wave
from pathlib import Path

from gi.repository import Gio, GLib

root = Path(__file__).resolve().parents[1]
cache = Path.home() / ".cache/softfall"
WAV, LOG = Path(os.environ["SOFTFALL_WAV"]), Path(os.environ["SOFTFALL_LOG"])
bus = Gio.bus_get_sync(Gio.BusType.SESSION)


def js(code):
    return bus.call_sync("org.gnome.Shell", "/org/gnome/Shell", "org.gnome.Shell", "Eval", GLib.Variant("(s)", (code,)), None, 0, 5000, None).unpack()


def softfall(code):
    return js("(() => { const f = Main.extensionManager.lookup('softfall@avifenesh').stateObj; return " + code + "; })()")


def shot(name):
    path = str(cache / f"{name}.png")
    bus.call_sync("org.gnome.Shell.Screenshot", "/org/gnome/Shell/Screenshot", "org.gnome.Shell.Screenshot", "Screenshot",
                  GLib.Variant("(bbs)", (False, False, path)), None, 0, 8000, None)


def events():
    return [json.loads(line) for line in LOG.read_text().splitlines()] if LOG.exists() else []


def wait(test, seconds, since=0.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for e in events():
            if e["at"] >= since and test(e):
                return e
        time.sleep(0.02)
    return None


def start(settle=0.6):
    LOG.unlink(missing_ok=True)
    WAV.unlink(missing_ok=True)
    for _ in range(300):
        if js("!!Main.extensionManager.lookup('softfall@avifenesh')?.stateObj")[1] == "true":
            break
        time.sleep(0.1)
    print("open", softfall("f.open()"))
    ok = wait(lambda e: e["t"] == "event" and e["event"]["t"] == "ready", 40)
    if not ok:
        print("NOT READY", events()[-5:])
        sys.exit(1)
    time.sleep(settle)


def say(name):
    """Play a sample. Returns when its audio begins and ends, on the same clock as the log."""
    src = cache / f"wav/{name}.wav"
    with wave.open(str(src)) as w:
        length = w.getnframes() / w.getframerate()
    tmp = WAV.with_suffix(".tmp")
    shutil.copy(src, tmp)
    began = time.monotonic()
    tmp.rename(WAV)
    return began, began + length


def app(*cmd):
    return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def show(since, zero):
    for e in events():
        if e["at"] >= since and not (e["t"] == "event" and e["event"]["t"] in ("user",)):
            print(f"  {e['at'] - zero:6.2f}", {k: v for k, v in e.items() if k != "at"})
