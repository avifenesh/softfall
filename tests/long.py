"""Long texts stay whole: line breaks do not send a chat message, and a pause in dictation does not cut it in two.

usage: tests/desk.sh /usr/bin/python3 tests/long.py
"""

import re
import sys
import time

from drive import app, events, js, root, say, start


def title():
    return js("global.display.focus_window?.get_title() ?? ''")[1].strip('"')


chrome = ("google-chrome-stable", "--no-first-run", "--no-default-browser-check", "--password-store=basic", "--ozone-platform=wayland", "--force-renderer-accessibility", "--window-size=1100,700")
bad = 0
for i, (sample, want) in enumerate((("long-poem", r"^Chat 0 sent, [4-9] lines"), ("long-pause", r"^Chat 0 sent, 1 lines: .*upstairs.*notebook"), ("long-think", r"^Chat 0 sent, 1 lines: .*machine.*clean way.*copy everything"), ("long-message", r"^Chat 0 sent, \d lines: (?!.*\b(?:uh|that,|write)\b)(?!to Dana).*new machine.*clean way"), ("long-send", r"^Chat 1 sent, 0 lines: (?!.*\bsend\b).*train.*keys"), ("long-about", r"^Chat 0 sent - "), ("long-place", r"^Chat 0 sent - "), ("pause-b", r"^Chat 0 sent, 1 lines: So please.*notebook"))):
    app(*chrome, f"file://{root}/tests/chat.html")
    end = time.monotonic() + 15
    while time.monotonic() < end and not title().startswith("Chat 0 sent -"):
        time.sleep(0.1)
    if not i:
        start(1.5)
    time.sleep(2)
    began, end = say(sample)
    time.sleep(max(0, end - time.monotonic()))
    # Wait until it is idle again, then read what is there.
    while time.monotonic() < end + (9 if "0 sent -" in want else 40) and not (re.search(want, title()) and time.monotonic() > end + 6):
        time.sleep(0.2)
    ok = bool(re.search(want, title()))
    first = next((round(e["at"] - end, 1) for e in events() if e["at"] > began and e["t"] == "start" and e["kind"] == "type"), None)
    bad += not ok
    print("ok  " if ok else "FAIL", sample, "|", title(), "| first words", first, "s after the last spoken one", flush=True)
    if not ok or "-v" in sys.argv:
        for e in events():
            if e["at"] > began and e["t"] in ("answer", "start", "say", "crash", "ignored", "plan", "stop", "pause"):
                print("    ", round(e["at"] - end, 2), e["t"], e.get("line") or e.get("what") or e.get("text"))
sys.exit(bool(bad))
