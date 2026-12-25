"""Every way to reach a planner. Each takes a message and yields the answer line by line.

Claude Code, Codex, OpenCode and Pi use the login they already have. They are started
without tools, ahead of time, so nobody waits for them to load. The rest is plain HTTP.
"""

import concurrent.futures
import contextlib
import http.client
import json
import math
import os
import queue
import re
import shutil
import signal
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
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


class Refused(Trouble):
    """The server did not like this request."""


def claude_content(message, picture):
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": picture}}
    return [{"type": "text", "text": message}] + [image] * bool(picture)


class Model:
    SILENT = 120  # seconds without a sign of life before a request is given up

    def __init__(self, name, conf, system):
        self.name, self.conf, self.system = NAMES[name], conf, system
        self.events, self.open_turn = queue.Queue(), False
        self.came = ""  # what arrived of the answer and was not handed out yet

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

    def start(self, cmd, **env):
        home.mkdir(parents=True, exist_ok=True)
        try:
            self.proc = subprocess.Popen(
                cmd, cwd=home, env={**os.environ, **env}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                start_new_session=True,  # so that close() reaches what it starts itself
            )
        except OSError:
            raise Trouble(f"{self.name} isn’t installed.") from None
        threading.Thread(target=self.listen, daemon=True).start()

    def listen(self):
        for line in self.proc.stdout:
            if line.startswith("{"):
                with contextlib.suppress(ValueError):  # a line of its log
                    self.events.put(json.loads(line))
        self.events.put(Trouble(self.name + " stopped. Check that you are logged in."))

    def write(self, **msg):
        try:
            print(json.dumps(msg), file=self.proc.stdin, flush=True)
        except OSError:
            raise Trouble(self.name + " stopped. Check that you are logged in.") from None

    def refuse(self):
        """It was told to answer in words. If it reaches for a tool, it goes."""
        self.close()
        raise Trouble(f"{self.name} tried to use its own tools, so I stopped it.")

    def up(self):
        return self.proc.poll() is None

    def close(self):
        with contextlib.suppress(OSError):
            os.killpg(self.proc.pid, signal.SIGKILL)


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


class Codex(Rpc):
    OFF = ("shell_tool", "unified_exec", "apps", "plugins", "memories", "multi_agent", "collaboration_modes", "goals", "code_mode_host",
           "browser_use", "computer_use", "in_app_browser", "image_generation", "view_image", "tool_suggest", "sleep_tool", "hooks")
    WORDS = ("userMessage", "agentMessage", "reasoning")

    def __init__(self, *args):
        super().__init__(*args)
        self.thread = None
        self.start(["codex", "app-server", *(x for f in self.OFF for x in ("--disable", f)), "-c", 'web_search="disabled"', "-c", "notify=[]"])
        self.hello = self.request("initialize", clientInfo={"name": "softfall", "version": settings.VERSION})

    def models(self, alive=lambda: None):
        self.reply(self.hello, alive)
        self.write(method="initialized", params={})
        self.listed = sorted(self.reply(self.request("model/list"), alive)["data"], key=lambda m: not m["isDefault"])
        return [m["model"] for m in self.listed]

    def pick(self, names):
        return self.conf["model"] or next((n for n in names if SMALL.search(n)), names[0] if names else None)

    def ready(self, alive):
        if self.thread:
            return
        model = self.pick(self.models(alive))
        servers = self.reply(self.request("config/read"), alive)["config"].get("mcp_servers") or {}
        self.thread = self.reply(self.request(
            "thread/start", cwd=str(home), ephemeral=True, approvalPolicy="never", sandbox="read-only", model=model,
            baseInstructions=self.system, config={f"mcp_servers.{s}.enabled": False for s in servers},
        ), alive)["thread"]["id"]

    def send(self, message, picture):
        parts = [{"type": "text", "text": message}] + ([{"type": "image", "url": JPEG + picture}] if picture else [])
        more = {"effort": self.conf["effort"]} if self.conf["effort"] else {}
        self.request("turn/start", threadId=self.thread, input=parts, **more)

    def read(self, e):
        p = e.get("params") or {}
        match e.get("method"):
            case "item/agentMessage/delta":
                return p["delta"]
            case "item/started" if p["item"]["type"] not in self.WORDS:
                self.refuse()
            case "error" if not p.get("willRetry"):
                raise Trouble(f"Codex: {p['error']['message'][:160]}")
            case "turn/completed":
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
        self.hello = self.request("initialize", protocolVersion=1, clientCapabilities={}, clientInfo={"name": "softfall", "version": settings.VERSION})

    def launch(self):
        if not self.conf["command"]:
            raise Trouble("Set the command of your agent in settings, for example qwen --acp.")
        self.name = Path(self.conf["command"][0]).name
        quiet = ["--chat-recording=false"] if self.name == "qwen" and not any(x.startswith("--chat-recording") for x in self.conf["command"]) else []
        self.start([os.path.expanduser(x) for x in self.conf["command"]] + quiet)  # Qwen Code would keep every question on disk

    def open(self, alive=lambda: None):
        self.can = (self.reply(self.hello, alive) or {}).get("agentCapabilities") or {}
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


