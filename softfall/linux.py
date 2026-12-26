"""Any Linux desktop: computer-use-linux sees and does everything. gnome.py replaces the parts its extension does better."""

import contextlib
import ctypes
import json
import math
import os
import re
import select
import socket
import struct
import threading
import time
from pathlib import Path

from gi.repository import Gio, GLib

import hands
import settings
from computer import Computer, Refused, pieces
from hands import Look, View
from intent import norm
from models import Trouble

A11Y = "org.a11y.atspi."
OWN = 0.25  # seconds after our own input in which activity is not the user's


def start():
    # Softfall shows its own cursor, so the Computer Use banner and glow stay off here.
    return Computer(settings.helper() or "computer-use-linux", "mcp", COMPUTER_USE_LINUX_INDICATOR="0")


class Controls(hands.Hands):
    """Installed apps and the controls in a window, the same on every desktop."""

    def __init__(self, shell, alive):
        super().__init__(shell, alive)
        self.computer = start()
        self.computer.alive = alive
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        addr = bus.call_sync("org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress", None, None, 0, 2000, None).unpack()[0]
        flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
        self.a11y = Gio.DBusConnection.new_for_address_sync(addr, flags, None, None)

    def installed(self):
        apps = {}
        for a in Gio.AppInfo.get_all():
            if a.should_show() and a.get_id():
                for name in {a.get_name(), a.get_display_name()}:
                    apps.setdefault(norm(name), a.get_id())
        return apps

    def title(self, app):
        try:
            return Gio.DesktopAppInfo.new(app).get_name()
        except TypeError:
            return app

    def see(self, win, wid, words=False):
        state = self.computer.call("get_app_state", window_id=wid, include_screenshot=False, visible_only=not (words or self.words))
        nodes = state.get("accessibility_tree") or []
        if rest := state.get("accessibility_tree_spill"):
            # A crowded window does not fit into the answer. The file has all of it, until the next look.
            with contextlib.suppress(OSError, ValueError):
                nodes = json.loads(Path(rest["path"]).read_text())
        return Look(win, wid, state.get("snapshot_id"), nodes, state.get("typing"))

    def read(self, win, words=False):
        try:
            return self.see(win, win["id"], words)
        except Refused:
            return None  # the window changed meanwhile

    def ref(self, node, iface, method, args=None):
        name, path = re.match(r"([^/]+)(/.*)", node["object_ref"]).groups()
        return self.a11y.call_sync(name, path, A11Y + iface, method, args, None, 0, 700, None).unpack()

    def place(self, node, look):
        """Screen rectangle of a control, if its corner is in the window."""
        at, win = self.box(node, look), look.win
        return at if at and -1 <= at["x"] - win["x"] < win["w"] and -1 <= at["y"] - win["y"] < win["h"] else None

    def box(self, node, look):
        """Screen rectangle of a control, also where it reaches out of the window. GTK 4 only knows window coordinates on Wayland."""
        try:
            x, y, w, h = self.ref(node, "Component", "GetExtents", GLib.Variant("(u)", (1,)))[0]
        except (GLib.Error, KeyError, AttributeError):
            return None
        win = look.win
        # Chrome counts from the edge of its shadow, GTK from the edge of the window. The size of the whole tells which.
        dx, dy, whole = win.get("shadow", (0, 0, 0))
        if dx and any(n.get("role") in ("frame", "window") and (n.get("bounds") or {}).get("width") == whole for n in look.nodes):
            x, y = x - dx, y - dy
        if w <= 0 or h <= 0:
            return None
        return {"x": win["x"] + x, "y": win["y"] + y, "w": w, "h": h}

    def press(self, node, look):
        good = next((a for a in node.get("actions") or [] if a.lower() in ("click", "press", "activate", "jump", "toggle", "select", "open")), None)
        if good is None:
            return False
        try:
            return bool(self.computer.call("perform_action", action=good, element_index=node["index"], snapshot_id=look.snapshot, window_id=look.wid).get("ok"))
        except Refused:
            return False

    def grab(self, node):
        try:
            return self.ref(node, "Component", "GrabFocus")[0]
        except (GLib.Error, KeyError, AttributeError):
            return False

    def focus(self, node, look, at):
        if not self.grab(node) and at:
            self.tap(at["x"] + at["w"] / 2, at["y"] + at["h"] / 2)
        self.pause(0.12)

    def selected(self, node):
        """Is some of its text selected right now?"""
        try:
            return self.ref(node, "Text", "GetNSelections")[0] > 0 and len(set(self.ref(node, "Text", "GetSelection", GLib.Variant("(i)", (0,))))) > 1
        except (GLib.Error, KeyError, AttributeError):
            return False

    def insert(self, node, look, text):
        # Text set directly goes beside a selection, not over it. Typed text replaces it.
        if not node.get("supports_editable_text") or "\n" in text or self.selected(node):
            return False
        args = {"element_index": node["index"], "snapshot_id": look.snapshot, "window_id": look.wid}
        return bool(self.computer.call("type_text", text=text, paste_fallback=False, **args).get("ok"))

    def url(self, address):
        Gio.AppInfo.launch_default_for_uri(hands.web(address), None)


