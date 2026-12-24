"""The whole brain on a Mac without the app: a stand-in computer-use-mac answers, speech comes from files. Shows nothing and touches nothing.

usage: ~/.local/share/softfall/voice/bin/python tests/mac_brain.py FOLDER_WITH_WAVS [PLANNER]
"""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

root, me = Path(__file__).resolve().parents[1], Path(__file__).resolve()
WIN = {"window_id": 7, "title": "Practice", "app": "TextEdit", "app_id": "x", "pid": 1, "focused": True, "bounds": {"x": 100, "y": 100, "width": 800, "height": 600}}
NODES = [{"index": i, "role": r, "name": n, "states": ["showing", "sensitive", *more], "bounds": {"x": 120, "y": 120 + 40 * i, "width": 200, "height": 30}}
         for i, (r, n, *more) in enumerate((("text box", "Note", "editable"), ("button", "Save"), ("button", "Send")))]


def stand_in(log):
    for line in sys.stdin:
        m = json.loads(line)
        if "id" not in m:
            continue
        result = {}
        if m["method"] == "tools/call":
            name, args = m["params"]["name"], m["params"]["arguments"]
            facts = {"list_windows": {"windows": [WIN]}, "get_app_state": {"snapshot_id": "1", "accessibility_tree": NODES, "typing": {"target": 0}}}.get(name, {"ok": True})
            result = {"content": [], "isError": True} if name == "screenshot" else {"content": [], "structuredContent": facts}
            if name not in ("list_windows", "get_app_state", "screenshot") and args.get("text") != "" and args.get("action") != "focus":
                with open(log, "a") as f:
                    f.write(json.dumps([time.monotonic(), name, args.get("text") or args.get("key") or args.get("element_index") or ""]) + "\n")
        print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": result}), flush=True)


if os.getenv("STAND_IN"):
    stand_in(os.environ["STAND_IN"])
    sys.exit()

wavs, folder = Path(sys.argv[1]), Path(tempfile.mkdtemp())
planner, acts, opened = sys.argv[2] if len(sys.argv) > 2 else "claude", folder / "acts", folder / "log.jsonl"
(folder / "s.toml").write_text(f'planner = "{planner}"\n')
(folder / "computer").write_text(f'#!/bin/sh\nSTAND_IN={acts} exec "{sys.executable}" "{me}"\n')
(folder / "computer").chmod(0o700)
acts.touch()
env = {**os.environ, "SOFTFALL_WAV": str(folder / "next.wav"), "SOFTFALL_SETTINGS": str(folder / "s.toml"), "SOFTFALL_LOG": str(opened), "SOFTFALL_RUN": str(folder),
       "SOFTFALL_APP": "/usr/bin/false", "SOFTFALL_COMPUTER": str(folder / "computer")}
p = subprocess.Popen([sys.executable, str(root / "softfall/brain.py")], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
said, ready = [], threading.Event()


def read():
    for line in p.stdout:
        m = json.loads(line)
        if m["t"] == "level":
            ready.set()
        if m["t"] == "say" and m["text"]:
            said.append((time.monotonic(), m["text"]))


threading.Thread(target=read, daemon=True).start()
if not ready.wait(60):
    sys.exit("the ears never opened")
bad = 0
for sample, want in (("scroll", ["scroll"]), ("chatter", []), ("save", ["type_text", "perform_action"]), ("close", []), ("close-it", ["press_key"]), ("close", []), ("no", []), ("banana", ["type_text", "perform_action"])):
    src = wavs / f"{sample}.wav"
    with wave.open(str(src)) as w:
        length = w.getnframes() / w.getframerate()
    (folder / "tmp").write_bytes(src.read_bytes())
    began = time.monotonic()
    (folder / "tmp").rename(folder / "next.wav")
    time.sleep(length + (8 if sample == "banana" else 2))
    did = [(round(t - began - length, 2), name, what) for t, name, what in map(json.loads, acts.read_text().splitlines()) if t > began]
    ok = [d[1] for d in did if d[2] != "cmd+a"] == want  # some planners select what is there first
    bad += not ok
    print("ok  " if ok else "FAIL", sample, did, [text for t, text in said if t > began], flush=True)
p.stdin.close()
sys.exit(bool(bad))
