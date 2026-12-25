"""Everything that can be changed, in one TOML file. The settings window writes the same file.

Speech recognition always runs on this machine, so [voice] offers local models only.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
import urllib.parse
from pathlib import Path

VERSION = "0.5.2"
path = Path(os.getenv("SOFTFALL_SETTINGS") or Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "softfall/settings.toml")
home = Path.home() / ".local/share/softfall"  # programs and models
STORES = (home / "models", Path.home() / ".local/share/parlar/models")  # Parlar keeps the same kind of models
speaker = home / "speaker.onnx"


def model(name):
    """A model file or folder such as "vad/silero_vad.onnx", wherever it is."""
    return next((d / name for d in STORES if (d / name).exists()), STORES[0] / name)


def speech():
    """The names of the speech models on this machine."""
    return sorted({f.parent.name for d in STORES for f in d.glob("stt/*/config.json")})


heard = speech()


def helper():
    """Computer Use Linux: the one a package or setup brought, which this version was tested with, or the one on the path."""
    mine = [Path("/usr/lib/softfall/bin/computer-use-linux")] * Path(__file__).is_relative_to("/usr/share") + [home / "bin/computer-use-linux"]
    return os.getenv("SOFTFALL_COMPUTER") or next((str(x) for x in mine if x.exists()), None) or shutil.which("computer-use-linux") or ""


data = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share")
people = data / "softfall/people"  # one voice print per person
memory = people.with_name("memory.txt")  # what the person asked it to remember, one line each
welcome = people.with_name("welcome")  # how often it has said hello, or "done"

MAC = sys.platform == "darwin"
# A desktop starts programs without the shell's own folders, and that is where the agents often are.
os.environ["PATH"] = ":".join(dict.fromkeys([f"{Path.home()}/.local/bin", *["/opt/homebrew/bin"] * MAC, *os.environ.get("PATH", "/usr/bin:/bin").split(":")]))

# An empty model means a quick one of that account.
DEFAULTS = {
    "planner": "claude",
    "claude": {"command": [], "model": "", "effort": "low"},
    "codex": {"model": "", "effort": "low"},
    "opencode": {"model": "", "effort": ""},
    "pi": {"model": "", "effort": "off"},
    "harness": {"command": [], "model": "", "effort": ""},
    "openai": {"url": "https://api.openai.com/v1", "model": "gpt-6-luna", "effort": "", "key_env": "", "key_cmd": [], "extra": {}},
    "anthropic": {"url": "https://api.anthropic.com/v1", "model": "claude-haiku-5-5", "effort": "low", "key_env": "", "key_cmd": [], "extra": {}},
    # Without an address it is the server that runs here, and without a model the one that server has loaded.
    "local": {
        "url": "", "model": "", "effort": "", "key_env": "", "key_cmd": [],
        "extra": {"temperature": 0, "chat_template_kwargs": {"enable_thinking": False}},
    },
    # Says pass or hold before the planner is asked. "same" is the cheapest model of the planner's
    # account, "systemone" a decision model behind a /v1/systemone address. "off" asks the planner every time.
    "decider": {"use": "same", "command": [], "url": "", "model": "", "effort": "", "key_env": "", "key_cmd": [], "extra": {}},
    "voice": {"model": next((v for v in heard if v.startswith("parakeet")), heard[0] if heard else "phonon-2"), "microphone": "", "pause": 0.55, "write_pause": 1.5, "threads": 6, "attention": "smart", "follow": 60.0, "match": 0.25},
    "behavior": {"see": True, "start_early": True, "ask": True, "safe_word": "", "ask_words": [], "ask_for": 8.0, "hold": 3.0, "yield_for": 0.9, "hold_words": [], "accept_requests": False, "pace": "balanced", "instructions": "", "watch_for": 60.0},
    "orb": {"position": "pointer", "captions": True},
}
PLANNERS = ("claude", "codex", "opencode", "pi", "harness", "openai", "anthropic", "local")
# Services that speak the OpenAI API, for the settings windows. Any other address works too.
APIS = {
    "OpenAI": "https://api.openai.com/v1", "OpenRouter": "https://openrouter.ai/api/v1", "Google Gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "Groq": "https://api.groq.com/openai/v1", "Mistral": "https://api.mistral.ai/v1", "xAI": "https://api.x.ai/v1", "DeepSeek": "https://api.deepseek.com/v1",
    "Cerebras": "https://api.cerebras.ai/v1", "Together": "https://api.together.ai/v1", "Fireworks": "https://api.fireworks.ai/inference/v1",
}
WHERE = {  # what leaves this machine with each planner
    "claude": "Requests and window pictures go to Anthropic.", "codex": "Requests and window pictures go to OpenAI.",
    "opencode": "Requests and window pictures go wherever this OpenCode model runs.", "pi": "Requests and window pictures go wherever this Pi model runs.",
    "harness": "Requests and window pictures go wherever this agent sends them.", "openai": "Requests and window pictures go to the address below.",
    "anthropic": "Requests and window pictures go to the address below.", "local": "Nothing leaves this machine, unless you give another address or pick a model that Ollama runs in its cloud.",
}
LOOP = ("127.0.0.1", "localhost", "::1")  # this machine
PACES = {"deliberate": 2.5, "balanced": 1.0, "fast": 0.45}  # how long its moves take
ATTENTION = ("smart", "name", "all")  # what it answers to: requests, only its name, or every word
EFFORTS = {  # what each one takes. The others pass on whatever is written there
    "claude": ("low", "medium", "high", "xhigh", "max"), "anthropic": ("low", "medium", "high", "xhigh", "max"),
    "codex": ("none", "minimal", "low", "medium", "high", "xhigh"), "pi": ("off", "minimal", "low", "medium", "high", "xhigh", "max"),
    "openai": ("none", "minimal", "low", "medium", "high", "xhigh"), "local": ("none", "low", "medium", "high"), "systemone": (),
    "opencode": ("none", "low", "medium", "high", "max"), "harness": ("none", "low", "medium", "high", "max"),
}
PLACES = ("pointer", "top", "top-left", "top-right", "bottom", "bottom-left", "bottom-right")
CHOICES = {"planner": PLANNERS, "decider.use": ("same", "systemone", "off", *PLANNERS), "voice.attention": ATTENTION, "behavior.pace": tuple(PACES), "orb.position": PLACES,
           "claude.effort": ("", *EFFORTS["claude"]), "pi.effort": ("", *EFFORTS["pi"])}
# The least and the most that make sense. The settings windows show a smaller part of it.
RANGES = {
    "voice.pause": (0.1, 5), "voice.write_pause": (0, 60), "voice.threads": (1, 256), "voice.follow": (0, 86400), "voice.match": (0, 1),
    "behavior.ask_for": (2, 600), "behavior.hold": (0, 600), "behavior.yield_for": (0, 600), "behavior.watch_for": (0.1, 10080),
}

UNSAFE = {"yeah", "yep", "ok", "okay", "no", "stop", "cancel", "wait", "pause", "never mind", "nevermind", "hold on"}  # noise is often heard as "yeah"


class Wrong(Exception):
    """The file says something Softfall cannot use. The text is for the user."""


def load():
    return parse(path.read_text() if path.exists() else "")


def parse(text):
    """The settings in this text, with the defaults for what it leaves out. Wrong says what cannot be used, and why."""
    try:
        mine = tomllib.loads(text)
    except tomllib.TOMLDecodeError as err:
        raise Wrong(f"settings.toml: {err}") from None
    out = {}
    for name, default in DEFAULTS.items():
        got = mine.pop(name, default)
        check(name, default, got)
        if isinstance(default, dict):
            for key, value in got.items():
                if key not in default:
                    raise Wrong(f"settings.toml: there is no “{key}” in [{name}].")
                check(f"{name}.{key}", default[key], value)
            got = {**default, **got}
        out[name] = got
    if mine:
        raise Wrong(f"settings.toml: there is no setting “{next(iter(mine))}”.")
    return out


def check(name, default, got):
    number = isinstance(default, (int, float)) and not isinstance(default, bool)
    fits = isinstance(got, (int, float)) and not isinstance(got, bool) if number else isinstance(got, type(default))
    if not fits:
        kind = "a number" if number else {bool: "true or false", str: "text", list: "a list", dict: "a table"}[type(default)]
        raise Wrong(f"{name} must be {kind}.")
    if name in CHOICES and got not in CHOICES[name]:
        raise Wrong(f"{name} can be {', '.join(x or 'empty' for x in CHOICES[name])}, not “{got}”.")
    if name in RANGES and not RANGES[name][0] <= got <= RANGES[name][1]:
        raise Wrong(f"{name} goes from {RANGES[name][0]} to {RANGES[name][1]}, not {got}.")
    if isinstance(default, list) and not all(isinstance(x, str) for x in got):
        raise Wrong(f"{name} must be a list of words.")
    if name.endswith(".url") and got and not address(got):
        raise Wrong(f"“{got}” is not an address. It begins with https://, or http:// for this machine.")
    if name == "behavior.safe_word" and got.strip(" .!?,").casefold() in UNSAFE:
        raise Wrong("That safe word is taken or too easy to mishear. Choose another.")


def address(url):
    try:
        at = urllib.parse.urlsplit(url)
        return at.scheme in ("http", "https") and bool(at.hostname) and (at.port or 1) > 0 and not re.search(r"\s", url)
    except ValueError:
        return False


def save(name, value):
    """Change one setting ("planner" or "voice.pause") and leave the rest of the file, comments included, as it is.

    What Softfall could not use is refused, and the file stays as it was.
    """
    table, _, key = name.rpartition(".")
    default = (DEFAULTS[table] if table else DEFAULTS)[key]
    check(name, default, value)
    line = f"{key} = {toml(value)}"
    lines = path.read_text().splitlines() if path.exists() else []
    start = 0 if not table else next((i + 1 for i, x in enumerate(lines) if re.fullmatch(rf"\s*\[{table}\]\s*(#.*)?", x)), None)
    if start is None:
        lines += [""] * bool(lines) + [f"[{table}]", line]
    else:
        end = next((i for i in range(start, len(lines)) if re.match(r"\s*\[", lines[i])), len(lines))
        at = next((i for i in range(start, end) if re.match(rf"\s*{key}\s*=", lines[i])), None)
        if at is None:
            while end > start and not lines[end - 1].strip():
                end -= 1
            lines.insert(end, line)
            if not table and end + 1 < len(lines) and lines[end + 1].strip():
                lines.insert(end + 1, "")
        else:
            lines[at] = line
    text = "\n".join(lines) + "\n"
    try:
        got = tomllib.loads(text)
        if (got[table] if table else got)[key] != value:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise Wrong("Softfall could not change settings.toml safely. Please edit it by hand.") from None
    write(text)


def move(name, url):
    """Another address for "openai" or "local". The model, the key and the extras of the old one do not go there."""
    now, first = load()[name], DEFAULTS[name]
    if url == now["url"]:
        return
    save(f"{name}.url", url)
    for key, value in {**first, "model": first["model"] if url == first["url"] else ""}.items():
        if key != "url" and now[key] != value:
            save(f"{name}.{key}", value)


def toml(value):
    if isinstance(value, dict):
        return "{" + ", ".join(f"{json.dumps(k, ensure_ascii=False)} = {toml(v)}" for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(map(toml, value)) + "]"
    return json.dumps(value, ensure_ascii=False)


def write(text):
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_suffix(".new")
    new.write_text(text)
    new.replace(path)


def reset():
    """Every setting back to its default. The old file stays beside it."""
    if path.exists():
        path.replace(path.with_suffix(".toml.old"))


# ---- what it remembers

def memories():
    return memory.read_text().splitlines() if memory.exists() else []


def remember(lines):
    """Keep these lines and nothing else."""
    memory.parent.mkdir(parents=True, exist_ok=True)
    new = memory.with_suffix(".new")
    new.touch(mode=0o600)
    new.write_text("".join(line + "\n" for line in lines[-100:]))
    new.replace(memory)


# ---- API keys stay in the keyring, one per host, and never in the file

def account(conf):
    return urllib.parse.urlsplit(conf["url"]).hostname or ""


def key(conf):
    if conf["key_env"]:
        return os.getenv(conf["key_env"], "")
    mine = ["security", "find-generic-password", "-s", "softfall", "-a", account(conf), "-w"] if MAC else ["secret-tool", "lookup", "service", "softfall", "account", account(conf)]
    cmd = conf["key_cmd"] or mine
    try:
        return subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=20).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def save_key(conf, secret):
    host = account(conf)
    if not host:
        return False
    if MAC:
        # Through stdin, so the key is never on a command line. It takes quoted words, so a key with a quote in it is refused.
        if re.search(r"[\s\"'\\]", secret):
            return False
        line = f'add-generic-password -U -s softfall -a "{host}" -w "{secret}"\n'
        return subprocess.run(["security", "-i"], check=False, input=line, text=True, capture_output=True, timeout=60).returncode == 0
    cmd = ["secret-tool", "store", f"--label=Softfall key for {host}", "service", "softfall", "account", host]
    return subprocess.run(cmd, check=False, input=secret, text=True, capture_output=True, timeout=60).returncode == 0
