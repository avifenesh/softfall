"""Ctrl+Alt+Space on desktops where Softfall has no extension to listen for it: one line in the config of the compositor, or a launcher for KDE."""

import errno
import glob
import os
import re
import shutil
import tempfile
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


def read(file):
    """Any bytes and any line ends come back the way they were."""
    with file.open(encoding="utf-8", errors="surrogateescape", newline="") as f:
        return f.read()


def write(file, text):
    """All of it or nothing: a full disk must not cost somebody their config."""
    if not os.access(file, os.W_OK):
        raise OSError(errno.EACCES, "it is read-only")
    file = file.resolve()  # a link to a dotfiles folder stays a link
    fd, new = tempfile.mkstemp(prefix=f".{file.name}.", dir=file.parent)
    try:
        with open(fd, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
            f.write(text)
        shutil.copymode(file, new)
        os.replace(new, file)
    except BaseException:
        Path(new).unlink(missing_ok=True)
        raise


def whole(file, seen):
    """The lines of a config and of the files it brings in."""
    file = file.resolve()
    if file in seen or not file.is_file():
        return []
    seen.add(file)
    try:
        lines = read(file).splitlines()
    except OSError:
        return []
    for x in list(lines):
        if more := re.match(r"\s*(?:source\s*=|include\s)\s*[\"']?([^\"'#]+)", x):
            path = os.path.expandvars(os.path.expanduser(more[1].strip()))
        elif more := re.match(r"\s*(?:local\s.*=\s*)?(?:require|dofile)\s*\(?\s*[\"']([^\"']+)", x):
            path = more[1] if more[1].endswith(".lua") else more[1].replace(".", "/") + ".lua"
        else:
            continue
        for found in sorted(glob.glob(os.path.join(file.parent, path))):
            lines += whole(Path(found), seen)
    return lines


def taken(lines):
    """Does a line of the person's own already use these keys?"""
    lines = [x for x in lines if not x.lstrip().startswith(("#", "--")) and "kb_options" not in x]
    names = dict(m.groups() for x in lines if (m := re.match(r"\s*(?:set\s+|local\s+)?(\$?\w+)\s*=?\s*[\"']?([^\"'#]+)", x)) and (x.lstrip().startswith(("set", "local", "$"))))
    for x in lines:
        for _ in range(3):  # a name may stand for other names
            for name in sorted(names, key=len, reverse=True):
                x = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", lambda _, name=name: names[name], x)
        x = x.lower()
        if re.search(r"(?<![a-z])space(?![a-z])|(?<!\w)(?:code:)?65(?!\w)", x) and re.search(r"ctrl|control", x) and re.search(r"alt(?!gr)|mod1", x):
            return True
    return False


def there():
    if desktop() == "kde":
        return kde.exists()
    spot = place("")
    try:
        return bool(spot) and spot[0].exists() and NOTE in read(spot[0])
    except OSError:
        return False


def add(start, launcher):
    """Returns what to tell the person."""
    if desktop() == "kde":
        kde.parent.mkdir(parents=True, exist_ok=True)
        kde.write_text(launcher.replace("Type=Application\n", f"Type=Application\nX-KDE-Shortcuts={KEYS}\n", 1))
        return f"{KEYS} opens the orb from your next login on. Change it in System Settings under Shortcuts."
    file, line, again = place(start)
    try:
        text = read(file)
        if taken(whole(file, set())):
            return f"{KEYS} is used in your config already. Give the orb other keys in {file}:\n  {line.splitlines()[-1]}"
        end = "\r\n" if "\r\n" in text else "\n"
        write(file, text + end * (bool(text) and not text.endswith("\n")) + f"\n{line}\n".replace("\n", end))
    except OSError as err:
        return f"{file} could not be changed ({err.strerror}). Add this yourself:\n  {line.splitlines()[-1]}"
    if again and doctor.run(*again)[0]:
        return f"{KEYS} opens and closes the orb once you reload your desktop's config."
    return f"{KEYS} opens and closes the orb."


def remove():
    """Take away what add() wrote and nothing else, whichever desktop is running now. Returns what could not be changed."""
    kde.unlink(missing_ok=True)
    left = []
    for file in (config / "hypr/hyprland.lua", config / "hypr/hyprland.conf", config / "sway/config", config / "i3/config", Path.home() / ".i3/config"):
        try:
            if not file.exists():
                continue
            lines = read(file).splitlines(keepends=True)
            kept, note = [], False
            for x in lines:
                ours = note and "space" in x and "softfall" in x
                note = NOTE in x and x.startswith("#")
                if NOTE in x or ours:
                    if NOTE in x and kept and not kept[-1].strip():
                        kept.pop()  # the empty line above it came with it
                    continue
                kept.append(x)
            if kept != lines:
                write(file, "".join(kept))
        except OSError as err:
            left.append(f"{file} still has the shortcut ({err.strerror}). Remove the line with softfall in it.")
    return left
