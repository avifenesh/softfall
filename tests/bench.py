"""Time from speech to action, for whichever planner the settings name.

usage: tests/desk.sh /usr/bin/python3 tests/bench.py NAME [RUNS]     needs SOFTFALL_WAV, SOFTFALL_LOG, SOFTFALL_SETTINGS
"""

import json
import os
import subprocess
import sys
import time
import wave

import numpy as np
from drive import cache, events, softfall, js, root, say, shot, start, wait

sys.path.insert(0, str(root / "softfall"))
from computer import Computer

name, runs = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 3
pad = cache / "pad.jsonl"
computer = Computer("computer-use-linux", "mcp", COMPUTER_USE_LINUX_INDICATOR="0")


def saved():
    lines = pad.read_text().splitlines()
    return json.loads(lines[-1])[1] if lines else ""


def scrolled():
    lines = pad.read_text().splitlines()
    return json.loads(lines[-1])[2] if lines else 0


def calculator():
    for w in computer.call("list_windows")["windows"]:
        if w.get("title") == "Calculator":
            tree = computer.call("get_app_state", window_id=w["window_id"], include_screenshot=False)["accessibility_tree"]
            return " ".join((n.get("text") or {}).get("content") or n.get("name") or "" for n in tree if n.get("role") in ("text box", "text", "label", "list item"))
    return None


FULL = ("apple", "long")  # the field already holds other words
only = os.getenv("ONLY", "").split()
TASKS = {
    # sample: (first action that counts, how to know it worked)
    "calc": (("open", "org.gnome.Calculator.desktop"), lambda: calculator() is not None),
    "scroll": (("scroll", "down"), lambda: scrolled() > base + 20),
    "save": (("type", "hello world"), lambda: saved().lower() == "saved hello world"),
    "sum": (("open", "org.gnome.Calculator.desktop"), lambda: "60" in (calculator() or "").split()),
    "apple": (("type", "apple"), lambda: saved().lower() == "saved apple" and clean("saved apple") and scrolled() > base + 300),
    "long": (("type", "banana"), lambda: saved().lower() == "saved banana" and clean("saved banana") and scrolled() > base + 300),
    "tour": (("open", "org.gnome.Calculator.desktop"), lambda: "60" in (calculator() or "").split()),
    "banana": (("type", "banana"), lambda: saved().lower() == "saved banana"),
}


def span(sample):
    """Where the voice itself starts and ends inside the file."""
    with wave.open(str(cache / f"wav/{sample}.wav")) as w:
        a = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(float)
        rate = w.getframerate()
    loud = np.flatnonzero(np.abs(a) > 0.03 * np.abs(a).max())
    return loud[0] / rate, loud[-1] / rate


def clean(want):
    """Nothing but the right words was ever saved."""
    return {json.loads(line)[1].lower() for line in pad.read_text().splitlines()} <= {"nothing saved yet", want}


def stage(full=False):
    subprocess.run(["pkill", "-x", "gnome-calculato"], check=False)
    subprocess.run(["pkill", "-f", "[p]ractice.py"], check=False)
    time.sleep(0.3)
    subprocess.Popen(["/usr/bin/python3", str(root / "tests/practice.py"), "--test", *["--full"] * full], stdout=pad.open("w"), stderr=subprocess.DEVNULL)
    for _ in range(80):
        if "Practice" in js("global.display.focus_window?.get_title() ?? ''")[1]:
            break
        time.sleep(0.05)
    time.sleep(1.2)


def cost(mine):
    """What the questions took. A new token counts 1, one kept by the server 0.1 and one it stores 1.25, as Anthropic counts them."""
    used = [e for e in mine if e["t"] == "used"]
    new, kept, stored = (sum(e.get(k, 0) for e in used) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    return {"new": new, "kept": kept, "stored": stored, "cost": round(new + 0.1 * kept + 1.25 * stored)}


rows = []
stage()
start(1.0)
for run in range(runs):
    for sample, (first, worked) in TASKS.items():
        if only and sample not in only:
            continue
        stage(sample in FULL)
        base = scrolled()
        a, b = span(sample)
        began, _ = say(sample)
        onset, end = began + a, began + b
        hit = lambda e: e["t"] == "start" and (e["kind"], str(e["what"]).lower()) == (first[0], first[1].lower())
        limit = 25 if sample not in ("calc", "scroll", "save") else 7
        got = wait(hit, limit, began)
        ok = False
        while time.monotonic() < began + limit and not (ok := bool(pad.exists() and worked())):
            time.sleep(0.1)
        finished = time.monotonic()
        time.sleep(0.8)
        mine = [e for e in events() if e["at"] >= began]
        starts = [e for e in mine if e["t"] == "start"]
        plan = next((e for e in mine if e["t"] == "plan"), None)
        after = next((e for e in starts if plan and e["at"] > plan["at"]), None)
        heard = [e["event"]["text"] for e in mine if e["t"] == "event" and e["event"]["t"] in ("final", "text")]
        row = {
            "sample": sample, "run": run, "ok": ok,
            "first": round(got["at"] - onset, 2) if got else None,
            "from_end": round(got["at"] - end, 2) if got else None,
            "whole": round(finished - onset, 2) if ok else None,
            "plan": round(after["at"] - plan["at"], 2) if after else None,
            "speech": round(end - onset, 2), "heard": heard, "did": [(e["kind"], e["what"]) for e in starts],
            "said": [e["text"] for e in mine if e["t"] == "say"], "load": os.getloadavg()[0],
            "asks": sum(e["t"] == "ask" for e in mine), "checks": sum(e["t"] == "decided" for e in mine), **cost(mine),
        }
        rows.append(row)
        print(json.dumps(row), flush=True)
        wait(lambda e: e["t"] == "idle", 3, finished)
shot("bench-" + name)
softfall("f.close()")
closed = wait(lambda e: e["t"] == "event" and e["event"]["t"] == "closed", 4)
(cache / f"bench-{name}.json").write_text(json.dumps(rows, indent=1))
for key in ("first", "from_end", "whole", "asks", "cost"):
    print(key, {s: round(sum(got) / len(got), 2) for s in TASKS if (got := [r[key] for r in rows if r["sample"] == s and r[key] is not None])})
