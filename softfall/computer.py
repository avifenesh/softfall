"""Softfall's side of Computer Use. The servers know the desktop, Softfall only decides what to do on it."""

import contextlib
import json
import math
import os
import queue
import re
import subprocess
import threading
import time

import settings
from models import Trouble


class Refused(Trouble):
    def __init__(self, why):
        super().__init__("That didn’t work.")
        self.why = why


def pieces(text):
    """A long text in parts, so that a stop comes through in the middle of it."""
    return re.findall(r".{1,80}(?:\s|$)|.{1,80}", text, re.DOTALL) or [text]


class Computer:
    """One long-lived server: computer-use-linux or computer-use-mac. Both use the same tool names and results.

    One that stopped or hangs is replaced on the next call.
    """

    LONGEST = 60  # seconds for one call
    ACTS = ("type_text", "press_key", "click", "drag", "scroll")

    def __init__(self, *command, **env):
        self.command, self.env = command, {**os.environ, **env}
        self.lock = threading.Lock()
        self.alive = lambda: None  # raises once nobody waits for the answer any more
        self.seq = 0
        self.start()

    def start(self):
        try:
            self.proc = subprocess.Popen(self.command, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        except OSError:
            raise Trouble(f"{os.path.basename(self.command[0])} is missing. Softfall needs it to see and use the desktop.") from None
        self.said = queue.Queue()
        threading.Thread(target=self.listen, args=(self.proc, self.said), daemon=True).start()
        info = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "Softfall", "version": settings.VERSION}}
        self.talk("initialize", info)
        self.talk("notifications/initialized", {}, reply=False)

    @staticmethod
    def listen(proc, said):
        for line in proc.stdout:
            with contextlib.suppress(ValueError):
                said.put(json.loads(line))
        said.put(None)

    def rpc(self, method, params):
        with self.lock:
            if self.proc.poll() is not None:
                self.start()
            return self.talk(method, params)

    def talk(self, method, params, reply=True):
        self.seq += 1
        msg = {"jsonrpc": "2.0", "method": method, "params": params, **({"id": self.seq} if reply else {})}
        try:
            print(json.dumps(msg), file=self.proc.stdin, flush=True)
        except OSError:
            raise Trouble("The desktop helper stopped.") from None
        end, late = time.monotonic() + self.LONGEST, math.inf
        acts = method == "tools/call" and params["name"] in self.ACTS
        while reply:
            try:
                self.alive()
            except Exception:
                # The helper goes on by itself. What it does now ends first, or it would still type after a stop.
                late = min(late, time.monotonic() + 3)
                if not acts:
                    raise
                if time.monotonic() >= late:
                    self.proc.kill()
                    raise
            try:
                got = self.said.get(timeout=0.05)
            except queue.Empty:
                if time.monotonic() > end:
                    self.proc.kill()
                    self.proc.wait()
                    raise Trouble("The desktop helper does not answer.") from None
                continue
            if got is None:
                self.proc.wait()
                raise Trouble("The desktop helper stopped.")
            if got.get("id") == self.seq:
                if "error" in got or got["result"].get("isError"):
                    raise Refused(next((c["text"] for c in got.get("result", {}).get("content", []) if c.get("text")), ""))
                return got["result"]

    def call(self, name, **args):
        res = self.rpc("tools/call", {"name": name, "arguments": args})
        return res.get("structuredContent", res)
