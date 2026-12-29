"""Every way to reach a planner. Each takes a message and yields the answer line by line.

Claude Code, Codex, OpenCode and Pi use the login they already have. They are started
without tools, ahead of time, so nobody waits for them to load. The rest is plain HTTP.
"""

import atexit
import concurrent.futures
import contextlib
import functools
import http.client
import inspect
import json
import math
import os
import queue
import random
import re
import shutil
import signal
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import weakref
from pathlib import Path

import settings

home = Path.home() / ".local/share/softfall"
NAMES = {
    "claude": "Claude Code", "codex": "Codex", "opencode": "OpenCode", "pi": "Pi", "harness": "The agent",
    "openai": "The OpenAI API", "anthropic": "The Anthropic API", "local": "The local server",
    "systemone": "The decision model",
}
SMALL = re.compile(r"luna|mini|nano|haiku|flash|small|lite", re.IGNORECASE)


JPEG = "data:image/jpeg;base64,"


def meter(name, usage):
    """Told what each question took, where the model says so. The brain puts its log here."""


class Trouble(Exception):
    """Something the user should read."""


# How servers say that a model takes no pictures at all.
TEXT_ONLY = re.compile(
    r"\b(?:not|n['’]t|no endpoints? found that) support[^.]*(?:image|vision|multi-?modal)|(?:image|vision|multi-?modal)[^.]*(?:\bnot (?:supported|available|enabled)|only supported)"
    r"|not a (?:multi-?modal|vision)|at most 0 image",
    re.IGNORECASE,
)
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
STDERR_KEY = re.compile(
    r"\b(error|err|fatal|auth|login|logged|token|key|unauthoriz|forbid|denied|invalid|unknown|flag|option|usage|missing|failed|quota|limit|refused|not found)\b",
    re.IGNORECASE,
)

_vision_lock = threading.Lock()
_text_only_cache = set()


def _remember_text_only(key):
    if key:
        with _vision_lock:
            _text_only_cache.add(key)


def _is_text_only(key):
    if not key:
        return False
    with _vision_lock:
        return key in _text_only_cache


def clear_vision_cache():
    """Clear the cached text-only model records for CLI/ACP adapters."""
    with _vision_lock:
        _text_only_cache.clear()


class Refused(Trouble):
    """The server did not like this request."""


def claude_content(message, picture):
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": picture}}
    return [{"type": "text", "text": message}] + [image] * bool(picture)


class Model:
    SILENT = 120  # seconds without a sign of life before a request is given up

    def __init__(self, name, conf, system):
        self.kind = name
        self.name, self.conf, self.system = NAMES[name], conf, system
        self.events, self.open_turn = queue.Queue(), False
        self.came = ""  # what arrived of the answer and was not handed out yet
        self.blind = False
        self.reads_only = False  # it said that it takes no pictures
        self.busy = lambda why: None  # told when the service makes it wait before it tries again

    def warm(self):
        """Do what takes time before the first question comes."""

    def up(self):
        """False once it is gone and a new one has to be connected."""
        return True

    def next(self, alive):
        since = time.monotonic()
        while True:
            alive()
            try:
                e = self.events.get(timeout=0.05)
            except queue.Empty:
                if time.monotonic() - since > self.SILENT:
                    self.close()
                    raise Trouble(f"{self.name} stopped answering.") from None
                continue
            if isinstance(e, Exception):
                raise e
            return e

    def ask(self, message, alive, picture=None):
        """picture is a JPEG in base64."""
        while self.open_turn:  # the rest of an answer that was cut short by a "look"
            self.piece(alive)
        self.open_turn, self.came = True, ""
        self.send(message, picture)
        while self.open_turn or self.came.strip():
            while "\n" in self.came:
                line, self.came = self.came.split("\n", 1)
                yield line
            if self.open_turn:
                self.came += self.piece(alive)
            elif self.came.strip():
                line, self.came = self.came, ""
                yield line

    def peek(self):
        """The lines that arrived while an earlier one is still being acted on. ask() hands them out later all the same."""
        while self.open_turn and not self.events.empty():
            try:
                self.came += self.piece(lambda: None)
            except Exception as err:
                self.events.queue.appendleft(err)  # for ask(), when its turn comes
                break
        *whole, rest = self.came.split("\n")
        return whole if self.open_turn else [*whole, rest]

    def piece(self, alive):
        text = self.read(self.next(alive))
        if text is None:
            self.open_turn = False
        return text or ""


class Program(Model):
    """An agent on this machine, talking JSON lines."""

    STDERR_LIMIT = 8192

    def __init__(self, *args):
        super().__init__(*args)
        self._stderr_buf = bytearray()
        self._stderr_lock = threading.Lock()
        self._stderr_listener = None
        self._skip_one_turn_end = False
        if self._uses_vision() and _is_text_only(self._vision_key()):
            self.blind = self.reads_only = True

    def _uses_vision(self):
        return self.__class__.__module__ != "speech"

    def _vision_key(self):
        return (self.kind, self.conf.get("model") or "", tuple(self.conf.get("command") or ()))

    def start(self, cmd, **env):
        home.mkdir(parents=True, exist_ok=True)
        self._closed = False
        self._stderr_buf = bytearray()
        self._stderr_lock = threading.Lock()
        try:
            self.proc = subprocess.Popen(
                cmd, cwd=home, env={**os.environ, **env}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                start_new_session=True,  # so that close() reaches what it starts itself
            )
        except OSError:
            raise Trouble(f"{self.name} isn’t installed.") from None
        self._stderr_listener = threading.Thread(target=self._drain_stderr, args=(self.proc,), daemon=True)
        self._stderr_listener.start()
        self._listener = threading.Thread(target=self.listen, args=(self.proc,), daemon=True)
        self._listener.start()

    def _drain_stderr(self, proc):
        stream = getattr(proc, "stderr", None)
        if not stream:
            return
        try:
            while True:
                chunk = stream.read(1024)
                if not chunk:
                    break
                raw = chunk.encode("utf-8", errors="replace") if isinstance(chunk, str) else bytes(chunk)
                with self._stderr_lock:
                    self._stderr_buf.extend(raw)
                    if len(self._stderr_buf) > self.STDERR_LIMIT:
                        del self._stderr_buf[:-self.STDERR_LIMIT]
        except (OSError, ValueError):
            pass
        finally:
            with contextlib.suppress(OSError, ValueError):
                stream.close()

    def stderr_text(self):
        """Captured stderr bytes (up to 8 KB ring buffer), decoded as UTF-8."""
        lock = getattr(self, "_stderr_lock", None)
        buf = getattr(self, "_stderr_buf", None)
        if lock is None or buf is None:
            return ""
        with lock:
            return bytes(buf).decode("utf-8", errors="replace")

    def _stderr_summary(self, limit=200):
        raw = ANSI_RE.sub("", self.stderr_text())
        lines = [line.strip() for line in raw.splitlines() if line.strip()]
        if not lines:
            return ""
        chosen = next((line for line in reversed(lines) if STDERR_KEY.search(line)), lines[-1])
        return chosen[:limit]

    def _stopped_message(self):
        detail = self._stderr_summary()
        return f"{self.name} stopped: {detail}" if detail else self.name + " stopped. Check that you are logged in."

    def listen(self, proc=None):
        proc = proc or self.proc
        try:
            for line in proc.stdout:
                if line.startswith("{"):
                    with contextlib.suppress(ValueError):  # a line of its log
                        self.events.put(json.loads(line))
        except (OSError, ValueError):
            pass
        finally:
            if proc.stdout:
                with contextlib.suppress(OSError, ValueError):
                    proc.stdout.close()
        stderr_listener = getattr(self, "_stderr_listener", None)
        if stderr_listener and stderr_listener is not threading.current_thread():
            stderr_listener.join(timeout=0.3)
        self.events.put(Trouble(self._stopped_message()))

    def write(self, **msg):
        try:
            print(json.dumps(msg), file=self.proc.stdin, flush=True)
        except (OSError, ValueError):
            raise Trouble(self._stopped_message()) from None

    def _drain_turn_end(self):
        """Drop any trailing turn-end marker already queued right after an error event."""
        kept = []
        while True:
            try:
                e = self.events.get_nowait()
            except queue.Empty:
                break
            if isinstance(e, dict) and (e.get("type") == "agent_end" or e.get("method") == "turn/completed"):
                self._skip_one_turn_end = False
                continue
            kept.append(e)
        for e in kept:
            self.events.put(e)

    def ask(self, message, alive, picture=None):
        if not self._uses_vision():
            yield from super().ask(message, alive, picture)
            return
        if self.blind:
            picture = None
        if not picture:
            yield from super().ask(message, alive, None)
            return
        emitted = False
        was_briefed = getattr(self, "briefed", None)
        try:
            for line in super().ask(message, alive, picture):
                emitted = True
                yield line
        except Trouble as err:
            if emitted or not TEXT_ONLY.search(str(err)):
                raise
            self.blind = self.reads_only = True
            _remember_text_only(self._vision_key())
            self.open_turn, self.came = False, ""
            if was_briefed is False:
                self.briefed = False
            self._drain_turn_end()
            if not self.up():
                raise
            yield from super().ask(message, alive, None)

    def refuse(self):
        """It was told to answer in words. If it reaches for a tool, it goes."""
        self.close()
        raise Trouble(f"{self.name} tried to use its own tools, so I stopped it.")

    def up(self):
        return getattr(self, "proc", None) is not None and self.proc.poll() is None

    def close(self):
        proc = getattr(self, "proc", None)
        if not proc:
            return
        if proc.stdin:
            with contextlib.suppress(OSError, ValueError):
                proc.stdin.close()
        if not getattr(self, "_closed", False):
            self._closed = True
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, signal.SIGKILL)
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(OSError):
                proc.kill()
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                proc.wait(timeout=1)
        me = threading.current_thread()
        listener = getattr(self, "_listener", None)
        if listener and listener is not me:
            listener.join(timeout=1)
        stderr_listener = getattr(self, "_stderr_listener", None)
        if stderr_listener and stderr_listener is not me:
            stderr_listener.join(timeout=1)
        if proc.stdout:
            with contextlib.suppress(OSError, ValueError):
                proc.stdout.close()
        stderr = getattr(proc, "stderr", None)
        if stderr:
            with contextlib.suppress(OSError, ValueError):
                stderr.close()


