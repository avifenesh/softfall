"""Everything that can be changed, in one TOML file. The settings window writes the same file.

A model on this machine always hears first. [speech] can name another one that reads a finished sentence again.
"""

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
import urllib.parse
from pathlib import Path

from intent import norm, refuses

VERSION = "0.8.0"
path = Path(os.getenv("SOFTFALL_SETTINGS") or Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "softfall/settings.toml")
home = Path.home() / ".local/share/softfall"  # programs and models
STORES = (home / "models", Path.home() / ".local/share/parlar/models")  # Parlar keeps the same kind of models
speaker = home / "speaker.onnx"
SPEECH_PRE_ROLL = 0.35  # seconds retained while the detector confirms an onset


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
# A desktop starts programs without the shell's own folders, and that is where the agents often are. The installers of OpenCode, Bun
# and Pi have folders of their own, and Node.js puts npm's programs in /usr/local/bin on a Mac. Those come last: what is found without them stays.
os.environ["PATH"] = ":".join(dict.fromkeys([
    f"{Path.home()}/.local/bin", *["/opt/homebrew/bin"] * MAC, *os.environ.get("PATH", "/usr/bin:/bin").split(":"),
    *(f"{Path.home()}/{x}/bin" for x in (".opencode", ".bun", ".pi/agent")), *["/usr/local/bin"] * MAC]))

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
    # Reads a finished sentence once more, after the model on this machine heard it. "here" leaves it at that.
    "speech": {"use": "here", "command": [], "url": "https://api.openai.com/v1", "model": "", "language": "", "wait": 4.0, "key_env": "", "key_cmd": []},
    "voice": {"model": next((v for v in heard if v.startswith("parakeet")), heard[0] if heard else "phonon-2"), "microphone": "", "pause": 0.55, "write_pause": 1.5, "threads": 6, "attention": "smart", "follow": 60.0, "match": 0.25},
    "behavior": {"see": True, "start_early": True, "ask": True, "safe_word": "", "ask_words": [], "ask_for": 8.0, "hold": 3.0, "yield_for": 0.9, "hold_words": [], "accept_requests": False, "pace": "balanced", "instructions": "", "watch_for": 60.0},
    "orb": {"position": "pointer", "captions": True},
}
PLANNERS = ("claude", "codex", "opencode", "pi", "harness", "openai", "anthropic", "local")
# Services by the API they speak, for the settings windows. Any other address works too.
APIS = {
    "OpenAI": "https://api.openai.com/v1", "OpenRouter": "https://openrouter.ai/api/v1", "Google Gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "Groq": "https://api.groq.com/openai/v1", "Mistral": "https://api.mistral.ai/v1", "xAI": "https://api.x.ai/v1", "DeepSeek": "https://api.deepseek.com/v1",
    "Cerebras": "https://api.cerebras.ai/v1", "Together": "https://api.together.ai/v1", "Fireworks": "https://api.fireworks.ai/inference/v1",
    "Z.ai": "https://api.z.ai/api/paas/v4", "Kimi": "https://api.moonshot.ai/v1", "Qwen": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "MiniMax": "https://api.minimax.io/v1",
    "Hugging Face": "https://router.huggingface.co/v1", "NVIDIA": "https://integrate.api.nvidia.com/v1", "SambaNova": "https://api.sambanova.ai/v1",
    "Nebius": "https://api.tokenfactory.nebius.com/v1", "Vercel": "https://ai-gateway.vercel.sh/v1", "Ollama Cloud": "https://ollama.com/v1",
}
MESSAGES = {  # the same for the Anthropic API
    "Anthropic": "https://api.anthropic.com/v1", "Z.ai": "https://api.z.ai/api/anthropic/v1", "DeepSeek": "https://api.deepseek.com/anthropic/v1", "Kimi": "https://api.moonshot.ai/anthropic/v1",
    "MiniMax": "https://api.minimax.io/anthropic/v1", "OpenRouter": "https://openrouter.ai/api/v1", "Qwen": "https://dashscope-intl.aliyuncs.com/apps/anthropic/v1",
}
SPEECHES = {  # and for speech, with a model to begin with
    "OpenAI": ("https://api.openai.com/v1", "gpt-transcribe"), "Groq": ("https://api.groq.com/openai/v1", "whisper-large-v3-turbo"), "Mistral": ("https://api.mistral.ai/v1", "voxtral-mini-transcribe-3-1"),
    "Together": ("https://api.together.ai/v1", "openai/whisper-large-v3"), "DeepInfra": ("https://api.deepinfra.com/v1/openai", "openai/whisper-large-v3"), "OpenRouter": ("https://openrouter.ai/api/v1", ""),
}
KEYS = {  # by host: the variable its own guide names, and the page that makes a key
    "api.openai.com": ("OPENAI_API_KEY", "https://platform.openai.com/api-keys"), "openrouter.ai": ("OPENROUTER_API_KEY", "https://openrouter.ai/keys"),
    "generativelanguage.googleapis.com": ("GEMINI_API_KEY", "https://aistudio.google.com/apikey"), "api.groq.com": ("GROQ_API_KEY", "https://console.groq.com/keys"),
    "api.mistral.ai": ("MISTRAL_API_KEY", "https://console.mistral.ai/api-keys"), "api.x.ai": ("XAI_API_KEY", "https://console.x.ai/team/default/api-keys"),
    "api.deepseek.com": ("DEEPSEEK_API_KEY", "https://platform.deepseek.com/api_keys"), "api.cerebras.ai": ("CEREBRAS_API_KEY", "https://cloud.cerebras.ai"),
    "api.together.ai": ("TOGETHER_API_KEY", "https://api.together.ai/settings/projects/~current/api-keys"), "api.fireworks.ai": ("FIREWORKS_API_KEY", "https://app.fireworks.ai/settings/users/api-keys"),
    "api.z.ai": ("ZAI_API_KEY", "https://z.ai/manage-apikey/apikey-list"), "api.moonshot.ai": ("MOONSHOT_API_KEY", "https://platform.kimi.ai/console/api-keys"),
    "dashscope-intl.aliyuncs.com": ("DASHSCOPE_API_KEY", "https://modelstudio.console.alibabacloud.com/ap-southeast-1/settings/api-key"),
    "api.minimax.io": ("MINIMAX_API_KEY", "https://platform.minimax.io/user-center/basic-information/interface-key"), "router.huggingface.co": ("HF_TOKEN", "https://huggingface.co/settings/tokens"),
    "integrate.api.nvidia.com": ("NVIDIA_API_KEY", "https://build.nvidia.com/settings"), "api.sambanova.ai": ("SAMBANOVA_API_KEY", "https://cloud.sambanova.ai/apis"),
    "api.tokenfactory.nebius.com": ("NEBIUS_API_KEY", "https://tokenfactory.nebius.com/project/api-keys"), "ai-gateway.vercel.sh": ("AI_GATEWAY_API_KEY", "https://vercel.com/docs/ai-gateway"),
    "ollama.com": ("OLLAMA_API_KEY", "https://ollama.com/settings/keys"), "api.anthropic.com": ("ANTHROPIC_API_KEY", "https://platform.claude.com/keys/api-keys"),
    "api.deepinfra.com": ("DEEPINFRA_API_KEY", "https://deepinfra.com/dash/api_keys"),
}
# Agents that speak the Agent Client Protocol by themselves, and how each is started.
AGENTS = {
    "Antigravity": ["agy", "acp"], "Qwen Code": ["qwen", "--acp"], "GitHub Copilot": ["copilot", "--acp"], "Gemini CLI": ["gemini", "--acp"], "Kimi Code": ["kimi", "acp"], "Goose": ["goose", "acp"],
    "Grok Build": ["grok", "agent", "stdio"], "Mistral Vibe": ["vibe-acp"], "Kiro": ["kiro-cli", "acp"], "Cline": ["cline", "--acp"], "Junie": ["junie", "--acp", "true"], "Auggie": ["auggie", "--acp"],
    "Droid": ["droid", "exec", "--output-format", "acp"], "Crush": ["crush", "acp"], "Hermes": ["hermes", "acp"],
}
SPEAKERS = ("here", "codex", "gemini", "harness", "openai")  # who may turn a finished sentence into words
STAYS = " The model on this computer still hears everything first. Only a finished sentence that is for Softfall is read again, never a plain order such as “scroll down”, and never a stranger’s once it knows your voice. For a while after a request everything you say counts as for Softfall. Longer requests start when your sentence ends, not while you still talk."
HEARD = {  # and with each of those
    "here": "The model on this computer hears you and that is all. Your voice never leaves it.",
    "codex": "Goes to OpenAI through the login Codex already has. Takes about 2 to 3 seconds a sentence." + STAYS,
    "gemini": "Goes to Google through the login Antigravity already has. The slowest of these, so give it more time below." + STAYS,
    "openai": "Goes to the address below. That can be a server of your own." + STAYS,
    "harness": "Goes to the agent you name, and to whoever it asks. It has to take sound." + STAYS,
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
CHOICES = {"planner": PLANNERS, "speech.use": SPEAKERS, "decider.use": ("same", "systemone", "off", *PLANNERS), "voice.attention": ATTENTION, "behavior.pace": tuple(PACES), "orb.position": PLACES,
           "claude.effort": ("", *EFFORTS["claude"]), "pi.effort": ("", *EFFORTS["pi"])}
# The least and the most that make sense. The settings windows show a smaller part of it.
RANGES = {
    "speech.wait": (1, 30), "voice.pause": (0.1, 5), "voice.write_pause": (0, 60), "voice.threads": (1, 256), "voice.follow": (0, 86400), "voice.match": (0, 1),
    "behavior.ask_for": (2, 600), "behavior.hold": (0, 600), "behavior.yield_for": (0, 600), "behavior.watch_for": (0.1, 10080),
}

UNSAFE = {"yeah", "yep", "ok", "okay", "pause"}  # noise is often heard as "yeah"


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
    if mine.get("planner") == "auto":  # 0.7.0 wrote this. A model nobody chose is no reason to refuse the rest
        del mine["planner"]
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


BAD_HOST = re.compile(r"^-|[\s\"'\\\x00-\x1f\x7f]")
BAD_SECRET = re.compile(r"[\s\"'\\\x00-\x1f\x7f]")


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
    if name == "behavior.safe_word" and got:
        word = norm(got)
        if not word or not any(ch.isalnum() for ch in word) or word in UNSAFE or refuses(got, True):
            raise Wrong("That safe word is taken or too easy to mishear. Choose another.")


def address(url):
    try:
        if not url or "\\" in url or re.search(r"[\s\x00-\x1f\x7f]", url):
            return False
        at = urllib.parse.urlsplit(url)
        host = (at.hostname or "").lower()
        return (
            at.scheme in ("http", "https")
            and bool(host)
            and (at.scheme == "https" or host in LOOP)
            and at.username is None
            and at.password is None
            and "@" not in at.netloc
            and (at.port or 1) > 0
            and not BAD_HOST.search(host)
        )
    except ValueError:
        return False


def parses(text):
    try:
        tomllib.loads(text)
        return True
    except tomllib.TOMLDecodeError:
        return False


def _parsed(part):
    try:
        return tomllib.loads(part)
    except tomllib.TOMLDecodeError:
        return None


def _table_header(part, table):
    if not re.match(r"\s*\[", part) or re.match(r"\s*\[\[", part):
        return False
    return _parsed(part) == {table: {}}


def _subtable(part, table, key):
    if not re.match(r"\s*\[", part):
        return False
    got = _parsed(part)
    return isinstance(got, dict) and isinstance(got.get(table), dict) and key in got[table]


def _key_sets(part, key):
    if not part.strip() or re.match(r"\s*[#\[]", part):
        return False
    got = _parsed(part)
    return isinstance(got, dict) and key in got


def _strip_subtables(lines, table, key):
    out, i, removed = [], 0, False
    while i < len(lines):
        if _subtable(lines[i], table, key):
            removed = True
            j = next((k for k in range(i + 1, len(lines)) if re.match(r"\s*\[", lines[k])), len(lines))
            keep = j
            if j < len(lines):
                while keep > i + 1 and lines[keep - 1].lstrip().startswith("#"):
                    keep -= 1
                if keep < j and (keep <= i + 1 or lines[keep - 1].strip()):
                    keep = j
            out.extend(lines[keep:j])
            i = j
            continue
        out.append(lines[i])
        i += 1
    if removed:
        clean = []
        for x in out:
            if not x.strip() and (not clean or not clean[-1].strip()):
                continue
            clean.append(x)
        while clean and not clean[-1].strip():
            clean.pop()
        out = clean
    return out


def parts(lines):
    """The same lines, with a value that takes several of them in one piece. What is inside a long text is no setting."""
    out, i = [], 0
    while i < len(lines):
        end = i + 1
        if "=" in lines[i] and not re.match(r"\s*[#\[]", lines[i]):
            end = next((j for j in range(i + 1, len(lines) + 1) if parses("\n".join(lines[i:j]))), end)
        out.append("\n".join(lines[i:end]))
        i = end
    return out


def remark(line):
    """The comment behind a value. A # inside a text is none."""
    at = next((i for i, ch in enumerate(line) if ch == "#" and parses(line[:i])), None)
    return "" if at is None else "  " + line[at:]


def save(name, value):
    """Change one setting ("planner" or "voice.pause") and leave the rest of the file, comments included, as it is.

    What Softfall could not use is refused, and the file stays as it was.
    """
    table, _, key = name.rpartition(".")
    default = (DEFAULTS[table] if table else DEFAULTS)[key]
    check(name, default, value)
    line = f"{key} = {toml(value)}"
    lines = path.read_text().removesuffix("\n").split("\n") if path.exists() else []
    lines = parts(lines) if any(lines) else []
    if table:
        lines = _strip_subtables(lines, table, key)
        first = next((i for i, x in enumerate(lines) if re.match(r"\s*\[", x)), len(lines))
        lines = [
            x for i, x in enumerate(lines)
            if i >= first or not (_key_sets(x, table) and isinstance((p := _parsed(x)).get(table), dict) and list(p[table]) == [key])
        ]
    start = 0 if not table else next((i + 1 for i, x in enumerate(lines) if _table_header(x, table)), None)
    if start is None:
        lines += [""] * bool(lines) + [f"[{table}]", line]
    else:
        end = next((i for i in range(start, len(lines)) if re.match(r"\s*\[", lines[i])), len(lines))
        hits = [i for i in range(start, end) if _key_sets(lines[i], key)]
        at = hits[0] if hits else None
        told = next((i for i in range(start, end) if re.match(rf"#\s*{key}\s*=", lines[i])), None)
        if at is None and told is not None:
            lines.insert(told + 1, line)  # below the line that shows its default
        elif at is None:
            if end < len(lines):
                k = end
                while k > start and lines[k - 1].lstrip().startswith("#"):
                    k -= 1
                if k < end and k > start and not lines[k - 1].strip():
                    end = k
            while end > start and not lines[end - 1].strip():
                end -= 1
            lines.insert(end, line)
            if not table and end + 1 < len(lines) and lines[end + 1].strip():
                lines.insert(end + 1, "")
        else:
            note = remark(lines[at]) if re.match(rf"\s*{re.escape(key)}\s*=", lines[at]) else ""
            lines[at] = line + note
            for dup in reversed(hits[1:]):
                del lines[dup]
    text = "\n".join(lines) + "\n"
    try:
        got = tomllib.loads(text)
        if (got[table] if table else got)[key] != value:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise Wrong("Softfall could not change settings.toml safely. Please edit it by hand.") from None
    write(text)


def move(name, url):
    """Another address for a service. The model, the key and the extras of the old one do not go there."""
    now, first = load()[name], DEFAULTS[name]
    if url == now["url"]:
        return
    save(f"{name}.url", url)
    for key, value in {**first, "model": first["model"] if url == first["url"] else ""}.items():
        if key in ("model", "effort", "key_env", "key_cmd", "extra") and now[key] != value:
            save(f"{name}.{key}", value)


def toml(value):
    if isinstance(value, dict):
        return "{" + ", ".join(f"{json.dumps(k, ensure_ascii=False)} = {toml(v)}" for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(map(toml, value)) + "]"
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def write(text):
    path.parent.mkdir(parents=True, exist_ok=True)
    real = path.resolve()  # a link to a file elsewhere stays a link
    new = real.with_suffix(".new")
    new.unlink(missing_ok=True)
    new.touch(mode=0o600)
    new.chmod(real.stat().st_mode & 0o777 if real.exists() else 0o600)
    new.write_text(text)
    new.replace(real)


def reset():
    """Every setting back to its default. The old file stays beside it."""
    if path.exists():
        path.replace(path.with_suffix(".toml.old"))


# ---- the same file with everything explained

NOTES = {
    "planner": "Who works out what plain commands do not cover: claude, codex, opencode, pi, harness, openai, anthropic or local.\nSoftfall never changes it by itself. Settings and softfall doctor show which ones are on this computer.",
    "claude": "Claude Code, with the login it has.",
    "claude.command": "Another way to start it, such as a script that points it at a compatible provider: [\"my-claude\"]",
    "claude.model": "haiku, sonnet, opus, or a full name. Empty means sonnet.",
    "claude.effort": "How long it thinks: low, medium, high, xhigh or max. More is slower.",
    "codex": "Codex, with your ChatGPT login.",
    "codex.model": "Empty means the quickest one your login offers.",
    "codex.effort": "none, minimal, low, medium, high or xhigh.",
    "opencode": "OpenCode, with the login it has.",
    "opencode.model": "Empty means the one OpenCode is set to.",
    "opencode.effort": "none, low, medium, high or max. Empty means its own.",
    "pi": "Pi, with the login it has.",
    "pi.model": "Empty means the one Pi is set to.",
    "pi.effort": "off, minimal, low, medium, high, xhigh or max.",
    "harness": "Any other agent that speaks the Agent Client Protocol.",
    "harness.command": "What starts it: [\"qwen\", \"--acp\"], [\"agy\", \"acp\"], [\"copilot\", \"--acp\"], [\"goose\", \"acp\"] ...",
    "harness.model": "Empty means the one the agent is set to.",
    "harness.effort": "Empty means its own.",
    "openai": "The OpenAI API, or any service that speaks it: OpenRouter, Gemini, Groq, Mistral, DeepSeek and more.",
    "openai.url": "The address, up to and without /chat/completions.",
    "openai.model": "A name from that service.",
    "openai.effort": "none, minimal, low, medium, high or xhigh. Empty leaves it out, for services that do not know it.",
    "openai.key_env": "Keys belong in the keyring: paste them in the settings window. Or name a variable that holds the key: \"MY_KEY\"",
    "openai.key_cmd": "Or a command that prints it: [\"pass\", \"show\", \"openrouter\"]",
    "openai.extra": "Sent along with every request: { temperature = 0 }",
    "anthropic": "The Anthropic API, or any service that speaks it.",
    "anthropic.url": "The address, up to and without /messages.",
    "anthropic.model": "A name from that service.",
    "anthropic.effort": "low, medium, high, xhigh or max. Empty leaves it out.",
    "anthropic.key_env": "A variable that holds the key, instead of the keyring.",
    "anthropic.key_cmd": "Or a command that prints it.",
    "anthropic.extra": "Sent along with every request.",
    "local": "A model server on this machine. With everything empty it is found by itself.",
    "local.url": "Empty means the one that runs: Ollama, LM Studio, llama-server, vLLM, SGLang, Jan, GPT4All, KoboldCpp, oMLX, LocalAI, Docker Model Runner, Lemonade ...",
    "local.model": "Empty means the one it has loaded.",
    "local.effort": "none, low, medium or high, for models that take it.",
    "local.key_env": "A variable that holds the key, for a server that wants one.",
    "local.key_cmd": "Or a command that prints it.",
    "local.extra": "Sent along with every request. This turns thinking off in most open models.",
    "decider": "The small model in front. It says pass or hold, so the planner is asked only when there is something to do.",
    "decider.use": "same: the cheapest model of the planner's account. off: always ask the planner. systemone: a decision model behind /v1/systemone.\nOr any planner: claude, codex, opencode, pi, harness, openai, anthropic, local.",
    "decider.command": "For claude or harness, what starts it.",
    "decider.url": "Empty means the address that planner has above.",
    "decider.model": "Empty means its cheapest one. The smaller the better.",
    "decider.effort": "It answers with one word, so little is enough.",
    "decider.key_env": "A variable that holds the key, instead of the keyring.",
    "decider.key_cmd": "Or a command that prints it.",
    "decider.extra": "Sent along with every request.",
    "speech": "Who turns your words into text. The model on this machine always hears first and drops what is not for Softfall.\nAnother one reads a finished sentence again, only when it is for Softfall, and never a stranger's once it knows your voice.\nFor \"follow\" seconds after a request everything you say counts as for Softfall. With another one, longer requests start when your sentence ends.",
    "speech.use": "here: nothing leaves this machine. codex: your ChatGPT login. gemini: your Google login in Antigravity.\nharness: another agent that takes sound. openai: any service or server that answers at /audio/transcriptions.",
    "speech.command": "For harness, what starts the agent.",
    "speech.url": "For openai: OpenAI, Groq, Mistral, Together, DeepInfra, OpenRouter, or your own server such as http://127.0.0.1:11434/v1",
    "speech.model": "Empty means a good one of that account or service.",
    "speech.language": "Such as \"en\" or \"de\". Empty means it finds out.",
    "speech.wait": "Seconds to wait for it. After that the words heard on this machine count.",
    "speech.key_env": "A variable that holds the key, instead of the keyring.",
    "speech.key_cmd": "Or a command that prints it.",
    "voice": "How it listens.",
    "voice.model": "The speech model on this machine: a folder in ~/.local/share/softfall/models/stt",
    "voice.microphone": "Empty means the one the system uses.",
    "voice.pause": "Seconds of silence that end a sentence.",
    "voice.write_pause": "Seconds to think while you dictate. Twice that in mid-sentence, half of it in other requests.",
    "voice.threads": "Processor threads for speech recognition.",
    "voice.attention": "What it answers to. smart: requests. name: only \"Softfall ...\". all: every word.",
    "voice.follow": "Seconds after a request in which everything you say counts as said to Softfall. 0 turns it off.",
    "voice.match": "How alike a voice must sound to one it knows, from 0 to 1. Higher keeps more strangers out and may miss you.",
    "behavior": "How it acts.",
    "behavior.see": "Send the model a picture of the window you work in.",
    "behavior.start_early": "Begin steps that are easy to undo while you still talk.",
    "behavior.ask": "Closing, quitting, deleting and buying need your yes.",
    "behavior.safe_word": "Only this lets such a step go on. Two words are heard best. Empty means \"yes\" or \"close it\".",
    "behavior.ask_words": "More words on buttons that need your yes: [\"merge\", \"deploy\"]",
    "behavior.ask_for": "Seconds to wait for your answer. None means no.",
    "behavior.hold": "Seconds to cancel a send or a publish. 0 sends at once.",
    "behavior.yield_for": "Seconds it stays back after you touch the mouse or the keyboard.",
    "behavior.hold_words": "More words on buttons that wait like a send: [\"share\", \"reply\"]",
    "behavior.accept_requests": "Let other agents ask Softfall for something, through softfall mcp.",
    "behavior.pace": "How fast it moves: deliberate, balanced or fast.",
    "behavior.instructions": "What the model should know with every request. Three quotes hold several lines.",
    "behavior.watch_for": "Minutes to watch for something you asked it to wait for.",
    "orb": "The drop of light.",
    "orb.position": "pointer, or a fixed place: top, top-left, top-right, bottom, bottom-left, bottom-right.",
    "orb.captions": "Say what it is doing in a short line beside it.",
}


def template():
    """Every setting with what it does and its default, ready to edit. Nothing in it is switched on."""
    def told(name, sep="# "):
        return [sep + x for x in NOTES[name].split("\n")]

    out = ["# Softfall's settings. Every line shows a default: take the # away before a name and change the value.", "# An open orb follows at once. The settings window writes the same file and keeps your comments.", ""]
    for name, default in DEFAULTS.items():
        if not isinstance(default, dict):
            out += [*told(name), f"# {name} = {toml(default)}", ""]
            continue
        out += [*told(name), f"[{name}]"]
        for key, value in default.items():
            low, high = RANGES.get(f"{name}.{key}", (None, None))
            out += [*told(f"{name}.{key}", "#   "), *([f"#   From {low} to {high}."] if high else []), f"# {key} = {toml('phonon-2' if (name, key) == ('voice', 'model') else value)}"]
        out.append("")
    return "\n".join(out)


def make():
    """The file, for somebody who wants to edit it. A new one explains itself."""
    if not path.exists() or not path.read_text().strip():
        write(template())
    return path


# ---- what it remembers

def memories():
    return memory.read_text().splitlines() if memory.exists() else []


ROOM = 100  # lines it keeps by itself. All of them go to the model with each request


def remember(lines):
    """Keep these lines and nothing else."""
    memory.parent.mkdir(parents=True, exist_ok=True)
    new = memory.with_suffix(".new")
    new.unlink(missing_ok=True)
    new.touch(mode=0o600)
    new.chmod(0o600)
    new.write_text("".join(line + "\n" for line in lines))
    new.replace(memory)


def listener(conf):
    """What ears.py needs to know. With another speech model it hands over the sound of each sentence too."""
    voice = conf["voice"]
    return {**voice, "model": str(model("stt/" + voice["model"])), "speaker": str(speaker), "people": str(people), "keep": conf["speech"]["use"] != "here"}


# ---- API keys stay in the keyring, one per host, and never in the file

def _clean_secret(value):
    """Extract the first non-empty line of a secret without CR/LF characters."""
    if not value:
        return ""
    for line in str(value).splitlines():
        clean = line.strip()
        if clean:
            return clean
    return ""


def account(conf):
    url = conf["url"]
    if not url or "\\" in url or re.search(r"[\s\x00-\x1f\x7f]", url):
        return ""
    try:
        at = urllib.parse.urlsplit(url)
    except ValueError:
        return ""
    if at.username is not None or at.password is not None or "@" in at.netloc:
        return ""
    host = at.hostname or ""
    return "" if not host or BAD_HOST.search(host) else host


def key(conf):
    return found_key(conf)[0]


def found_key(conf):
    """The key for this address and where it came from: the settings, the keyring, or the variable that service's own guide names."""
    if conf["key_env"]:
        return _clean_secret(os.getenv(conf["key_env"], "")), conf["key_env"]
    host = account(conf)
    mine = ["security", "find-generic-password", "-s", "softfall", "-a", host, "-w"] if MAC else ["secret-tool", "lookup", "--", "service", "softfall", "account", host]
    got = ""
    if conf["key_cmd"] or host:
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            res = subprocess.run(conf["key_cmd"] or mine, check=False, capture_output=True, text=True, timeout=20)
            if res.returncode == 0:
                got = _clean_secret(res.stdout)
    if got or conf["key_cmd"]:
        return got, "key_cmd" if conf["key_cmd"] else "keyring"
    name = KEYS.get(host, ("",))[0]
    return (_clean_secret(os.environ[name]), name) if name and os.getenv(name) else ("", "")


def found_keys():
    """Services whose key is in the environment: their name, the API they speak, and the variable."""
    return [[name, table, KEYS[host][0]] for table, known in (("openai", APIS), ("anthropic", MESSAGES)) for name, url in known.items()
            if (host := urllib.parse.urlsplit(url).hostname) in KEYS and os.getenv(KEYS[host][0])]


def about_key(conf):
    """Whether there is a key for this address, for the settings windows. Never the key."""
    host = account(conf)
    got, where = found_key(conf) if host else ("", "")
    return {"host": host, "there": bool(got), "where": where, "page": KEYS.get(host, ("", ""))[1]}


def drop_key(conf):
    host = account(conf)
    cmd = ["security", "delete-generic-password", "-s", "softfall", "-a", host] if MAC else ["secret-tool", "clear", "--", "service", "softfall", "account", host]
    return bool(host) and subprocess.run(cmd, check=False, capture_output=True, timeout=60).returncode == 0


def save_key(conf, secret):
    host = account(conf)
    if not host or BAD_HOST.search(host):
        return False
    if MAC:
        # Through stdin, so the key is never on a command line. It takes quoted words, so a key with a quote in it is refused.
        if BAD_SECRET.search(secret):
            return False
        line = f'add-generic-password -U -s softfall -a "{host}" -w "{secret}"\n'
        return subprocess.run(["security", "-i"], check=False, input=line, text=True, capture_output=True, timeout=60).returncode == 0
    cmd = ["secret-tool", "store", f"--label=Softfall key for {host}", "--", "service", "softfall", "account", host]
    return subprocess.run(cmd, check=False, input=secret, text=True, capture_output=True, timeout=60).returncode == 0
