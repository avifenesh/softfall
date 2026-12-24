#!/usr/bin/python3
"""Softfall's presence on desktops other than GNOME: the orb, its cursor and its words, over everything else.

Runs while the orb is open. Starting it again closes it, so one shortcut does both. KDE, Hyprland, Sway,
niri and COSMIC give it a layer of its own. On X11 it is a window no click lands on.
"""

import contextlib
import ctypes
import json
import math
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

with contextlib.suppress(OSError):
    ctypes.CDLL("libgtk4-layer-shell.so.0", ctypes.RTLD_GLOBAL)  # has to come before GTK
import cairo
import gi

gi.require_foreign("cairo")
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango, PangoCairo

try:
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import Gtk4LayerShell as Layer
except (ValueError, ImportError):
    Layer = None


def layers():
    """Can the compositor give the orb a layer of its own?"""
    return Layer and "Wayland" in type(Gdk.Display.get_default()).__name__ and Layer.is_supported()


here = Path(__file__).resolve().parent
ORB = 52
TINT = {
    "listening": (0.56, 0.85, 1.0), "hearing": (0.56, 0.85, 1.0), "thinking": (0.76, 0.70, 1.0),
    "acting": (0.62, 0.95, 0.80), "hold": (1.0, 0.78, 0.42), "paused": (0.72, 0.74, 0.80), "watching": (0.56, 0.85, 1.0), "muted": (0.52, 0.54, 0.60),
}
RESTING = ("listening", "watching", "muted")
NAME, PATH = "io.softfall.Desktop", "/io/softfall/Desktop"
BUS = f"""<node><interface name="{NAME}"><method name="Toggle"/>
<method name="Request"><arg type="s" direction="in"/><arg type="s" direction="out"/></method></interface></node>"""
CSS = """
window.softfall { background: none; }
.softfall-caption { font-size: 14px; font-weight: 500; color: #f4f5f8; background: rgba(18, 19, 24, 0.86); border-radius: 14px; padding: 9px 15px; }
.softfall-entry { font-size: 14px; color: #f4f5f8; caret-color: #8fd8ff; background: rgba(18, 19, 24, 0.92); border: 1px solid rgba(143, 216, 255, 0.55);
  border-radius: 18px; padding: 5px 14px; outline: none; box-shadow: none; min-width: 310px; }
.softfall-menu { background: rgba(18, 19, 24, 0.95); border: 1px solid rgba(255, 255, 255, 0.10); border-radius: 14px; padding: 5px; }
.softfall-menu button { font-size: 14px; font-weight: 500; color: #f4f5f8; background: none; border: none; box-shadow: none; outline: none; border-radius: 9px; padding: 7px 14px; }
.softfall-menu button:hover { background: rgba(143, 216, 255, 0.16); }
.softfall-target { border: 2px solid rgba(143, 216, 255, 0.95); background: rgba(143, 216, 255, 0.10); border-radius: 9px; }
"""


def smooth(x):
    return 1 - (1 - min(1.0, max(0.0, x))) ** 3


def rounded(cr, x, y, w, h, c):
    for cx, cy, a in ((x + w - c, y + c, -0.5), (x + w - c, y + h - c, 0), (x + c, y + h - c, 0.5), (x + c, y + c, 1)):
        cr.arc(cx, cy, c, a * math.pi, (a + 0.5) * math.pi)
    cr.close_path()


class Fade:
    """Opacity over time: up, stay, down."""

    def __init__(self, widget):
        self.widget, self.steps = widget, []
        widget.set_visible(False)

    def show(self, rise, stay=None, fall=300, wait=0):
        begin = time.monotonic() + wait / 1000
        start = self.widget.get_opacity() if self.widget.get_visible() else 0.0
        self.steps = [(begin, rise / 1000, start, 1.0)]
        if stay is not None:
            self.steps.append((begin + (rise + stay) / 1000, fall / 1000, 1.0, 0.0))
        self.widget.set_opacity(start)
        self.widget.set_visible(True)

    def hide(self, fall=200, wait=0):
        if self.widget.get_visible():
            self.steps = [(time.monotonic() + wait / 1000, fall / 1000, self.widget.get_opacity(), 0.0)]

    def tick(self, now):
        for begin, long, a, b in self.steps:
            if now >= begin:
                self.widget.set_opacity(a + (b - a) * min(1.0, (now - begin) / max(long, 0.001)))
        if self.steps and self.steps[-1][3] == 0 and now > self.steps[-1][0] + self.steps[-1][1]:
            self.steps = []
            self.widget.set_visible(False)
        elif self.steps and self.steps[-1][3] == 1 and now > self.steps[-1][0] + self.steps[-1][1]:
            self.steps = []


