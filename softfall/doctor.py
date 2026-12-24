"""What Softfall needs on this machine, whether it is there, and what to do when it is not."""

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

VOICE = settings.home / "voice/bin/python"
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
        "gtk": "python-gobject python-cairo gtk4 libadwaita", "layer": "gtk4-layer-shell", "record": "pipewire", "schemas": "glib2", "keyring": "libsecret",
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
    code = "import gi, sys\nfor x in sys.argv[1:]:\n    gi.require_version(*x.split('='))\n"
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
            return item("Orb", BAD, "GNOME does not know the extension yet.", "Log out and back in, then run: gnome-extensions enable softfall@avifenesh")
        return item("Orb", BAD, "The GNOME extension is off.", "gnome-extensions enable softfall@avifenesh")
    if kind == "Wayland" and not has("Gtk4LayerShell=1.0"):
        return item("Orb", BAD, "On this desktop the orb needs gtk4-layer-shell.", install("layer"))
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
        fix = f"{helper} setup-window-targeting, then log out and back in" if desktop() == "GNOME" else f"Run {helper} doctor to see what this desktop lacks."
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
    return account("Model", conf["planner"], conf[conf["planner"]])


def gate(conf):
    """The small model in front."""
    chosen = decide.chosen(conf)
    if not chosen:
        return item("Small model", GOOD, "Off. Every request goes to the model.")
    if conf["decider"]["use"] == "same":
        return item("Small model", GOOD, "The cheapest of the same account.")
    return account("Small model", *chosen)


def account(what, name, mine):
    """Is what this model needs here? Whether it answers is for "Try it", which costs a request."""
    if name in AGENTS or name == "harness":
        program, title, home = AGENTS.get(name, ("", "The agent", ""))
        command = mine.get("command") or [program]
        if not command[0]:
            return item(what, BAD, "No command is set for the agent.", "Fill it in under Model.")
        if not shutil.which(command[0]):
            return item(what, BAD, f"{title} is not installed ({command[0]}).", f"Get it at {home} and log in, or choose another under Model." if home else "Install it, or change the command under Model.")
        return item(what, GOOD, f"{title}{', ' + mine['model'] if mine['model'] else ''}. “Try it” under Model shows whether it answers.")
    if name == "local":
        try:
            found = models.serving(mine, settings.key(mine) if mine["url"] else "")
        except models.Trouble as err:
            return item(what, BAD, str(err), "Start Ollama, LM Studio, llama-server, vLLM or SGLang, or choose another under Model.")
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
        ours = host in ("api.openai.com", "api.anthropic.com")  # any other could be a server that takes none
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
        return [mine, ears(conf), planner(conf), gate(conf)]
    return [mine, orb(), hands(), microphone(conf), ears(conf), planner(conf), gate(conf)]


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
