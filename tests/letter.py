"""A window with something worth holding: a Send button and a password field."""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk

loop = GLib.MainLoop()
win = Gtk.Window(title="Letter", default_width=380, default_height=240)
box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_top=24, margin_bottom=24, margin_start=24, margin_end=24)
secret, send, sent = Gtk.PasswordEntry(), Gtk.Button(label="Send"), Gtk.Label(label="0 sent")
send.connect("clicked", lambda *_: sent.set_label(f"{int(sent.get_label().split()[0]) + 1} sent"))
win.connect("close-request", lambda *_: loop.quit())
for x in (send, sent, secret):
    box.append(x)
win.set_child(box)
win.present()
loop.run()