class Stage:
    """A transparent sheet over one monitor. Clicks pass through it, except on the orb."""

    def __init__(self, app, monitor):
        self.box = monitor.get_geometry()
        self.window = Gtk.Window(application=app, decorated=False, title="Softfall orb")
        self.window.add_css_class("softfall")
        self.window.set_default_size(self.box.width, self.box.height)
        self.floor = Gtk.Fixed()
        self.window.set_child(self.floor)
        self.x11 = None
        if layers():
            Layer.init_for_window(self.window)
            Layer.set_namespace(self.window, "softfall")
            Layer.set_layer(self.window, Layer.Layer.OVERLAY)
            Layer.set_monitor(self.window, monitor)
            Layer.set_exclusive_zone(self.window, -1)
            for edge in (Layer.Edge.LEFT, Layer.Edge.RIGHT, Layer.Edge.TOP, Layer.Edge.BOTTOM):
                Layer.set_anchor(self.window, edge, True)
            self.window.present()
        else:
            self.window.realize()
            self.x11 = X11(self.window, self.box, monitor.get_scale_factor())
            self.window.present()
            self.x11.place()

    def reach(self, *widgets):
        """Only these take clicks."""
        area = cairo.Region()
        for w in widgets:
            ok, r = w.compute_bounds(self.window)
            if ok:
                area.union(cairo.RectangleInt(int(r.get_x()), int(r.get_y()), math.ceil(r.get_width()), math.ceil(r.get_height())))
        self.window.get_surface().set_input_region(area)

    def keyboard(self, on):
        if self.x11:
            self.x11.keyboard(on)
        else:
            Layer.set_keyboard_mode(self.window, Layer.KeyboardMode.EXCLUSIVE if on else Layer.KeyboardMode.NONE)


class X11:
    """What GTK 4 no longer does itself: a window the window manager leaves alone."""

    def __init__(self, window, box, scale):
        gi.require_version("GdkX11", "4.0")

        self.x, self.xext = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXext.so.6")
        self.x.XOpenDisplay.restype = ctypes.c_void_p
        self.display = ctypes.c_void_p(self.x.XOpenDisplay(None))
        self.xid = ctypes.c_ulong(window.get_surface().get_xid())
        self.box, self.scale, self.before = box, scale, None

        class Attributes(ctypes.Structure):
            _fields_ = [("pixmap", ctypes.c_ulong), ("pixel", ctypes.c_ulong), ("border_pixmap", ctypes.c_ulong), ("border", ctypes.c_ulong), ("bit", ctypes.c_int),
                        ("win", ctypes.c_int), ("store", ctypes.c_int), ("planes", ctypes.c_ulong), ("backing", ctypes.c_ulong), ("under", ctypes.c_int),
                        ("events", ctypes.c_long), ("dont", ctypes.c_long), ("override", ctypes.c_int), ("colormap", ctypes.c_ulong), ("cursor", ctypes.c_ulong)]

        self.x.XChangeWindowAttributes(self.display, self.xid, ctypes.c_ulong(1 << 9), ctypes.byref(Attributes(override=1)))
        self.x.XSync(self.display, 0)

    def place(self):
        b, s = self.box, self.scale
        self.x.XMoveResizeWindow(self.display, self.xid, b.x * s, b.y * s, b.width * s, b.height * s)
        self.up()

    def up(self):
        self.x.XRaiseWindow(self.display, self.xid)
        self.x.XSync(self.display, 0)

    def keyboard(self, on):
        if on:
            before, how = ctypes.c_ulong(), ctypes.c_int()
            self.x.XGetInputFocus(self.display, ctypes.byref(before), ctypes.byref(how))
            self.before = before
        to = self.xid if on else self.before
        if to is not None:
            self.x.XSetInputFocus(self.display, to, 2, ctypes.c_ulong(0))
            self.x.XSync(self.display, 0)

    def clip(self, rects):
        """Without a compositor nothing is transparent, so the window is cut to what it shows."""
        each = (ctypes.c_short * (4 * len(rects)))(*[round(v * self.scale) for r in rects for v in r])
        self.xext.XShapeCombineRectangles(self.display, self.xid, 0, 0, 0, each, len(rects), 0, 0)
        self.x.XFlush(self.display)


