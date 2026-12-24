"""The orb draws little at rest, its captions stay without animations, and it survives a change of screens.

usage: tests/desk.sh /usr/bin/python3 tests/orb.py
"""

import subprocess
import sys
import time

from drive import softfall, js, shot, start

bad = 0


def check(ok, what, more=""):
    global bad
    bad += not ok
    print("ok  " if ok else "FAIL", what, "" if ok else more, flush=True)


def playing():
    return softfall("f._frames.is_playing()")[1] == "true"


start(3)
check(not playing(), "at rest the frame clock stands still")
check(softfall("!!f._breathing")[1] == "true", "it still breathes")
softfall("f._handle({t: 'state', state: 'thinking'})")
time.sleep(0.3)
check(playing(), "it runs while it thinks")
softfall("f._handle({t: 'state', state: 'listening'})")
time.sleep(1.5)
check(not playing(), "and stops after that")
softfall("f._handle({t: 'marks', items: [{shape: 'note', text: 'Hello', x: 200, y: 200}]})")
time.sleep(1)
js("Main.layoutManager.emit('monitors-changed')")
time.sleep(0.5)
check(softfall("f._sheets.length")[1] != "0", "the drawings are still there when the screens change")
shot("orb-screens")
subprocess.run(["gsettings", "set", "org.gnome.desktop.interface", "enable-animations", "false"], check=True)
time.sleep(0.5)
softfall("f._handle({t: 'say', text: 'Without animations', ms: 1500})")
time.sleep(0.8)
check(softfall("f._caption.visible && f._caption.opacity > 200")[1] == "true", "a caption stays without animations")
time.sleep(1.6)
check(softfall("f._caption.visible")[1] == "false", "and then goes")
time.sleep(1)
check(softfall("!!f._breathing")[1] == "false", "nothing moves without animations")
sys.exit(bool(bad))
