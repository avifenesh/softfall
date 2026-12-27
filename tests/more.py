"""Right and double clicks, dragging, switching windows, marks, watching, memory and mute, on a real desktop with a real planner.

usage: [SOFTFALL_TEST_PLANNER=codex] tests/desk.sh /usr/bin/python3 tests/more.py [NAME ...]     DESKTOP=X11 and Hyprland work too
"""

import json
import os
import subprocess
import sys
import threading
import time

from drive import LOG, WAV, cache, events, root, say, wait

sys.path.insert(0, str(root / "softfall"))
import settings
from computer import Computer, Refused
from mcp import ask

kind = os.environ["DESKTOP"]
computer = Computer(os.getenv("SOFTFALL_COMPUTER", "computer-use-linux"), "mcp", COMPUTER_USE_LINUX_INDICATOR="0")
bad = 0


def check(ok, what, more=""):
    global bad
    bad += not ok
    print("ok  " if ok else "FAIL", what, "" if ok else more, flush=True)


def titles():
    try:
        return " / ".join(w.get("title") or "" for w in computer.call("list_windows")["windows"])
    except (Refused, KeyError):
        return ""


def until(test, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if got := test():
            return got
        time.sleep(0.1)
    return None


def picture(name):
    path = cache / "pics" / f"more-{kind}-{name}.png"
    path.parent.mkdir(exist_ok=True)
    path.unlink(missing_ok=True)
    if kind == "GNOME":
        from drive import shot
        shot(f"pics/{path.stem}")
        return
    try:
        computer.call("screenshot", full_screen=True, screenshot_file_path=str(path))
    except Refused as err:
        print("     no picture:", err.why[:200])


def seen(what, since):
    return [e for e in events() if e["t"] == what and e["at"] > since]


LOG.unlink(missing_ok=True)
WAV.unlink(missing_ok=True)
settings.path.unlink(missing_ok=True)
settings.save("planner", os.getenv("SOFTFALL_TEST_PLANNER", "claude"))
settings.save("behavior.accept_requests", True)
chrome = ["google-chrome-stable", f"--user-data-dir={os.environ['XDG_CONFIG_HOME']}/more-chrome", "--no-first-run", "--no-default-browser-check", "--password-store=basic", "--force-renderer-accessibility", "--window-size=1000,760", f"--ozone-platform={'x11' if kind == 'X11' else 'wayland'}"]
subprocess.Popen([*chrome, f"file://{root}/tests/chat.html"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
check(until(lambda: "Chat 0" in titles()), "the first window is open")
subprocess.Popen([*chrome, "--new-window", f"file://{root}/tests/pad.html"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
check(until(lambda: "Pad" in titles()), "the second window is open", titles())
if kind == "GNOME":
    from drive import softfall
    softfall("f.open()")
else:
    orb = subprocess.Popen([root / "softfall/overlay.py"])
check(until(lambda: any(e["t"] == "event" and e["event"]["t"] == "ready" for e in events()), 40), "the orb listens")
time.sleep(1.5)
only = sys.argv[1:]
pointer = kind != "Hyprland"  # a private Hyprland has nothing that may move a pointer


def task(name, request, good, shown=None, seconds=8, aloud=False):
    if only and name not in only or not pointer and name in ("right", "double", "drag"):
        return
    at = time.monotonic()
    said = []
    if aloud:
        _, end = say(name)
        time.sleep(end - at + 1)
        if name == "remember":
            prompt = wait(lambda e: e["t"] == "hold" and e["what"].startswith("Remember") and "green tea" in e["what"].lower(), seconds, at)
            check(prompt and not settings.memories(), "memory waits for confirmation")
            if not prompt:
                return
            say("confirm-memory")
    else:
        def job():
            while "busy" in (answer := ask(request)) and time.monotonic() - at < 30:
                time.sleep(0.5)  # it still finishes the one before
            said.append(answer)

        asking = threading.Thread(target=job, daemon=True)
        asking.start()
        asking.join(70)
    ok = until(lambda: good(at), seconds)
    if shown:
        time.sleep(0.5)
        picture(shown)
    check(ok, f"{request}  ({time.monotonic() - at:.1f} s)", f"{titles()} | {said}")
    if not ok:
        for e in events():
            if e["at"] > at and e["t"] in ("answer", "start", "say", "mark", "hold", "crash", "watched", "happened"):
                print("    ", round(e["at"] - at, 2), e["t"], str(e.get("line") or e.get("what") or e.get("text") or e.get("item") or e.get("error"))[:300])
    wait(lambda e: e["t"] == "idle", 4, time.monotonic() - 1)
    time.sleep(0.6)


task("right", "Right-click the Apples card.", lambda _: "right=Apples" in titles())
task("double", "Double-click the Pears card.", lambda _: "double=Pears" in titles())
task("drag", "Drag the Plums card into the basket.", lambda _: "dropped=Plums" in titles())
task("where", "Show me where the preferences are.", lambda at: (seen("mark", at) or [e for e in seen("start", at) if e["kind"] == "point"]) and "prefs" not in titles(), "circle")
task("note", "Put a note on the screen that says the score is 2 to 1.", lambda at: any("2" in m["item"]["text"] for m in seen("mark", at)), "note")
task("clear", "Clear the drawings.", lambda at: any(e["t"] == "event" for e in events()), "cleared")
task("watch", "Click download report, and when the download is finished open the report.", lambda _: "opened=1" in titles(), "watched", seconds=45)
task("guide", "I want to do it myself. Show me how to download the report.", lambda at: seen("mark", at) and "download=busy" not in titles(), "guide", aloud=True)
task("stop", "stop", lambda at: True)
task("remember", "Remember that I drink green tea.", lambda _: any("tea" in x for x in settings.memories()), aloud=True)
task("recall", "Write my favourite drink into the message box of the chat window.", lambda _: "tea" in titles().split("Chat", 1)[-1].lower())
task("switch", "Go to the pad window.", lambda _: any(w.get("focused") and w["title"].startswith("Pad") for w in computer.call("list_windows")["windows"]))
ears = lambda: subprocess.run(["pgrep", "-f", "ears.py"], check=False, capture_output=True).returncode == 0
task("mute", "Mute yourself.", lambda _: not ears(), "muted")
task("unmute", "Unmute yourself.", lambda _: ears(), "unmuted")
if not only or "menu" in only:
    # The menu of the orb: right click, Mute, and the same again to listen.
    if kind == "GNOME":
        from drive import js
        softfall("f._openMenu()")
        time.sleep(0.6)
        picture("menu")
        entries = json.loads(json.loads(js("JSON.stringify(Main.extensionManager.lookup('softfall@avifenesh').stateObj._menu._getMenuItems().map(i => i.label?.text ?? ''))")[1]))
        check(entries[0] == "Mute" and "Settings" in entries and entries[-1] == "Close", "the menu opens", str(entries))
        softfall("f._menu.firstMenuItem.activate(null)")
        check(until(lambda: not ears(), 5), "Mute in the menu mutes")
    elif kind == "X11":
        middle = int(os.environ["SIZE"].split("x")[0]) // 2
        xdo = lambda *args: subprocess.run(["xdotool", *args], check=False)
        xdo("mousemove", str(middle), "300")  # the orb comes and rests beside the pointer
        time.sleep(1)
        xdo("mousemove_relative", "25", "27")
        time.sleep(0.5)
        xdo("click", "3")
        time.sleep(0.8)
        picture("menu")
        xdo("mousemove_relative", "50", "8", "click", "1")
        check(until(lambda: not ears(), 5), "Mute in the menu mutes")
check(not [e for e in events() if e["t"] == "crash"], "nothing crashed", str([e.get("error") for e in events() if e["t"] == "crash"])[:900])
settings.path.unlink(missing_ok=True)
sys.exit(bool(bad))
