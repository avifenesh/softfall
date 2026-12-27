#!/usr/bin/python3
"""The softfall command: open the orb, set Softfall up, check it, take it away again. Standard library only."""

import argparse
import hashlib
import http.client
import os
import platform
import plistlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
from pathlib import Path

if sys.version_info < (3, 11):
    sys.exit(f"Softfall needs Python 3.11 or later. This is {platform.python_version()}.")

import doctor
import models
import settings
import shortcut

here = Path(__file__).resolve().parent
root = here.parent
packaged = root == Path("/usr/share/softfall")  # a distribution's package brings the links and the helper itself
data = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share")
REPO = "https://github.com/avifenesh/softfall"
UUID = doctor.UUID

VOICE = ("sherpa-onnx==2.0.4", "onnx-asr==0.13.0", "onnxruntime==1.32.0", "numpy==2.5.5")

# Every download is pinned to one version and checked. Where it goes, its size in MB, its sha256, and its address.
PHONON = "https://huggingface.co/Avifenesh/Phonon-2-ONNX/resolve/17ac254c838e29d59e92df13c1be3c0221f8f4ed/"
MODELS = (
    ("models/stt/phonon-2/vocab.txt", 0, "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d", PHONON + "vocab.txt"),
    ("models/stt/phonon-2/preprocessor-model.onnx", 1, "8184d564f7d34d1daf04e4b35a0222fb72c54668b38dcd2b8ddda3517676614b", PHONON + "preprocessor-model.onnx"),
    ("models/stt/phonon-2/decoder_joint-model.onnx", 73, "420125e0e13596692320c35ef648eee9bf4583718c7896c8732ebf6f50b9ca0d", PHONON + "decoder_joint-model.onnx"),
    ("models/stt/phonon-2/encoder-model.int8.onnx", 614, "3c100e38ca2e70623c928ab5c5414c62848603ea3d943a7f2e1c3ce1d92fc04b", PHONON + "encoder-model.int8.onnx"),
    # The config comes last: a model folder counts once it is there.
    ("models/stt/phonon-2/config.json", 0, "db59e29a3c1fde6a081bf04965e72bba26cd65be1aee65b064360df8aef468e5", PHONON + "config.json"),
)
SMALL = (
    ("models/vad/silero_vad.onnx", 2, "1a153a22f4509e292a94e67d6f9b85e8deb25b4988682b7e174c65279d8788e3",
     "https://raw.githubusercontent.com/snakers4/silero-vad/v6.2.3/src/silero_vad/data/silero_vad.onnx"),
    ("models/turn/smart-turn-v3.2-cpu.onnx", 9, "2bb026316b14a660486a75b1733cd3fbab8c2fd0314dc9af7be49f8cca967e4f",
     "https://huggingface.co/pipecat-ai/smart-turn-v3/resolve/f766f81d3cfdf7737ac64aad813d91bbfd56bf93/smart-turn-v3.2-cpu.onnx"),
    ("speaker.onnx", 30, "98daf9bcf1c8abf3db374fec4c27a5eda7c58705bb3f180d057b085a72a88bb5",
     "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx"),
)
HELPER = "0.7.76"  # Computer Use Linux: sees and uses the windows
HELPERS = {
    "computer-use-linux-x86_64-unknown-linux-gnu": "87defa95274931f164788ffffadb9a471ce7b54f5b21c9f3d6b2df7097d58f06",
    "computer-use-linux-cosmic-x86_64-unknown-linux-gnu": "19dd5a3b8f5b0f6b00e728adeaf83251affcdcbb655321753f6f05b7f8fe06ff",
    "computer-use-linux-x86_64-unknown-linux-musl": "dd742c132c4eed649d18e022ed72e5a61fadee8e2150dca0799f22fb133e5469",
    "computer-use-linux-cosmic-x86_64-unknown-linux-musl": "d63944a6ae627f4e62f82fd0da8b468d8d217cb069fef7c2a53dc99fc92d27c3",
    "computer-use-linux-aarch64-unknown-linux-gnu": "ee5cbfcd1bbce6d2cc2a0e4021f3b23e5d426d314a017553197f2685b8ebab17",
    "computer-use-linux-cosmic-aarch64-unknown-linux-gnu": "71823de6e9173faf62917c903db666f559599fe22a3177d95279562bcefa96b8",
    "computer-use-linux-aarch64-unknown-linux-musl": "1ee816a9afa6bae834f136509a2aaf47d5fcad57330fe73265b5b8752c994c4a",
    "computer-use-linux-cosmic-aarch64-unknown-linux-musl": "aed4de648535a34dae515f70f54ca811b7928fa0153d2e2a77a288b113247f5d",
}


