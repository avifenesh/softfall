import json
import sys

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk

loop = GLib.MainLoop()
win = Gtk.Window(title="Softfall Practice")
win.set_default_size(390, 480)
win.connect("close-request", lambda *_: loop.quit())
box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
for side in ("top", "bottom", "start", "end"):
    getattr(box, "set_margin_" + side)(24)
entry = Gtk.Entry(placeholder_text="Type here")
button = Gtk.Button(label="Save")
label = Gtk.Label(label="Nothing saved yet")
button.connect("clicked", lambda *_: label.set_text("Saved " + entry.get_text()))
scroll = Gtk.ScrolledWindow(vexpand=True)
scroll.set_child(Gtk.Label(label="\n".join("Line " + str(i) for i in range(1, 101))))
progress = Gtk.ProgressBar(show_text=True)
adjustment = scroll.get_vadjustment()


def report_progress(adj):
    maximum = adj.get_upper() - adj.get_page_size()
    if maximum <= 0:
        return
    fraction = max(0, min(1, adj.get_value() / maximum))
    progress.set_fraction(fraction)
    progress.set_text(
        "Top"
        if fraction == 0
        else "Bottom"
        if fraction == 1
        else f"{fraction:.0%} through page"
    )


adjustment.connect("value-changed", report_progress)


def center():
    maximum = adjustment.get_upper() - adjustment.get_page_size()
    if maximum <= 0:
        return True
    adjustment.set_value(maximum / 2)
    return False


GLib.timeout_add(50, center)
for x in (entry, button, label, progress, scroll):
    box.append(x)
win.set_child(box)
win.present()
if "--full" in sys.argv:
    entry.set_text("hello world")
if "--test" in sys.argv:

    def report():
        print(
            json.dumps(
                [
                    entry.get_text(),
                    label.get_text(),
                    scroll.get_vadjustment().get_value(),
                ]
            ),
            flush=True,
        )
        return True

    GLib.timeout_add(250, report)
    GLib.timeout_add_seconds(45, loop.quit)
loop.run()
