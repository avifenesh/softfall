"""Pictures of every settings page, dark and light, plus the orb."""

import os
import subprocess
import sys
import time

from drive import js, root, shot

sys.path.insert(0, str(root / "softfall"))
from computer import Computer

computer = Computer("computer-use-linux", "mcp", COMPUTER_USE_LINUX_INDICATOR="0")
for scheme in ("prefer-dark", "prefer-light"):
    # The private desktop has no settings portal, so the theme is told directly.
    win = subprocess.Popen(["/usr/bin/python3", str(root / "softfall/window.py")], env={**os.environ, "ADW_DEBUG_COLOR_SCHEME": scheme})
    time.sleep(3)
    js("Main.messageTray.getSources().forEach(s => s.destroy())")
    for page in ("Model", "Listening", "Acting", "You", "Orb", "Checkup"):
        w = next(w for w in computer.call("list_windows")["windows"] if w["title"] == "Softfall Settings")
        tree = computer.call("get_app_state", window_id=w["window_id"], include_screenshot=False)
        found = [n for n in tree["accessibility_tree"] if n.get("name") == page and "button" in n["role"]]
        if not found:
            sys.exit(str([(n["role"], n.get("name")) for n in tree["accessibility_tree"]][:60]))
        tab = found[0]
        computer.call("click", element_index=tab["index"], window_id=w["window_id"], snapshot_id=tree["snapshot_id"])
        time.sleep(4 if page == "Checkup" else 0.6)
        shot(f"look-{scheme.split('-')[-1]}-{page.lower()}")
    win.terminate()
    win.wait()
