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


class Editor:
    """Expose the result of each input to the same readback path as a real editor."""

    def __init__(self):
        self.text = ""
        self.selected = self.saved = False
        self.revision = 0

    def call(self, name, args):
        if name == "list_windows":
            return {"windows": [WIN]}
        if name == "type_text" and args.get("text"):
            self.text = ("" if self.selected else self.text) + args["text"]
            self.selected = self.saved = False
        if name == "press_key" and args["key"] == "cmd+a":
            self.selected = True
        if ((name == "perform_action" and args.get("element_index") == 1 and args.get("action") == "press")
                or name == "press_key" and args["key"] == "cmd+s"):
            self.saved = True
        if name == "get_app_state" or args.get("include_tree"):
            self.revision += 1
            nodes = [dict(NODES[0], states=[*NODES[0]["states"], "focused"], text={"content": self.text}), *NODES[1:]]
            if self.saved:
                nodes.append({"index": 3, "role": "status", "name": "Saved", "states": ["showing"]})
            return {"ok": True, "window_id": WIN["window_id"], "snapshot_id": str(self.revision),
                    "accessibility_tree": nodes, "typing": {"target": 0, "focused": 0, "secret": False}}
        return {"ok": True}


def stand_in(log):
    editor = Editor()
    for line in sys.stdin:
        m = json.loads(line)
        if "id" not in m:
            continue
        result = {}
        if m["method"] == "tools/call":
            name, args = m["params"]["name"], m["params"]["arguments"]
            facts = editor.call(name, args)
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
       "SOFTFALL_APP": "/usr/bin/false", "SOFTFALL_BROWSER": "/usr/bin/false", "SOFTFALL_COMPUTER": str(folder / "computer")}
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


def events_since(since):
    for line in opened.read_text().splitlines(keepends=True):
        if not line.endswith("\n"):
            break
        event = json.loads(line)
        if event["at"] > since:
            yield event


def finished(since):
    # A refusal stops a pending action on a partial. An early action going idle does not end the turn.
    final = stopped = settled = False
    for event in events_since(since):
        kind = event.get("event", {}).get("t")
        if kind == "speech":
            final = stopped = settled = False
        elif kind == "final":
            final = True
        elif event["t"] == "stop":
            stopped = True
        elif final and event["t"] in ("idle", "ignored", "hold", "unclear"):
            settled = True
    return final and (stopped or settled)


bad = 0
for sample, want in (("scroll", ["scroll"]), ("chatter", []), ("save", ["type_text", "perform_action"]), ("close", []), ("close-it", ["press_key"]), ("close", []), ("no", []), ("banana", ["type_text", "perform_action"])):
    src = wavs / f"{sample}.wav"
    with wave.open(str(src)) as w:
        length = w.getnframes() / w.getframerate()
    (folder / "tmp").write_bytes(src.read_bytes())
    began = time.monotonic()
    (folder / "tmp").rename(folder / "next.wav")
    time.sleep(length + 2)
    deadline = began + length + 8
    while not finished(began) and time.monotonic() < deadline:
        time.sleep(0.05)
    if not finished(began):
        p.stdin.close()
        sys.exit(f"FAIL {sample}: no completed turn, stopping before the next recording")
    did = [(round(t - began - length, 2), name, what) for t, name, what in map(json.loads, acts.read_text().splitlines()) if t > began]
    ok = [d[1] for d in did if d[2] != "cmd+a"] == want  # some planners select what is there first
    if sample == "close":
        ok = ok and any(e["t"] == "hold" for e in events_since(began))
    if sample == "close-it":
        ok = ok and [v for _, _, v in did] == ["cmd+w"] and any(e["t"] == "yes" for e in events_since(began))
    if sample == "no":
        events = list(events_since(began))
        transcript = [e["event"]["text"] for e in events if e.get("event", {}).get("t") == "final"]
        ok = ok and bool(transcript) and transcript[-1].lower().strip(" .!?") in ("no", "nope", "nah")
        ok = ok and any(e["t"] == "stop" for e in events) and not any(e["t"] in ("yes", "unclear") for e in events)
    if sample in ("save", "banana"):
        expected = "hello world" if sample == "save" else "banana"
        ok = ok and [(n, v) for _, n, v in did if v != "cmd+a"] == [("type_text", expected), ("perform_action", 1)]
        observed = [(e["kind"], e["status"]) for e in events_since(began) if e["t"] == "observed"]
        ok = ok and observed == [("type", "ok"), ("click", "ok")]
    bad += not ok
    print("ok  " if ok else "FAIL", sample, did, [text for t, text in said if t > began], flush=True)
p.stdin.close()
status = p.wait(timeout=10)
sys.exit(bool(bad) or status)
