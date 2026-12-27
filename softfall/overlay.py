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

import drop

try:
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import Gtk4LayerShell as Layer
except (ValueError, ImportError):
    Layer = None


def layers():
    """Can the compositor give the orb a layer of its own?"""
    return Layer and "Wayland" in type(Gdk.Display.get_default()).__name__ and Layer.is_supported()


here = Path(__file__).resolve().parent
ORB = 52  # what a click reaches at a fixed place
FIELD, TRAVEL = 128, 200  # the pictures of the orb and of the cursor, with room for light and trail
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
.softfall-target { border: 2px solid rgba(47, 147, 230, 0.95); background: rgba(143, 216, 255, 0.10); border-radius: 9px; }
.softfall-light { border: 2px solid rgba(143, 216, 255, 0.70); border-radius: 13px; box-shadow: 0 0 4px 1px rgba(143, 216, 255, 0.45), 0 0 16px 3px rgba(143, 216, 255, 0.28); transition: border-color 200ms, box-shadow 200ms; }
.softfall-light.hold { border-color: rgba(255, 199, 107, 0.80); box-shadow: 0 0 4px 1px rgba(255, 199, 107, 0.45), 0 0 16px 3px rgba(255, 199, 107, 0.28); }
.softfall-sweep { background: linear-gradient(to bottom, rgba(143, 216, 255, 0), rgba(143, 216, 255, 0.26)); }
.softfall-ghost { font-size: 13px; color: rgba(31, 111, 214, 0.62); }
.softfall-number { font-size: 11px; font-weight: 600; color: #fff; background: #1f7fd6; border: 1.5px solid #fff; border-radius: 99px; min-width: 15px; min-height: 15px; padding: 0; }
.veiled { opacity: 0; }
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

    def reach(self, *widgets, spot=None, cover=False):
        """Only these take clicks, and a small square around spot."""
        surface = self.window.get_surface()
        if not surface:
            return
        area = cairo.Region()
        if cover:
            area.union(cairo.RectangleInt(0, 0, self.box.width, self.box.height))
        if spot:
            x, y, half = spot
            area.union(cairo.RectangleInt(round(x - half), round(y - half), 2 * half, 2 * half))
        for w in widgets:
            ok, r = w.compute_bounds(self.window)
            if ok:
                area.union(cairo.RectangleInt(int(r.get_x()), int(r.get_y()), math.ceil(r.get_width()), math.ceil(r.get_height())))
        surface.set_input_region(area)

    def keyboard(self, on):
        if self.x11:
            self.x11.keyboard(on)
        else:
            Layer.set_keyboard_mode(self.window, Layer.KeyboardMode.EXCLUSIVE if on else Layer.KeyboardMode.NONE)

    def destroy(self):
        self.window.destroy()
        if self.x11:
            self.x11.close()
            self.x11 = None


class X11:
    """What GTK 4 no longer does itself: a window the window manager leaves alone."""

    def __init__(self, window, box, scale):
        gi.require_version("GdkX11", "4.0")

        self.x, self.xext = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXext.so.6")
        self.x.XOpenDisplay.restype = ctypes.c_void_p
        self.x.XCloseDisplay.argtypes = [ctypes.c_void_p]
        self.display = ctypes.c_void_p(self.x.XOpenDisplay(None))
        self.xid = ctypes.c_ulong(window.get_surface().get_xid())
        self.box, self.scale, self.before = box, scale, None

        class Attributes(ctypes.Structure):
            _fields_ = [("pixmap", ctypes.c_ulong), ("pixel", ctypes.c_ulong), ("border_pixmap", ctypes.c_ulong), ("border", ctypes.c_ulong), ("bit", ctypes.c_int),
                        ("win", ctypes.c_int), ("store", ctypes.c_int), ("planes", ctypes.c_ulong), ("backing", ctypes.c_ulong), ("under", ctypes.c_int),
                        ("events", ctypes.c_long), ("dont", ctypes.c_long), ("override", ctypes.c_int), ("colormap", ctypes.c_ulong), ("cursor", ctypes.c_ulong)]

        if self.display:
            self.x.XChangeWindowAttributes(self.display, self.xid, ctypes.c_ulong(1 << 9), ctypes.byref(Attributes(override=1)))
            self.x.XSync(self.display, 0)

    def close(self):
        if self.display:
            self.x.XCloseDisplay(self.display)
            self.display = None

    def __del__(self):
        with contextlib.suppress(Exception):
            self.close()

    def place(self):
        if not self.display:
            return
        b, s = self.box, self.scale
        self.x.XMoveResizeWindow(self.display, self.xid, b.x * s, b.y * s, b.width * s, b.height * s)
        self.up()

    def pointer(self):
        """Where the pointer is, in desktop coordinates."""
        if not self.display:
            return 0, 0
        root, child, mask = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_uint()
        x, y, inx, iny = (ctypes.c_int() for _ in range(4))
        self.x.XQueryPointer(self.display, self.xid, *(ctypes.byref(v) for v in (root, child, x, y, inx, iny, mask)))
        return x.value / self.scale, y.value / self.scale

    def up(self):
        if not self.display:
            return
        self.x.XRaiseWindow(self.display, self.xid)
        self.x.XSync(self.display, 0)

    def keyboard(self, on):
        if not self.display:
            return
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
        if not self.display:
            return
        each = (ctypes.c_short * (4 * len(rects)))(*[round(v * self.scale) for r in rects for v in r])
        self.xext.XShapeCombineRectangles(self.display, self.xid, 0, 0, 0, each, len(rects), 0, 0)
        self.x.XFlush(self.display)


class Orb(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="io.softfall.Orb", flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.drop = drop.Motion()
        self.hold_ms, self.hold_end, self.hold_from, self.hold_extend_at, self.low = 1, 0.0, 0.0, 0.0, False
        self.nod, self.entry, self.brain = None, None, None
        self.marks, self.sheets, self.drawing, self.muted, self.menu, self.hint_edges = [], [], 0.0, False, None, {}
        self.requests, self.clock, self.breath, self.where = {}, 0, 0, "pointer"
        self.goal, self.light, self.swept, self.plan, self.tapped = None, None, 0.0, [], None  # the control in hand, the window with light around it, since when it is read, the preview, and where it clicked

    # ---- what you see

    def make_stage(self, monitor):
        stage = Stage(self, monitor)
        click = Gtk.GestureClick(button=0)
        click.connect("pressed", lambda g, n, x, y, s=stage: self.outside(s, g, n, x, y))
        stage.window.add_controller(click)
        return stage

    def do_activate(self):
        display = Gdk.Display.get_default()
        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(display, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.solid = not display.is_composited()
        monitors = list(display.get_monitors())
        if not monitors:
            GLib.timeout_add(400, lambda: (self.do_activate(), GLib.SOURCE_REMOVE)[1])
            return
        stages = []
        try:
            for m in monitors:
                stages.append(self.make_stage(m))
        except BaseException:
            for s in stages:
                with contextlib.suppress(Exception):
                    s.destroy()
            raise
        self.stages = stages
        self.home = self.stages[0]
        self.drop.still = not Gtk.Settings.get_default().get_property("gtk-enable-animations")

        self.orb = Gtk.DrawingArea(content_width=FIELD, content_height=FIELD, accessible_role=Gtk.AccessibleRole.BUTTON)
        self.orb.update_property([Gtk.AccessibleProperty.LABEL], ["Softfall"])
        self.orb.set_draw_func(self.paint_orb)
        press = Gtk.GestureClick(button=0)
        press.connect("pressed", self.pressed)
        self.orb.add_controller(press)
        self.caption = Gtk.Label(wrap=True, natural_wrap_mode=Gtk.NaturalWrapMode.NONE, max_width_chars=60, css_classes=["softfall-caption"], can_target=False)
        self.target = Gtk.Box(css_classes=["softfall-target"], can_target=False)
        self.glow = Gtk.Box(css_classes=["softfall-light"], can_target=False)
        self.sweep = Gtk.Box(css_classes=["softfall-sweep"], can_target=False, visible=False)
        self.ring = Gtk.DrawingArea(can_target=False, visible=False)
        self.ring.set_draw_func(self.paint_ring)
        self.cursor = Gtk.DrawingArea(content_width=TRAVEL, content_height=TRAVEL, can_target=False, visible=False)
        self.cursor.set_draw_func(self.paint_cursor)
        self.on = {w: self.home for w in (self.glow, self.sweep, self.target, self.ring, self.caption, self.orb, self.cursor)}
        for w in self.on:
            self.home.floor.put(w, 0, 0)
        self.fades = [Fade(w) for w in (self.caption, self.target, self.glow)]
        self.words, self.box, self.shine = self.fades
        self.following, self.clicks = 0, False  # whether it looks where the pointer is, and whether the drop takes clicks
        self.put("pointer")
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
        self.draw_plan([])
        self.shine.hide(1)
        self.light = None
        for w, stage in self.on.items():
            stage.floor.remove(w)
        old, self.stages = self.stages, [self.make_stage(m) for m in monitors]
        self.home, self.goal, self.drop.away, self.drop.path = self.stages[0], None, False, None
        for w in self.on:
            self.on[w] = self.home
            self.home.floor.put(w, 0, 0)
        for stage in old:
            stage.destroy()
        self.put(self.where)
        self.draw_marks(marks)
        self.clock = 0  # the old one went with its window
        self.wake()
        return GLib.SOURCE_REMOVE

    def wake(self):
        if not self.clock:
            self.clock = self.home.floor.add_tick_callback(self.frame)

    def breathe(self):
        """At rest the orb only breathes, which needs few pictures, and none when it is muted."""
        if self.clock or self.drop.still or self.drop.state == "muted":
            self.breath = 0
            return GLib.SOURCE_REMOVE
        self.wake() if self.drop.step(time.monotonic()) else self.orb.queue_draw()
        return GLib.SOURCE_CONTINUE

    def put(self, where):
        """Beside the pointer, or at a fixed place. On Wayland only GNOME tells where the pointer is, so elsewhere it is the top."""
        self.where = where
        x11 = self.home.x11
        self.drop.fixed = where != "pointer" or not x11 or self.solid
        row, _, side = ("top" if where == "pointer" else where).partition("-")
        w, h = self.home.box.width, self.home.box.height
        self.low = row == "bottom"
        if self.drop.fixed:
            self.drop.home = self.home.box.x + {"left": 24 + ORB / 2, "right": w - ORB / 2 - 24}.get(side, w / 2), self.home.box.y + (h - ORB / 2 - 34 if self.low else 34 + ORB / 2)
            self.drop.armed = True
        else:
            self.drop.pointer, self.drop.armed = None, False
            self.follow()
            self.drop.home = self.drop.want
            self.following = self.following or GLib.timeout_add(40, self.follow)
        self.wake()
        GLib.timeout_add(50, self.reach)  # once it has a size

    def follow(self):
        """Look where the pointer is. The drop rests below it, on the side with room."""
        if self.drop.fixed:
            self.following = 0
            return GLib.SOURCE_REMOVE
        x, y = self.home.x11.pointer()
        if (x, y) != self.drop.pointer:
            box = self.stage_at(x, y).box
            want = x + (-25 if x + 44 > box.x + box.width else 25), y + (-25 if y + 46 > box.y + box.height else 27)
            self.drop.frozen = bool(self.entry or self.menu)
            self.drop.point(x, y, want, time.monotonic())
            self.wake()
        return GLib.SOURCE_CONTINUE

    def reach(self):
        (x, y), d = self.drop.home, self.drop
        self.clicks = d.armed and (d.fixed or not d.away)
        cover = bool((self.entry or self.menu) and not self.solid)
        for s in self.stages:
            here = s is self.on[self.orb]
            s.reach(*(w for w in (self.entry, self.menu) if w and self.on[w] is s),
                    spot=(x - s.box.x, y - s.box.y, ORB // 2 if d.fixed else 18) if here and self.clicks else None,
                    cover=cover)
        self.wake()  # without a compositor the window is cut again, now to the real size

    def beside(self, widget):
        """Under the control in hand, else next to the drop."""
        # Gtk.Fixed gives a child its smallest size, which for a caption is one word a line.
        widget.set_size_request(-1, -1)
        width = min(460, widget.measure(Gtk.Orientation.HORIZONTAL, -1)[1])
        widget.set_size_request(width, -1)
        height = widget.measure(Gtk.Orientation.VERTICAL, width)[1]
        d = self.drop
        x, y = d.at if d.away else d.home
        box = self.stage_at(x, y).box
        if d.away and self.goal and widget is self.caption:
            gx, gy, gw, gh = self.goal
            left, top = gx + gw / 2 - width / 2, gy + gh + 12
            if top + height > box.y + box.height - 8:
                top = gy - height - 12
        elif d.fixed and not d.away:
            left, top = x - width / 2, y - ORB / 2 - height - 4 if self.low else y + ORB / 2 + 4
        else:
            left, top = x + 22 + 16 * d.lean, y - 17 + (14 if d.away else 0)
            if left + width > box.x + box.width - 8:
                left = x - 22 - width - (26 if not d.away else 0)
        left = max(box.x + 8, min(left, box.x + box.width - width - 8))
        self.move(widget, round(left), round(max(box.y + 8, min(top, box.y + box.height - height - 8))))

    def frame(self, *_):
        now = time.monotonic()
        d, leaned, was = self.drop, self.drop.lean, (self.drop.at if self.drop.away else self.drop.home)
        moves = d.step(now)
        here = d.at if d.away else d.home
        self.orb.set_visible(d.fixed or not d.away)
        self.cursor.set_visible(d.away)
        self.move(self.orb, d.home[0] - FIELD / 2, d.home[1] - FIELD / 2, FIELD / 2)
        if d.away:
            down = 0
            if self.nod:
                begin, way = self.nod
                k = (now - begin) / 0.41
                down = 22 * way * math.sin(math.pi * min(1.0, k))
                self.nod = self.nod if k < 1 else None
            self.move(self.cursor, d.at[0] - TRAVEL / 2, d.at[1] + down - TRAVEL / 2, TRAVEL / 2)
            self.cursor.queue_draw()
        else:
            self.goal = self.nod = None
        self.orb.queue_draw()
        if (here != was or d.lean != leaned) and self.caption.get_visible() and not self.goal:
            self.beside(self.caption)
        clicks = d.armed and (d.fixed or not d.away)
        if clicks != self.clicks or clicks and not d.fixed and here != was:
            self.reach()
        if self.tapped or self.ring.get_visible():
            self.ring.queue_draw()
            self.ring.set_visible(d.state == "hold" or bool(self.tapped and now - self.tapped < 0.5))
        self.sweeping(now)
        for fade in self.fades:
            fade.tick(now)
        if now < self.drawing:
            for sheet in self.sheets:
                sheet.queue_draw()
        if self.solid and self.home.x11:
            self.cut()
        if moves or self.nod or self.ring.get_visible() or self.sweep.get_visible() or now < self.drawing or any(f.steps for f in self.fades):
            return GLib.SOURCE_CONTINUE
        self.clock = 0
        self.breath = self.breath or GLib.timeout_add(66, self.breathe)
        return GLib.SOURCE_REMOVE

    def sweeping(self, now):
        """Light passes over the window once while it is read."""
        k = now - self.swept
        show = bool(self.light and 0 <= k < 1 and not self.drop.still)
        if show:
            x, y, w, h = self.light
            tall = min(70, h * 0.4)
            self.sweep.set_size_request(round(w), round(tall))
            self.sweep.set_opacity(math.sin(math.pi * k))
            self.move(self.sweep, x, y + (h - tall) * (k * k * (3 - 2 * k)))
        self.sweep.set_visible(show)

    def stage_at(self, x, y):
        return next((s for s in self.stages if s.box.x <= x < s.box.x + s.box.width and s.box.y <= y < s.box.y + s.box.height), self.home)

    def cut(self):
        for s in self.stages:
            rects = []
            for m in self.marks:
                rects += [(a - s.box.x, b - s.box.y, c, d) for a, b, c, d in m["edges"].get(s, ())]
            for a, b, c, d in self.hint_edges.get(s, ()):
                rects.append((a - s.box.x, b - s.box.y, c, d))
            for w, stage in self.on.items():
                if w in (self.orb, self.cursor):
                    x, y = self.drop.home if w is self.orb else self.drop.at
                    if stage is s and w.get_visible():
                        rects.append((x - s.box.x - 20, y - s.box.y - 20, 40, 44))  # the arrow reaches 22 down
                elif stage is s and w.get_visible():
                    ok, r = w.compute_bounds(s.window)
                    if ok:
                        rects.append((r.get_x(), r.get_y(), r.get_width(), r.get_height()))
            s.x11.clip(rects)

    def move(self, widget, x, y, middle=8):
        """Desktop coordinates. A widget changes sheets when it goes to another monitor."""
        stage = next((s for s in self.stages if s.box.x <= x + middle < s.box.x + s.box.width and s.box.y <= y + middle < s.box.y + s.box.height), self.on[widget])
        if stage is not self.on[widget]:
            self.on[widget].floor.remove(widget)
            stage.floor.put(widget, 0, 0)
            self.on[widget] = stage
        stage.floor.move(widget, x - stage.box.x, y - stage.box.y)

    def left(self):
        """What remains of the countdown, from 1 to 0."""
        if self.drop.state != "hold":
            return None
        now = time.monotonic()
        target = max(0.0, min(1.0, (self.hold_end - now) * 1000 / max(1, self.hold_ms)))
        if self.hold_extend_at and not self.drop.still and now - self.hold_extend_at < 0.18:
            k = smooth((now - self.hold_extend_at) / 0.18)
            return self.hold_from + (target - self.hold_from) * k
        return target

    def extend_hold(self, ms):
        """Smoothly extend an active countdown when confirmation grace time is granted."""
        if self.drop.state != "hold" or not ms or ms <= 0:
            return
        now = time.monotonic()
        self.hold_from = self.left() or 0.0
        self.hold_extend_at = now
        self.hold_ms = max(self.hold_ms, ms)
        self.hold_end = now + ms / 1000
        if self.caption.get_visible():
            self.words.show(1, ms, 320)
        self.wake()

    def paint_orb(self, _area, cr, w, h):
        drop.paint(cr, w / 2, h / 2, **self.drop.look(time.monotonic(), left=None if self.goal else self.left()))

    def paint_cursor(self, _area, cr, w, h):
        look = self.drop.look(time.monotonic(), True, None if self.goal else self.left())
        x, y = self.drop.at
        look["trail"] = [(a - x + w / 2, b - y + h / 2) for a, b in look["trail"]]
        drop.paint(cr, w / 2, h / 2, **look)

    def paint_ring(self, _area, cr, w, h):
        """Time runs out around the control. After a click a wave leaves from it."""
        left, now = self.left(), time.monotonic()
        if left is not None:
            wide, tall = w - 40, h - 40
            c = min(18, wide / 2, tall / 2)
            rounded(cr, 20, 20, wide, tall, c)
            cr.set_line_width(3.5)
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.set_source_rgba(1, 0.78, 0.42, 0.35)
            cr.stroke_preserve()
            whole = 2 * (wide + tall - 4 * c) + 2 * math.pi * c
            cr.set_dash([max(0.01, whole * left), whole])
            cr.set_source_rgba(0.94, 0.59, 0.12, 1)
            cr.stroke()
        elif self.tapped and 0 <= (k := (now - self.tapped) / 0.45) < 1:
            cr.arc(w / 2, h / 2, 6 + 24 * (1 - (1 - k) ** 3), 0, 2 * math.pi)
            cr.set_line_width(2.5)
            cr.set_source_rgba(0.18, 0.58, 0.90, 1 - k)
            cr.stroke()

    def set_state(self, state):
        self.drop.set_state(state, time.monotonic())
        if state == "hold":
            self.glow.add_css_class("hold")
        else:
            self.glow.remove_css_class("hold")
        if self.drop.resting():
            self.light = None
            self.shine.hide(500, 300)
            self.draw_plan([])

    def say(self, text, ms, maybe=""):
        if not text and not maybe:
            self.words.hide()
            return
        faint = f'<span alpha="50%">{" " if text else ""}{GLib.markup_escape_text(maybe)}</span>' if maybe else ""
        self.caption.set_markup(GLib.markup_escape_text(text) + faint)
        self.words.show(140, ms, 320)
        self.beside(self.caption)

    def glide(self, x, y, w, h, ms, tap=False):
        now = time.monotonic()
        self.drop.go(x + w / 2, y + h / 2, ms, now)
        self.goal = (x, y, w, h) if 4 <= w and 4 <= h and w * h <= 400000 else (x + w / 2 - 14, y + h / 2 - 14, 28, 28)
        self.around(*self.goal)
        self.tapped = now + ms / 1000 if tap and not self.drop.still else None
        if self.caption.get_visible():
            self.beside(self.caption)
        if w >= 4 and self.goal[2] == w:
            self.target.set_size_request(round(w + 8), round(h + 8))
            self.move(self.target, x - 4, y - 4)
            self.box.show(90, ms + 260, 260)  # it lights up before the cursor is there

    def around(self, x, y, w, h):
        w, h = max(w, 28), max(h, 28)
        self.ring.set_content_width(round(w + 50))
        self.ring.set_content_height(round(h + 50))
        self.move(self.ring, x - 25, y - 25, 25)

    def shine_on(self, box, read):
        if self.solid or not box or not box[2] or self.drop.resting():
            self.light = self.drop.light = None
            self.shine.hide(200)
            return
        # A window that fills the screen shows the light inside its edge.
        x, y, w, h = box
        s = self.stage_at(x + w / 2, y + h / 2).box
        l, t, r, b = max(x - 2, s.x), max(y - 2, s.y), min(x + w + 2, s.x + s.width), min(y + h + 2, s.y + s.height)
        if r - l < 40 or b - t < 40:
            return
        fresh, self.light = self.light is None, (l, t, r - l, b - t)
        self.drop.light = l + (r - l) / 2, t + (b - t) / 2
        self.glow.set_size_request(round(r - l), round(b - t))
        self.move(self.glow, l, t)
        if fresh:
            self.shine.show(280)
        if read:
            self.swept = time.monotonic()

    def draw_plan(self, items):
        """What comes next, faintly: words in the field they will fill, and a number on each place."""
        for w in self.plan:
            self.on.pop(w).floor.remove(w)
        self.plan = []
        if self.solid or self.drop.resting():
            return
        for m in items:
            if m.get("text"):
                words = Gtk.Label(label=m["text"], xalign=0, ellipsize=Pango.EllipsizeMode.END, css_classes=["softfall-ghost"], can_target=False)
                words.set_size_request(max(10, round(m["w"] - 22)), -1)
                words.set_max_width_chars(1)
                self.lay(words, m["x"] + 11, m["y"] + (min(m["h"], 40) - 18) / 2)
            if m.get("n"):
                self.lay(Gtk.Label(label=str(m["n"]), css_classes=["softfall-number"], can_target=False), m["x"] - 7, m["y"] - 9)

    def lay(self, widget, x, y):
        self.plan.append(widget)
        self.on[widget] = self.home
        self.home.floor.put(widget, 0, 0)
        self.move(widget, round(x), round(y))

    def veil(self, on):
        """Out of the picture that the model gets of the window. The drop moves all the time, so with it no two pictures were the same."""
        for w in (self.caption, self.target, self.glow, self.sweep, self.ring, self.orb, self.cursor, *self.plan):
            (w.remove_css_class if on else w.add_css_class)("veiled")

    # ---- your clicks and words

    def pressed(self, gesture, *_):
        if gesture.get_current_button() == Gdk.BUTTON_SECONDARY:
            self.shut_menu() if self.menu else self.open_menu()
        elif self.menu:
            self.shut_menu()
        elif not self.drop.resting() and self.drop.state != "hearing":
            self.send(t="stop")
        elif self.entry:
            self.dismiss()
        else:
            self.ask()

    def outside(self, stage, _gesture, _n, x, y):
        """Dismiss the typed entry or menu on an outside click."""
        if not self.entry and not self.menu:
            return
        if stage is self.on.get(self.orb) and self.clicks:
            ox, oy = self.drop.home
            half = ORB / 2 if self.drop.fixed else 18
            if abs(x - (ox - stage.box.x)) <= half and abs(y - (oy - stage.box.y)) <= half:
                return
        if self.entry:
            if self.on.get(self.entry) is stage:
                ok, r = self.entry.compute_bounds(stage.window)
                if ok and r.get_x() <= x <= r.get_x() + r.get_width() and r.get_y() <= y <= r.get_y() + r.get_height():
                    return
            self.dismiss()
        if self.menu:
            if self.on.get(self.menu) is stage:
                ok, r = self.menu.compute_bounds(stage.window)
                if ok and r.get_x() <= x <= r.get_x() + r.get_width() and r.get_y() <= y <= r.get_y() + r.get_height():
                    return
            self.shut_menu()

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
        self.drop.frozen = True
        self.wake()
        self.home.floor.put(self.menu, 0, 0)
        self.beside(self.menu)
        self.reach()
        GLib.timeout_add(50, self.reach)  # once it has a size

    def shut_menu(self):
        menu, self.menu = self.menu, None
        if menu:
            stage = self.on.pop(menu)
            self.drop.frozen = False
            self.wake()
            stage.floor.remove(menu)
            self.reach()
            GLib.timeout_add(50, self.reach)  # once it has a size

    # ---- what it draws

    def draw_marks(self, items):
        born = {m["key"]: m["born"] for m in self.marks}
        now = time.monotonic()
        self.marks = [{**m, "key": (key := json.dumps(m)), "born": born.get(key, now), "edges": {}} for m in items]
        self.hint_edges = {}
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
                sheet.insert_after(s.floor, None)
                self.sheets.append(sheet)

    @staticmethod
    def place_pill(left, top, pw, ph, box, placed):
        """Nudge a Guide Mode pill vertically away from already-placed pills so stacked labels stay readable."""
        gap = 6
        left = max(box.x + 8, min(left, box.x + box.width - pw - 8))
        top = max(box.y + 8, min(top, box.y + box.height - ph - 8))
        initial_top = top

        def hits(y):
            return [r for r in placed if left < r[0] + r[2] + gap and left + pw + gap > r[0] and y < r[1] + r[3] + gap and y + ph + gap > r[1]]

        collided = hits(top)
        for _ in range(12):
            if not collided:
                break
            next_top = max(r[1] + r[3] for r in collided) + gap
            if next_top + ph > box.y + box.height - 8:
                break
            top = next_top
            collided = hits(top)
        if collided:
            top = initial_top
            collided = hits(top)
            for _ in range(12):
                if not collided:
                    break
                next_top = min(r[1] for r in collided) - ph - gap
                if next_top < box.y + 8:
                    break
                top = next_top
                collided = hits(top)
        top = max(box.y + 8, min(top, box.y + box.height - ph - 8))
        return left, top

    def paint_marks(self, area, cr, _w, _h, stage):
        """Rings, boxes, arrows and notes. No click lands on them."""
        box, now = stage.box, time.monotonic()
        cr.translate(-box.x, -box.y)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        edge = box.y + 96
        placed = []
        self.hint_edges[stage] = []
        for m in self.marks:
            k = 1 if self.drop.still else smooth((now - m["born"]) / 0.38)
            # Cut to its shape, a window without a compositor can only show straight frames.
            shape = "box" if self.solid and m["shape"] == "circle" else m["shape"]
            x, y, w, h = (m.get(i, 0) for i in "xywh")
            edges = []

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

            if shape != "note" and "x" in m:
                if shape == "arrow":
                    l, t, r, b = min(x, m["x2"]) - 20, min(y, m["y2"]) - 20, max(x, m["x2"]) + 20, max(y, m["y2"]) + 20
                else:
                    pad = max(24, w * 0.2 + 12, h * 0.2 + 12)
                    l, t, r, b = x - pad, y - pad, x + w + pad, y + h + pad
                if r > box.x and l < box.x + box.width and b > box.y and t < box.y + box.height:
                    for width, color, alpha in ((7, (0.04, 0.05, 0.08), 0.38), (3.2, drop.TINT["listening"][0], 0.96)):
                        path()
                        cr.set_line_width(width)
                        cr.set_source_rgba(*color, alpha * k)
                        cr.stroke()
                    if shape == "box":
                        edges += [(x - 8, y - 8, w + 16, 4), (x - 8, y + h + 4, w + 16, 4), (x - 8, y - 8, 4, h + 16), (x + w + 4, y - 8, 4, h + 16)]
                    elif shape == "arrow":
                        edges.append((min(x, m["x2"]) - 8, min(y, m["y2"]) - 8, abs(m["x2"] - x) + 16, abs(m["y2"] - y) + 16))
            if not m.get("text"):
                m["edges"][stage] = edges
                continue
            if "x" not in m:
                if stage is not self.home:
                    m["edges"][stage] = edges
                    continue
            else:
                ax, ay = (x, y) if shape in ("note", "arrow") else (x + w / 2, y + h / 2)
                if self.stage_at(ax, ay) is not stage:
                    m["edges"][stage] = edges
                    continue
            layout = area.create_pango_layout(m["text"])
            layout.set_font_description(Pango.FontDescription.from_string("Sans 500 10.5"))
            layout.set_width(300 * Pango.SCALE)
            layout.set_wrap(Pango.WrapMode.WORD_CHAR)
            tw, th = layout.get_pixel_size()
            pw, ph = tw + 24, th + 14
            if "x" not in m:
                left, top = self.place_pill(box.x + box.width - pw - 24, edge, pw, ph, box, placed)
                edge = max(edge, top + ph + 8)
            else:
                if shape == "note":
                    left, top = x, y
                elif shape == "arrow":
                    left, top = x - pw / 2, y + 8 if m["y2"] < y else y - ph - 8
                else:
                    left, top = x + w / 2 - pw / 2, y + h * 1.1 + 16
                if top + ph > box.y + box.height - 8:
                    top = y - ph - 16
                left, top = self.place_pill(left, top, pw, ph, box, placed)
            placed.append((left, top, pw, ph))
            edges.append((left, top, pw, ph))
            m["edges"][stage] = edges
            cr.new_path()
            rounded(cr, left, top, pw, ph, min(13, ph / 2))
            cr.set_source_rgba(0.07, 0.075, 0.094, 0.96 * k)
            cr.fill()
            cr.set_source_rgba(0.957, 0.96, 0.973, k)
            cr.move_to(left + 12, top + 7)
            PangoCairo.show_layout(cr, layout)
        if stage is self.home and self.marks:
            earliest = min(m["born"] for m in self.marks)
            k = 1 if self.drop.still else smooth((now - earliest) / 0.38)
            layout = area.create_pango_layout("Clear marks · say “clear”")
            layout.set_font_description(Pango.FontDescription.from_string("Sans 500 9.5"))
            tw, th = layout.get_pixel_size()
            pw, ph = tw + 20, th + 10
            left, top = self.place_pill(box.x + box.width - pw - 24, box.y + box.height - ph - 24, pw, ph, box, placed)
            self.hint_edges[stage] = [(left, top, pw, ph)]
            cr.new_path()
            rounded(cr, left, top, pw, ph, min(11, ph / 2))
            cr.set_source_rgba(0.07, 0.075, 0.094, 0.72 * k)
            cr.fill_preserve()
            cr.set_line_width(1)
            cr.set_source_rgba(*drop.TINT["listening"][0], 0.22 * k)
            cr.stroke()
            cr.set_source_rgba(0.90, 0.92, 0.96, 0.80 * k)
            cr.move_to(left + 10, top + 5)
            PangoCairo.show_layout(cr, layout)

    def ask(self):
        entry = self.entry = Gtk.Entry(placeholder_text="Tell Softfall what to do", css_classes=["softfall-entry"])
        self.words.hide(1)
        self.on[entry] = self.home
        self.drop.frozen = True
        self.wake()
        self.home.floor.put(entry, 0, 0)
        self.beside(entry)
        self.on[entry].keyboard(True)
        entry.grab_focus()
        entry.connect("activate", self.typed)
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", lambda _, key, *__: key == Gdk.KEY_Escape and (self.dismiss() or True))
        entry.add_controller(keys)
        entered = [False]
        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda _: entered.__setitem__(0, True))
        focus.connect("leave", lambda _: entered[0] and self.entry is entry and self.dismiss())
        entry.add_controller(focus)
        self.reach()
        GLib.timeout_add(50, self.reach)  # once it has a size

    def typed(self, entry):
        text = entry.get_text().strip()
        self.dismiss()
        if text:
            self.send(t="text", text=text)

    def dismiss(self):
        entry, self.entry = self.entry, None
        if entry:
            stage = self.on.pop(entry)
            self.drop.frozen = False
            self.wake()
            stage.floor.remove(entry)
            stage.keyboard(False)
            self.reach()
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
        if kind != "level" or abs(m["v"] - self.drop.shown) >= 0.02:
            self.wake()
        if kind == "state":
            self.set_state(m["state"])
        elif kind == "level":
            self.drop.level = m["v"]
        elif kind == "say":
            self.say(m["text"], m.get("ms", 2600))
        elif kind == "hold":
            self.hold_ms, self.hold_end, self.hold_from, self.hold_extend_at = max(1, m["ms"]), time.monotonic() + m["ms"] / 1000, 0.0, 0.0
            self.tapped = None
            self.set_state("hold")
            self.ring.set_visible(bool("x" in m and not self.solid))
            if "x" not in m or self.solid:
                self.goal = None
        elif kind == "hold_extend":
            self.extend_hold(m["ms"])
        elif kind == "glide":
            self.glide(m["x"], m["y"], m["w"], m["h"], m["ms"], m.get("tap", False))
        elif kind == "lean":
            self.nod = (time.monotonic(), m["way"])
        elif kind == "heard":
            self.say(m["sure"], 2600, m["maybe"])
        elif kind == "window":
            self.shine_on((m["x"], m["y"], m["w"], m["h"]) if "x" in m else None, m.get("read"))
        elif kind == "plan":
            self.draw_plan(m["items"])
        elif kind == "tick":
            self.drop.ticked = time.monotonic()
        elif kind == "veil":
            self.veil(m["on"])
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
            if s.x11 and kind in ("say", "heard", "glide", "state", "marks"):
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
        for stage in getattr(self, "stages", ()):
            stage.destroy()
        self.stages = []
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
