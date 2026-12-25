"""Real Chrome on real pages, by voice, filmed.   usage: ONLY="web-go web-form" tests/desk.sh /usr/bin/python3 tests/browser.py [FOLDER]"""

import functools
import http.server
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from drive import app, cache, events, softfall, js, root, start, wait
from film import Film

folder = Path(sys.argv[1] if len(sys.argv) > 1 else cache / "browser")


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


web = http.server.ThreadingHTTPServer(("127.0.0.1", 8765), functools.partial(Quiet, directory=str(root / "tests")))
threading.Thread(target=web.serve_forever, daemon=True).start()
# The profile is new and private: XDG_CONFIG_HOME points into the private desktop.
chrome = "google-chrome-stable --no-first-run --no-default-browser-check --password-store=basic --ozone-platform=wayland --window-size=1180,700 " + os.getenv("CHROME", "")
apps = Path(os.environ["XDG_DATA_HOME"]) / "applications"
apps.mkdir(exist_ok=True)
(apps / "google-chrome.desktop").write_text(f"[Desktop Entry]\nType=Application\nName=Google Chrome\nExec={chrome} %U\nMimeType=text/html;x-scheme-handler/http;x-scheme-handler/https;\n")
(Path(os.environ["XDG_CONFIG_HOME"]) / "mimeapps.list").write_text("[Default Applications]\nx-scheme-handler/http=google-chrome.desktop\nx-scheme-handler/https=google-chrome.desktop\n")
subprocess.run(["update-desktop-database", apps], check=False)
app(*chrome.split(), "about:blank")


def title():
    return js("global.display.focus_window?.get_title() ?? ''")[1].strip('"')


for _ in range(100):
    if "Chrome" in title():
        break
    time.sleep(0.1)
else:
    sys.exit("Chrome did not open")
js("Main.messageTray.getSources().forEach(s => s.destroy())")
TASKS = (
    ("web-go", "Go to wikipedia dot org.", r"^Wikipedia"),
    ("web-search", "Search for Alan Turing, open the article and scroll down.", r"^Alan Turing - "),
    ("web-link", "Scroll back to the top, and click on the link that says Bletchley Park.", r"^Bletchley Park - "),
    ("web-tab", "Open a new tab and go to python dot org.", r"^Welcome to Python"),
    ("web-form", "Go to localhost port 8765 slash form dot html, then write Dana as the name, put the meeting is on Friday in the message, and send it.", r"^Sent: Dana / [Tt]he meeting is on Friday"),
)
bad = 0
with Film(folder) as film:
    start(1.5)
    for y in (400, 500):  # the first move of a new device counts only sideways
        js(f"Main.extensionManager.lookup('softfall@avifenesh').stateObj._pointer.notify_absolute_motion(imports.gi.GLib.get_monotonic_time(), 700, {y})")
        time.sleep(0.3)
    for sample, words, want in [t for t in TASKS if t[0] in os.getenv("ONLY", t[0]).split()]:
        began, end = film.say(sample, words)
        time.sleep(max(0, end - time.monotonic()))
        limit = time.monotonic() + 40
        while time.monotonic() < limit and not re.search(want, title()):
            time.sleep(0.1)
        ok, took = bool(re.search(want, title())), time.monotonic() - end
        wait(lambda e, t=time.monotonic(): e["t"] == "idle" and e["at"] > t - 0.3, 15, end)
        first = next((e for e in events() if e["t"] == "start" and e["at"] > began), None)
        bad += not ok
        print("ok  " if ok else "FAIL", words, "|", title(), f"| first step {first['at'] - end:+.2f} s, done {took:.1f} s after the last word" if first else "| nothing done", flush=True)
        time.sleep(2)
    softfall("f.close()")
    time.sleep(0.6)
film.cut("browser.mp4")
sys.exit(bool(bad))
