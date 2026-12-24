"""The installed Mac app doing real work on the real screen, by voice, filmed. Takes over the screen for about two minutes.

The browser is a second Chrome with an empty profile, so your own is not touched.
usage, on the Mac: ~/.local/share/softfall/voice/bin/python tests/mac_film.py [FOLDER] [SAMPLE ...]
"""

import functools
import http.server
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import wave
from pathlib import Path

root, cache = Path(__file__).resolve().parents[1], Path.home() / ".cache/softfall"
folder = Path(sys.argv[1] if len(sys.argv) > 1 else cache / "macfilm")
app = Path.home() / "Applications/Softfall.app"
X, Y, W, H = 1950, 0, 1220, 930  # what is filmed: the orb at the top center of a 5120 wide screen, and Chrome under it
shutil.rmtree(folder, ignore_errors=True)
folder.mkdir(parents=True)
WAV, LOG, RAW = folder / "next.wav", folder / "log.jsonl", folder / "raw.mp4"
profile = tempfile.mkdtemp(prefix="softfall-chrome-", dir=cache)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


web = http.server.ThreadingHTTPServer(("127.0.0.1", 8765), functools.partial(Quiet, directory=str(root / "tests")))
threading.Thread(target=web.serve_forever, daemon=True).start()


def sh(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, check=False).stdout.strip()


def events():
    return [json.loads(line) for line in LOG.read_text().splitlines()] if LOG.exists() else []


def wait(test, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if got := test():
            return got
        time.sleep(0.1)
    return None


def titles():
    try:
        with urllib.request.urlopen("http://127.0.0.1:9333/json", timeout=2) as r:
            return [t["title"] for t in json.load(r) if t["type"] == "page"]
    except OSError:
        return []


opener = folder / "open.sh"
opener.write_text(f"""#!/bin/sh
exec /usr/bin/open -na "Google Chrome" --args "--user-data-dir={profile}" --remote-debugging-port=9333 --no-first-run --no-default-browser-check \\
  --use-mock-keychain --window-position=1970,125 --window-size=1180,780 "$1"
""")
opener.chmod(0o700)


def chrome(address):
    sh(str(opener), address)


def did(since, kind, what=""):
    return any(e["t"] == "done" and e["at"] > since and e["kind"] == kind and what in str(e["what"]) for e in events())


TASKS = (
    ("web-search", "Search for Alan Turing, open the article and scroll down.", lambda t: any(x.startswith("Alan Turing - ") for x in titles()) and did(t, "scroll")),
    ("web-link", "Scroll back to the top, and click on the link that says Bletchley Park.", lambda t: any(x.startswith("Bletchley Park - ") for x in titles())),
    ("web-fill", "Write Dana as the name, put the meeting is on Friday in the message, and send it.", lambda t: any(re.match("Sent: Dana / [Tt]he meeting is on Friday", x) for x in titles())),
    ("chatter", "Yeah so I told him we would be there around six, and then we can get something to eat.", None),
    # Calculator remembers its last sum, so this one must not be on it already.
    ("tour", "I would like to see the calculator now, and once it is open please work out how much twelve times five is.", lambda t: did(t, "open", "alculator") and did(t, "key")),
)
had_calculator = bool(sh("pgrep", "-x", "Calculator"))
sh("osascript", "-e", 'display notification "Hands off for about two minutes, please." with title "Softfall is being filmed"')
time.sleep(4)
sh("pkill", "-x", "Softfall")
time.sleep(2)
marks, bad = [], 0
try:
    sh("open", "--env", f"SOFTFALL_BROWSER={opener}", "--env", f"SOFTFALL_WAV={WAV}", "--env", f"SOFTFALL_LOG={LOG}", "--env", f"SOFTFALL_FILM={RAW}", "--env", f"SOFTFALL_FILM_BOX={X},{Y},{W},{H}", str(app))
    if not wait(lambda: any(e["t"] == "event" and e["event"]["t"] == "ready" for e in events()), 40):
        sys.exit("the ears never opened")
    chrome("https://www.wikipedia.org")
    if not wait(lambda: "Wikipedia" in titles(), 20):
        sys.exit("Chrome did not open")
    time.sleep(2)
    for sample, words, good in [t for t in TASKS if len(sys.argv) < 3 or t[0] in sys.argv[2:]]:
        if sample == "web-fill":
            chrome("http://localhost:8765/form.html")
            wait(lambda: "Contact us" in titles(), 10)
            time.sleep(1.5)
        src = cache / f"wav/{sample}.wav"
        with wave.open(str(src)) as w:
            length = w.getnframes() / w.getframerate()
        shutil.copy(src, folder / "tmp")
        began = time.monotonic()
        (folder / "tmp").rename(WAV)
        marks.append({"at": began, "end": began + length, "words": words, "wav": str(src)})
        time.sleep(length)
        if good:
            ok = bool(wait(lambda g=good, b=began: g(b), 40))
        else:
            time.sleep(4)
            ok = not any(e["t"] == "start" and e["at"] > began for e in events())
        took = time.monotonic() - began - length
        since = time.monotonic()
        wait(lambda t=since: any(e["t"] == "idle" and e["at"] > t - 0.5 for e in events()), 8 if good else 0)
        first = next((e for e in events() if e["t"] == "start" and e["at"] > began), None)
        bad += not ok
        print("ok  " if ok else "FAIL", words, f"| first step {first['at'] - began - length:+.2f} s, done {took:.1f} s after the last word" if first else "| nothing done", flush=True)
        time.sleep(2)
finally:
    sh("open", str(app))  # opening it again closes the orb, which ends the film
    time.sleep(3)
    sh("pkill", "-x", "Softfall")
    sh("pkill", "-f", profile)
    if not had_calculator:
        sh("pkill", "-x", "Calculator")
    time.sleep(1)
    shutil.rmtree(profile, ignore_errors=True)
    sh("open", str(app))
start = folder / "raw.mp4.start"
(folder / "marks.json").write_text(json.dumps({"zero": float(start.read_text()) if start.exists() else None, "marks": marks}))
for e in events():
    if marks and e["at"] > marks[0]["at"] and e["t"] in ("start", "hold", "say", "ignored", "crash"):
        print(f"{e['at'] - marks[0]['at']:6.2f}", e["t"], e.get("kind", ""), str(e.get("what", e.get("text", e.get("error", ""))))[:300])
sys.exit(bool(bad))