class Stop(Exception):
    """Setup cannot go on. The text says what to do."""


def say(text):
    print(text, flush=True)


def fetch(url, file, sha, size=0):
    """Download one file, check it, and only then put it in its place."""
    file.parent.mkdir(parents=True, exist_ok=True)
    part = file.with_name(file.name + ".part")
    say(f"  {file.name.removesuffix('.new')}" + (f", {size} MB" if size else ""))
    seen = hashlib.sha256()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "softfall"}), timeout=60) as got, part.open("wb") as out:
            whole, done, shown = int(got.headers.get("Content-Length") or 0), 0, 0
            while block := got.read(1 << 20):
                out.write(block)
                seen.update(block)
                done += len(block)
                if whole > 20_000_000 and sys.stdout.isatty() and done * 100 // whole != shown:
                    shown = done * 100 // whole
                    print(f"\r    {shown}%", end="\n" if shown == 100 else "", flush=True)
        if seen.hexdigest() != sha:
            raise Stop(f"{url} is not the file this version expects, so it was thrown away. Try again, or report it at {REPO}/issues.")
        part.replace(file)
    except (OSError, http.client.HTTPException) as err:
        raise Stop(f"Could not download {url}: {err}. Run softfall setup again to go on.") from None
    finally:
        part.unlink(missing_ok=True)


def call(*cmd, what):
    try:
        bad = subprocess.run([str(c) for c in cmd], check=False).returncode
    except OSError as err:
        raise Stop(f"{what} ({err})") from None
    if bad:
        raise Stop(what)


# ---- setup

def voice():
    """Speech recognition in a Python of its own, so nothing on the system changes."""
    say("Speech programs")
    env, python = settings.home / "voice", doctor.VOICE
    uv = shutil.which("uv")
    no = "The speech programs could not be installed. " + ("See the lines above." if uv else "Install uv (https://docs.astral.sh/uv) and run softfall setup again. It brings a Python they work with.")
    if env.exists() and doctor.run(python, "-c", "import encodings" if uv else "import pip")[0]:
        shutil.rmtree(env)  # the Python it was made with is gone, for example after an upgrade of the system
    if uv:
        if not python.exists():
            call(uv, "venv", "-q", "--python", "3.12", env, what=no)
        call(uv, "pip", "install", "-q", "--python", python, *VOICE, what=no)
        return
    if not python.exists() and subprocess.run([sys.executable, "-m", "venv", env], check=False, capture_output=True).returncode:
        shutil.rmtree(env, ignore_errors=True)
        raise Stop(no if settings.MAC else f"Python cannot make an environment of its own here. {doctor.install('venv')}, or install uv (https://docs.astral.sh/uv). Then run softfall setup again.")
    call(python, "-m", "pip", "install", "-q", "--disable-pip-version-check", "--only-binary", ":all:", *VOICE, what=no)


def apple_speech_available(app=None):
    """True on macOS 26+ Apple silicon when Softfall --speech reports SpeechAnalyzer is ready."""
    if not settings.MAC or platform.machine() != "arm64":
        return False
    try:
        major = int(platform.mac_ver()[0].split(".")[0])
    except (ValueError, IndexError):
        return False
    if major < 26:
        return False
    binary = Path(app) if app else Path.home() / "Applications/Softfall.app/Contents/MacOS/Softfall"
    if not binary.exists():
        return False
    try:
        return subprocess.run([str(binary), "--speech", "--check"], check=False, capture_output=True, timeout=3.0).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def speech_models():
    say("Speech models")
    for name, size, sha, url in (() if settings.speech() else MODELS) + SMALL:
        there = settings.home / name if name == "speaker.onnx" else settings.model(name.removeprefix("models/"))
        if not there.exists():
            fetch(url, settings.home / name, sha, size)