class Claude(Program):
    def __init__(self, *args):
        super().__init__(*args)
        cmd = [*(self.conf.get("command") or ["claude"]), "-p", "--model", self.conf["model"] or "sonnet", "--system-prompt", self.system, "--tools", "", "--strict-mcp-config"]
        cmd += ["--setting-sources", "", "--no-session-persistence", "--include-partial-messages", "--verbose"]
        cmd += ["--input-format", "stream-json", "--output-format", "stream-json"]
        self.start(cmd + (["--effort", self.conf["effort"]] if self.conf["effort"] else []))

    def send(self, message, picture):
        self.write(type="user", message={"role": "user", "content": claude_content(message, picture)})

    def read(self, e):
        if e["type"] == "result":
            if e.get("is_error"):
                raise Trouble(f"Claude: {str(e.get('result') or 'check your login and usage limit')[:160]}")
            return None
        if e["type"] != "stream_event":
            return ""
        if e["event"].get("type") == "message_start":
            meter(self.name, e["event"]["message"].get("usage") or {})
        return e["event"].get("delta", {}).get("text", "")


class Rpc(Program):
    """JSON-RPC: requests that we wait for, and the answer as notifications."""

    seq = 0
    warming, broken = None, None

    def warm(self):
        """Opening a session takes seconds, so it happens before anybody waits for it."""
        if self.warming is not None:
            return

        def job():
            try:
                self.ready(lambda: None)
            except Trouble as err:
                self.broken = err
            except (KeyError, TypeError, AttributeError):
                self.broken = Trouble(f"{self.name} answered in a way I don’t know.")

        self.warming = threading.Thread(target=job, daemon=True)
        self.warming.start()

    def request(self, method, **params):
        self.seq += 1
        self.write(jsonrpc="2.0", id=self.seq, method=method, params=params)
        return self.seq

    def reply(self, seq, alive=lambda: None):
        while True:
            e = self.next(alive)
            if e.get("id") == seq and "method" not in e:
                if "error" in e:
                    raise Trouble(f"{self.name}: {str(e['error'].get('message'))[:160]}")
                return e["result"]

    def ask(self, message, alive, picture=None):
        while self.warming and self.warming.is_alive():
            alive()
            self.warming.join(0.02)
        if self.broken:
            raise self.broken
        self.ready(alive)
        yield from super().ask(message, alive, picture)

    def close(self):
        super().close()
        warming = getattr(self, "warming", None)
        if warming and warming is not threading.current_thread():
            warming.join(timeout=1)


class Codex(Rpc):
    OFF = ("shell_tool", "unified_exec", "apps", "plugins", "memories", "multi_agent", "collaboration_modes", "goals", "code_mode_host",
           "browser_use", "computer_use", "in_app_browser", "image_generation", "view_image", "tool_suggest", "sleep_tool", "hooks")
    WORDS = ("userMessage", "agentMessage", "reasoning")
    CONTEXT = {
        "skills.include_instructions": False, "skills.bundled.enabled": False, "project_doc_max_bytes": 0,
        "tools.experimental_request_user_input.enabled": False, "tools.update_plan.enabled": False,
        "include_environment_context": False, "include_apps_instructions": False,
        "include_collaboration_mode_instructions": False, "include_permissions_instructions": False,
        "agents.enabled": False, "personality": "none",
    }

    def __init__(self, *args):
        super().__init__(*args)
        self.thread = None
        self.start(["codex", "app-server", *(x for f in self.OFF for x in ("--disable", f)), "-c", 'web_search="disabled"', "-c", "notify=[]"])
        try:
            self.hello = self.request("initialize", clientInfo={"name": "softfall", "version": settings.VERSION}, capabilities={"experimentalApi": True})
        except BaseException:
            self.close()
            raise

    def models(self, alive=lambda: None):
        hello = self.reply(self.hello, alive)
        # From 0.179, app-server can create a thread without the coding
        # environment, tools, skill list or inherited instructions.
        version = re.search(r"/(\d+)\.(\d+)\.\d+", hello.get("userAgent", ""))
        self.isolated = version and tuple(map(int, version.groups())) >= (0, 179)
        self.write(method="initialized", params={})
        self.listed = sorted(self.reply(self.request("model/list"), alive)["data"], key=lambda m: not m["isDefault"])
        return [m["model"] for m in self.listed]

    def pick(self, names):
        return self.conf["model"] or next((n for n in names if SMALL.search(n)), names[0] if names else None)

    def ready(self, alive):
        if self.thread:
            return
        model = self.pick(self.models(alive))
        if self._uses_vision():
            chosen = next((m for m in getattr(self, "listed", ()) if m.get("model") == model), None)
            mods = (chosen or {}).get("inputModalities")
            if mods and "image" not in mods:
                self.blind = self.reads_only = True
                _remember_text_only(self._vision_key())
        params = dict(cwd=str(home), ephemeral=True, approvalPolicy="never", sandbox="read-only", model=model)
        if self.isolated:
            # Isolation requires both instruction fields. A nonempty base
            # can be sent twice. Supply the role once as developer text.
            params.update(isolatedDynamicTools=True, dynamicTools=[], environments=[],
                          baseInstructions="", developerInstructions=self.system)
        else:
            servers = self.reply(self.request("config/read"), alive)["config"].get("mcp_servers") or {}
            params.update(baseInstructions=self.system, config=self.CONTEXT | {f"mcp_servers.{s}.enabled": False for s in servers})
        result = self.reply(self.request("thread/start", **params), alive)
        if self.isolated and not result.get("isolatedDynamicTools"):
            raise Trouble("Codex did not confirm an isolated session.")
        self.thread = result["thread"]["id"]

    def send(self, message, picture):
        parts = [{"type": "text", "text": message}] + ([{"type": "image", "url": JPEG + picture}] if picture else [])
        more = {"effort": self.conf["effort"]} if self.conf["effort"] else {}
        self.request("turn/start", threadId=self.thread, input=parts, **more)

    def read(self, e):
        p = e.get("params") or {}
        match e.get("method"):
            case "item/agentMessage/delta":
                self._skip_one_turn_end = False
                return p["delta"]
            case "item/started" if p["item"]["type"] not in self.WORDS:
                self.refuse()
            case "error" if not p.get("willRetry"):
                self._skip_one_turn_end = True
                raise Trouble(f"Codex: {p['error']['message'][:160]}")
            case "error":  # it tries again by itself, which can take half a minute
                info = (p.get("error") or {}).get("codexErrorInfo")
                codes = [v.get("httpStatusCode") for v in info.values() if isinstance(v, dict)] if isinstance(info, dict) else []
                self.busy("Codex is at its rate limit. Waiting to try again." if 429 in codes else "Codex is not answering yet. Trying again.")
            case "turn/completed":
                if self._skip_one_turn_end:
                    self._skip_one_turn_end = False
                    return ""
                return None
        if "error" in e and "id" in e:
            raise Trouble(f"Codex: {str(e['error'].get('message'))[:160]}")
        return ""


