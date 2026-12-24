"""The first minute of somebody new: one hint to say, a longer one, and then it is done.

usage: WELCOME=0 tests/desk.sh /usr/bin/python3 tests/welcome.py
"""

import os
import sys
import time
from pathlib import Path

from drive import events, say, shot, softfall, start, wait

bad = 0


def check(ok, what, more=""):
    global bad
    bad += not ok
    print("ok  " if ok else "FAIL", what, more, flush=True)


def hint(n, seconds=20):
    got = wait(lambda e: e["t"] == "hint" and e["tour"] == n, seconds)
    time.sleep(0.8)
    shot(f"welcome-{n}")
    return got


start(0)
check(hint(1), "it says hello")
say("calc")
check(wait(lambda e: e["t"] == "done" and e["kind"] == "open", 10), "the calculator opens")
check(hint(2), "then a longer one")
say("sum")
check(hint(3, 30), "and that was it")
done = Path(os.environ["XDG_DATA_HOME"]) / "softfall/welcome"
check(done.read_text() == "done", "it will not say so again")
check(len([e for e in events() if e["t"] == "hint"]) == 3, "three hints in all")
softfall("f.close()")
sys.exit(bad > 0)
