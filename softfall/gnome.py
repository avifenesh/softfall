"""The GNOME desktop: computer-use-linux reads and uses the controls, the extension sends keys, clicks and pictures."""

import base64
import os
from pathlib import Path

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf

import linux
from hands import View


class Picture(View):
    def __init__(self, path, box):
        whole = GdkPixbuf.Pixbuf.new_from_file(path)
        shrink = min(1, self.LONG / max(whole.get_width(), whole.get_height()))
        w, h = round(whole.get_width() * shrink), round(whole.get_height() * shrink)
        small = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, w, h)  # JPEG has no transparency
        small.fill(0xFFFFFFFF)
        whole.composite(small, 0, 0, w, h, 0, 0, shrink, shrink, GdkPixbuf.InterpType.BILINEAR, 255)
        super().__init__(base64.b64encode(small.save_to_bufferv("jpeg", ["quality"], ["80"])[1]).decode(), w, h, box)


class Hands(linux.Controls):
    def picture(self, look):
        """Add a picture to a look. It passes through memory only, and is gone once read."""
        if not look.win or (self.desk["focus"] or {}).get("id") != look.win["id"]:
            return  # only the window in front can be pictured
        path = Path(os.environ["XDG_RUNTIME_DIR"]) / f"softfall-{os.getpid()}.png"
        try:
            box = self.shell.ask(t="see", file=str(path))
            look.picture = Picture(str(path), box) if isinstance(box, dict) else None
        finally:
            path.unlink(missing_ok=True)