class Hands(Controls):
    def __init__(self, shell, alive):
        super().__init__(shell, alive)
        self.names = {}
        for app in Gio.AppInfo.get_all():
            for key in (app.get_id(), app.get_startup_wm_class()):
                if key:
                    self.names.setdefault(key.lower().removesuffix(".desktop"), app.get_name())
        self.own = 0.0  # until when activity counts as ours
        self.blind = 0.0  # until when not to try another picture: a refusal can take seconds
        self.scale = 1.0  # captured pixels for one pixel of the desktop

    # ---- windows and the user's own hands

    def watch(self, tell):
        for job in (self.windows, self.activity):
            threading.Thread(target=job, args=(tell,), daemon=True).start()

    def called(self, w):
        for key in (w.get("app_id"), w.get("wm_class")):
            if key:
                key = key.lower().removesuffix(".desktop")
                if name := self.names.get(key) or self.names.get(key.rsplit(".", 1)[-1]):
                    return name
                return key if "__" in key else key.rsplit(".", 1)[-1]  # a page opened as an app is called after its address
        return ""

    def windows(self, tell):
        computer, last, focus = start(), None, None  # its own server, so watching never waits for acting
        while True:
            try:
                got = computer.call("list_windows")["windows"]
            except (Trouble, KeyError):
                time.sleep(1)
                continue
            seen = []
            for w in got:
                box = w.get("bounds") or {}
                seen.append({"id": w["window_id"], "title": w.get("title") or "", "app": self.called(w), "pid": w.get("pid"), "x": box.get("x", 0), "y": box.get("y", 0),
                             "w": box.get("width", 0), "h": box.get("height", 0), "focused": bool(w.get("focused")), "by_title": w.get("backend") in ("labwc", "wlr-foreign-toplevel")})
            # The orb takes the keyboard while you type into it. The window you were in is still the one you mean.
            now = next((w for w in seen if w["focused"]), None) or next((w for w in seen if focus and w["id"] == focus["id"]), None)
            if (seen, now) != (last, focus):
                last, focus = seen, now
                tell({"t": "desk", "focus": now, "windows": seen})
            time.sleep(0.12)

    def ours(self):
        return time.monotonic() < self.own

    def activity(self, tell):
        for watch in (wayland_activity, x11_activity):
            try:
                watch(tell, self.ours)
            except (OSError, KeyError, AttributeError) as err:
                print(f"Softfall: {watch.__name__}: {err!r}")

    # ---- seeing

    def picture(self, look):
        """Add a picture to a look. It passes through memory only."""
        look.picture = None
        if not look.wid or time.monotonic() < self.blind:
            return
        # What Softfall shows over the window is no part of it. Two pictures of the screen later it is gone from there.
        self.shell.send(t="veil", on=False)
        time.sleep(0.035)
        args = {"window_id": look.wid, "raise_window": False, "max_width": View.LONG, "max_height": View.LONG, "format": "jpeg"}
        try:
            got = self.computer.rpc("tools/call", {"name": "screenshot", "arguments": args})["content"]
        except Refused:
            self.blind = time.monotonic() + 60
            return
        finally:
            self.shell.send(t="veil", on=True)
        image = next(c["data"] for c in got if c["type"] == "image")
        facts = json.loads(next(c["text"] for c in got if c["type"] == "text"))
        win = look.win
        if not facts.get("cropped_to_window") or not win["w"]:
            return
        self.scale = facts["coordinate_width"] / win["w"]
        look.picture = View(image, facts["width"], facts["height"], {k: win[k] for k in "xywh"})

    # ---- doing

    def do(self, name, **args):
        self.own = math.inf
        try:
            got = self.computer.call(name, **args)
        except Refused as err:
            if self.into:  # the helper may have seen another window first, and the list of windows follows in a moment
                self.pause(0.3)
                self.stay()
            why = err.why
            with contextlib.suppress(ValueError, TypeError, KeyError):
                why = str(json.loads(why)["message"] or "")  # the rest of its answer is for programs
            raise Trouble(re.sub(r"\s+", " ", why)[:160] or "That didn’t work.") from None
        finally:
            self.own = time.monotonic() + OWN
        if got.get("ok") is False:
            raise Trouble("That didn’t work.")
        return True

    def click(self, node, look, button="left", times=1):
        self.glide(node, look, tap=True)
        self.alive()
        plain = button == "left" and times == 1
        if plain and node.get("role") in hands.EDITABLE:
            self.focus(node, look, None)
        elif not plain or not self.press(node, look):
            # It knows how this desktop maps a control to the screen.
            self.do("click", element_index=node["index"], snapshot_id=look.snapshot, window_id=look.wid, button=button, click_count=times)
            self.pause(0.3)

    def press(self, node, look):
        self.own = math.inf
        try:
            return super().press(node, look)
        finally:
            self.own = time.monotonic() + OWN

    def focus(self, node, look, at):
        if not self.grab(node):
            self.do("click", element_index=node["index"], snapshot_id=look.snapshot, window_id=look.wid)
        self.pause(0.12)

    def send(self, kind, **args):
        return getattr(self, "send_" + kind)(**args)

    def send_open(self, app):
        name = self.title(app)
        running = next((w for w in self.desk["windows"] if norm(w["app"]) == norm(name)), None)
        if running:
            return self.do("activate_window", window_id=running["id"])
        self.own = time.monotonic() + OWN
        return Gio.DesktopAppInfo.new(app).launch([], None)

    def send_secret(self):
        """Is the caret in a password field?"""
        look = self.look() if self.look_now.stale else self.look_now
        return any("focused" in n.get("states", []) and ("password" in (n.get("role") or "") or n.get("role") in hands.EDITABLE and hands.SECRET.search(n.get("name") or "")) for n in look.nodes)

    def send_type(self, text):
        for part in pieces(text):
            self.alive()
            # Told the window, the helper would bring it back in front of what the person may be using now.
            self.stay()
            self.begun = True
            self.do("type_text", text=part)
            self.there += part
        return True

    def send_key(self, keys):
        names = {"Control_L": "ctrl", "Shift_L": "shift", "Alt_L": "alt", "Super_L": "super", "Return": "enter"}
        return self.do("press_key", key="+".join(names.get(k, k.replace("_", "")) for k in keys))

    def send_click(self, x, y, times=1, button="left"):
        return self.do("click", x=round(x * self.scale), y=round(y * self.scale), click_count=times, button=button)

    def send_drag(self, x, y, x2, y2):
        return self.do("drag", **{k: round(v * self.scale) for k, v in (("start_x", x), ("start_y", y), ("end_x", x2), ("end_y", y2))})

    def send_focus(self, win):
        return self.do("activate_window", window_id=win)

    def send_scroll(self, x, y, dy):
        self.shell.send(t="lean", way=1 if dy > 0 else -1)
        # One notch moves most apps by about 100 pixels, and a page is five of them.
        self.do("scroll", x=round(x * self.scale), y=round(y * self.scale), direction="down" if dy > 0 else "up", pages=min(abs(dy) / 500, 40))


