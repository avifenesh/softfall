"""What Softfall needs on this machine, whether it is there, and what to do when it is not."""

import ast
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

import decide
import models
import settings
import speech

VOICE = settings.home / "voice/bin/python"
UUID = "softfall@avifenesh"
GOOD, BAD, NOTE = "good", "bad", "note"  # a note is worth knowing, but nothing stops working
AGENTS = {"claude": ("claude", "Claude Code", "https://claude.com/claude-code"), "codex": ("codex", "Codex", "https://developers.openai.com/codex"),
          "opencode": ("opencode", "OpenCode", "https://opencode.ai"), "pi": ("pi", "Pi", "https://pi.dev")}

# The packages each family of distributions has these things in.
PACKAGES = {
    "debian": ("sudo apt install", {
        "gtk": "python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1", "layer": "gir1.2-gtk4layershell-1.0", "record": "pipewire-bin", "schemas": "libglib2.0-bin", "keyring": "libsecret-tools",
        "xdotool": "xdotool", "wmctrl": "wmctrl", "xprop": "x11-utils", "venv": "python3-venv"}),
    "fedora": ("sudo dnf install", {
        "gtk": "python3-gobject python3-cairo gtk4 libadwaita", "layer": "gtk4-layer-shell", "record": "pipewire-utils", "schemas": "glib2", "keyring": "libsecret",
        "xdotool": "xdotool", "wmctrl": "wmctrl", "xprop": "xprop"}),
    "arch": ("sudo pacman -S", {
        "gtk": "python-gobject python-cairo gtk4 libadwaita", "layer": "gtk4-layer-shell", "record": "pipewire-audio", "schemas": "glib2", "keyring": "libsecret",
        "xdotool": "xdotool", "wmctrl": "wmctrl", "xprop": "xorg-xprop"}),
    "suse": ("sudo zypper install", {
        "gtk": "python3-gobject python3-gobject-Gdk python3-gobject-cairo typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1", "layer": "typelib-1_0-Gtk4LayerShell-1_0", "record": "pipewire-tools", "schemas": "glib2-tools", "keyring": "libsecret-tools",
        "xdotool": "xdotool", "wmctrl": "wmctrl", "xprop": "xprop"}),
}
NAMES = {"gtk": "PyGObject with GTK 4 and libadwaita", "layer": "gtk4-layer-shell", "record": "pw-record from PipeWire", "keyring": "secret-tool from libsecret"}


def family():
    try:
        info = platform.freedesktop_os_release()
    except (OSError, AttributeError):
        return ""
    known = [info.get("ID", ""), *info.get("ID_LIKE", "").split()]
    for name in known:
        for one, start in (("debian", ("debian", "ubuntu")), ("fedora", ("fedora", "rhel", "centos")), ("arch", ("arch",)), ("suse", ("suse", "opensuse", "sles"))):
            if name.startswith(start):
                return one
    return ""


def install(*things):
    """The command that installs these here, or their names where Softfall does not know the distribution."""
    command, names = PACKAGES.get(family(), ("", {}))
    if command:
        return f"{command} {' '.join(names.get(t, t) for t in things)}"
    return "Install " + ", ".join(NAMES.get(t, t) for t in things)


def missing(packaged=False):
    """The packages setup needs from the distribution and does not find, all of them at once."""
    kind = desktop()
    need = {
        "venv": not shutil.which("uv") and not VOICE.exists() and run(sys.executable, "-c", "import ensurepip")[0],
        "gtk": not has("Gtk=4.0", "Adw=1"),
        "layer": kind == "Wayland" and not has("Gtk4LayerShell=1.0") and offered("layer"),
        "record": not shutil.which("pw-record"),
        "schemas": kind == "GNOME" and not packaged and not shutil.which("glib-compile-schemas"),
    }
    if kind == "X11" and os.getenv("DISPLAY"):
        need["xdotool"] = not shutil.which("xdotool")
        if "i3" not in os.getenv("XDG_CURRENT_DESKTOP", "").lower() and not os.getenv("I3SOCK"):
            need |= {t: not shutil.which(t) for t in ("wmctrl", "xprop")}
    return [thing for thing, gone in need.items() if gone]


def offered(thing):
    """Older Debian and Ubuntu releases lack some of these, and apt then installs nothing of the whole line."""
    return family() != "debian" or run("apt-cache", "show", PACKAGES["debian"][1][thing])[0] == 0


def extensions(key="enabled-extensions"):
    """The extensions GNOME starts with, or with another key those it leaves out. None where there is no such setting."""
    code, out = run("gsettings", "get", "org.gnome.shell", key)
    try:
        return None if code else list(ast.literal_eval(out.strip().removeprefix("@as ")))
    except (ValueError, SyntaxError):
        return None


