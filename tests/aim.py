"""With the caret in Chrome's address bar, dictated words must land in the page. Then "the same" must mean the last step.

usage: tests/desk.sh /usr/bin/python3 tests/aim.py
"""

import re
import sys
import time

from drive import app, events, js, root, say, shot, start


def title():
    return js("global.display.focus_window?.get_title() ?? ''")[1].strip('"')


def until(want, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not re.search(want, title()):
        time.sleep(0.1)
    return bool(re.search(want, title()))


chrome = ("google-chrome-stable", "--no-first-run", "--no-default-browser-check", "--password-store=basic", "--ozone-platform=wayland", "--force-renderer-accessibility", "--window-size=1100,700")
bad = 0
for i, (page, samples) in enumerate((("#one", (("aim-type", r"^Got: hello there \| "),)), ("", (("aim-type", r"^Got: (?:hello there \|| \| hello there)"), ("aim-same", r"^Got: hello there \| hello there"))))):
    app(*chrome, f"file://{root}/tests/aim.html{page}")
    until("^Aim", 15)
    if not i:
        start(1.5)
    time.sleep(1.5)
    js("(() => { const C = imports.gi.Clutter, d = C.get_default_backend().get_default_seat().create_virtual_device(C.InputDeviceType.KEYBOARD_DEVICE); for (const [k, s] of [[C.KEY_Control_L, 1], [C.KEY_l, 1], [C.KEY_l, 0], [C.KEY_Control_L, 0]]) d.notify_keyval(0, k, s); })()")
    time.sleep(1.5)  # the caret is in the address bar now
    for sample, want in samples:
        began, end = say(sample)
        time.sleep(max(0, end - time.monotonic()))
        ok = until(want, 25)
        bad += not ok
        print("ok  " if ok else "FAIL", sample, page or "two fields", "|", title(), f"| {time.monotonic() - end:.1f} s after the last word", flush=True)
        if not ok:
            shot(f"aim-{sample}")
            print([(e["t"], e.get("line") or e.get("what") or e.get("text")) for e in events() if e["at"] > began and e["t"] in ("answer", "start", "say", "crash", "ignored")])
        time.sleep(2)
sys.exit(bool(bad))