class OpenCode(Harness):
    """With an agent of its own that may do nothing, so a tool it tries is refused and only a finished one ends it."""

    MODE, ENDED = "softfall", ("completed",)

    def launch(self):
        agent = {"mode": "primary", "prompt": self.system, "permission": {"*": "deny"}}
        conf = {"permission": {"*": "deny"}, "agent": {"softfall": agent}, "default_agent": "softfall"}
        self.start(["opencode", "acp"], OPENCODE_CONFIG_CONTENT=json.dumps(conf))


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
            return new["delta"] if new["type"] == "text_delta" else ""
        if e["type"] == "message_end" and e["message"].get("stopReason") == "error":
            raise Trouble(f"Pi: {str(e['message'].get('errorMessage'))[:160]}")
        if e["type"] == "response" and not e.get("success", True):
            raise Trouble(f"Pi: {str(e.get('error'))[:160]}")
        return None if e["type"] == "agent_end" else ""


class Http(Model):
    LAST = re.compile(rb'\[DONE\]|message_stop|"finish_reason": ?"|"error"')  # how a whole answer ends

    def __init__(self, *args):
        super().__init__(*args)
        self.messages, self.secret, self.closed, self.blind = [], None, False, False
        self.reads_only = False  # it said that it takes no pictures
        self.seen = None  # the newest picture, and which message brought it

    def headers(self):
        if self.secret is None:
            self.secret = settings.key(self.conf)
        url = self.conf["url"]
        if self.secret and not url.startswith("https://") and settings.account(self.conf) not in settings.LOOP:
            raise Trouble("I only send a key over https.")
        return {"Content-Type": "application/json", **(self.auth(self.secret) if self.secret else {})}

    def open(self, path, body=None, **headers):
        data = body if isinstance(body, bytes) else json.dumps(body).encode() if body else None
        req = urllib.request.Request(self.conf["url"].rstrip("/") + path, data, self.headers() | headers)
        try:
            return (near if settings.account(self.conf) in settings.LOOP else direct).open(req, timeout=60)
        except urllib.error.HTTPError as err:
            if err.code in (401, 403):
                raise Trouble(f"{self.name} refused the key." if self.secret else f"{self.name} needs a key. Add it in settings.") from None
            why = f"{self.name} answered {err.code}: {err.read(300).decode(errors='replace')[:160]}"
            if err.code in (408, 429, 502, 503, 504, 529):
                raise Trouble(why) from None  # busy or out of credit, which says nothing about the picture
            raise Refused(why) from None
        except (OSError, http.client.HTTPException):
            raise Trouble(f"I can’t reach {settings.account(self.conf)}.") from None

    def ask(self, message, alive, picture=None):
        self.events = queue.Queue()  # an answer nobody waits for any more goes nowhere
        self.open_turn = False
        yield from super().ask(message, alive, picture)

    def send(self, message, picture):
        self.messages += [{"role": "user", "content": message}, {"role": "assistant", "content": ""}]
        # Only the newest picture is worth sending again. It stays with its message when nothing changed since.
        plain, seen = self.messages[:-1], None
        if picture:
            self.seen = len(plain) - 1, picture
        if self.seen and not self.blind:
            at, picture = self.seen
            seen = [*plain[:at], {"role": "user", "content": self.content(plain[at]["content"], picture)}, *plain[at + 1:]]
        threading.Thread(target=self.fetch, args=(self.events, plain, seen), daemon=True).start()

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

    def fetch(self, events, plain, seen):
        try:
            whole = False
            with self.answer_to(plain, seen) as res:
                for raw in res:
                    if self.closed or events is not self.events:
                        return
                    whole = whole or bool(self.LAST.search(raw))
                    if raw.startswith(b"data:") and b"[DONE]" not in raw:
                        events.put(json.loads(raw[5:]))
            events.put({"end": True} if whole else Trouble(f"{self.name} broke off."))
        except Trouble as err:
            events.put(err)
        except (OSError, ValueError, http.client.HTTPException):
            events.put(Trouble(f"{self.name} broke off."))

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
                return talkers(json.load(res)["data"])
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
            raise Trouble(f"{settings.account(self.conf)} does not list its models. Type the name instead.") from None

    def close(self):
        self.closed = True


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
        kind, state = message.split(": ", 1)
        what, state = state.split("\n\n", 1) if kind == "WAIT FOR" else ("", state)
        ask, yes, no = self.ASK[kind]
        question = {"type": "choice", "instructions": ask.format(what), "criteria": {"pass": yes, "hold": no}}
        body = {**({"model": self.conf["model"]} if self.conf["model"] else {}), "state": state, "questions": {"next": question}, **self.conf["extra"]}
        self.events = queue.Queue()
        threading.Thread(target=self.fetch_answer, args=(self.events, body), daemon=True).start()
        yield self.next(alive)

    def fetch_answer(self, events, body):
        try:
            with self.open("/systemone", body) as res:
                word = json.load(res)["answers"]["next"]["choice"]
            if word not in ("pass", "hold"):
                raise ValueError
            events.put(word)
        except Trouble as err:
            events.put(err)
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
            events.put(Trouble(f"{self.name} gave no answer I can read."))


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
        with near.open(urllib.request.Request(at, headers={"Authorization": "Bearer " + secret} if secret else {}), timeout=1.5) as res:
            return json.loads(res.read(8_000_000))

    try:
        listed = get(url + "/models")["data"] or []  # Ollama without a model says null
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


