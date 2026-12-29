"""The GNOME desktop: computer-use-linux reads and uses the controls, the extension sends keys, clicks and pictures."""

import base64
import inspect
import queue

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf

import linux
from computer import pieces
from hands import View
from models import Trouble


class Picture(View):
    def __init__(self, source, box):
        if isinstance(source, (bytes, bytearray, memoryview)):
            loader = GdkPixbuf.PixbufLoader.new_with_type("png")
            try:
                loader.write(bytes(source))
            finally:
                loader.close()
            whole = loader.get_pixbuf()
        else:
            whole = GdkPixbuf.Pixbuf.new_from_file(str(source))
        shrink = min(1, self.LONG / max(whole.get_width(), whole.get_height()))
        w, h = round(whole.get_width() * shrink), round(whole.get_height() * shrink)
        small = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, w, h)  # JPEG has no transparency
        small.fill(0xFFFFFFFF)
        whole.composite(small, 0, 0, w, h, 0, 0, shrink, shrink, GdkPixbuf.InterpType.BILINEAR, 255)
        super().__init__(base64.b64encode(small.save_to_bufferv("jpeg", ["quality"], ["80"])[1]).decode(), w, h, box)


class Hands(linux.Controls):
    def _ask(self, timeout=2.0, **msg):
        """Ask the GNOME extension with an explicit timeout."""
        if "timeout" in inspect.signature(self.shell.ask).parameters:
            return self.shell.ask(timeout=timeout, **msg)
        if hasattr(self.shell, "waiting") and hasattr(self.shell, "lock") and hasattr(self.shell, "seq"):
            with self.shell.lock:
                self.shell.seq += 1
                seq, slot = self.shell.seq, queue.Queue()
                self.shell.waiting[seq] = slot
            self.shell.send(id=seq, **msg)
            try:
                return slot.get(timeout=timeout)
            except queue.Empty:
                self.shell.waiting.pop(seq, None)
                raise Trouble("The desktop did not answer.") from None
        return self.shell.ask(**msg)

    def send(self, kind, **args):
        if kind == "type":
            text = args.get("text", "")
            for part in pieces(text):
                self.alive()
                self.stay()
                self.begun = True
                ok = self._ask(timeout=max(4.0, len(part) * 0.04 + 2.0), t="type", text=part)
                if not ok:
                    self.alive()
                    self.stay(after_error=True)
                    return False
                self.there += part
            return True
        return self._ask(t=kind, **args)

    def picture(self, look):
        """Add a picture to a look. It passes through memory only, with no temporary file on disk."""
        if not look.win or (self.desk["focus"] or {}).get("id") != look.win["id"]:
            return  # only the window in front can be pictured
        got = self._ask(timeout=6.0, t="see")
        if isinstance(got, dict) and got.get("png"):
            box = {k: got[k] for k in "xywh"}
            look.picture = Picture(base64.b64decode(got["png"]), box)
        else:
            look.picture = None