class Orb(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="io.softfall.Orb", flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.state, self.level, self.shown = "listening", 0.0, 0.0
        self.hold_ms, self.hold_end, self.low = 1, 0.0, False
        self.path, self.lean, self.entry, self.brain = None, None, None, None
        self.marks, self.sheets, self.drawing, self.muted, self.menu = [], [], 0.0, False, None
        self.requests, self.clock, self.breath, self.where = {}, 0, 0, "top"

    # ---- what you see

    def do_activate(self):
        display = Gdk.Display.get_default()
        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(display, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.solid = not display.is_composited()
        self.stages = [Stage(self, m) for m in display.get_monitors()]
        self.home = self.stages[0]
        self.still = not Gtk.Settings.get_default().get_property("gtk-enable-animations")

        self.orb = Gtk.DrawingArea(content_width=ORB, content_height=ORB, accessible_role=Gtk.AccessibleRole.BUTTON)
        self.orb.update_property([Gtk.AccessibleProperty.LABEL], ["Softfall"])
        self.orb.set_draw_func(self.paint_orb)
        press = Gtk.GestureClick(button=0)
        press.connect("pressed", self.pressed)
        self.orb.add_controller(press)
        self.caption = Gtk.Label(wrap=True, natural_wrap_mode=Gtk.NaturalWrapMode.NONE, max_width_chars=60, css_classes=["softfall-caption"], can_target=False)
        self.target = Gtk.Box(css_classes=["softfall-target"], can_target=False)
        self.cursor = Gtk.DrawingArea(content_width=30, content_height=34, can_target=False)
        self.cursor.set_draw_func(self.paint_cursor)
        self.on = {w: self.home for w in (self.orb, self.caption, self.target, self.cursor)}
        for w in self.on:
            self.home.floor.put(w, 0, 0)
        self.fades = [Fade(w) for w in (self.caption, self.target, self.cursor)]
        self.words, self.box, self.hand = self.fades
        self.at = None
        self.put("top")
        self.wake()
        self.changing = 0
        display.get_monitors().connect("items-changed", self.screens)
        self.begin()

    def screens(self, *_):
        """A screen came or went. Several changes arrive at once, so it waits for the last."""
        if self.changing:
            GLib.source_remove(self.changing)
        self.changing = GLib.timeout_add(400, self.rebuild)

    def rebuild(self):
        monitors = list(Gdk.Display.get_default().get_monitors())
        if not monitors:
            return GLib.SOURCE_CONTINUE
        self.changing = 0
        self.dismiss()
        self.shut_menu()
        marks = [{k: v for k, v in m.items() if k not in ("key", "born", "edges")} for m in self.marks]
        self.draw_marks([])
        for w, stage in self.on.items():
            stage.floor.remove(w)
        old, self.stages = self.stages, [Stage(self, m) for m in monitors]
        self.home, self.at, self.path = self.stages[0], None, None
        for w in self.on:
            self.on[w] = self.home
            self.home.floor.put(w, 0, 0)
        for stage in old:
            stage.window.destroy()
        self.put(self.where)
        self.draw_marks(marks)
        self.clock = 0  # the old one went with its window
        self.wake()
        return GLib.SOURCE_REMOVE

    def wake(self):
        if not self.clock:
            self.clock = self.orb.add_tick_callback(self.frame)

    def breathe(self):
        """At rest the orb only breathes, which needs few pictures, and none when it is muted."""
        if self.clock or self.still or self.state == "muted":
            self.breath = 0
            return GLib.SOURCE_REMOVE
        self.orb.queue_draw()
        return GLib.SOURCE_CONTINUE

    def put(self, where):
        self.where = where
        row, _, side = where.partition("-")
        w, h = self.home.box.width, self.home.box.height
        self.low = row == "bottom"
        self.spot = ({"left": 24, "right": w - ORB - 24}.get(side, (w - ORB) / 2), h - ORB - 34 if self.low else 34)
        self.home.floor.move(self.orb, *self.spot)
        GLib.timeout_add(50, self.reach)  # once it has a size

    def reach(self):
        self.home.reach(self.orb, *(w for w in (self.entry, self.menu) if w))
        for s in self.stages[1:]:
            s.reach()
        self.wake()  # without a compositor the window is cut again, now to the real size

    def beside(self, widget):
        # Gtk.Fixed gives a child its smallest size, which for a caption is one word a line.
        widget.set_size_request(-1, -1)
        width = min(460, widget.measure(Gtk.Orientation.HORIZONTAL, -1)[1])
        widget.set_size_request(width, -1)
        height = widget.measure(Gtk.Orientation.VERTICAL, width)[1]
        x, y = self.spot
        x = max(16, min(x + ORB / 2 - width / 2, self.home.box.width - width - 16))
        self.home.floor.move(widget, round(x), round(y - height - 4 if self.low else y + ORB + 4))

    def frame(self, *_):
        now = time.monotonic()
        self.shown += (self.level - self.shown) * 0.22
        self.orb.queue_draw()
        for fade in self.fades:
            fade.tick(now)
        if now < self.drawing:
            for sheet in self.sheets:
                sheet.queue_draw()
        if self.path:
            (x0, y0), (x1, y1), begin, long = self.path
            k = smooth((now - begin) / long)
            self.at = (x0 + (x1 - x0) * k, y0 + (y1 - y0) * k)
            self.move(self.cursor, *self.at)
            if k >= 1:
                self.path = None
                if self.state in RESTING:
                    self.rest()
        elif self.lean and self.at:
            begin, way = self.lean
            k = (now - begin) / 0.41
            self.move(self.cursor, self.at[0], self.at[1] + 22 * way * math.sin(math.pi * min(1.0, k)))
            if k >= 1:
                self.lean = None
        if self.solid and self.home.x11:
            self.cut()
        if self.state not in RESTING or self.path or self.lean or now < self.drawing or abs(self.level - self.shown) >= 0.02 or any(f.steps for f in self.fades):
            return GLib.SOURCE_CONTINUE
        self.clock = 0
        self.breath = self.breath or GLib.timeout_add(66, self.breathe)
        return GLib.SOURCE_REMOVE

    def cut(self):
        for s in self.stages:
            rects = []
            for m in self.marks:
                rects += [(a - s.box.x, b - s.box.y, c, d) for a, b, c, d in m["edges"]]
            for w, stage in self.on.items():
                if stage is s and w.get_visible():
                    ok, r = w.compute_bounds(s.window)
                    if ok:
                        rects.append((r.get_x(), r.get_y(), r.get_width(), r.get_height()))
            s.x11.clip(rects)

    def move(self, widget, x, y):
        """Desktop coordinates. A widget changes sheets when it goes to another monitor."""
        stage = next((s for s in self.stages if s.box.x <= x + 8 < s.box.x + s.box.width and s.box.y <= y + 8 < s.box.y + s.box.height), self.on[widget])
        if stage is not self.on[widget]:
            self.on[widget].floor.remove(widget)
            stage.floor.put(widget, 0, 0)
            self.on[widget] = stage
        stage.floor.move(widget, x - stage.box.x, y - stage.box.y)

    def paint_orb(self, _area, cr, _w, _h):
        s, c = time.monotonic(), ORB / 2
        r, g, b = TINT.get(self.state, TINT["listening"])
        radius = 11 + (0 if self.still else math.sin(s * 1.7) * 0.6) + self.shown * 7

        def disc(rad, alpha):
            cr.set_source_rgba(r, g, b, alpha)
            cr.arc(c, c, rad, 0, 2 * math.pi)
            cr.fill()

        disc(radius + 9, 0.07)
        disc(radius + 5, 0.12)
        cr.set_source_rgba(0.07, 0.08, 0.11, 0.92)
        cr.arc(c, c, radius + 1.5, 0, 2 * math.pi)
        cr.fill()
        disc(radius, 0.30)
        # A light that drifts inside the orb. It turns faster while Softfall thinks.
        turn = 0 if self.still else s * (5 if self.state == "thinking" else 1.1)
        cr.set_source_rgba(r, g, b, 0.95)
        cr.arc(c + math.cos(turn) * radius * 0.30, c + math.sin(turn) * radius * 0.30, radius * 0.52, 0, 2 * math.pi)
        cr.fill()
        if self.state == "watching":
            at = -math.pi / 2 if self.still else s * 1.4
            cr.set_line_width(1.8)
            cr.set_source_rgba(r, g, b, 0.75)
            cr.arc(c, c, radius + 6, at, at + 1.5)
            cr.stroke()
        if self.state == "muted":
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            for width, color in ((5, (0.07, 0.08, 0.11)), (2.2, (0.93, 0.94, 0.97))):
                cr.set_line_width(width)
                cr.set_source_rgb(*color)
                cr.move_to(c - 9, c - 9)
                cr.line_to(c + 9, c + 9)
                cr.stroke()
        if self.state == "hold":
            left = max(0.0, (self.hold_end - s) * 1000 / self.hold_ms)
            cr.set_line_width(2.5)
            cr.set_source_rgba(r, g, b, 1)
            cr.arc(c, c, radius + 7, -math.pi / 2, -math.pi / 2 + left * 2 * math.pi)
            cr.stroke()

    @staticmethod
    def paint_cursor(_area, cr, _w, _h):
        def arrow(d):
            cr.move_to(4 + d, 3 + d)
            for x, y in ((4, 24), (9.6, 18.6), (18.6, 18.2)):
                cr.line_to(x + d, y + d)
            cr.close_path()

        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_line_width(3)
        arrow(1.5)
        cr.set_source_rgba(0, 0, 0, 0.28)
        cr.stroke_preserve()
        cr.fill()
        arrow(0)
        cr.set_source_rgba(1, 1, 1, 1)
        cr.stroke_preserve()
        cr.set_source_rgba(0.20, 0.62, 0.95, 1)
        cr.fill()

    def set_state(self, state):
        self.state = state
        if state in RESTING and not self.path:
            self.rest()

    def rest(self):
        """The cursor stays where it worked and moves on from there. It fades once the task is over."""
        self.hand.hide(400, 900)

    def say(self, text, ms):
        if not text:
            self.words.hide()
            return
        self.caption.set_text(text)
        self.words.show(140, ms, 320)
        self.beside(self.caption)

    def glide(self, x, y, w, h, ms):
        if self.at is None:
            self.at = (self.home.box.x + self.spot[0] + ORB / 2, self.home.box.y + self.spot[1] + ORB)
        self.path, self.lean = (self.at, (x + w / 2 - 4, y + h / 2 - 3), time.monotonic(), max(ms, 1) / 1000), None
        self.hand.show(60)
        if w >= 4 and h >= 4 and w * h <= 400000:
            self.target.set_size_request(round(w + 8), round(h + 8))
            self.move(self.target, x - 4, y - 4)
            self.box.show(90, 260, 260, wait=ms * 0.6)

    # ---- your clicks and words

    def pressed(self, gesture, *_):
        if gesture.get_current_button() == Gdk.BUTTON_SECONDARY:
            self.shut_menu() if self.menu else self.open_menu()
        elif self.menu:
            self.shut_menu()
        elif self.state in ("thinking", "acting", "hold", "paused"):
            self.send(t="stop")
        elif self.entry:
            self.dismiss()
        else:
            self.ask()

    def open_menu(self):
        self.dismiss()
        self.words.hide(1)
        self.menu = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["softfall-menu"])
        for name, act in (("Listen again" if self.muted else "Mute", lambda: self.send(t="mute")), *([("Clear the screen", lambda: self.send(t="clear"))] if self.marks else []),
                          ("Settings", lambda: subprocess.Popen(["/usr/bin/python3", str(here / "window.py")])), ("Close", self.quit)):
            button = Gtk.Button(child=Gtk.Label(label=name, xalign=0))
            button.connect("clicked", lambda _, act=act: (self.shut_menu(), act()))
            self.menu.append(button)
        self.on[self.menu] = self.home
        self.wake()
        self.home.floor.put(self.menu, 0, 0)
        self.beside(self.menu)
        GLib.timeout_add(50, self.reach)  # once it has a size

    def shut_menu(self):
        menu, self.menu = self.menu, None
        if menu:
            del self.on[menu]
            self.wake()
            self.home.floor.remove(menu)
            GLib.timeout_add(50, self.reach)  # once it has a size

    # ---- what it draws

    def draw_marks(self, items):
        born = {m["key"]: m["born"] for m in self.marks}
        now = time.monotonic()
        self.marks = [{**m, "key": (key := json.dumps(m)), "born": born.get(key, now), "edges": []} for m in items]
        self.drawing = now + 0.6
        if not items:
            for s, sheet in zip(self.stages, self.sheets):
                s.floor.remove(sheet)
            self.sheets = []
        elif not self.sheets:
            for s in self.stages:
                sheet = Gtk.DrawingArea(content_width=s.box.width, content_height=s.box.height, can_target=False)
                sheet.set_draw_func(self.paint_marks, s)
                s.floor.put(sheet, 0, 0)
                self.sheets.append(sheet)

    def paint_marks(self, area, cr, _w, _h, stage):
        """Rings, boxes, arrows and notes. No click lands on them."""
        box, now = stage.box, time.monotonic()
        cr.translate(-box.x, -box.y)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        edge = box.y + 96
        for m in self.marks:
            k = 1 if self.still else smooth((now - m["born"]) / 0.38)
            # Cut to its shape, a window without a compositor can only show straight frames.
            shape = "box" if self.solid and m["shape"] == "circle" else m["shape"]
            x, y, w, h = (m.get(i, 0) for i in "xywh")
            m["edges"] = []

            def path(shape=shape, x=x, y=y, w=w, h=h, k=k, m=m):
                cr.new_path()
                if shape == "circle":
                    cr.save()
                    cr.translate(x + w / 2, y + h / 2)
                    cr.scale(max(16, w * 0.6 + 6), max(16, h * 0.6 + 6))
                    cr.arc(0, 0, 1, -math.pi / 2, -math.pi / 2 + 2 * math.pi * k)
                    cr.restore()
                elif shape == "box":
                    rounded(cr, x - 6, y - 6, w + 12, h + 12, 9)
                else:
                    ex, ey, turn = x + (m["x2"] - x) * k, y + (m["y2"] - y) * k, math.atan2(m["y2"] - y, m["x2"] - x)
                    cr.move_to(x, y)
                    cr.line_to(ex, ey)
                    for side in (2.6, -2.6):
                        cr.move_to(ex, ey)
                        cr.line_to(ex + 15 * math.cos(turn + side), ey + 15 * math.sin(turn + side))

            if shape != "note":
                for width, color, alpha in ((7, (0.04, 0.05, 0.08), 0.38), (3.2, TINT["listening"], 0.96)):
                    path()
                    cr.set_line_width(width)
                    cr.set_source_rgba(*color, alpha * k)
                    cr.stroke()
            if shape == "box":
                m["edges"] += [(x - 8, y - 8, w + 16, 4), (x - 8, y + h + 4, w + 16, 4), (x - 8, y - 8, 4, h + 16), (x + w + 4, y - 8, 4, h + 16)]
            elif shape == "arrow":
                m["edges"].append((min(x, m["x2"]) - 8, min(y, m["y2"]) - 8, abs(m["x2"] - x) + 16, abs(m["y2"] - y) + 16))
            if not m["text"]:
                continue
            layout = area.create_pango_layout(m["text"])
            layout.set_font_description(Pango.FontDescription.from_string("Sans 500 10.5"))
            layout.set_width(300 * Pango.SCALE)
            layout.set_wrap(Pango.WrapMode.WORD_CHAR)
            tw, th = layout.get_pixel_size()
            pw, ph = tw + 24, th + 14
            if "x" not in m:
                if stage is not self.home:
                    continue
                left, top = box.x + box.width - pw - 24, edge
                edge += ph + 8
            else:
                if shape == "note":
                    left, top = x, y
                elif shape == "arrow":
                    left, top = x - pw / 2, y + 8 if m["y2"] < y else y - ph - 8
                else:
                    left, top = x + w / 2 - pw / 2, y + h * 1.1 + 16
                if top + ph > box.y + box.height - 8:
                    top = y - ph - 16
                left = max(box.x + 8, min(left, box.x + box.width - pw - 8))
            m["edges"].append((left, top, pw, ph))
            cr.new_path()
            rounded(cr, left, top, pw, ph, min(13, ph / 2))
            cr.set_source_rgba(0.07, 0.075, 0.094, 0.96 * k)
            cr.fill()
            cr.set_source_rgba(0.957, 0.96, 0.973, k)
            cr.move_to(left + 12, top + 7)
            PangoCairo.show_layout(cr, layout)

    def ask(self):
        self.entry = Gtk.Entry(placeholder_text="Tell Softfall what to do", css_classes=["softfall-entry"])
        self.words.hide(1)
        self.on[self.entry] = self.home
        self.wake()
        self.home.floor.put(self.entry, 0, 0)
        self.beside(self.entry)
        self.home.keyboard(True)
        self.entry.grab_focus()
        self.entry.connect("activate", self.typed)
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", lambda _, key, *__: key == Gdk.KEY_Escape and (self.dismiss() or True))
        self.entry.add_controller(keys)
        GLib.timeout_add(50, self.reach)  # once it has a size

    def typed(self, entry):
        text = entry.get_text().strip()
        self.dismiss()
        if text:
            self.send(t="text", text=text)

    def dismiss(self):
        entry, self.entry = self.entry, None
        if entry:
            del self.on[entry]
            self.wake()
            self.home.floor.remove(entry)
            self.home.keyboard(False)
            GLib.timeout_add(50, self.reach)  # once it has a size

    # ---- the brain

    def begin(self):
        self.brain = subprocess.Popen(["/usr/bin/python3", str(here / "brain.py")], env={**os.environ, "SOFTFALL_OVERLAY": "1"}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        for line in self.brain.stdout:
            GLib.idle_add(self.handle, json.loads(line))
        GLib.idle_add(self.quit)

    def send(self, **msg):
        try:
            print(json.dumps(msg), file=self.brain.stdin, flush=True)
        except OSError:
            self.quit()

    def handle(self, m):
        kind = m["t"]
        if kind != "level" or abs(m["v"] - self.shown) >= 0.02:
            self.wake()
        if kind == "state":
            self.set_state(m["state"])
        elif kind == "level":
            self.level = m["v"]
        elif kind == "say":
            self.say(m["text"], m.get("ms", 2600))
        elif kind == "hold":
            self.hold_ms, self.hold_end = max(1, m["ms"]), time.monotonic() + m["ms"] / 1000
            self.set_state("hold")
        elif kind == "glide":
            self.glide(m["x"], m["y"], m["w"], m["h"], m["ms"])
        elif kind == "lean":
            self.lean = (time.monotonic(), m["way"])
        elif kind == "marks":
            self.draw_marks(m["items"])
        elif kind == "muted":
            self.muted = m["on"]
        elif kind == "orb":
            self.put(m["position"])
        elif kind == "answer":
            call = self.requests.pop(m["to"], None)
            if call:
                call.return_value(GLib.Variant("(s)", (m["text"],)))
        for s in self.stages:
            if s.x11 and kind in ("say", "glide", "state", "marks"):
                s.x11.up()  # a window opened since may lie over it
        return GLib.SOURCE_REMOVE

    def called(self, _bus, _sender, _path, _iface, method, args, call):
        if method == "Toggle":
            call.return_value(None)
            self.quit()
        else:
            key = uuid.uuid4().hex
            self.requests[key] = call
            self.send(t="request", id=key, text=args.unpack()[0])

    def do_shutdown(self):
        for call in self.requests.values():
            call.return_value(GLib.Variant("(s)", ("The user closed Softfall.",)))
        if self.brain:
            with contextlib.suppress(OSError):
                self.brain.stdin.close()
            try:
                self.brain.wait(1.5)
            except subprocess.TimeoutExpired:
                self.brain.kill()
        Gtk.Application.do_shutdown(self)


def main():
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    call = ("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus")
    if bus.call_sync(*call, "RequestName", GLib.Variant("(su)", (NAME, 4)), None, 0, 2000, None).unpack()[0] != 1:
        bus.call_sync(NAME, PATH, NAME, "Toggle", None, None, 0, 2000, None)
        return 0
    if not Gtk.init_check():
        print("Softfall needs a desktop session.", file=sys.stderr)
        return 1
    if not layers() and "X11" not in type(Gdk.Display.get_default()).__name__:
        print("This desktop has no place for the orb. On GNOME, enable the Softfall extension. Elsewhere, install gtk4-layer-shell.", file=sys.stderr)
        return 1
    orb = Orb()
    bus.register_object(PATH, Gio.DBusNodeInfo.new_for_xml(BUS).interfaces[0], orb.called, None, None)
    return orb.run()


if __name__ == "__main__":
    sys.exit(main())
