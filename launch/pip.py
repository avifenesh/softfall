"""Starts Softfall's own command, softfall/cli.py, with a Python it works with. In the wheel this is softfall_app/__init__.py."""

import os
import sys
from pathlib import Path


def main():
    cli = str(Path(__file__).resolve().parent / "softfall/cli.py")
    mac = sys.platform == "darwin"
    # On Linux it needs the system's own Python, which has GTK.
    start = ["uv", "run", "--quiet", "--no-project", "--python", "3.12"] if mac else ["/usr/bin/python3"]
    try:
        os.execvp(start[0], [*start, cli, *sys.argv[1:]])
    except OSError:
        sys.exit("Softfall needs uv on a Mac: https://docs.astral.sh/uv" if mac else "Softfall needs Python 3.11 or later at /usr/bin/python3.")
