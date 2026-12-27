"""Starts Softfall's own command, softfall/cli.py, with a Python it works with. In the wheel this is softfall_app/__init__.py."""

import os
import subprocess
import sys
from pathlib import Path

UV_START = ["uv", "run", "--quiet", "--no-project", "--python", "3.12"]
SKIP_VOICE_SUBCOMMANDS = frozenset({"setup", "uninstall"})


def voice_python(home=None):
    base = Path(home) if home is not None else Path.home()
    voice = base / ".local/share/softfall/voice/bin/python"
    if voice.is_file() and os.access(voice, os.X_OK):
        return str(voice)
    return None


def voice_python_healthy(python):
    try:
        res = subprocess.run(
            [python, "-c", "import encodings, pathlib"],
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def start_command(mac=None, home=None, args=()):
    if mac is None:
        mac = sys.platform == "darwin"
    if not mac:
        # On Linux it needs the system's own Python, which has GTK.
        return ["/usr/bin/python3"]
    if args and args[0] in SKIP_VOICE_SUBCOMMANDS:
        return list(UV_START)
    voice = voice_python(home)
    if voice and voice_python_healthy(voice):
        return [voice]
    return list(UV_START)


def main():
    cli = str(Path(__file__).resolve().parent / "softfall/cli.py")
    mac = sys.platform == "darwin"
    start = start_command(mac=mac, args=sys.argv[1:])
    try:
        os.execvp(start[0], [*start, cli, *sys.argv[1:]])
    except OSError:
        if mac and start[0] != "uv":
            try:
                os.execvp(UV_START[0], [*UV_START, cli, *sys.argv[1:]])
            except OSError:
                pass
        sys.exit("Softfall needs uv on a Mac: https://docs.astral.sh/uv" if mac else "Softfall needs Python 3.11 or later at /usr/bin/python3.")
