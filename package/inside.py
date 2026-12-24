"""Runs inside a container after the package was installed."""

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, "/usr/share/softfall/softfall")
import cli
import doctor
import settings


def out(*cmd):
    return subprocess.run(cmd, check=False, capture_output=True, text=True).stdout


assert out("softfall", "--version") == f"softfall {settings.VERSION}\n"
assert cli.packaged
assert doctor.family(), "this distribution is not known"
assert doctor.has("Gtk=4.0", "Adw=1"), "GTK is missing"
assert settings.helper() == "/usr/lib/softfall/bin/computer-use-linux"
assert "readiness" in json.loads(out(settings.helper(), "doctor"))
for name in ("applications/io.softfall.Desktop.desktop", "applications/io.softfall.Settings.desktop", "icons/hicolor/scalable/apps/softfall.svg",
             "gnome-shell/extensions/softfall@avifenesh/metadata.json", "gnome-shell/extensions/softfall@avifenesh/../softfall/brain.py", "softfall/shell/schemas/gschemas.compiled"):
    assert os.path.exists(f"/usr/share/{name}"), name
assert subprocess.run(["/usr/bin/python3", "-c", "import cairo, gi; gi.require_foreign('cairo')"], check=False).returncode == 0, "cairo is missing"
for module in ("brain", "overlay", "window", "bridge"):
    compile(Path(f"/usr/share/softfall/softfall/{module}.py").read_text(), module, "exec")
os.environ["WAYLAND_DISPLAY"] = "wayland-0"
print(f"{doctor.family()}, Python {sys.version.split()[0]}, layer-shell {'there' if doctor.has('Gtk4LayerShell=1.0') else 'missing: ' + doctor.install('layer')}, helper starts")
