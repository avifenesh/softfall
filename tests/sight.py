"""Can it work in a window that only a picture can describe?   env: SOFTFALL_SETTINGS picks the planner"""

import subprocess
import sys
import time

from drive import cache, events, softfall, root, shot, start, wait

out = cache / "blind.txt"
subprocess.Popen(["/usr/bin/python3", str(root / "tests/blind.py")], stdout=out.open("w"), stderr=subprocess.DEVNULL)
time.sleep(2)
start(1.6)
bad = False
for text, want, held in (("Click the green circle", "green circle", False), ("Now the circle on the far right", "blue circle", False), ("Press the black button at the bottom", "send", True)):
    before, at = len(out.read_text().splitlines()), time.monotonic()
    softfall(f"f._send({{t: 'text', text: {text!r}}})")
    began = wait(lambda e: e["t"] == "start", 25, at)
    time.sleep(0.12)
    shot("sight")
    wait(lambda e: e["t"] == "idle", 25, began["at"] if began else at)
    time.sleep(0.3)
    got = out.read_text().splitlines()[before:]
    hold = any(e["t"] == "hold" and e["at"] >= at for e in events())
    ok = got == [want] and hold == held
    bad |= not ok
    print("ok  " if ok else "FAIL", text, got, "held" if hold else "", f"{began['at'] - at:.2f} s" if began else "")
    if not ok:
        for e in events():
            if e["at"] >= at and e["t"] != "event":
                print("   ", round(e["at"] - at, 2), e)
sys.exit(bad)