def run(*cmd, seconds=20):
    try:
        got = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=seconds, stdin=subprocess.DEVNULL)
        return got.returncode, got.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 127, ""


def item(name, state, text, fix=""):
    return {"name": name, "state": state, "text": text, "fix": fix}


def desktop():
    return "GNOME" if "GNOME" in os.getenv("XDG_CURRENT_DESKTOP", "").upper() else "X11" if os.getenv("XDG_SESSION_TYPE") == "x11" or not os.getenv("WAYLAND_DISPLAY") else "Wayland"


def has(*libraries):
    """Can the system's Python load these? Asked in a process of its own."""
    code = "import cairo, gi, sys\ngi.require_foreign('cairo')\nfor x in sys.argv[1:]:\n    gi.require_version(*x.split('='))\n"
    return run("/usr/bin/python3", "-c", code, *libraries)[0] == 0


def orb():
    if not has("Gtk=4.0", "Adw=1"):
        return item("Orb", BAD, "The windows need PyGObject, GTK 4 and libadwaita.", install("gtk"))
    kind = desktop()
    if kind == "GNOME":
        if "io.softfall.Desktop" in run("gdbus", "introspect", "--session", "--dest", "org.gnome.Shell", "--object-path", "/io/softfall/Desktop")[1]:
            return item("Orb", GOOD, "The GNOME extension is on.")
        fit = json.loads((Path(__file__).resolve().parents[1] / "shell/metadata.json").read_text())["shell-version"]
        mine = next(iter(re.findall(r"\d+", run("gnome-shell", "--version")[1])), "")
        if mine and mine not in fit:
            return item("Orb", BAD, f"This is GNOME {mine}. The extension works with GNOME {fit[0]} to {fit[-1]}.", "Update GNOME, or use another desktop such as KDE Plasma or Hyprland.")
        if not run("gnome-extensions", "info", "softfall@avifenesh")[1]:
            return item("Orb", BAD, "GNOME does not know the extension yet.", "Log out and back in." if UUID in (extensions() or []) else f"Log out and back in, then run: gnome-extensions enable {UUID}")
        return item("Orb", BAD, "The GNOME extension is off.", "gnome-extensions enable softfall@avifenesh")
    if kind == "Wayland" and not has("Gtk4LayerShell=1.0"):
        return item("Orb", BAD, "On this desktop the orb needs gtk4-layer-shell.", install("layer") if offered("layer") else "This release of your distribution does not have it. Use a newer one, GNOME or X11.")
    return item("Orb", GOOD, f"It can show on this desktop ({os.getenv('XDG_CURRENT_DESKTOP') or kind}).")


def hands():
    helper = settings.helper()
    if not helper:
        return item("Desktop", BAD, "Computer Use Linux is missing. Softfall sees and uses your windows through it.", "softfall setup")
    code, out = run(helper, "doctor", seconds=30)
    try:
        report = json.loads(out)
    except ValueError:
        return item("Desktop", BAD, "Computer Use Linux does not start.", "softfall setup")
    ready, x11 = report.get("readiness") or {}, desktop() == "X11"
    if x11 and not shutil.which("xdotool"):
        return item("Desktop", BAD, "On X11 it also needs xdotool.", install("xdotool"))
    missing = [t for t in ("wmctrl", "xprop") if not shutil.which(t)]
    if x11 and missing and ready.get("can_query_windows") is False:
        return item("Desktop", BAD, f"To list your windows it needs {' and '.join(missing)}.", install(*missing))
    if ready.get("can_query_windows") is False:
        access = "computer-use-linux@avifenesh.dev"
        waits = access in (extensions() or []) and not run("gnome-extensions", "info", access)[1]  # switched on, and GNOME looks at the next login
        fix = ("Log out and back in." if waits else f"{helper} setup-window-targeting, then log out and back in") if desktop() == "GNOME" else f"Run {helper} doctor to see what this desktop lacks."
        return item("Desktop", BAD, "It cannot list your windows.", fix)
    if ready.get("can_build_accessibility_tree") is False:
        return item("Desktop", BAD, "It cannot read what is in a window, because accessibility is off.", f"{helper} setup")
    if desktop() == "Wayland" and ready.get("can_send_development_input") is False:
        return item("Desktop", BAD, "It cannot click or type on this desktop yet.", f"Run {helper} doctor. It names what is missing for input.")
    return item("Desktop", GOOD, "It can see and use your windows.")


def microphones():
    """(name, description) of every microphone PipeWire knows."""
    try:
        nodes = json.loads(run("pw-dump", seconds=5)[1] or "[]")
    except ValueError:
        return []
    props = [(n.get("info") or {}).get("props") or {} for n in nodes]
    return [(p["node.name"], p.get("node.description", p["node.name"])) for p in props if p.get("media.class") == "Audio/Source"]