def wayland_activity(tell, ours):
    """Ask the compositor when the user is active, over its own wire protocol (ext-idle-notify)."""
    path = Path(os.environ["XDG_RUNTIME_DIR"]) / os.environ["WAYLAND_DISPLAY"]
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(str(path))

        def send(thing, op, *args):
            body = b""
            for a in args:
                raw = a.encode() + b"\0" if isinstance(a, str) else None
                body += struct.pack("=I", a) if raw is None else struct.pack("=I", len(raw)) + raw + b"\0" * (-len(raw) % 4)
            s.sendall(struct.pack("=II", thing, (len(body) + 8) << 16 | op) + body)

        registry, ready, seat, notifier, idle = 2, 3, 4, 5, 6
        send(1, 1, registry)
        send(1, 0, ready)
        found, rest, active = {}, b"", False
        while True:
            if select.select([s], [], [], 0.1)[0]:
                got = s.recv(65536)
                if not got:
                    raise OSError("the compositor closed the connection")
                rest += got
            while len(rest) >= 8 and len(rest) >= (size := struct.unpack_from("=I", rest, 4)[0] >> 16):
                thing, op, body, rest = *struct.unpack_from("=IH", rest), rest[8:size], rest[size:]
                if thing == 1 and op == 0:
                    raise OSError("the compositor refused idle notifications")
                if thing == registry and op == 0:
                    name, length = struct.unpack_from("=II", body)
                    found[body[8 : 7 + length].decode()] = name
                elif thing == ready:
                    if not {"wl_seat", "ext_idle_notifier_v1"} <= found.keys():
                        raise OSError("this compositor has no idle notifications")
                    send(registry, 0, found["wl_seat"], "wl_seat", 1, seat)
                    send(registry, 0, found["ext_idle_notifier_v1"], "ext_idle_notifier_v1", 1, notifier)
                    send(notifier, 1, idle, 100, seat)
                elif thing == idle:
                    active = op == 1
            if active and not ours():
                tell({"t": "user"})


def x11_activity(tell, ours):
    """The time since the last input, and the Escape key, read from the X server."""
    x, xss = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXss.so.1")

    class Info(ctypes.Structure):
        _fields_ = [("window", ctypes.c_ulong), ("state", ctypes.c_int), ("kind", ctypes.c_int), ("since", ctypes.c_ulong), ("idle", ctypes.c_ulong), ("mask", ctypes.c_ulong)]

    x.XOpenDisplay.restype = ctypes.c_void_p
    x.XDefaultRootWindow.restype = ctypes.c_ulong
    display = ctypes.c_void_p(x.XOpenDisplay(None))
    if not display:
        raise OSError("no X server")
    root, info, keys = x.XDefaultRootWindow(display), Info(), ctypes.create_string_buffer(32)
    escape = x.XKeysymToKeycode(display, ctypes.c_ulong(0xFF1B))
    while True:
        time.sleep(0.05)
        xss.XScreenSaverQueryInfo(display, ctypes.c_ulong(root), ctypes.byref(info))
        if info.idle < 60 and not ours():
            x.XQueryKeymap(display, keys)
            tell({"t": "escape" if keys.raw[escape // 8] >> escape % 8 & 1 else "user"})
