"""The same orb on other desktops: it shows up, opens an app, types, reads the window and closes.

usage: DESKTOP=X11 tests/desk.sh /usr/bin/python3 tests/any.py     or KDE, Hyprland
"""

import os
import subprocess
import sys
import time

from drive import LOG, WAV, cache, events, root, say

sys.path.insert(0, str(root / "softfall"))
from computer import Computer, Refused

kind = os.environ["DESKTOP"]
computer = Computer(os.getenv("SOFTFALL_COMPUTER", "computer-use-linux"), "mcp", COMPUTER_USE_LINUX_INDICATOR="0")
bad = 0


def check(ok, what, more=""):
    global bad
    bad += not ok
    print("ok  " if ok else "FAIL", what, more, flush=True)
    return ok


def windows():
    try:
        return computer.call("list_windows")["windows"]
    except (Refused, KeyError):
        return []


def until(test, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if got := test():
            return got
        time.sleep(0.1)
    return None


def titles():
    return " / ".join(w.get("title") or "" for w in windows())


def picture(name):
    path = cache / "pics" / f"{kind}-{name}.png"
    path.parent.mkdir(exist_ok=True)
    path.unlink(missing_ok=True)
    try:
        computer.call("screenshot", full_screen=True, screenshot_file_path=str(path))
    except Refused as err:
        print("     no picture:", err.why[:200])


LOG.unlink(missing_ok=True)
WAV.unlink(missing_ok=True)
chrome = ["google-chrome-stable", "--no-first-run", "--no-default-browser-check", "--password-store=basic", "--force-renderer-accessibility", "--window-size=1100,700"]
chrome += [f"--ozone-platform={'x11' if kind == 'X11' else 'wayland'}", f"file://{root}/tests/chat.html"]
subprocess.Popen(chrome, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
check(until(lambda: "Chat 0 sent -" in titles()), "a page is open", titles())
orb = subprocess.Popen([root / "softfall/overlay.py"])
check(until(lambda: any(e["t"] == "event" and e["event"]["t"] == "ready" for e in events()), 30), "the orb listens")
time.sleep(2)
picture("orb")
if kind == "X11":
    # Click the orb and type into it. The page gets its keyboard back, and your own mouse is noticed.
    size = [int(v) for v in os.environ["SIZE"].split("x")]
    xdo = lambda *args: subprocess.run(["xdotool", *map(str, args)], check=False)
    xdo("mousemove", size[0] // 2, 300)  # the orb comes and rests beside the pointer
    time.sleep(1)
    xdo("mousemove_relative", 25, 27)
    time.sleep(0.5)
    xdo("click", 1)
    time.sleep(0.6)
    xdo("type", "--delay", "20", "type hello there")
    picture("entry")
    xdo("key", "Return")
    check(until(lambda: "hello there" in titles(), 12), "words typed into the orb are done in the page", titles())
    check([e for e in events() if e["t"] == "event" and e["event"]["t"] == "user"], "the user's own hands are noticed")
_, end = say("long-pause")
time.sleep(max(0, end - time.monotonic()) - 1.5 if end - time.monotonic() > 1.5 else 0)
picture("typing")
check(until(lambda: "1 lines" in titles() and "notebook" in titles(), 25), "dictation lands in the page", titles())
_, end = say("calc")
check(until(lambda: "alculat" in titles(), 20), "an app opens", titles())
time.sleep(3)
picture("app")
check(not [e for e in events() if e["t"] == "crash"], "nothing crashed", str([e.get("error") for e in events() if e["t"] == "crash"])[:600])
subprocess.run([root / "softfall/overlay.py"], timeout=10, check=False)
check(until(lambda: orb.poll() is not None, 6), "starting it again closes it")
if bad:
    for e in events():
        if e["t"] in ("answer", "start", "say", "plan", "stop", "ignored", "stopped") or e["t"] == "event" and e["event"]["t"] in ("user", "error"):
            print("    ", round(e["at"] - end, 2), e["t"], str(e.get("line") or e.get("what") or e.get("text") or e.get("event"))[:200])
sys.exit(bool(bad))
