"""A window that draws itself and tells accessibility nothing, like many apps. It prints what gets clicked."""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk

SHAPES = {"green circle": ((0.2, 0.75, 0.4), 170, 200), "red circle": ((0.9, 0.25, 0.25), 420, 200), "blue circle": ((0.25, 0.45, 0.95), 670, 200)}


def draw(_, cr, w, h):
    cr.set_source_rgb(0.95, 0.95, 0.95)
    cr.paint()
    for color, x, y in SHAPES.values():
        cr.set_source_rgb(*color)
        cr.arc(x, y, 55, 0, 6.3)
        cr.fill()
    cr.set_source_rgb(0.1, 0.1, 0.1)
    cr.rectangle(300, 380, 240, 60)
    cr.fill()
    cr.set_source_rgb(1, 1, 1)
    cr.set_font_size(26)
    cr.move_to(385, 419)
    cr.show_text("Send")


def click(_, n, x, y):
    hit = next((name for name, (_, cx, cy) in SHAPES.items() if (x - cx) ** 2 + (y - cy) ** 2 < 55**2), None)
    print(hit or ("send" if 300 < x < 540 and 380 < y < 440 else f"nothing {x:.0f} {y:.0f}"), flush=True)


def start(app):
    win = Gtk.ApplicationWindow(application=app, title="Blind", default_width=840, default_height=520)
    area = Gtk.DrawingArea(accessible_role=Gtk.AccessibleRole.PRESENTATION)
    area.set_draw_func(draw)
    tap = Gtk.GestureClick()
    tap.connect("pressed", click)
    area.add_controller(tap)
    win.set_child(area)
    win.present()


Gdk.set_allowed_backends("wayland")
app = Gtk.Application(application_id="io.softfall.Blind")
app.connect("activate", start)
app.run()
