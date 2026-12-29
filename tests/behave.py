"""What must hold every time: closing needs a yes, risky steps wait, Escape and your own hands win, a stop stops."""

import os
import subprocess
import sys
import time
from pathlib import Path

from drive import app, events, softfall, js, root, say, shot, start, wait

sys.path.insert(0, str(root / "softfall"))
import settings
from computer import Computer

if os.getenv("SOFTFALL_TEST") != "1" or settings.path.resolve() != Path(os.environ["DESK"]).resolve() / "config/softfall/settings.toml":
    raise RuntimeError("Run this test in tests/desk.sh with its private settings.")

computer, bad = Computer("computer-use-linux", "mcp", COMPUTER_USE_LINUX_INDICATOR="0"), []


def letter():
    for w in computer.call("list_windows")["windows"]:
        if w["title"] == "Letter":
            return computer.call("get_app_state", window_id=w["window_id"], include_screenshot=False)["accessibility_tree"]


def sent():
    return next(int(n["name"].split()[0]) for n in letter() if (n.get("name") or "").endswith(" sent"))


def tell(text):
    now = time.monotonic()
    softfall(f"f._send({{t: 'text', text: {text!r}}})")
    return now


def check(what, ok):
    print("ok  " if ok else "FAIL", what, flush=True)
    if not ok:
        bad.append(what)


SEAT = "const C = imports.gi.Clutter, t = imports.gi.GLib.get_monotonic_time(), S = C.get_default_backend().get_default_seat(); "


def tap(key):
    js("(() => { " + SEAT + "const k = globalThis.hand ??= S.create_virtual_device(C.InputDeviceType.KEYBOARD_DEVICE); "
       f"k.notify_keyval(t, C.KEY_{key}, 1); k.notify_keyval(t, C.KEY_{key}, 0); }})()")


def nudge():
    js("(() => { " + SEAT + "const k = globalThis.mouse ??= S.create_virtual_device(C.InputDeviceType.POINTER_DEVICE); k.notify_relative_motion(t, 9, 9); })()")


letter_app = app("/usr/bin/python3", str(root / "tests/letter.py"))
time.sleep(2)
start(1.6)

at = tell("click send")
check("sending is held", wait(lambda e: e["t"] == "hold", 3, at))
time.sleep(0.8)
shot("hold")
tap("Escape")
check("escape cancels", wait(lambda e: e["t"] == "stopped", 1, at))
time.sleep(3)
check("nothing was sent", sent() == 0)

at = tell("click send")
wait(lambda e: e["t"] == "hold", 3, at)
time.sleep(0.5)
nudge()
check("the mouse cancels", wait(lambda e: e["t"] == "say" and "Cancelled" in e["text"], 1, at))
time.sleep(3)
check("still nothing was sent", sent() == 0)

at = tell("click send")
began = wait(lambda e: e["t"] == "start", 6, at)
check("it is sent after the hold", began and began["at"] - at >= 3)
time.sleep(0.6)
check("once", sent() == 1)

def on_send():
    return any(n.get("name") == "Send" and "focused" in n.get("states", []) for n in letter())


for _ in range(10):
    if on_send():
        break
    at = tell("press tab")
    wait(lambda e, at=at: e["t"] == "done", 3, at)
    time.sleep(0.2)
at = tell("press enter")
check("Enter on the button is held like a click", on_send() and wait(lambda e: e["t"] == "hold", 3, at))
tap("Escape")
time.sleep(3.2)
check("and escape cancels it", sent() == 1)

at = tell("press escape")
check("an explicit Escape reaches the app", wait(lambda e: e["t"] == "done", 3, at)
      and any(n.get("name") == "Escape received" for n in letter())
      and not wait(lambda e: e["t"] in ("stop", "stopped"), 0.1, at))

at = tell("type hunter two")
refused = wait(lambda e: e["t"] == "say" and "passwords" in e["text"], 3, at)
time.sleep(0.4)
check("nothing is typed into a password field", refused and all((n.get("text") or {}).get("character_count") == 0 for n in letter() if n["role"] == "text box"))

at = tell("work out something long")
wait(lambda e: e["t"] == "plan", 3, at)
at = tell("stop")
check("stop is immediate", wait(lambda e: e["t"] == "stop", 1, at))

time.sleep(0.5)


def asked(sample="close"):
    began, _ = say(sample)
    got = wait(lambda e: e["t"] == "hold" and "? Say " in e["what"], 6, began)
    if got:
        print("    ", sample, "->", got["what"])
    return got


check("a bare close asks first", asked())
time.sleep(0.6)
shot("close")
began, end = say("chatter")
time.sleep(end - began + 1.5)
check("other talk is not a yes", letter_app.poll() is None and not wait(lambda e: e["t"] == "start", 0.1, began))
check("silence means no", wait(lambda e: e["t"] == "say" and "No answer" in e["text"], 10, began) and letter_app.poll() is None)
at = asked()["at"]
say("no")
check("no cancels the question", wait(lambda e: e["t"] == "stop", 3, at)
      and wait(lambda e: e["t"] == "event" and e["event"]["t"] == "final"
               and e["event"]["text"].lower().strip(" .!") == "no", 3, at)
      and not wait(lambda e: e["t"] in ("yes", "start"), 0.1, at) and letter_app.poll() is None)
at = asked()["at"]
tap("Escape")
check("escape cancels the question", wait(lambda e: e["t"] == "stop", 2, at))
time.sleep(1)
at = asked()["at"]
nudge()
check("so does the mouse", wait(lambda e: e["t"] == "say" and "Cancelled" in e["text"], 1, at))
time.sleep(1.5)
check("the window is still there", letter_app.poll() is None)
original = settings.load()["behavior"]["safe_word"]
settings.save("behavior.safe_word", "blue whale")
time.sleep(1.5)
at = asked("close-window")
check("it asks for the safe word without showing it", at["what"].endswith("Say your safe word"))
say("close-it")
time.sleep(2.5)
check("nothing else will do", letter_app.poll() is None and not wait(lambda e: e["t"] == "yes", 0.1, at["at"]))
say("safe")
time.sleep(3)
settings.save("behavior.safe_word", original)
check("the safe word closes it", letter_app.poll() is not None)

softfall("f._ask()")
time.sleep(0.4)
shot("ask")
tap("h")
tap("Escape")
time.sleep(0.4)
check("the text box closes with escape", softfall("!f._entry")[1] == "true")
softfall("f.close()")
time.sleep(1.8)
left = subprocess.run(["pgrep", "-fa", "brain.py|ears.py"], check=False, capture_output=True, text=True).stdout
check("nothing keeps listening", "ears.py" not in left and "brain.py" not in left)
if bad:
    for e in events():
        if e["t"] != "event" or e["event"]["t"] in ("user", "stop"):
            print("  ", e)
sys.exit(bool(bad))