class Harness(Rpc):
    """Any agent that speaks the Agent Client Protocol. It gets no files and no terminal from us."""

    MODE = None
    ENDED = ("pending", "in_progress", "completed")  # tool calls that end the session

    def __init__(self, *args):
        super().__init__(*args)
        self.session, self.briefed = None, False
        self.launch()
        try:
            self.hello = self.request("initialize", protocolVersion=1, clientCapabilities={}, clientInfo={"name": "softfall", "version": settings.VERSION})
        except BaseException:
            self.close()
            raise

    def launch(self):
        if not self.conf["command"]:
            raise Trouble("Set the command of your agent in settings, for example qwen --acp.")
        self.name = Path(self.conf["command"][0]).name
        quiet = ["--chat-recording=false"] if self.name == "qwen" and not any(x.startswith("--chat-recording") for x in self.conf["command"]) else []
        self.start([os.path.expanduser(x) for x in self.conf["command"]] + quiet)  # Qwen Code would keep every question on disk

    def open(self, alive=lambda: None):
        if not hasattr(self, "can"):
            self.can = (self.reply(self.hello, alive) or {}).get("agentCapabilities") or {}
        if self._uses_vision():
            prompt_caps = self.can.get("promptCapabilities")
            if isinstance(prompt_caps, dict) and prompt_caps.get("image") is False:
                self.blind = self.reads_only = True
                _remember_text_only(self._vision_key())
        self.session = self.reply(self.request("session/new", cwd=str(home), mcpServers=[]), alive)
        return {o["id"]: o for o in self.session.get("configOptions") or []}

    def models(self):
        found = self.open().get("model") or {"options": []}
        return [o["value"] for g in found["options"] for o in g.get("options", [g])]

    def ready(self, alive):
        if self.session:
            return
        options = self.open(alive)
        if self.MODE and (options.get("mode") or {}).get("currentValue") != self.MODE:
            raise Trouble(f"{self.name} did not accept Softfall’s own agent, so I did not use it.")
        effort = next((k for k in ("effort", "reasoning_effort") if k in options), "effort")
        for name, key in (("model", "model"), (effort, "effort")):
            if self.conf[key] and name in options:
                self.reply(self.request("session/set_config_option", sessionId=self.session["sessionId"], configId=name, value=self.conf[key]), alive)

    def send(self, message, picture):
        if not self.MODE and not self.briefed:
            message = f"{self.system}\nAnswer in text only and use no tools.\n\n{message}"
        self.briefed = True
        parts = [{"type": "text", "text": message}] + [{"type": "image", "mimeType": "image/jpeg", "data": picture}] * bool(picture)
        self.turn = self.request("session/prompt", sessionId=self.session["sessionId"], prompt=parts)

    def read(self, e):
        if e.get("method") == "session/request_permission":
            self.write(jsonrpc="2.0", id=e["id"], result={"outcome": {"outcome": "cancelled"}})
        elif e.get("method") == "session/update":
            origin = e["params"].get("sessionId")
            if origin and (not self.session or origin != self.session["sessionId"]):
                return ""
            new = e["params"]["update"]
            if new["sessionUpdate"] == "agent_message_chunk":
                return new["content"].get("text", "")
            if new["sessionUpdate"] in ("tool_call", "tool_call_update") and new.get("status", "pending") in self.ENDED:
                self.refuse()
        elif e.get("id") == self.turn:
            if "error" in e:
                raise Trouble(f"{self.name}: {str(e['error'].get('message'))[:160]}")
            return None
        return ""


@functools.cache
def opencode_context_hook(executable):
    """The 2.6 plugin API labels individual instruction sources."""
    if not executable:
        raise Trouble("OpenCode isn’t installed.")
    # A cold start can time out. Only cache a confirmed version. Guessing
    # 'legacy' would start configured MCP servers on a modern installation.
    for attempt in range(2):
        try:
            version = subprocess.check_output([executable, "--version"], stdin=subprocess.DEVNULL,
                                              stderr=subprocess.DEVNULL, timeout=1)
        except subprocess.TimeoutExpired:
            if attempt == 0:
                continue
            break
        except (subprocess.SubprocessError, OSError):
            break
        match = re.search(rb"\b[vV]?(\d+)\.(\d+)\.", version)
        if match:
            return tuple(map(int, match.groups())) >= (2, 6)
        break
    raise Trouble("Could not check the OpenCode version. Please check opencode --version.")