def servers():
    """Every model server that answers on this machine."""
    with concurrent.futures.ThreadPoolExecutor(len(PORTS)) as pool:
        return [s for s in pool.map(lambda port: look(f"http://127.0.0.1:{port}{PATHS.get(port, '/v1')}"), PORTS) if s]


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
        secret = secret if conf["url"].startswith("https://") or settings.account(conf) in settings.LOOP else ""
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
NONE = "There is no model on this computer yet. Install Claude Code, Codex, OpenCode or Pi, start Ollama or LM Studio, or add an API key in settings."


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


def picked(conf):
    """The settings with "auto" replaced by the first model that is here. It stays "auto" when there is none.

    An API key that lies around is never used without being chosen, because it costs money.
    """
    if conf["planner"] != "auto":
        return conf
    conf = {**conf, "auto": conf["harness"]}  # so that again() can look once more
    here = [n for n, program in LOGINS.items() if shutil.which(program)]
    if name := next((n for n in here if conf[n].get("command") or signed_in(n)), None):
        return {**conf, "planner": name}
    if any(s["model"] for s in servers()):
        return {**conf, "planner": "local"}
    if other := next(iter(agents().values()), None):
        return {**conf, "planner": "harness", "harness": {**conf["harness"], "command": other}}
    return {**conf, "planner": here[0]} if here else conf  # it will say that nobody is logged in


def kept(conf, old):
    """Changed settings with the choice made before. Looking for servers takes a moment, and whoever listens cannot wait for it."""
    if conf["planner"] != "auto" or not old or "auto" not in old or old["planner"] == "auto":
        return conf
    command = {"command": old["harness"]["command"]} if old["planner"] == "harness" else {}
    return {**conf, "auto": conf["harness"], "planner": old["planner"], "harness": {**conf["harness"], **command}}


def again(conf):
    """The same choice made anew: a server may have stopped since, or somebody logged in."""
    return picked({**{k: v for k, v in conf.items() if k != "auto"}, "planner": "auto", "harness": conf["auto"]} if "auto" in conf else conf)


def make(conf, system):
    conf = picked(conf)
    name = conf["planner"]
    if name == "auto":
        raise Trouble(NONE)
    return KINDS[name](name, conf[name], system)


def connect(conf, system):
    model = make(conf, system)
    model.warm()
    return model


def available(conf):
    """The models this account offers, for the settings window."""
    conf = picked(conf)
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
