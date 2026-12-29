"""Any Linux desktop: computer-use-linux sees and does everything. gnome.py replaces the parts its extension does better."""

import contextlib
import ctypes
import json
import math
import os
import re
import select
import shutil
import socket
import struct
import subprocess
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
FOCUSED = 1 << 12  # Atspi.StateType.FOCUSED in the first word of Accessible.GetState
OWN = 0.25  # seconds after our own input in which activity is not the user's
CLIP_MAX = 8 * 1024 * 1024  # do not risk clobbering huge copied images/files (>8 MB)
_CLIP_SKIP = frozenset({"TARGETS", "TIMESTAMP", "MULTIPLE", "SAVE_TARGETS", "DELETE", "ATOM", "INTEGER"})
_CLIP_ORDER = (
    "text/plain;charset=utf-8",
    "UTF8_STRING",
    "text/plain",
    "text/html",
    "text/rtf",
    "text/uri-list",
    "image/png",
    "image/jpeg",
)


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
        look = Look(win, wid, state.get("snapshot_id"), nodes, state.get("typing"))
        look.scope_browser(self.look_now, nodes)
        return look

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

    @staticmethod
    def action(node):
        return next((a for a in node.get("actions") or [] if a.lower() in ("click", "press", "activate", "jump", "toggle", "select", "open")), None)

    def approach(self, node, look, button, times):
        # AT-SPI targets the control itself. Let the app handle activation
        # while the cursor animates. Keep the lead-in for physical clicks.
        direct = node.get("object_ref") if node.get("role") in hands.EDITABLE else self.action(node)
        if self.pace <= 1 and button == "left" and times == 1 and direct:
            return self.glide(node, look, wait=0, tap=True)
        return super().approach(node, look, button, times)

    def press(self, node, look):
        good = self.action(node)
        if good is None:
            return False
        reply = self.computer.call("perform_action", action=good, element_index=node["index"], snapshot_id=look.snapshot, window_id=look.wid)
        return hands.accepted(reply)

    def wait_for_notice(self, node, before):
        """Wait for the target app to change a label. Only a fresh tree can confirm the save."""
        sender = ((node or {}).get("object_ref") or "").partition("/")[0]
        if not re.fullmatch(r":\d+\.\d+", sender):
            return False
        db, context = self.a11y, GLib.MainContext.new()
        registry = A11Y + "Registry"
        event = "object:property-change:accessible-name"
        changed = False

        def notified(*_):
            nonlocal changed
            changed = True

        context.push_thread_default()
        try:
            sub = db.signal_subscribe(sender, A11Y + "Event.Object", "PropertyChange", None, "accessible-name",
                                      Gio.DBusSignalFlags.NONE, notified)
        finally:
            context.pop_thread_default()
        try:
            db.call_sync(registry, "/org/a11y/atspi/registry", registry, "RegisterEvent",
                         GLib.Variant("(sass)", (event, [], sender)), None, 0, 700, None)
            deadline = time.monotonic() + hands.COMES
            while not changed and not self.look_now.replaced and self.desk["focus"] == before.win and time.monotonic() < deadline:
                context.iteration(False)
                if not changed:
                    self.pause(0.016)
            return True
        except GLib.Error:
            return False
        finally:
            db.signal_unsubscribe(sub)
            with contextlib.suppress(GLib.Error):
                db.call_sync(registry, "/org/a11y/atspi/registry", registry, "DeregisterEvent",
                             GLib.Variant("(ss)", (event, sender)), None, 0, 700, None)

    def grab(self, node):
        try:
            ok = self.ref(node, "Component", "GrabFocus")[0]
        except (GLib.Error, KeyError, AttributeError):
            return False
        if ok and getattr(self, "look_now", None) is not None:
            self.look_now.stale = True
        return ok

    def close(self):
        close = getattr(getattr(self, "computer", None), "close", None)
        if callable(close):
            with contextlib.suppress(Exception):
                close()

    @staticmethod
    def _clip_backend():
        if os.getenv("WAYLAND_DISPLAY") and shutil.which("wl-copy") and shutil.which("wl-paste"):
            return "wl"
        if os.getenv("DISPLAY"):
            if shutil.which("xclip"):
                return "xclip"
            if shutil.which("xsel"):
                return "xsel"
        if shutil.which("wl-copy") and shutil.which("wl-paste"):
            return "wl"
        return ""

    def can_paste(self):
        if self.clipboard_enabled is not None:
            return bool(self.clipboard_enabled)
        return not os.getenv("SOFTFALL_COMPUTER") and isinstance(getattr(self, "computer", None), Computer) and bool(self._clip_backend())

    def paste_keys(self):
        return ("Control_L", "v")

    _CLIP_CONCEALED = re.compile(r"passwordmanager|concealed|transient|keepass|1password", re.IGNORECASE)
    _PLAIN_MIMES = frozenset({
        "text/plain;charset=utf-8", "text/plain", "UTF8_STRING", "STRING", "TEXT", "text/plain;charset=us-ascii",
    })

    @staticmethod
    def _pick_mimes(available):
        clean = [m.strip() for m in available if m.strip() and m.strip() not in _CLIP_SKIP]
        chosen = [m for m in _CLIP_ORDER if m in clean]
        if not chosen:
            chosen = [m for m in clean if "/" in m][:2]
        return chosen[:4]

    def _safe_plain_mimes(self, raw_lines):
        """Return plain-text MIME types to save, [] if empty, or None if concealed/rich multi-MIME."""
        all_types = [m.strip() for m in raw_lines if m.strip()]
        if any(self._CLIP_CONCEALED.search(m) for m in all_types):
            return None
        clean = [m for m in all_types if m not in _CLIP_SKIP]
        if not clean:
            return []
        # wl-copy/xclip can only restore one MIME type; skip paste if clipboard holds rich/non-text data.
        if any(m not in self._PLAIN_MIMES for m in clean):
            return None
        return self._pick_mimes(clean)

    def clipboard_save(self):
        backend = self._clip_backend()
        if not backend:
            return None
        if backend == "wl":
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                listed = subprocess.run(["wl-paste", "--list-types"], check=False, capture_output=True, text=True, timeout=0.5)
                if listed.returncode != 0:
                    if "nothing is copied" in (listed.stderr or "").lower():
                        return {"kind": "wl", "empty": True, "types": {}}
                    return None
                mimes = self._safe_plain_mimes(listed.stdout.splitlines())
                if mimes is None:
                    return None
                if not mimes:
                    return {"kind": "wl", "empty": True, "types": {}}
                saved, total = {}, 0
                for mime in mimes:
                    got = subprocess.run(["wl-paste", "--no-newline", "--type", mime], check=False, capture_output=True, timeout=0.5)
                    if got.returncode == 0:
                        total += len(got.stdout)
                        if total > CLIP_MAX:
                            return None
                        saved[mime] = got.stdout
                if not saved:
                    return None
                return {"kind": "wl", "empty": False, "types": saved}
            return None
        if backend == "xclip":
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                listed = subprocess.run(["xclip", "-selection", "clipboard", "-t", "TARGETS", "-o"], check=False, capture_output=True, text=True, timeout=0.5)
                if listed.returncode != 0:
                    return None
                mimes = self._safe_plain_mimes(listed.stdout.splitlines())
                if mimes is None:
                    return None
                if not mimes:
                    return {"kind": "xclip", "empty": True, "types": {}}
                saved, total = {}, 0
                for mime in mimes:
                    got = subprocess.run(["xclip", "-selection", "clipboard", "-t", mime, "-o"], check=False, capture_output=True, timeout=0.5)
                    if got.returncode == 0:
                        total += len(got.stdout)
                        if total > CLIP_MAX:
                            return None
                        saved[mime] = got.stdout
                if not saved:
                    return None
                return {"kind": "xclip", "empty": False, "types": saved}
            return None
        if backend == "xsel":
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                got = subprocess.run(["xsel", "--clipboard", "--output"], check=False, capture_output=True, timeout=0.5)
                if got.returncode != 0:
                    return None
                if len(got.stdout) > CLIP_MAX:
                    return None
                return {"kind": "xsel", "empty": not got.stdout, "data": got.stdout}
            return None
        return None

    def clipboard_set(self, text):
        backend = self._clip_backend()
        raw = text.encode("utf-8")
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            if backend == "wl":
                out = subprocess.run(["wl-copy", "--type", "text/plain;charset=utf-8"], input=raw, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.0)
                return out.returncode == 0
            if backend == "xclip":
                out = subprocess.run(["xclip", "-selection", "clipboard", "-t", "UTF8_STRING", "-i"], input=raw, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.0)
                return out.returncode == 0
            if backend == "xsel":
                out = subprocess.run(["xsel", "--clipboard", "--input"], input=raw, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.0)
                return out.returncode == 0
        return False

    def clipboard_restore(self, saved):
        if not isinstance(saved, dict):
            return
        kind = saved.get("kind")
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            if kind == "wl":
                if saved.get("empty"):
                    subprocess.run(["wl-copy", "--clear"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.0)
                    return
                types = saved.get("types") or {}
                mime = next((m for m in _CLIP_ORDER if m in types), next(iter(types), None))
                if mime:
                    subprocess.run(["wl-copy", "--type", mime], input=types[mime], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.0)
            elif kind == "xclip":
                if saved.get("empty"):
                    subprocess.run(["xclip", "-selection", "clipboard", "-i"], input=b"", check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.0)
                    return
                types = saved.get("types") or {}
                mime = next((m for m in _CLIP_ORDER if m in types), next(iter(types), None))
                if mime:
                    subprocess.run(["xclip", "-selection", "clipboard", "-t", mime, "-i"], input=types[mime], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.0)
            elif kind == "xsel":
                if saved.get("empty"):
                    subprocess.run(["xsel", "--clipboard", "--clear"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.0)
                else:
                    subprocess.run(["xsel", "--clipboard", "--input"], input=saved.get("data", b""), check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.0)

    def focus(self, node, look, at):
        grabbed = self.grab(node)
        if not grabbed:
            if not at:
                raise Trouble("I couldn’t focus that field. I didn’t type anything.")
            self.tap(at["x"] + at["w"] / 2, at["y"] + at["h"] / 2)
        if getattr(self, "look_now", None) is not None:
            self.look_now.stale = True
        if grabbed:
            self.pause(0.04)

    def character_count(self, node):
        """Chrome can omit the text object entirely for an empty input."""
        match = re.fullmatch(r"(:\d+\.\d+)(/.*)", node.get("object_ref") or "")
        if match:
            with contextlib.suppress(GLib.Error):
                return self.a11y.call_sync(
                    *match.groups(), "org.freedesktop.DBus.Properties", "Get",
                    GLib.Variant("(ss)", (A11Y + "Text", "CharacterCount")), None, 0, 700, None,
                ).unpack()[0]

    def check_field(self, node, look):
        """GrabFocus can report success while the caret is still in another field."""
        super().check_field(node, look)
        if not node or "editable" not in (node.get("states") or ()):
            return
        if not node.get("object_ref") and "focused" in node["states"]:
            return
        for retry in (False, True):
            if retry:
                self.pause(0.04)
            self.check_target(look)
            try:
                if self.ref(node, "Accessible", "GetState")[0][0] & FOCUSED:
                    return
            except (GLib.Error, AttributeError, KeyError, IndexError, TypeError):
                break
        raise Trouble("I couldn’t confirm focus in that field. I didn’t type anything.")

    def select_replacement(self, node, look):
        if not node or not node.get("object_ref") or node.get("role") not in hands.EDITABLE:
            return super().select_replacement(node, look)
        text = node.get("text") or {}
        expected = text.get("character_count")
        count = self.character_count(node)
        if type(count) is not int or count < 0 or (type(expected) is int and count != expected):
            raise Trouble("I couldn’t confirm the field length. I didn’t replace the text.")
        self.check_target(look)
        if count == 0:
            return
        self.key((hands.CMD, "a"))
        for retry in (False, True):
            if retry:
                self.pause(0.05)
            self.check_target(look)
            try:
                if self.ref(node, "Text", "GetNSelections")[0] == 1:
                    span = self.ref(node, "Text", "GetSelection", GLib.Variant("(i)", (0,)))
                    if sorted(span) == [0, count]:
                        return
            except (GLib.Error, AttributeError, KeyError):
                break
        raise Trouble("I couldn’t verify the selection. I didn’t replace the text.")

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
        has_param = getattr(getattr(self, "computer", None), "has_param", None)
        if look.wid is not None and callable(has_param) and has_param("type_text", "require_focused_window_id"):
            args["require_focused_window_id"] = look.wid
        return hands.accepted(self.computer.call("type_text", text=text, paste_fallback=False, **args))

    def main_bar(self, look):
        """The scroll bar of what fills the window. A sidebar can have the only one."""
        bar, win = hands.vertical_bar(look), look.win
        if not bar or not win or "sensitive" not in bar["states"] or not (at := self.box(bar, look)):
            return None
        x, y = win["x"] + win["w"] / 2, win["y"] + win["h"] / 2
        if at["x"] <= x or not at["y"] <= y <= at["y"] + at["h"]:
            return None
        # GTK 4 puts the bar directly under the window. Where an app tells the
        # panel it belongs to, that has to reach the middle as well.
        panel = next((n for n in look.nodes if n["index"] == bar.get("parent_index")), None)
        if panel and panel.get("role") not in ("window", "frame", "application"):
            around = self.box(panel, look)
            if around and not around["x"] <= x <= around["x"] + around["w"]:
                return None
        return bar

    def scroll(self, way, amount=0.5, over=None, look=None):
        # A numerical endpoint needs no wheel gesture or pointer round trip.
        # Keep gestures for relative distances, which may use different units.
        view = look or self.look_now
        if (over is None and way in ("to top", "to bottom") and self.pace <= 1
                and view.win and view.snapshot and not view.stale and not view.replaced
                and self.computer.has_param("set_value", "snapshot_id") and (bar := self.main_bar(view))):
            self.alive()
            self.check_target(view)
            target = bar["value"]["minimum" if way == "to top" else "maximum"]
            if target == bar["value"]["current"]:
                return
            if hands.accepted(self.computer.call("set_value", window_id=view.wid, snapshot_id=view.snapshot,
                                                element_index=bar["index"], value=str(target))):
                return
        super().scroll(way, amount, over, look)

    def url(self, address):
        if not Gio.AppInfo.launch_default_for_uri(hands.web(address), None):
            raise Trouble("I couldn’t open that page.")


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

    def _capture_view(self, look, annotate=False):
        args = {"window_id": look.wid, "raise_window": False, "max_width": View.LONG, "max_height": View.LONG, "format": "jpeg"}
        if annotate:
            args["annotate"] = True
        got = self.computer.rpc("tools/call", {"name": "screenshot", "arguments": args})["content"]
        image = next(c["data"] for c in got if c["type"] == "image")
        facts = json.loads(next(c["text"] for c in got if c["type"] == "text"))
        win = look.win
        if not facts.get("cropped_to_window") or not win["w"]:
            return None
        self.scale = facts["coordinate_width"] / win["w"]
        return View(image, facts["width"], facts["height"], {k: win[k] for k in "xywh"})

    def picture(self, look):
        """Add a picture to a look. It passes through memory only."""
        look.picture = None
        if not look.wid or time.monotonic() < self.blind:
            return
        # What Softfall shows over the window is no part of it. Two pictures of the screen later it is gone from there.
        self.shell.send(t="veil", on=False)
        time.sleep(0.035)
        try:
            look.picture = self._capture_view(look, annotate=False)
        except Refused:
            self.blind = time.monotonic() + 60
            return
        finally:
            self.shell.send(t="veil", on=True)

    def annotate(self, look):
        """Delegate Set-of-Marks screenshot annotation to computer-use-linux when supported, else Pillow helper."""
        has_param = getattr(getattr(self, "computer", None), "has_param", None)
        if getattr(look, "wid", None) and not getattr(look, "_tried_marks", False) and time.monotonic() >= self.blind and callable(has_param) and has_param("screenshot", "annotate"):
            look._tried_marks = True
            self.shell.send(t="veil", on=False)
            time.sleep(0.035)
            try:
                view = self._capture_view(look, annotate=True)
                if view is not None:
                    look.picture = view
                    return view
            except (Refused, Trouble, KeyError, StopIteration, ValueError):
                pass
            finally:
                self.shell.send(t="veil", on=True)
        return super().annotate(look)

    # ---- doing

    def _focus_guard(self, name):
        """Non-raising atomic focus guard when computer-use-linux advertises require_focused_window_id."""
        if name not in Computer.ACTS:
            return {}
        has_param = getattr(getattr(self, "computer", None), "has_param", None)
        if not callable(has_param) or not has_param(name, "require_focused_window_id"):
            return {}
        desk = getattr(self, "desk", None)
        win = self.into or (desk.get("focus") if isinstance(desk, dict) else None)
        return {"require_focused_window_id": win["id"]} if win and win.get("id") is not None else {}

    def _wait_focus_change(self, seconds=0.3):
        end = time.monotonic() + seconds
        changed = getattr(self, "changed", None)
        while (left := end - time.monotonic()) > 0:
            self.alive()
            self.tick()
            if hands.another(self.into, self.desk):
                return
            step = min(left, 0.03)
            if changed is not None:
                with changed:
                    if hands.another(self.into, self.desk):
                        return
                    changed.wait(step)
            else:
                time.sleep(step)
        self.alive()

    def do(self, name, **args):
        if "require_focused_window_id" not in args:
            args.update(self._focus_guard(name))
        self.own = math.inf
        try:
            got = self.computer.call(name, **args)
        except Refused as err:
            if self.into:  # the helper may have seen another window first, and the list of windows follows in a moment
                self._wait_focus_change(0.3)
                self.stay(after_error=True)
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
        self.approach(node, look, button, times)
        self.alive()
        plain = button == "left" and times == 1
        if plain and node.get("role") in hands.EDITABLE:
            self.focus(node, look, None)
        elif not plain or not self.press(node, look):
            # It knows how this desktop maps a control to the screen.
            was = self._desk_sig()
            self.do("click", element_index=node["index"], snapshot_id=look.snapshot, window_id=look.wid, button=button, click_count=times)
            self.settle_after(was, max_wait=0.15, min_wait=0.05)

    def press(self, node, look):
        self.own = math.inf
        try:
            return super().press(node, look)
        finally:
            self.own = time.monotonic() + OWN

    def focus(self, node, look, at):
        grabbed = self.grab(node)
        if not grabbed:
            was = self._desk_sig()
            self.do("click", element_index=node["index"], snapshot_id=look.snapshot, window_id=look.wid)
            self.settle_after(was, max_wait=0.15, min_wait=0.05)
        if getattr(self, "look_now", None) is not None:
            self.look_now.stale = True
        if grabbed:
            self.pause(0.04)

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
        if isinstance(getattr(look, "typing", None), dict) and look.typing.get("secret"):
            return True
        for n in look.nodes:
            states = n.get("states") or []
            if "focused" not in states:
                continue
            role = (n.get("role") or "").lower()
            attrs = n.get("attributes") or {}
            if "password" in role or "secret" in states or "password" in str(attrs.get("purpose") or "").lower():
                return True
            if (role in hands.EDITABLE or "editable" in states) and hands.SECRET.search(n.get("name") or ""):
                return True
        return False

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