class OpenCode(Harness):
    """With an agent of its own that may do nothing, so a tool it tries is refused and only a finished one ends it."""

    MODE, ENDED = "softfall", ("completed",)
    # The provider config can also register skills, MCP servers and coding
    # instructions. Denying tool calls alone still starts those servers.
    CONTEXT = """
export default {
  id: "softfall-context",
  async setup({session, mcp, skill}) {
    await mcp.transform(editor => {
      for (const [name] of editor.list()) editor.remove(name)
    })
    await skill.transform(editor => {
      for (const {id} of editor.list()) editor.remove(id)
    })
    const omit = new Set(["core/instructions", "core/date", "core/environment", "core/temp-dir"])
    await session.hook("context", (request) => {
      if (request.agent !== "softfall") return
      request.system = request.system.filter(part => {
        const sources = part.metadata?.experimental?.instructions
        return !(Array.isArray(sources) && sources.length && sources.every(item => omit.has(item.key)))
      })
    })
  }
}
"""

    def launch(self):
        agent = {"mode": "primary", "prompt": self.system, "permission": {"*": "deny"}}
        agents = {"softfall": agent, "title": {"disable": True}, "summary": {"disable": True}}
        conf = {"permission": {"*": "deny"}, "agent": agents, "default_agent": "softfall"}
        # Load provider configuration at its original path without also
        # discovering the user's coding instructions, agents and skills.
        config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        root = Path(os.environ.get("OPENCODE_CONFIG_DIR") or config / "opencode")
        files = [p for name in ("config.json", "opencode.json", "opencode.jsonc") if (p := root / name).is_file()]
        self.directory = tempfile.TemporaryDirectory(prefix="softfall-opencode-")
        env = {"OPENCODE_CONFIG_DIR": self.directory.name, "OPENCODE_CONFIG_PROJECT_DISABLE": "1",
               "OPENCODE_DISABLE_PROJECT_CONFIG": "1", "OPENCODE_DISABLE_CLAUDE_CODE": "1"}
        try:
            if opencode_context_hook(shutil.which("opencode")):
                plugin = Path(self.directory.name) / "context"
                plugin.mkdir()
                package = {"name": "softfall-context", "version": "1.0.0", "type": "module", "main": "./index.mjs",
                           "exports": {".": "./index.mjs", "./server": "./index.mjs"}}
                (plugin / "package.json").write_text(json.dumps(package))
                (plugin / "index.mjs").write_text(self.CONTEXT)
                conf["plugins"] = [plugin.as_uri()]
            if len(files) == 1 and not os.environ.get("OPENCODE_CONFIG"):
                env["OPENCODE_CONFIG"] = str(files[0].absolute())
            else:
                for path in files:
                    (Path(self.directory.name) / path.name).symlink_to(path.absolute())
            self.start(["opencode", "acp"], OPENCODE_CONFIG_CONTENT=json.dumps(conf), **env)
        except BaseException:
            self.directory.cleanup()
            raise

    def forget(self):
        # A new ACP session keeps the connection but drops the transcript.
        session, self.session = self.session, None
        if session and "close" in (self.can.get("sessionCapabilities") or {}):
            # No need to block the next decision on detaching the old session.
            # The next reply loop ignores responses to other request IDs.
            with contextlib.suppress(Trouble):
                self.request("session/close", sessionId=session["sessionId"])

    def close(self):
        super().close()
        self.directory.cleanup()


class Pi(Program):
    def __init__(self, *args):
        super().__init__(*args)
        cmd = ["pi", "--mode", "rpc", "--system-prompt", self.system, "--no-session", "--no-tools", "--no-mcp", "--no-extensions"]
        cmd += ["--no-skills", "--no-prompt-templates", "--no-context-files", "--no-approve"]
        cmd += ["--model", self.conf["model"]] if self.conf["model"] else []
        self.start(cmd + (["--thinking", self.conf["effort"]] if self.conf["effort"] else []))

    def send(self, message, picture):
        more = {"images": [{"type": "image", "mimeType": "image/jpeg", "data": picture}]} if picture else {}
        self.write(type="prompt", message=message, **more)

    def read(self, e):
        if e["type"] == "message_update":
            new = e["assistantMessageEvent"]
            if new["type"] == "text_delta":
                self._skip_one_turn_end = False
                return new["delta"]
            return ""
        if e["type"] == "message_end" and e["message"].get("stopReason") == "error":
            self._skip_one_turn_end = True
            raise Trouble(f"Pi: {str(e['message'].get('errorMessage'))[:160]}")
        if e["type"] == "response" and not e.get("success", True):
            raise Trouble(f"Pi: {str(e.get('error'))[:160]}")
        if e["type"] == "agent_end":
            if self._skip_one_turn_end:
                self._skip_one_turn_end = False
                return ""
            return None
        return ""


class _RequestCancelled(Exception):
    pass


_RECONNECT_ERRORS = (
    http.client.RemoteDisconnected,
    http.client.BadStatusLine,
    http.client.CannotSendRequest,
    BrokenPipeError,
    ConnectionResetError,
    ConnectionAbortedError,
    ssl.SSLEOFError,
    ssl.SSLZeroReturnError,
)


def _sleep_cancelable(delay, alive=None, cancel=None):
    """Sleep up to delay seconds in short slices while checking alive() and cancel."""
    end = time.monotonic() + max(0.0, delay)
    while True:
        if alive is not None:
            alive()
        if cancel is not None and cancel.is_set():
            return False
        rem = end - time.monotonic()
        if rem <= 0:
            return True
        time.sleep(min(0.02, rem))


class _HttpPool:
    """Thread-safe persistent HTTP/1.1 connection pool keyed by (scheme, host, port)."""

    MAX_PER_KEY = 4
    IDLE_TTL = 60.0

    def __init__(self):
        self._lock = threading.Lock()
        self._idle = {}
        self._ssl_ctx = ssl.create_default_context()

    def _make(self, scheme, host, port, timeout):
        if scheme == "https":
            return http.client.HTTPSConnection(host, port, timeout=timeout, context=self._ssl_ctx)
        return http.client.HTTPConnection(host, port, timeout=timeout)

    def acquire(self, scheme, host, port, timeout=60):
        key = (scheme, host, port)
        now = time.monotonic()
        stale = []
        reused = None
        with self._lock:
            bucket = self._idle.get(key)
            while bucket:
                conn, ts = bucket.pop()
                if conn.sock is None or now - ts > self.IDLE_TTL:
                    stale.append(conn)
                else:
                    reused = conn
                    break
        for conn in stale:
            with contextlib.suppress(Exception):
                conn.close()
        if reused is not None:
            reused.timeout = timeout
            if reused.sock is not None:
                with contextlib.suppress(OSError):
                    reused.sock.settimeout(timeout)
            return reused, True
        return self._make(scheme, host, port, timeout), False

    def release(self, key, conn):
        if conn is None or conn.sock is None:
            if conn is not None:
                with contextlib.suppress(Exception):
                    conn.close()
            return
        drop = None
        with self._lock:
            bucket = self._idle.setdefault(key, [])
            if len(bucket) >= self.MAX_PER_KEY:
                drop = bucket.pop(0)[0]
            bucket.append((conn, time.monotonic()))
        if drop is not None:
            with contextlib.suppress(Exception):
                drop.close()

    def close_all(self):
        with self._lock:
            conns = [c for bucket in self._idle.values() for c, _ in bucket]
            self._idle.clear()
        for conn in conns:
            with contextlib.suppress(Exception):
                conn.close()


class _PooledResponse:
    """Context-managed HTTPResponse wrapper returning healthy keep-alive connections to _HttpPool."""

    def __init__(self, pool, key, conn, resp):
        self._pool = pool
        self._key = key
        self._conn = conn
        self._resp = resp
        self._done = False

    @property
    def status(self):
        return self._resp.status

    @property
    def code(self):
        return self._resp.status

    @property
    def headers(self):
        return self._resp.headers

    def getheader(self, name, default=None):
        return self._resp.getheader(name, default)

    def read(self, amt=None):
        return self._resp.read(amt)

    def readline(self, limit=-1):
        return self._resp.readline(limit)

    def __iter__(self):
        return iter(self._resp)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def close(self):
        if self._done:
            return
        self._done = True
        resp, conn = self._resp, self._conn
        conn_hdr = (resp.getheader("Connection") or "").lower()
        reusable = self._pool is not None and not resp.will_close and "close" not in conn_hdr
        if reusable and not resp.isclosed() and resp.length == 0:
            with contextlib.suppress(OSError, http.client.HTTPException):
                resp.read()
        if reusable and resp.isclosed() and conn.sock is not None:
            self._pool.release(self._key, conn)
        else:
            with contextlib.suppress(Exception):
                resp.close()
            with contextlib.suppress(Exception):
                conn.close()


