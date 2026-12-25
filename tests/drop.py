"""Pictures of the drop through one request: resting, hearing, thinking, preview, typing, asking, done.

usage: DESKTOP=GNOME tests/desk.sh /usr/bin/python3 tests/drop.py     or X11, KDE, Hyprland
"""

import json
import os
import subprocess
import sys
import threading
import time

from drive import app, cache, js, root, shot, softfall, start

sys.path.insert(0, str(root / "softfall"))
kind, bad = os.environ["DESKTOP"], 0
size = [int(v) for v in os.environ["SIZE"].split("x")]
follows = kind in ("GNOME", "X11") and not os.getenv("BARE")  # elsewhere nobody tells where the pointer is


def check(ok, what, more=""):
    global bad
    bad += not ok
    print("ok  " if ok else "FAIL", what, "" if ok else more, flush=True)


class Gnome:
    def begin(self):
        app("google-chrome-stable", *chrome, "--ozone-platform=wayland")
        time.sleep(4)
        start(1)

    def send(self, **m):
        ok, out = softfall(f"f._handle({json.dumps(m)})")
        if not ok:
            check(False, f"{m['t']} is handled", out)

    def get(self, code):
        return json.loads(softfall(code)[1])

    def pointer(self, x, y):
        js(f"(() => {{ const p = Main.extensionManager.lookup('softfall@avifenesh').stateObj; p._pointer.notify_absolute_motion(imports.gi.GLib.get_monotonic_time(), {x}, {y}); }})()")
        softfall(f"f._pointed({x}, {y})")

    def window(self):
        return self.get("(() => { const w = global.display.focus_window.get_frame_rect(); return {x: w.x, y: w.y, w: w.width, h: w.height}; })()")

    def home(self):
        return self.get("f._drop.home")

    def armed(self):
        return self.get("f._hit.reactive")

    def away(self):
        return self.get("f._drop.away")

    def moving(self):
        return self.get("f._frames.is_playing()")

    def picture(self, name):
        shot(f"drop-{name}")

    def errors(self):
        return subprocess.run(["grep", "-iE", "softfall.*(error|critical)|JS ERROR", "/tmp/run/shell.log"], capture_output=True, text=True, check=False).stdout

    def end(self):
        sys.exit(bool(bad))


class Other:
    """The overlay itself, in this process and without its brain."""

    def begin(self):
        import overlay
        from computer import Computer
        from gi.repository import GLib, Gtk

        subprocess.Popen(["google-chrome-stable", *chrome, f"--ozone-platform={'x11' if kind == 'X11' else 'wayland'}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.computer, self.glib = Computer(os.getenv("SOFTFALL_COMPUTER", "computer-use-linux"), "mcp", COMPUTER_USE_LINUX_INDICATOR="0"), GLib
        time.sleep(4)
        Gtk.init_check()
        overlay.Orb.begin, self.faults = lambda _: None, []
        sys.excepthook = lambda *err: (self.faults.append(repr(err[1])), sys.__excepthook__(*err))
        self.orb = overlay.Orb()
        threading.Thread(target=self.orb.run, daemon=True).start()
        time.sleep(2)

    def send(self, **m):
        self.glib.idle_add(self.orb.handle, m)

    def pointer(self, x, y):
        if kind == "X11":
            subprocess.run(["xdotool", "mousemove", str(x), str(y)], check=False)

    def window(self):
        b = next(w["bounds"] for w in self.computer.call("list_windows")["windows"] if "Contact" in (w.get("title") or ""))
        return {"x": b["x"], "y": b["y"], "w": b["width"], "h": b["height"]}

    def home(self):
        return self.orb.drop.home

    def armed(self):
        return self.orb.drop.armed

    def away(self):
        return self.orb.drop.away

    def moving(self):
        return bool(self.orb.clock)

    def picture(self, name):
        path = cache / f"drop-{kind}-{name}.png"
        path.unlink(missing_ok=True)
        from computer import Refused

        if kind == "KDE":
            return  # its screenshots ask for permission, which nobody gives here
        try:
            self.computer.call("screenshot", full_screen=True, screenshot_file_path=str(path))
        except Refused as err:
            print("     no picture:", err.why[:300])

    def errors(self):
        return "\n".join(self.faults)

    def end(self):
        sys.stdout.flush()
        os._exit(bool(bad))


chrome = ["--no-first-run", "--password-store=basic", "--window-size=1100,700", f"file://{root}/tests/form.html"]
desk = Gnome() if kind == "GNOME" else Other()
desk.begin()
send, picture = desk.send, desk.picture
win = desk.window()
px, py = win["x"] + 150, win["y"] + 220
if follows:
    desk.pointer(px, py)
    time.sleep(1.2)
    x, y = desk.home()
    check(abs(x - px - 25) < 2 and abs(y - py - 27) < 2, "it rests beside the pointer", (x, y))
    picture("1-rest")
    desk.pointer(px + 18, py + 20)
    time.sleep(0.1)
    check(not desk.armed(), "a quick click goes through it")
    time.sleep(0.6)
    check(desk.armed(), "it takes clicks once the pointer rests on it")
    desk.pointer(px, py)
else:
    check(desk.home()[1] < 80 and abs(desk.home()[0] - size[0] / 2) < 2, "without a pointer to follow it sits at the top", desk.home())
send(t="state", state="hearing")
send(t="level", v=0.7)
send(t="heard", sure="Write to Dana that", maybe="the meeting")
time.sleep(0.5)
picture("2-hearing")
send(t="level", v=0)
send(t="state", state="thinking")
send(t="window", read=True, **win)
time.sleep(0.45)
picture("3-thinking")
field, button = {"x": win["x"] + 264, "y": win["y"] + 255, "w": 572, "h": 46}, {"x": win["x"] + 264, "y": win["y"] + 522, "w": 178, "h": 45}
send(t="plan", items=[{**field, "n": 1, "text": "The meeting moved to Thursday."}, {**button, "n": 2}])
send(t="state", state="acting")
send(t="glide", ms=190, **field)
send(t="say", text="Typing", ms=2200)
time.sleep(0.4)
picture("4-typing")
send(t="veil", on=False)
send(t="veil", on=True)
send(t="plan", items=[])
send(t="glide", ms=260, **button)
send(t="hold", ms=6000, **button)
send(t="say", text="Clicking Send · Esc to cancel", ms=6000)
time.sleep(1.2)
picture("5-asking")
send(t="say", text="")
send(t="state", state="acting")
send(t="glide", ms=190, tap=True, **button)
time.sleep(0.35)
send(t="tick")
send(t="state", state="listening")
time.sleep(0.25)
picture("6-done")
time.sleep(3)
check(not desk.away(), "it comes back")
check(not desk.moving(), "and rests")
send(t="orb", position="top")
send(t="state", state="thinking")
send(t="glide", ms=190, **button)
time.sleep(0.5)
picture("7-fixed")
errors = desk.errors()
check(not errors, "no errors", errors[:1500])
desk.end()