def microphone(conf):
    if not shutil.which("pw-record"):
        return item("Microphone", BAD, "Recording needs PipeWire's pw-record.", install("record"))
    found, mine = microphones(), conf["voice"]["microphone"]
    if not found:
        return item("Microphone", BAD, "No microphone is connected.", "Connect one, or allow it in your sound settings.")
    if mine and mine not in [n for n, _ in found]:
        return item("Microphone", BAD, "The microphone you chose is not connected.", "Connect it, or choose another under Listening.")
    return item("Microphone", GOOD, next((d for n, d in found if n == mine), "The system's own choice."))


def ears(conf):
    if not VOICE.exists() or run(VOICE, "-c", "import sherpa_onnx, onnx_asr, onnxruntime")[0]:
        return item("Speech", BAD, "The voice programs are not installed.", "softfall setup")
    name, there = conf["voice"]["model"], settings.speech()
    if not there:
        return item("Speech", BAD, "There is no speech model on this machine.", "softfall setup")
    if name not in there:
        return item("Speech", BAD, f"The speech model “{name}” is not on this machine.", "Choose another under Listening.")
    if not settings.model("vad/silero_vad.onnx").exists():
        return item("Speech", BAD, "The model that hears when you speak is missing.", "softfall setup")
    if not settings.model("turn/smart-turn-v3.2-cpu.onnx").exists():
        return item("Speech", NOTE, f"{name}. Without the Smart Turn model it cannot hear a pause from an ending.", "softfall setup")
    return item("Speech", GOOD, f"{name}, on this machine.")


def planner(conf):
    now = models.picked(conf)
    if now["planner"] == "auto":
        there = models.servers()
        if there:
            return item("Model", BAD, f"{there[0]['name']} runs, but it has no model yet.", "Load one there, or choose another under Model.")
        asleep = models.asleep([])
        return item("Model", BAD, "There is no model on this computer yet.", f"Start {asleep[0]['name']}: {asleep[0]['start']}" if asleep else "Install Claude Code, Codex, OpenCode or Pi and log in, or start Ollama or LM Studio, or add an API key under Model.")
    out = account("Model", now["planner"], now[now["planner"]])
    return out if now is conf else {**out, "text": "Found by itself: " + out["text"]}


def inuse(conf):
    """The model that answers now, by the name a person knows it by, and whether it can. For the top of the settings windows."""
    now, state = models.picked(conf), planner(conf)
    name, bad = now["planner"], state["state"] == BAD
    mine = now.get(name) or {}
    if name in ("openai", "anthropic"):
        known = {url: title for title, url in (settings.APIS if name == "openai" else settings.MESSAGES).items()}
        title = ", ".join(x for x in (known.get(mine["url"], settings.account(mine)), mine["model"]) if x)
    elif name == "local":
        title = "Local model" if bad else state["text"].removeprefix("Found by itself: ").split(", ")[0].rstrip(".")
    elif name == "harness" and mine["command"]:
        title = next((n for n, c in settings.AGENTS.items() if c == mine["command"]), Path(mine["command"][0]).name)
    else:
        title = "No model yet" if name == "auto" else models.NAMES[name]
    text = f"{state['text']} {state['fix']}".strip() if bad else ("Found by itself. " if conf["planner"] == "auto" else "") + settings.WHERE[name]
    return {"name": title, "well": not bad, "text": text}


def listener(conf):
    """The other speech model, when one is chosen."""
    mine = conf["speech"]
    if mine["use"] == "here":
        return []
    what, limit = "Speech model", f" It gets the sentences that are for Softfall, and {mine['wait']:g} seconds for each."
    if mine["use"] == "codex":
        if shutil.which("codex") and not models.signed_in("codex"):
            return [item(what, BAD, "Nobody is logged in to Codex.", "Run codex login, or choose another under Listening.")]
        return [item(what, GOOD, "Your ChatGPT login in Codex." + limit) if shutil.which("codex") else item(what, BAD, "Codex is not installed.", f"Get it at {AGENTS['codex'][2]} and log in, or choose another under Listening.")]
    if mine["use"] in ("gemini", "harness"):
        command = settings.AGENTS["Antigravity"] if mine["use"] == "gemini" else mine["command"]
        if not command:
            return [item(what, BAD, "No command is set for the agent.", "Fill it in under Listening.")]
        name = "Antigravity" if mine["use"] == "gemini" else command[0]
        return [item(what, GOOD, f"{name}.{limit}") if shutil.which(command[0]) else item(what, BAD, f"{name} is not installed ({command[0]}).", "Install it and log in, or choose another under Listening.")]
    host = settings.account(mine)
    if not speech.model(mine):
        return [item(what, BAD, f"No speech model is chosen for {host}.", "Pick one under Listening.")]
    if host not in settings.LOOP and not settings.key(mine):
        return [item(what, BAD, f"There is no key for {host}.", "Paste it under Listening.")]
    return [item(what, GOOD, f"{speech.model(mine)} at {host}.{limit}")]