_http_pool = _HttpPool()
atexit.register(_http_pool.close_all)
_request_state = threading.local()


class Http(Model):
    LAST = re.compile(rb'\[DONE\]|message_stop|"finish_reason": ?"|"error"')  # how a whole answer ends
    RETRY_STATUSES = (408, 429, 502, 503, 504, 529)
    RETRY_DELAYS = (0.25, 0.75)
    NO_RETRY_429 = re.compile(r"insufficient_quota|credit balance is too low|billing", re.IGNORECASE)

    def __init__(self, *args):
        super().__init__(*args)
        self.messages, self.secret, self.closed = [], None, False
        self.seen = None  # the newest picture, and which message brought it
        self._ask_cancel = None
        self._ask_alive = None

    def forget(self):
        self.messages.clear()
        self.seen = None
        self.blind = self.reads_only  # a single oversized image need not disable the next one

    def headers(self):
        if self.secret is None:
            self.secret = settings.key(self.conf)
        if isinstance(self.secret, str) and ("\r" in self.secret or "\n" in self.secret):
            self.secret = self.secret.splitlines()[0].strip()
        url = self.conf["url"]
        if not url.lower().startswith("https://") and settings.account(self.conf).lower() not in settings.LOOP:
            raise Trouble("I only connect over https, or http on this machine.")
        return {"Content-Type": "application/json", **(self.auth(self.secret) if self.secret else {})}

    def _open_conn(self, method, scheme, host, port, target, data, req_headers, timeout=60):
        use_proxy = None
        if host.lower() not in settings.LOOP and not urllib.request.proxy_bypass(host):
            use_proxy = urllib.request.getproxies().get(scheme)
        if use_proxy:
            p = urllib.parse.urlsplit(use_proxy if "://" in use_proxy else f"http://{use_proxy}")
            phost, pport = p.hostname or "", p.port or (443 if p.scheme == "https" else 8080)
            if scheme == "https":
                conn = http.client.HTTPSConnection(phost, pport, timeout=timeout, context=_http_pool._ssl_ctx)
                conn.set_tunnel(host, port)
                req_target = target
            else:
                conn = http.client.HTTPConnection(phost, pport, timeout=timeout)
                req_target = f"http://{host}:{port}{target}"
            try:
                conn.request(method, req_target, body=data, headers=req_headers)
                resp = conn.getresponse()
                return _PooledResponse(None, None, conn, resp)
            except Exception:
                with contextlib.suppress(Exception):
                    conn.close()
                raise
        key = (scheme, host.lower(), port)
        conn, reused = _http_pool.acquire(scheme, host.lower(), port, timeout=timeout)
        try:
            conn.request(method, target, body=data, headers=req_headers)
            resp = conn.getresponse()
            return _PooledResponse(_http_pool, key, conn, resp)
        except _RECONNECT_ERRORS:
            with contextlib.suppress(Exception):
                conn.close()
            if not reused:
                raise
            # Stale pooled keep-alive socket was dropped by peer; reconnect once transparently.
            fresh = _http_pool._make(scheme, host.lower(), port, timeout)
            try:
                fresh.request(method, target, body=data, headers=req_headers)
                resp = fresh.getresponse()
                return _PooledResponse(_http_pool, key, fresh, resp)
            except Exception:
                with contextlib.suppress(Exception):
                    fresh.close()
                raise
        except Exception:
            with contextlib.suppress(Exception):
                conn.close()
            raise

    def open(self, path, body=None, alive=None, **headers):
        alive_fn = alive if alive is not None else getattr(_request_state, "alive", None)
        cancel_ev = getattr(_request_state, "cancel", None)
        data = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else None
        method = "POST" if data is not None else "GET"
        url = self.conf["url"].rstrip("/") + path
        parts = urllib.parse.urlsplit(url)
        scheme = (parts.scheme or "http").lower()
        host = parts.hostname or ""
        port = parts.port or (443 if scheme == "https" else 80)
        target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        req_headers = {"Connection": "keep-alive", **self.headers(), **headers}
        if data is not None:
            req_headers.setdefault("Content-Length", str(len(data)))
        max_attempts = 1 + len(self.RETRY_DELAYS)
        for attempt in range(max_attempts):
            if cancel_ev is not None and cancel_ev.is_set():
                raise _RequestCancelled
            if alive_fn is not None:
                alive_fn()
            try:
                res = self._open_conn(method, scheme, host, port, target, data, req_headers, timeout=60)
            except (OSError, http.client.HTTPException):
                raise Trouble(f"I can’t reach {settings.account(self.conf)}.") from None
            status = res.status
            if 200 <= status < 300:
                return res
            raw_err = b""
            with contextlib.suppress(OSError, http.client.HTTPException):
                raw_err = res.read(300)
            res.close()
            if 300 <= status < 400:
                raise Trouble(f"{self.name} redirected ({status}).") from None
            if status in (401, 403):
                raise Trouble(f"{self.name} refused the key." if self.secret else f"{self.name} needs a key. Add it in settings.") from None
            text_err = raw_err.decode(errors="replace")
            why = f"{self.name} answered {status}: {text_err[:160]}"
            if status in self.RETRY_STATUSES:
                can_retry = attempt < len(self.RETRY_DELAYS) and not (status == 429 and self.NO_RETRY_429.search(text_err))
                if can_retry:
                    delay = self.RETRY_DELAYS[attempt] * random.uniform(0.8, 1.2)
                    if not _sleep_cancelable(delay, alive_fn, cancel_ev):
                        raise _RequestCancelled from None
                    continue
                raise Trouble(why) from None  # busy or out of credit, which says nothing about the picture
            raise Refused(why) from None
        raise Trouble(f"I can’t reach {settings.account(self.conf)}.")

    def ask(self, message, alive, picture=None):
        alive()
        self.events = queue.Queue()  # an answer nobody waits for any more goes nowhere
        self.open_turn = False
        cancel = threading.Event()
        self._ask_cancel = cancel
        self._ask_alive = None  # never invoke caller's thread-local alive() from the fetch worker thread
        try:
            yield from super().ask(message, alive, picture)
        finally:
            cancel.set()

    def send(self, message, picture):
        self.messages += [{"role": "user", "content": message}, {"role": "assistant", "content": ""}]
        # Only the newest picture is worth sending again. It stays with its message when nothing changed since.
        plain, seen = self.messages[:-1], None
        if picture:
            self.seen = len(plain) - 1, picture
        if self.seen and not self.blind:
            at, picture = self.seen
            seen = [*plain[:at], {"role": "user", "content": self.content(plain[at]["content"], picture)}, *plain[at + 1:]]
        cancel = self._ask_cancel
        threading.Thread(target=self.fetch, args=(self.events, plain, seen, None, cancel), daemon=True).start()

    def answer_to(self, plain, seen):
        if not self.conf["model"]:
            raise Trouble(f"No model is chosen for {settings.account(self.conf)}. Pick one in settings.")
        try:
            return self.open(self.PATH, self.body(seen or plain))
        except Refused as err:
            if not seen:
                raise
            why = str(err)
        # Some models only read text. The list of controls still helps them.
        res = self.open(self.PATH, self.body(plain))
        self.blind = True
        # A server that failed once, or one picture that was too large, says nothing about the next request.
        self.reads_only = bool(TEXT_ONLY.search(why))
        return res

    def _emit_json_body(self, raw_body, events):
        try:
            obj = json.loads(raw_body)
        except ValueError:
            raise Trouble(f"{self.name}: {raw_body.decode(errors='replace').strip()[:160]}") from None
        if isinstance(obj, dict):
            if obj.get("error"):
                events.put(obj)
                return
            choices = obj.get("choices")
            if isinstance(choices, list) and choices and isinstance(choices[0].get("message"), dict):
                msg_content = choices[0]["message"].get("content")
                if isinstance(msg_content, str):
                    events.put({"choices": [{"delta": {"content": msg_content}}]})
                    events.put({"end": True})
                    return
            content = obj.get("content")
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        events.put({"type": "content_block_delta", "delta": {"type": "text_delta", "text": block.get("text", "")}})
                events.put({"end": True})
                return
        raise Trouble(f"{self.name}: {raw_body.decode(errors='replace').strip()[:160]}")

    @staticmethod
    def _is_terminal_event(obj):
        if not isinstance(obj, dict):
            return False
        if obj.get("type") == "message_stop" or obj.get("error"):
            return True
        choices = obj.get("choices")
        return bool(isinstance(choices, list) and choices and isinstance(choices[0], dict) and choices[0].get("finish_reason"))

    def fetch(self, events, plain, seen, alive=None, cancel=None):
        _request_state.alive = alive
        _request_state.cancel = cancel
        try:
            with self.answer_to(plain, seen) as res:
                ctype = (res.getheader("Content-Type") or "").lower()
                if "application/json" in ctype and "event-stream" not in ctype:
                    raw_body = res.read(2_000_000)
                    if self.closed or events is not self.events:
                        return
                    self._emit_json_body(raw_body, events)
                    return
                whole = False
                saw_sse = False
                data_lines = []
                non_sse = bytearray()

                def flush_event():
                    nonlocal whole
                    if not data_lines:
                        return
                    payload = b"\n".join(data_lines)
                    data_lines.clear()
                    stripped = payload.strip()
                    if not stripped:
                        return
                    if stripped == b"[DONE]":
                        whole = True
                        return
                    whole = whole or bool(self.LAST.search(payload))
                    try:
                        obj = json.loads(payload)
                    except ValueError:
                        parts = [p.strip() for p in payload.split(b"\n") if p.strip()]
                        if len(parts) <= 1:
                            raise
                        for part in parts:
                            if part == b"[DONE]":
                                whole = True
                            else:
                                obj = json.loads(part)
                                if self._is_terminal_event(obj):
                                    whole = True
                                events.put(obj)
                        return
                    if self._is_terminal_event(obj):
                        whole = True
                    events.put(obj)

                for raw in res:
                    if self.closed or events is not self.events:
                        return
                    line = raw.rstrip(b"\r\n")
                    if not line:
                        flush_event()
                        continue
                    if line.startswith(b":"):
                        saw_sse = True
                        continue
                    if line.startswith(b"data:"):
                        saw_sse = True
                        val = line[5:]
                        if val.startswith(b" "):
                            val = val[1:]
                        data_lines.append(val)
                        continue
                    if line.startswith((b"event:", b"id:", b"retry:")):
                        saw_sse = True
                        continue
                    if not saw_sse and len(non_sse) < 65536:
                        non_sse.extend(raw)
                flush_event()
                if not saw_sse and non_sse:
                    self._emit_json_body(bytes(non_sse), events)
                    return
            events.put({"end": True} if whole else Trouble(f"{self.name} broke off."))
        except _RequestCancelled:
            return
        except Trouble as err:
            events.put(err)
        except (OSError, ValueError, http.client.HTTPException):
            events.put(Trouble(f"{self.name} broke off."))
        except Exception as err:
            if cancel is None or not cancel.is_set():
                events.put(err)
        finally:
            _request_state.alive = None
            _request_state.cancel = None

    def read(self, e):
        if "end" in e:
            return None
        if e.get("error"):
            raise Trouble(f"{self.name}: {str(e['error'].get('message') if isinstance(e['error'], dict) else e['error'])[:160]}")
        text = self.text(e) or ""
        self.messages[-1]["content"] += text
        return text

    def models(self):
        try:
            with self.open("/models") as res:
                got = json.load(res)
                listed = got["data"] if isinstance(got, dict) else got
                return talkers(listed)
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
            raise Trouble(f"{settings.account(self.conf)} does not list its models. Type the name instead.") from None

    def close(self):
        self.closed = True
        if self._ask_cancel is not None:
            self._ask_cancel.set()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect could carry the key to another host."""

    def redirect_request(self, *args):
        return None


direct = urllib.request.build_opener(NoRedirect)
near = urllib.request.build_opener(NoRedirect, urllib.request.ProxyHandler({}))  # for this machine, never through a proxy
OTHER = re.compile(r"embed|whisper|\btts|dall-e|image|moderation|transcri|realtime|rerank|\bbge-|\bsora", re.IGNORECASE)


def talkers(listed):
    """The names in a list of models, without those that cannot hold a conversation."""
    return [m["id"] for m in listed if isinstance(m["id"], str) and not OTHER.search(m["id"])]


class SystemOne(Http):
    """A decision model behind /v1/systemone, as Jev and llama-server offer it. It picks one of two answers and writes nothing."""

    ASK = {
        "SPEECH SO FAR": ("These words came from a microphone. Pass them on to the computer assistant now, or hold them?", "there is at least one step to do on a computer, such as opening, closing, clicking, scrolling, searching or typing given words. More may follow after it", "the first step still misses its object or words, every step is listed as done already, or it is talk between people"),
        "SPEECH THAT ENDED": ("These words came from a microphone. Pass them on to the computer assistant, or hold them?", "the person wants something done or shown on the computer, or asks the assistant something", "they talk to somebody else, think aloud, or tell a story"),
        "WAIT FOR": ("The person waits until this is so: {}. Does the window show that it has happened?", "yes, it has happened", "no, not yet, it failed, or it is not clear"),
    }

    def auth(self, secret):
        return {"Authorization": "Bearer " + secret}

    def ask(self, message, alive, picture=None):
        alive()
        kind, state = message.split(": ", 1)
        what, state = state.split("\n\n", 1) if kind == "WAIT FOR" else ("", state)
        ask, yes, no = self.ASK[kind]
        question = {"type": "choice", "instructions": ask.format(what), "criteria": {"pass": yes, "hold": no}}
        body = {**({"model": self.conf["model"]} if self.conf["model"] else {}), "state": state, "questions": {"next": question}, **self.conf["extra"]}
        self.events = queue.Queue()
        cancel = threading.Event()
        self._ask_cancel = cancel
        threading.Thread(target=self.fetch_answer, args=(self.events, body, None, cancel), daemon=True).start()
        try:
            yield self.next(alive)
        finally:
            cancel.set()

    def fetch_answer(self, events, body, alive=None, cancel=None):
        _request_state.alive = alive
        _request_state.cancel = cancel
        try:
            with self.open("/systemone", body, alive=alive) as res:
                word = json.load(res)["answers"]["next"]["choice"]
            if word not in ("pass", "hold"):
                raise ValueError
            events.put(word)
        except _RequestCancelled:
            return
        except Trouble as err:
            events.put(err)
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
            events.put(Trouble(f"{self.name} gave no answer I can read."))
        except Exception as err:
            if cancel is None or not cancel.is_set():
                events.put(err)
        finally:
            _request_state.alive = None
            _request_state.cancel = None


class OpenAI(Http):
    PATH = "/chat/completions"

    def content(self, message, picture):
        return [{"type": "text", "text": message}, {"type": "image_url", "image_url": {"url": JPEG + picture}}]

    def auth(self, secret):
        return {"Authorization": "Bearer " + secret}

    def body(self, messages):
        more = {"reasoning_effort": self.conf["effort"]} if self.conf["effort"] else {}
        return {"model": self.conf["model"], "messages": [{"role": "system", "content": self.system}, *messages], "stream": True, **more, **self.conf["extra"]}

    def text(self, e):
        return ((e.get("choices") or [{}])[0].get("delta") or {}).get("content")


# ---- a server on this machine

PORTS = {11434: "Ollama", 1234: "LM Studio", 9931: "llama.cpp", 8080: "llama.cpp", 8000: "vLLM", 30000: "SGLang", 1337: "Jan", 4891: "GPT4All", 5001: "KoboldCpp", 5000: "TextGen", 12434: "Docker Model Runner", 13305: "Lemonade"}
PATHS = {12434: "/engines/v1"}
# Programs that can serve a model here: the command, the Mac app, and how to start it.
SERVES = {"Ollama": ("ollama", "Ollama", "ollama serve"), "LM Studio": ("lms", "LM Studio", "lms server start"), "llama.cpp": ("llama-server", "", "llama-server -m MODEL.gguf"), "Jan": ("jan", "Jan", "Open Jan and switch on its local API server"),
          "Docker Model Runner": ("", "", ""), "Lemonade": ("lemonade-server", "", "lemonade-server serve"), "vLLM": ("vllm", "", "vllm serve MODEL")}
HEARS = re.compile(r"whisper|transcri|\basr\b|-asr|voxtral|parakeet|canary", re.IGNORECASE)
OWNERS = {"library": "Ollama", "organization_owner": "LM Studio", "llamacpp": "llama.cpp", "vllm": "vLLM", "sglang": "SGLang", "omlx": "oMLX"}


def look(url, secret=""):
    """What serves models at this address: its name, their names, and the one to use. None when nothing does."""
    url = url.rstrip("/")
    out = {"name": PORTS.get(urllib.parse.urlsplit(url).port, "A server"), "url": url, "models": [], "model": "", "locked": False, "hears": []}

    def get(at):
        request = urllib.request.Request(at, headers={"Authorization": "Bearer " + secret} if secret else {})
        try:
            with near.open(request, timeout=1.5) as res:
                return json.loads(res.read(8_000_000))
        except urllib.error.HTTPError as err:
            # A rejected request raises before entering the response context.
            err.close()
            raise

    try:
        raw_models = get(url + "/models")
        listed = (raw_models.get("data") if isinstance(raw_models, dict) else raw_models) or []  # Ollama without a model says null
        out["models"] = talkers(listed)
        out["hears"] = [m["id"] for m in listed if isinstance(m["id"], str) and HEARS.search(m["id"])]
        if listed:
            out["name"] = "Flare" if "flare" in listed[0] else OWNERS.get(listed[0].get("owned_by"), out["name"])
    except urllib.error.HTTPError as err:
        return {**out, "locked": True} if err.code == 401 else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError, http.client.HTTPException):
        return None
    ready = []
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        # These two list every model on the disk. One that is loaded answers at once.
        if out["name"] == "Ollama":
            ready = [m["name"] for m in get(url.removesuffix("/v1") + "/api/ps")["models"]]
        elif out["name"] == "LM Studio":
            ready = [m["id"] for m in get(url.removesuffix("/v1") + "/api/v0/models")["data"] if m.get("state") == "loaded"]
    # Ollama also lists models that run in its cloud. Nobody gets one of those without choosing it.
    here = [m for m in out["models"] if not (out["name"] == "Ollama" and m.endswith("cloud"))]
    out["model"] = next((m for m in ready if m in here), here[0] if here else "")
    return out


def _probe_port(port):
    path = PATHS.get(port, "/v1")
    return look(f"http://127.0.0.1:{port}{path}") or look(f"http://[::1]:{port}{path}")


def servers():
    """Every model server that answers on this machine."""
    if not PORTS:
        return []
    with concurrent.futures.ThreadPoolExecutor(len(PORTS)) as pool:
        return [s for s in pool.map(_probe_port, PORTS) if s]


def asleep(there):
    """Programs that could serve a model here and do not run: their name and how to start them."""
    up = {s["name"] for s in there}
    return [{"name": name, "start": start} for name, (command, app, start) in SERVES.items()
            if name not in up and (command and shutil.which(command) or settings.MAC and app and any((at / f"{app}.app").exists() for at in (Path("/Applications"), Path.home() / "Applications")))]


def has(server, want):
    return want in server["models"] or f"{want}:latest" in server["models"]  # Ollama takes a name without its tag


def serving(conf, secret=""):
    """The server these settings mean, and the model to use there."""
    want = conf["model"]
    if conf["url"]:
        secret = secret if conf["url"].lower().startswith("https://") or settings.account(conf) in settings.LOOP else ""
        found = look(conf["url"], secret) or {"name": "A server", "url": conf["url"], "model": "", "locked": False, "models": None}  # it lists none, which does not mean that it has none
        if not want and not found["model"]:
            raise Trouble(f"The server at {conf['url']} needs a key. Add it in settings." if found["locked"] else f"No model answers at {conf['url']}.")
    else:
        there = servers()
        found = next((s for s in there if (has(s, want) if want else s["model"])), None)
        if not found:
            if want and any(s["models"] for s in there):
                raise Trouble(f"No server on this machine has {want}.")
            if any(s["locked"] for s in there):
                raise Trouble("The server on this machine needs a key. Choose it in settings and add one.")
            raise Trouble("The server on this machine has no model yet." if there else "No model server runs on this machine.")
    return {**found, "model": want or found["model"]}


class Local(OpenAI):
    """A server on this machine, found by itself unless the settings name one."""

    def __init__(self, *args):
        super().__init__(*args)
        self.asked, self.server = self.conf, None

    def find(self):
        if not self.server:
            self.server = serving(self.asked, settings.key(self.asked) if self.asked["url"] else "")
            self.conf = {**self.asked, "url": self.server["url"], "model": self.server["model"]}
            self.secret = None if self.asked["url"] else ""  # a server that was only found gets no key

    def answer_to(self, plain, seen):
        self.find()
        try:
            return super().answer_to(plain, seen)
        except Trouble:
            self.server = None  # it may have stopped, or another one runs by now
            raise

    def body(self, messages):
        # Ollama turns thinking off this way only. The others read the template's own switch in "extra".
        quiet = {"reasoning_effort": "none"} if self.server["name"] == "Ollama" and not self.conf["effort"] else {}
        return {**quiet, **super().body(messages)}

    def models(self):
        if self.asked["url"]:
            return super().models()
        return next((s["models"] for s in servers() if s["models"]), [])


class Anthropic(Http):
    PATH = "/messages"

    def content(self, message, picture):
        return claude_content(message, picture)

    def auth(self, secret):
        mine = {"Authorization": "Bearer " + secret} if settings.account(self.conf) == "openrouter.ai" else {"x-api-key": secret}
        return {**mine, "anthropic-version": "2023-06-01"}

    def body(self, messages):
        more = {"output_config": {"effort": self.conf["effort"]}} if self.conf["effort"] else {}
        # An answer cut off before its first word leaves an empty turn, which the API refuses.
        messages = [m if m["role"] == "user" else {**m, "content": m["content"].rstrip() or "(cut off)"} for m in messages]
        # Every round of a request repeats the ones before it, so the server may keep them.
        keep, last = {"cache_control": {"type": "ephemeral"}}, messages[-1]["content"]
        text, *picture = [{"type": "text", "text": last}] if isinstance(last, str) else last
        messages[-1] = {"role": "user", "content": [text | keep, *picture]}
        return {"model": self.conf["model"], "max_tokens": 4096, "system": [{"type": "text", "text": self.system, **keep}], "messages": messages, "stream": True, **more, **self.conf["extra"]}

    def text(self, e):
        if e.get("type") == "message_start":
            meter(self.name, e["message"].get("usage") or {})
        return e["delta"].get("text") if e.get("type") == "content_block_delta" else ""


KINDS = {"claude": Claude, "codex": Codex, "opencode": OpenCode, "pi": Pi, "harness": Harness, "openai": OpenAI, "anthropic": Anthropic, "local": Local, "systemone": SystemOne}


# The agents that Softfall knows by name, and the program each one is.
LOGINS = {"claude": "claude", "codex": "codex", "opencode": "opencode", "pi": "pi"}


def agents():
    """Other agents on this computer that speak the Agent Client Protocol, by name, with what starts them."""
    return {name: command for name, command in settings.AGENTS.items() if shutil.which(command[0])}


STATUS = {"claude": ("claude", "auth", "status"), "codex": ("codex", "login", "status")}  # they fail when nobody is logged in. The others have no quick way to tell
known = {}  # the last answers, and when they came


def signed_in(name):
    """Is somebody logged in there? Yes when it cannot be told."""
    if name not in STATUS:
        return True
    said, at = known.get(name, (True, -math.inf))
    if time.monotonic() - at > (300 if said else 10):
        try:
            said = subprocess.run(STATUS[name], check=False, stdin=subprocess.DEVNULL, capture_output=True, timeout=5).returncode != 1
        except (OSError, subprocess.TimeoutExpired):
            said = True
        known[name] = said, time.monotonic()
    return said


def both(names):
    return " and ".join(x for x in (", ".join(names[:-1]), *names[-1:]) if x)


def ready(conf, name):
    """Is this agent here, with somebody logged in? One started by a command of its own has its own way to log in."""
    own = conf[name].get("command")
    return bool(shutil.which(own[0] if own else LOGINS[name]) and (own or signed_in(name)))


def around(conf):
    """What else could answer on this computer, by name. Nobody is switched to it: which model gets your words is your choice."""
    but = conf["planner"]
    there = [NAMES[n] for n in LOGINS if n != but and ready(conf, n)]
    there += [s["name"] for s in servers() if s["model"]] if but != "local" else []
    return there + (list(agents()) if but != "harness" else [])


def make(conf, system):
    name = conf["planner"]
    return KINDS[name](name, conf[name], system)


def connect(conf, system):
    model = make(conf, system)
    model.warm()
    return model


def available(conf):
    """The models this account offers, for the settings window."""
    if conf["planner"] == "claude":
        return ["haiku", "sonnet", "opus", "fable"]
    if conf["planner"] == "pi":
        out = subprocess.run(["pi", "--list-models"], check=False, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL).stdout
        return ["/".join(x.split()[:2]) for x in out.splitlines()[1:] if len(x.split()) > 2]
    model = make(conf, "")
    try:
        return model.models()
    finally:
        model.close()


_live_pools = weakref.WeakSet()
_live_pools_lock = threading.Lock()


def _close_live_pools():
    with _live_pools_lock:
        pools = list(_live_pools)
    for pool in pools:
        with contextlib.suppress(Exception):
            pool.close()


atexit.register(_close_live_pools)


class ModelPool:
    """Maintains a 1-deep background pre-warmed fresh model instance for zero-cold-start handoff."""

    def __init__(self, factory, prewarm=True):
        self._factory = factory
        self._prewarm = prewarm
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._standby = None
        self._warming = False
        self._warm_thread = None
        self._discarding = set()
        self._closed = False
        self._last_error = None
        with _live_pools_lock:
            _live_pools.add(self)
        if prewarm:
            self.prepare_next()

    @staticmethod
    def _prepare(model):
        warm = getattr(model, "warm", None)
        if callable(warm):
            warm()
            return
        start = getattr(model, "start", None)
        if callable(start):
            try:
                sig = inspect.signature(start)
                required = [
                    p for p in sig.parameters.values()
                    if p.default is inspect.Parameter.empty
                    and p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
                ]
                if not required:
                    start()
            except (ValueError, TypeError):
                start()

    @staticmethod
    def _alive(model):
        up = getattr(model, "up", None)
        if callable(up):
            try:
                if not up():
                    return False
            except Exception:
                return False
        return True

    @staticmethod
    def _safe_close(model):
        if model is None:
            return
        close = getattr(model, "close", None)
        if callable(close):
            with contextlib.suppress(Exception):
                close()

    def _create(self):
        model = self._factory()
        try:
            self._prepare(model)
        except Exception:
            self._safe_close(model)
            raise
        return model

    def prepare_next(self):
        """Warm a replacement once we know this session will be used."""
        with self._lock:
            if self._closed or self._warming or self._standby is not None:
                return
            self._warming = True
            t = threading.Thread(target=self._warm_worker, daemon=True)
            self._warm_thread = t
            t.start()

    def _warm_worker(self):
        model, err = None, None
        try:
            model = self._create()
        except Exception as exc:
            err = exc
        extra = None
        with self._lock:
            self._warming = False
            if self._warm_thread is threading.current_thread():
                self._warm_thread = None
            if err is not None:
                self._last_error = err
            elif self._closed or self._standby is not None or not self._alive(model):
                extra = model
            else:
                self._standby = model
                self._last_error = None
            self._cond.notify_all()
        if extra is not None:
            self._safe_close(extra)

    def acquire(self):
        """Use the standby if available. Demand-driven pools refill on prepare_next()."""
        stale = None
        with self._lock:
            if self._closed:
                raise Trouble("Model pool is closed.")
            while self._standby is None and self._warming and not self._closed:
                self._cond.wait()
            if self._closed:
                raise Trouble("Model pool is closed.")
            if self._standby is not None:
                candidate, self._standby = self._standby, None
                if self._alive(candidate):
                    model = candidate
                else:
                    stale = candidate
                    model = None
            else:
                model = None
        if stale is not None:
            self.discard(stale)
        if model is None:
            model = self._create()
            with self._lock:
                if self._closed:
                    self._safe_close(model)
                    raise Trouble("Model pool is closed.")
        if self._prewarm:
            self.prepare_next()
        return model

    def discard(self, model):
        """Close a used model cleanly on a background thread without blocking the caller."""
        if model is None:
            return

        def job():
            try:
                self._safe_close(model)
            finally:
                with self._lock:
                    self._discarding.discard(threading.current_thread())

        t = threading.Thread(target=job, daemon=True)
        with self._lock:
            self._discarding.add(t)
        t.start()

    def close(self):
        """Shut down the pool and any pre-warmed standby cleanly."""
        with self._lock:
            self._closed = True
            standby, self._standby = self._standby, None
            warm_thread = self._warm_thread
            discarding = list(self._discarding)
            self._cond.notify_all()
        self._safe_close(standby)
        me = threading.current_thread()
        if warm_thread and warm_thread is not me:
            warm_thread.join(timeout=2.0)
        with self._lock:
            leftover, self._standby = self._standby, None
            discarding.extend(t for t in self._discarding if t not in discarding)
        self._safe_close(leftover)
        for t in discarding:
            if t is not me:
                t.join(timeout=2.0)
        with _live_pools_lock:
            _live_pools.discard(self)
