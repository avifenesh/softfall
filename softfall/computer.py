"""Softfall's side of Computer Use. The servers know the desktop, Softfall only decides what to do on it."""

import contextlib
import json
import math
import os
import queue
import re
import subprocess
import sys
import threading
import time

import settings
from models import Trouble


class Refused(Trouble):
    def __init__(self, why, stderr=""):
        super().__init__("That didn’t work.")
        self.why = why
        self.stderr = stderr


def pieces(text):
    """A long text in parts, so that a stop comes through in the middle of it."""
    return re.findall(r".{1,80}(?:\s|$)|.{1,80}", text, re.DOTALL) or [text]


class Computer:
    """One long-lived server: computer-use-linux or computer-use-mac. Both use the same tool names and results.

    One that stopped or hangs is replaced on the next call.
    """

    LONGEST = 60  # seconds for one call
    STDERR_MAX = 4096  # bounded 4 KB ring buffer for helper diagnostics
    ACTS = ("type_text", "press_key", "click", "drag", "scroll", "set_value", "perform_action")

    def __init__(self, *command, **env):
        self.command, self.env = command, {**os.environ, **env}
        self.lock = threading.Lock()
        self._proc_lock = threading.Lock()
        self._gen = 0
        self.alive = lambda: None  # raises once nobody waits for the answer any more
        self.seq = 0
        self.proc = None
        self.ready = False
        self._listener = None
        self._stderr_thread = None
        self._stderr_lock = threading.Lock()
        self._stderr = bytearray()
        self.capabilities = {}
        self.tools = {}
        self.start()

    def stderr_tail(self):
        """Return the last 4 KB of helper stderr text."""
        with self._stderr_lock:
            return bytes(self._stderr).decode("utf-8", errors="replace").strip()

    def _log_stderr(self, why):
        tail = self.stderr_tail()
        if tail:
            print(f"Softfall: {os.path.basename(self.command[0])} ({why}): {tail}", file=sys.stderr)

    def has_tool(self, name):
        return name in self.tools

    def tool_props(self, name):
        tool = self.tools.get(name) or {}
        schema = tool.get("inputSchema") or tool.get("input_schema") or {}
        props = schema.get("properties")
        return props if isinstance(props, dict) else {}

    def has_param(self, tool_name, param_name):
        return param_name in self.tool_props(tool_name)

    def output_props(self, name):
        tool = self.tools.get(name) or {}
        schema = tool.get("outputSchema") or tool.get("output_schema") or {}
        props = schema.get("properties")
        return props if isinstance(props, dict) else {}

    def has_output_path(self, tool_name, *path):
        tool = self.tools.get(tool_name)
        if not isinstance(tool, dict):
            return False
        schema = tool.get("outputSchema") or tool.get("output_schema")
        for key in path:
            if not isinstance(schema, dict):
                return False
            props = schema.get("properties")
            if not isinstance(props, dict) or key not in props:
                return False
            schema = props[key]
        return True

    def close(self):
        proc_lock = getattr(self, "_proc_lock", None)
        if proc_lock is None:
            proc_lock = self._proc_lock = threading.Lock()
        with proc_lock:
            self._gen = getattr(self, "_gen", 0) + 1
            self.ready = False
            proc, self.proc = self.proc, None
            listener, self._listener = self._listener, None
            stderr_thread, self._stderr_thread = self._stderr_thread, None
        if not proc:
            return
        if proc.stdin:
            with contextlib.suppress(OSError, ValueError, RuntimeError):
                proc.stdin.close()
        if proc.poll() is None:
            with contextlib.suppress(OSError):
                proc.kill()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(OSError):
                proc.kill()
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                proc.wait(timeout=1)
        if listener and listener is not threading.current_thread():
            listener.join(timeout=1)
        if stderr_thread and stderr_thread is not threading.current_thread():
            stderr_thread.join(timeout=1)
        if proc.stdout:
            with contextlib.suppress(OSError, ValueError, RuntimeError):
                proc.stdout.close()
        if proc.stderr:
            with contextlib.suppress(OSError, ValueError, RuntimeError):
                proc.stderr.close()

    def start(self):
        self.close()
        with self._stderr_lock:
            self._stderr.clear()
        self.capabilities = {}
        self.tools = {}
        try:
            proc = subprocess.Popen(
                self.command,
                env=self.env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        except OSError:
            raise Trouble(f"{os.path.basename(self.command[0])} is missing. Softfall needs it to see and use the desktop.") from None
        said = queue.Queue()
        listener = threading.Thread(target=self.listen, args=(proc, said), daemon=True)
        stderr_thread = threading.Thread(
            target=self.listen_stderr,
            args=(proc, self._stderr, self._stderr_lock, self.STDERR_MAX),
            daemon=True,
        )
        with self._proc_lock:
            gen = self._gen
            self.proc = proc
            self.said = said
            self._listener = listener
            self._stderr_thread = stderr_thread
        listener.start()
        stderr_thread.start()
        try:
            info = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "Softfall", "version": settings.VERSION}}
            init = self.talk("initialize", info) or {}
            self.capabilities = init.get("capabilities") or {} if isinstance(init, dict) else {}
            self.talk("notifications/initialized", {}, reply=False)
            if isinstance(self.capabilities, dict) and self.capabilities.get("tools") not in (None, False):
                with contextlib.suppress(Refused, Trouble):
                    listed = self.talk("tools/list", {})
                    for tool in (listed or {}).get("tools") or []:
                        if isinstance(tool, dict) and tool.get("name"):
                            self.tools[tool["name"]] = tool
            with self._proc_lock:
                if self._gen == gen and self.proc is proc:
                    self.ready = True
        except BaseException:
            self.close()
            raise

    @staticmethod
    def listen(proc, said):
        try:
            for line in proc.stdout:
                with contextlib.suppress(ValueError):
                    said.put(json.loads(line))
        except (OSError, ValueError, RuntimeError):
            pass
        finally:
            if proc.stdout:
                with contextlib.suppress(OSError, ValueError, RuntimeError):
                    proc.stdout.close()
        said.put(None)

    @staticmethod
    def listen_stderr(proc, buf, lock, limit):
        try:
            raw_stream = getattr(proc.stderr, "buffer", proc.stderr)
            read_chunk = getattr(raw_stream, "read1", raw_stream.read)
            while chunk := read_chunk(4096):
                raw = chunk if isinstance(chunk, (bytes, bytearray)) else chunk.encode("utf-8", errors="replace")
                with lock:
                    if len(raw) >= limit:
                        buf[:] = raw[-limit:]
                    else:
                        buf.extend(raw)
                        if len(buf) > limit:
                            del buf[:-limit]
        except (OSError, ValueError, RuntimeError):
            pass
        finally:
            if proc.stderr:
                with contextlib.suppress(OSError, ValueError, RuntimeError):
                    proc.stderr.close()

    def rpc(self, method, params):
        with self.lock:
            if not self.ready or self.proc is None or self.proc.poll() is not None:
                self.start()
            return self.talk(method, params)

    def talk(self, method, params, reply=True):
        self.seq += 1
        msg = {"jsonrpc": "2.0", "method": method, "params": params, **({"id": self.seq} if reply else {})}
        proc, said = self.proc, self.said
        if proc is None or proc.stdin is None:
            raise Trouble("The desktop helper stopped.")
        try:
            print(json.dumps(msg), file=proc.stdin, flush=True)
        except (OSError, ValueError):
            self.close()
            self._log_stderr("stopped")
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
                    self.close()
                    raise
            try:
                got = said.get(timeout=0.05)
            except queue.Empty:
                if time.monotonic() > end:
                    self.close()
                    self._log_stderr("timeout")
                    raise Trouble("The desktop helper does not answer.") from None
                continue
            if got is None:
                self.close()
                self._log_stderr("stopped")
                raise Trouble("The desktop helper stopped.")
            if got.get("id") == self.seq:
                if got.get("error") is not None:
                    err = got["error"]
                    why = err.get("message") if isinstance(err, dict) else err
                    time.sleep(0.01)
                    self._log_stderr(f"refused {params.get('name', method)}")
                    raise Refused(str(why or ""), self.stderr_tail())
                if "error" in got and "result" not in got:
                    time.sleep(0.01)
                    self._log_stderr(f"refused {params.get('name', method)}")
                    raise Refused("", self.stderr_tail())
                result = got.get("result") or {}
                if result.get("isError"):
                    why = next((c["text"] for c in result.get("content", []) if c.get("text")), "")
                    time.sleep(0.01)
                    self._log_stderr(f"refused {params.get('name', method)}")
                    raise Refused(why, self.stderr_tail())
                return result

    def call(self, name, **args):
        res = self.rpc("tools/call", {"name": name, "arguments": args})
        return res.get("structuredContent", res)