def target():
    arch = {"x86_64": "x86_64", "amd64": "x86_64", "aarch64": "aarch64", "arm64": "aarch64"}.get(platform.machine().lower())
    if not arch:
        raise Stop(f"There is no Computer Use Linux for {platform.machine()} yet.")
    return f"{arch}-unknown-linux-{'gnu' if platform.libc_ver()[0] == 'glibc' else 'musl'}"


def helper():
    """Computer Use Linux, in the version this one was tested with."""
    if packaged:
        return
    place, stamp = settings.home / "bin", settings.home / "bin/version"
    if stamp.exists() and stamp.read_text().strip() == HELPER:
        return
    say(f"Computer Use Linux {HELPER}")
    for name in ("computer-use-linux-cosmic", "computer-use-linux"):
        file = f"{name}-{target()}"
        fetch(f"https://github.com/agent-sh/computer-use-linux/releases/download/v{HELPER}/{file}", place / f"{name}.new", HELPERS[file])
        (place / f"{name}.new").chmod(0o755)
        (place / f"{name}.new").replace(place / name)
    stamp.write_text(HELPER + "\n")


def same(app):
    """Is that copy of Softfall this one?"""
    files = [f.relative_to(root) for part in ("softfall", "shell") for f in (root / part).rglob("*") if f.is_file() and f.suffix not in (".pyc", ".compiled")]
    return all((app / f).is_file() and (app / f).read_bytes() == (root / f).read_bytes() for f in files) and (app / "shell/schemas/gschemas.compiled").exists()


