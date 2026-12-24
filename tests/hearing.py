"""Whose voice, and is it meant for Softfall? Needs the samples from speech.sh."""

import os
import shutil
import subprocess
import sys
import time

from drive import bus, cache, softfall, root, say, start, wait
from gi.repository import GLib

sys.path.insert(0, str(root / "softfall"))
import settings

bad = []


def check(what, ok):
    print("ok  " if ok else "FAIL", what, flush=True)
    if not ok:
        bad.append(what)


def heard(sample):
    began, end = say(sample)
    wait(lambda e: e["t"] == "event" and e["event"]["t"] == "final", end - began + 6, began)
    time.sleep(1.2)
    did = lambda kind: wait(lambda e: e["t"] == kind, 0.05, began)
    return did("start"), did("ignored"), did("plan")


start(16)  # just opened, it listens to everything for a moment
did, ignored, plan = heard("chatter")
check("other talk is dropped before any planner", ignored and not did and not plan)
did, *_ = heard("scroll")
check("anybody may speak while it knows no voice", did)

file = settings.people / "Tester.npy"
voice = settings.Path.home() / ".local/share/softfall/voice/bin/python"
now = cache / "lesson-now.wav"
lesson = subprocess.Popen([voice, root / "softfall/people.py", settings.speaker, "", file], env={**os.environ, "SOFTFALL_WAV": str(now)}, stdout=subprocess.PIPE, text=True)
end = time.monotonic() + 45
while lesson.poll() is None and time.monotonic() < end:
    if not now.exists():
        shutil.copy(cache / "wav/lesson.wav", now)
    time.sleep(0.2)
lesson.kill()
now.unlink(missing_ok=True)
check("it learns a voice", lesson.wait() == 0 and file.exists())

did, ignored, _ = heard("stranger")
check("a stranger is ignored", ignored and not did)
did, *_ = heard("calc")
check("the person it knows is not", did)


def request(text):
    args = ("org.gnome.Shell", "/io/softfall/Desktop", "io.softfall.Desktop", "Request", GLib.Variant("(s)", (text,)))
    return bus.call_sync(*args, None, 0, 60000, None).unpack()[0]


got = request("scroll down")
check("other agents are refused by default", "off" in got)
settings.save("behavior.accept_requests", True)
time.sleep(1.5)
got = request("scroll down")
print("    ", got.replace("\n", " / "))
check("and answered once allowed", "Scrolling down" in got and "Finished" in got)
call = '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"softfall","arguments":{"request":"scroll up"}}}'
got = subprocess.run(["/usr/bin/python3", str(root / "softfall/mcp.py")], check=False, input=call, capture_output=True, text=True, timeout=30).stdout
check("through mcp.py too", "Scrolling up" in got)
settings.path.write_text("planner = 5\n")
check("a broken file is reported", wait(lambda e: e["t"] == "say" and "planner" in e["text"], 3, time.monotonic() - 0.2))
settings.path.unlink()
softfall("f.close()")
sys.exit(bool(bad))
