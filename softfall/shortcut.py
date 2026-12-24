"""Ctrl+Alt+Space on desktops where Softfall has no extension to listen for it: one line in the config of the compositor, or a launcher for KDE."""

import os
import re
from pathlib import Path

import doctor
import settings

KEYS = "Ctrl+Alt+Space"
NOTE = "Softfall: open or close the orb"
config = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
kde = settings.data / "kglobalaccel/io.softfall.Desktop.desktop"


def desktop():
    names = os.getenv("XDG_CURRENT_DESKTOP", "").lower().split(":")
    return next((x for x in ("kde", "hyprland", "sway", "i3") if x in names), "i3" if os.getenv("I3SOCK") else "")


def place(start):
    """Which file takes the shortcut, what goes into it and how the desktop reads it again. None where Softfall does not know."""
    kind = desktop()
    if kind == "hyprland":
        lua, old = config / "hypr/hyprland.lua", config / "hypr/hyprland.conf"  # Hyprland reads the first of the two that is there
        if lua.exists():
            return lua, f'hl.bind("CTRL + ALT + space", hl.dsp.exec_cmd([[{start}]])) -- {NOTE}', ()
        return old, f"# {NOTE}\nbind = CTRL ALT, space, exec, {start}", ()
    if kind == "sway":
        return config / "sway/config", f"# {NOTE}\nbindsym Ctrl+Mod1+space exec {start}", ("swaymsg", "reload")
    if kind == "i3":
        mine = next((x for x in (config / "i3/config", Path.home() / ".i3/config") if x.exists()), config / "i3/config")
        return mine, f"# {NOTE}\nbindsym Ctrl+Mod1+space exec --no-startup-id {start}", ("i3-msg", "reload")
    return None


def taken(text):
    """Does a line of the person's own already use these keys?"""
    return any(re.search(r"\bspace\b", x) and re.search(r"ctrl|control", x) and re.search(r"\balt\b|mod1", x) for x in text.lower().splitlines() if not x.lstrip().startswith(("#", "--")))


def there():
    if desktop() == "kde":
        return kde.exists()
    spot = place("")
    return bool(spot) and spot[0].exists() and NOTE in spot[0].read_text()


def add(start, launcher):
    """Returns what to tell the person."""
    if desktop() == "kde":
        kde.parent.mkdir(parents=True, exist_ok=True)
        kde.write_text(launcher.replace("Type=Application\n", f"Type=Application\nX-KDE-Shortcuts={KEYS}\n", 1))
        return f"{KEYS} opens the orb from your next login on. Change it in System Settings under Shortcuts."
    file, line, again = place(start)
    try:
        text = file.read_text()
        if taken(text):
            return f"{KEYS} is used in {file} already. Give the orb another one there:\n  {line.splitlines()[-1]}"
        with file.open("a") as out:
            out.write("\n" * (not text.endswith("\n")) + f"\n{line}\n")
    except OSError as err:
        return f"{file} could not be changed ({err.strerror}). Add this yourself:\n  {line.splitlines()[-1]}"
    if again and doctor.run(*again)[0]:
        return f"{KEYS} opens and closes the orb once you reload your desktop's config."
    return f"{KEYS} opens and closes the orb."


def remove():
    """Take away what add() wrote and nothing else."""
    kde.unlink(missing_ok=True)
    spot = place("")
    if not spot or not spot[0].exists():
        return
    lines = spot[0].read_text().splitlines(keepends=True)
    kept, skip = [], False
    for x in lines:
        if skip or NOTE in x:
            skip = NOTE in x and x.startswith("#")  # its line comes next
            continue
        kept.append(x)
    if kept != lines:
        if kept and not kept[-1].strip():
            kept.pop()
        spot[0].write_text("".join(kept))