def settle():
    """Where Softfall lives from now on. A package manager may move or delete its own copy, so the desktop gets one that stays."""
    if packaged or (root / ".git").exists():
        return root
    home = settings.home / "app"
    if root != home and not same(home):
        new = settings.home / "app.new"
        shutil.rmtree(new, ignore_errors=True)
        for part in ("softfall", "shell"):
            shutil.copytree(root / part, new / part, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(root / "softfall.svg", new)
        shutil.rmtree(home, ignore_errors=True)
        new.rename(home)
    return home


def entry(kind, start, icon):
    """The launcher entries, also for the packages."""
    if kind == "settings":
        return f"""[Desktop Entry]
Name=Softfall Settings
Comment=Choose the model, the voice and how Softfall behaves
Exec={start} settings
Type=Application
Icon={icon}
Categories=Utility;Accessibility;
Terminal=false
"""
    return f"""[Desktop Entry]
Name=Softfall
Comment=Tell your computer what to do and watch it happen
Exec={start} open
Type=Application
Icon={icon}
Categories=Utility;Accessibility;
Terminal=false
Actions=settings;

[Desktop Action settings]
Name=Settings
Exec={start} settings
"""


def link(app):
    """Put the launchers and, on GNOME, the extension where the desktop looks for them."""
    if not packaged:
        apps = data / "applications"
        apps.mkdir(parents=True, exist_ok=True)
        for kind in ("desktop", "settings"):
            (apps / f"io.softfall.{kind.capitalize()}.desktop").write_text(entry(kind, f'/usr/bin/python3 "{app}/softfall/cli.py"', app / "softfall.svg"))
    else:
        unlink()  # an earlier copy from npm, cargo or a checkout would win over the package
    if doctor.desktop() != "GNOME":
        return
    if not packaged:
        call("glib-compile-schemas", "--strict", app / "shell/schemas", what=f"The settings of the GNOME extension could not be prepared. {doctor.install('schemas')}")
        at = data / "gnome-shell/extensions" / UUID
        at.parent.mkdir(parents=True, exist_ok=True)
        if at.is_symlink() or not at.exists():
            at.unlink(missing_ok=True)
            at.symlink_to(app / "shell")
    if UUID not in (doctor.extensions("disabled-extensions") or []):  # there it is when the person switched it off
        listed("enabled-extensions", True)
    if doctor.hands()["state"] == doctor.BAD:
        say("Window access for GNOME")
        doctor.run(settings.helper(), "setup-window-targeting", seconds=60)


def listed(key, there):
    """Put the extension on one of GNOME's lists, or take it off. gnome-extensions cannot before GNOME has seen it at a login."""
    now = doctor.extensions(key)
    if now is not None and (UUID in now) != there:
        doctor.run("gsettings", "set", "org.gnome.shell", key, str([x for x in now if x != UUID] + [UUID] * there))


def unlink():
    """Take away the launchers and the extension link that setup made."""
    at = data / "gnome-shell/extensions" / UUID
    if at.is_symlink():
        at.unlink()
    for kind in ("Desktop", "Settings"):
        (data / f"applications/io.softfall.{kind}.desktop").unlink(missing_ok=True)


def signer(app):
    """The rule by which macOS knows an app again. A temporary signature has one that fits only this build."""
    return subprocess.run(["codesign", "-d", "-r-", app], check=False, capture_output=True, text=True).stdout


def mac_app():
    say(f"Softfall.app {settings.VERSION}")
    name, app = "Softfall-mac-arm64.zip", Path.home() / "Applications/Softfall.app"
    if platform.machine() != "arm64" or int(platform.mac_ver()[0].split(".")[0]) < 14:
        raise Stop("Softfall needs a Mac with Apple silicon and macOS 14 or later.")
    info = app / "Contents/Info.plist"
    if info.exists() and plistlib.loads(info.read_bytes()).get("CFBundleShortVersionString") == settings.VERSION:
        return app  # a new copy would lose the permissions for nothing
    base = f"{REPO}/releases/download/v{settings.VERSION}/{name}"
    with tempfile.TemporaryDirectory() as tmp:
        try:
            with urllib.request.urlopen(base + ".sha256", timeout=60) as got:
                sha = got.read().decode().split()[0]
        except OSError as err:
            if getattr(err, "code", 0) == 404:
                raise Stop(f"There is no Mac app to download for {settings.VERSION} yet. Build it from source:\n  git clone {REPO}\n  softfall/mac/install.sh") from None
            raise Stop(f"Could not download {base}.sha256: {err}") from None
        fetch(base, Path(tmp) / name, sha)
        call("ditto", "-xk", Path(tmp) / name, tmp, what="The app could not be unpacked.")
        subprocess.run(["pkill", "-x", "Softfall"], check=False)
        if app.exists():
            # macOS ties permissions to who signed it. After another signer old entries would look allowed and do nothing.
            if signer(app) != signer(Path(tmp) / "Softfall.app"):
                subprocess.run(["tccutil", "reset", "All", "io.softfall.Softfall"], check=False, capture_output=True)
            shutil.rmtree(app)
        app.parent.mkdir(exist_ok=True)
        shutil.move(Path(tmp) / "Softfall.app", app)
    return app


def setup(args):
    gone = [] if settings.MAC or not doctor.family() else doctor.missing(packaged)
    if gone:
        raise Stop(f"First install what is missing from your system. Nothing is downloaded yet.\n\n  {doctor.install(*gone)}\n\nThen run softfall setup again.")
    settings.home.mkdir(parents=True, exist_ok=True)
    if not settings.welcome.exists():
        # After an update they know their way around. A first setup that breaks off is still a first one the next time.
        settings.welcome.parent.mkdir(parents=True, exist_ok=True)
        settings.welcome.write_text("done" if doctor.VOICE.exists() else "0")
    choose()
    voice()
    speech_models()
    if settings.MAC:
        if not args.no_app:
            subprocess.run(["open", mac_app()], check=False)
            say("\nSoftfall is open. Allow the three permissions it asks for. Control Shift Space opens and closes the orb.")
        return 0
    helper()
    app = settle()
    link(app)
    told = keys(app)
    say("\nCheckup")
    bad = doctor.main()
    say("\n" + ("Do what is marked FIX, then run: softfall doctor" if bad else "Ready. Softfall is in your launcher too." if told else "Ready. Ctrl+Alt+Space opens and closes the orb." if doctor.desktop() == "GNOME" or shortcut.there()
                else f"Ready. Open Softfall from your launcher, or give this command a shortcut: {command(app)}"))
    return bad


def person():
    """Is somebody there to answer?"""
    return sys.stdin.isatty() and sys.stdout.isatty()


def choose():
    """Which model works out the requests, when there is a choice and nobody made it yet."""
    try:
        chosen = settings.path.exists() and tomllib.loads(settings.path.read_text()).get("planner", "auto") != "auto"
    except (OSError, ValueError):
        return
    if chosen or not person():
        return
    found = [(name, f"{doctor.AGENTS[name][1]}, with the login it has") for name, there in doctor.installed().items() if there and models.ready(settings.DEFAULTS, name)]
    if server := next((s for s in models.servers() if s["model"]), None):
        found.append(("local", f"{server['model']} in {server['name']}, on this machine"))
    others = models.agents()
    found += [("harness", name) for name in others]
    if not found or [name for name, _ in found] == ["claude"]:
        return  # Claude Code is what it uses anyway, and the checkup says what to do without any
    say("Which model works out your requests? Softfall settings can change it later.\n")
    for i, (name, title) in enumerate(found, 1):
        say(f"  {i}  {title}. {'Nothing leaves this machine.' if name == 'local' else settings.WHERE[name]}")
    while True:
        try:
            got = input(f"\nA number, or Enter for {found[0][1].split(',')[0]}: ").strip() or "1"
        except EOFError:
            say("")
            return  # no answer is no choice
        if got.isdecimal() and 0 < int(got) <= len(found):
            name, title = found[int(got) - 1]
            if name == "harness":
                settings.save("harness.command", others[title])
            settings.save("planner", name)
            say("")
            return


def keys(app):
    """GNOME's extension has a shortcut of its own. Elsewhere the desktop needs one, and the person says whether."""
    kind = shortcut.desktop()
    if not kind or doctor.desktop() == "GNOME" or shortcut.there():
        return
    start = command(app)
    spot = None if kind == "kde" else shortcut.place(start)
    if spot and not spot[0].exists():
        return  # the desktop runs on a default config, which a new file would replace
    if not person():
        say(f"To open the orb with {shortcut.KEYS}, run softfall setup in a terminal.")
        return
    try:
        yes = input(f"\nOpen the orb with {shortcut.KEYS}? {'KDE gets a shortcut for it' if kind == 'kde' else f'This adds one line to {spot[0]}'}. [Y/n] ").strip().lower() in ("", "y", "yes")
    except EOFError:
        yes = False
    if yes:
        say(shortcut.add(start, entry("desktop", start, "softfall" if packaged else app / "softfall.svg")))
    return yes


def command(app):
    """What the desktop can start. It may not search the folder where this command is, unless a package brought it."""
    return "softfall" if packaged else f'/usr/bin/python3 "{app}/softfall/cli.py"'


# ---- the rest

def live():
    """The copy the desktop uses, so that the command and the launcher start the same one."""
    app = settings.home / "app"
    return app if not packaged and not (root / ".git").exists() and (app / "shell/schemas/gschemas.compiled").exists() else root


def start(args):
    if settings.MAC:
        return subprocess.run(["open", "-b", "io.softfall.Softfall"], check=False).returncode and "Softfall.app is not installed. Run: softfall setup"
    if not doctor.VOICE.exists() and sys.stderr.isatty():  # from the launcher nobody would see it, and the orb says it itself
        return "Softfall is not set up yet. Run: softfall setup"
    if doctor.desktop() == "GNOME":
        cmd = ("gdbus", "call", "--session", "--dest", "org.gnome.Shell", "--object-path", "/io/softfall/Desktop", "--method", "io.softfall.Desktop.Toggle")
        return doctor.run(*cmd)[0] and f"{doctor.orb()['text']} {doctor.orb()['fix']}"
    os.execv("/usr/bin/python3", ["/usr/bin/python3", str(live() / "softfall/overlay.py")])


def window(args):
    if settings.MAC:
        return subprocess.run(["open", "-b", "io.softfall.Softfall", "softfall://settings"], check=False).returncode and "Softfall.app is not installed. Run: softfall setup"
    if not doctor.has("Gtk=4.0", "Adw=1"):
        return f"The windows need PyGObject, GTK 4 and libadwaita.\n  {doctor.install('gtk')}"
    os.execv("/usr/bin/python3", ["/usr/bin/python3", str(live() / "softfall/window.py")])


def config(args):
    """Print the settings file with everything explained, or open one's own in the editor."""
    if not args.edit:
        print(settings.template(), end="")
        return 0
    editor = os.getenv("VISUAL") or os.getenv("EDITOR")
    if not editor:
        print(settings.make())
        return 0
    return subprocess.run([*shlex.split(editor), str(settings.make())], check=False).returncode


def serve(args):
    os.execv(sys.executable, [sys.executable, str(here / "mcp.py")])


def uninstall(args):
    """Take away what setup brought, and nothing else. Settings, voices, memories and speech models of the person's own stay."""
    if not settings.MAC:
        doctor.run("gnome-extensions", "disable", UUID)
        for key in ("enabled-extensions", "disabled-extensions"):
            listed(key, False)
        for line in shortcut.remove():
            say(line)
        unlink()
    for x in [settings.home / x for x in ("voice", "bin", "app", "app.new")] + [Path.home() / "Applications/Softfall.app"] * settings.MAC:
        if x.is_dir() and not x.is_symlink():
            shutil.rmtree(x)
    for name, *_ in MODELS + SMALL:
        (settings.home / name).unlink(missing_ok=True)
        tidy((settings.home / name).parent)
    settings.welcome.unlink(missing_ok=True)
    voices = sorted(settings.people.glob("*.npy"))
    mine = [x for x in (settings.path, settings.path.with_suffix(".toml.old"), settings.memory, *voices) if x.exists()]
    if args.all:
        for x in mine:
            x.unlink()
        for x in (settings.path.parent, settings.people, settings.home):
            tidy(x)
    say("Softfall is gone." + ("" if args.all or not mine else " Your own things are still here:\n" + "\n".join(f"  {x}" for x in mine)))
    return 0


def tidy(folder):
    """Remove empty folders of Softfall's, from this one up."""
    while folder.is_dir() and "softfall" in folder.parts[-4:] and not any(folder.iterdir()):
        folder.rmdir()
        folder = folder.parent


def main():
    top = argparse.ArgumentParser(prog="softfall", description="Tell your computer what to do and watch it happen. Without a command it opens or closes the orb.")
    top.add_argument("--version", action="version", version=f"softfall {settings.VERSION}")
    subs = top.add_subparsers(metavar="command")
    for name, run, about in (("open", start, "open or close the orb"), ("setup", setup, "download what Softfall needs, link it into the desktop, and check it"), ("settings", window, "open the settings"),
                             ("doctor", lambda _: doctor.main(), "say what works and what to do about the rest"), ("config", config, "print every setting with what it does and its default"), ("mcp", serve, "let another agent ask Softfall, as an MCP server on stdio"),
                             ("uninstall", uninstall, "remove what setup brought")):
        sub = subs.add_parser(name, help=about, description=about.capitalize() + ".")
        sub.set_defaults(run=run)
        if name == "setup" and settings.MAC:
            sub.add_argument("--no-app", action="store_true", help="only the speech programs and models")
        if name == "config":
            sub.add_argument("--edit", action="store_true", help="open your settings file in $EDITOR, or print where it is")
        if name == "uninstall":
            sub.add_argument("--all", action="store_true", help="also your settings, voices and what it remembers")
    args = top.parse_args()
    try:
        return getattr(args, "run", start)(args)
    except Stop as err:
        return str(err)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
