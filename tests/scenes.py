"""The recordings in the README: real requests on real windows, filmed on the private desktop.

usage: SIZE=1200x750 tests/desk.sh /usr/bin/python3 tests/scenes.py [NAME ...]     docs/NAME.webp follows
"""

import functools
import http.server
import re
import subprocess
import sys
import threading
import time

from drive import app, cache, js, root, shot, softfall, start, wait
from film import Film

SCENES = {
    "mail": ("http://127.0.0.1:8765/mail.html", [("mail", "Write to Dana that the meeting moved to Friday at ten, and ask if she can bring the plans. Then send it.", r"^Sent to Dana: .*Friday")]),
    "web": ("https://en.wikipedia.org/wiki/Main_Page", [("web-search", "Search for Alan Turing, open the article and scroll down.", r"^Alan Turing - "),
                                                        ("web-link", "Scroll back to the top, and click on the link that says Bletchley Park.", r"^Bletchley Park - ")]),
    "guide": ("http://127.0.0.1:8765/reports.html", [("guide", "I want to do it myself. Show me how to download the report.", None)]),
    "care": ("http://127.0.0.1:8765/mail.html", [("close-window", "Close the window.", None), ("close-it", "Close it.", r"^$")]),
}


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


def title():
    return js("global.display.focus_window?.get_title() ?? ''")[1].strip('"')


web = http.server.ThreadingHTTPServer(("127.0.0.1", 8765), functools.partial(Quiet, directory=str(root / "tests")))
threading.Thread(target=web.serve_forever, daemon=True).start()
bad = 0
for name in sys.argv[1:] or SCENES:
    url, steps = SCENES[name]
    home = cache / "scenes" / f"chrome-{name}" / "Default"
    home.mkdir(parents=True, exist_ok=True)
    (home / "Preferences").write_text('{"extensions": {"theme": {"system_theme": 0}}, "browser": {"theme": {"color_scheme": 1}}}')  # Chrome's own light frame
    chrome = app("google-chrome-stable", "--no-first-run", "--no-default-browser-check", "--password-store=basic", "--ozone-platform=wayland", "--force-renderer-accessibility",
                 f"--user-data-dir={home.parent}", "--window-size=1060,620", f"--app={url}")
    for _ in range(100):
        if title():
            break
        time.sleep(0.1)
    time.sleep(2)
    js("Main.messageTray.getSources().forEach(s => s.destroy())")
    with Film(cache / "scenes" / name) as film:
        start(1.5)
        for x, y in ((760, 470), (700, 500)):
            js(f"Main.extensionManager.lookup('softfall@avifenesh').stateObj._pointer.notify_absolute_motion(imports.gi.GLib.get_monotonic_time(), {x}, {y})")
            time.sleep(0.3)
        time.sleep(1.6)
        for sample, words, want in steps:
            _, end = film.say(sample, words)
            time.sleep(max(0, end - time.monotonic()))
            limit = time.monotonic() + (40 if want else 2.5)
            while time.monotonic() < limit and not (want and re.search(want, title())):
                time.sleep(0.1)
            ok = not want or bool(re.search(want, title()))
            if sample != "close-window":  # its question is answered next
                wait(lambda e, t=time.monotonic(): e["t"] == "idle" and e["at"] > t - 3, 12, end)
            bad += not ok
            print("ok  " if ok else "FAIL", name, words, "|", title(), f"| {time.monotonic() - end:.1f} s", flush=True)
            time.sleep(0.4 if sample == "close-window" else 2.2)
        shot(f"scene-{name}")
        softfall("f.close()")
        time.sleep(0.4)
    film.cut(f"{name}.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", film.folder / f"{name}.mp4", "-vf", "fps=16,scale=1000:-1:flags=lanczos", "-an", "-c:v", "libwebp_anim", "-quality", "62", "-compression_level", "5", "-loop", "0", film.folder / f"{name}.webp"], check=False)
    chrome.terminate()
    time.sleep(1)
sys.exit(bool(bad))