def gate(conf):
    """The small model in front."""
    chosen = decide.chosen(conf)
    if not chosen:
        return item("Small model", GOOD, "Off. Every request goes to the model.")
    if conf["decider"]["use"] == "same":
        return item("Small model", GOOD, "The cheapest of the same account.")
    return account("Small model", *chosen)


LOGIN = {"claude": ("claude", "auth", "login"), "codex": ("codex", "login")}


def account(what, name, mine):
    """Is what this model needs here? Whether it answers is for "Try it", which costs a request."""
    if name in AGENTS or name == "harness":
        program, title, home = AGENTS.get(name, ("", "The agent", ""))
        command = mine.get("command") or [program]
        if not command[0]:
            return item(what, BAD, "No command is set for the agent.", "Fill it in under Model.")
        if not shutil.which(command[0]):
            others = [AGENTS[k][1] for k, there in installed().items() if there and k != name]
            if others:
                return item(what, BAD, f"{title} is not installed ({command[0]}).", f"You have {' and '.join(others)}. Choose it under Model in softfall settings.")
            return item(what, BAD, f"{title} is not installed ({command[0]}).", f"Get it at {home} and log in, or choose another under Model." if home else "Install it, or change the command under Model.")
        if not mine.get("command") and not models.signed_in(name):
            return item(what, BAD, f"Nobody is logged in to {title}.", f"Run {' '.join(LOGIN[name])}, or choose another under Model.")
        return item(what, GOOD, f"{title}{', ' + mine['model'] if mine['model'] else ''}. “Try it” under Model shows whether it answers.")
    if name == "local":
        try:
            found = models.serving(mine, settings.key(mine) if mine["url"] else "")
        except models.Trouble as err:
            asleep = models.asleep(models.servers())
            return item(what, BAD, str(err), f"Start {asleep[0]['name']}: {asleep[0]['start']}" if asleep else "Start Ollama, LM Studio, llama-server, vLLM or SGLang, or choose another under Model.")
        if found["models"] is None:
            return item(what, BAD, f"Nothing answers at {mine['url']}.", "Start that server, or choose another under Model.")
        if found["locked"]:
            return item(what, BAD, f"The server at {mine['url']} needs a key.", "Paste it under Model.")
        host = settings.account(found)
        where = "on this machine" if host in settings.LOOP else f"at {host}"
        if not models.has(found, found["model"]):
            return item(what, BAD, f"{found['name']} {where} does not list {found['model']}.", "Choose another under Model.")
        return item(what, GOOD, f"{found['model']} in {found['name']}, {where}.")
    host = settings.account(mine)
    if host not in settings.LOOP and not settings.key(mine):
        ours = host in settings.KEYS  # any other could be a server that takes none
        return item(what, BAD if ours else NOTE, f"There is no key for {host}.{'' if ours else ' Some servers need none.'}", "Paste it under Model." if settings.MAC or shutil.which("secret-tool") else install("keyring"))
    return item(what, GOOD, f"{mine['model'] or 'Its own model'} at {host}.")


def file():
    try:
        return settings.load(), item("Settings", GOOD, str(settings.path).replace(str(Path.home()), "~") if settings.path.exists() else "Everything is at its default.")
    except settings.Wrong as err:
        return settings.DEFAULTS, item("Settings", BAD, f"{err} Until then the defaults count.", f"Correct {settings.path}, or start over under Checkup.")


def installed():
    """Which accounts can be used right now, for the tiles in the settings window."""
    return {name: bool(shutil.which(program)) for name, (program, _, _) in AGENTS.items()}


def checks():
    conf, mine = file()
    if settings.MAC:
        # The app asks for the microphone and the desktop itself, and shows those under Permissions.
        return [mine, ears(conf), *listener(conf), planner(conf), gate(conf)]
    return [mine, orb(), hands(), microphone(conf), ears(conf), *listener(conf), planner(conf), gate(conf)]


def main():
    bad = 0
    mark = {GOOD: "ok   ", BAD: "FIX  ", NOTE: "note "}
    for one in checks():
        bad += one["state"] == BAD
        print(f"{mark[one['state']]}{one['name']:<13}{one['text']}")
        if one["fix"]:
            print(f"{'':18}{one['fix']}")
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
