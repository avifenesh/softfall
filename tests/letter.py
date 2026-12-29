"""A window with something worth holding: a Send button and a password field."""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk

loop = GLib.MainLoop()
win = Gtk.Window(title="Letter", default_width=380, default_height=240)
box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_top=24, margin_bottom=24, margin_start=24, margin_end=24)
secret, send, sent = Gtk.PasswordEntry(), Gtk.Button(label="Send"), Gtk.Label(label="0 sent")
send.connect("clicked", lambda *_: sent.set_label(f"{int(sent.get_label().split()[0]) + 1} sent"))
win.connect("close-request", lambda *_: loop.quit())
receipt = Gtk.Label()
keys = Gtk.EventControllerKey()
keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
keys.connect("key-pressed", lambda _, key, *_args: receipt.set_label("Escape received") if key == Gdk.KEY_Escape else False)
win.add_controller(keys)
for x in (send, sent, secret, receipt):
    box.append(x)
win.set_child(box)
win.present()
loop.run()
