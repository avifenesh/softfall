"""The Mac: computer-use-mac reads and uses the desktop, this turns Softfall's words into its calls."""

import os
import subprocess
import threading
import time
from pathlib import Path

import hands
from computer import Computer, Refused, pieces
from hands import Look, View
from intent import norm
from models import Trouble

FOLDERS = ("/System/Applications", "/System/Applications/Utilities", "/Applications", "/Applications/Utilities", Path.home() / "Applications")
# With a stand-in for the desktop, as in tests, nothing may open on the real one.
OPEN = "/usr/bin/true" if os.getenv("SOFTFALL_COMPUTER") else "/usr/bin/open"
KEYS = {"Super_L": "cmd", "Control_L": "ctrl", "Alt_L": "alt", "Shift_L": "shift", "bracketleft": "["}


def start():
    # It runs inside Softfall.app, whose permissions it uses. Softfall's own orb is never a target.
    command = os.getenv("SOFTFALL_COMPUTER") or str(Path(os.environ["SOFTFALL_APP"]).with_name("computer-use-mac"))
    return Computer(command, "mcp", COMPUTER_USE_MAC_HIDE="io.softfall.Softfall")


class Hands(hands.Hands):
    def __init__(self, shell, alive):
        super().__init__(shell, alive)
        self.computer = start()
        self.computer.alive = alive

    def installed(self):
        found = [Path("/System/Library/CoreServices/Finder.app")]
        for folder in FOLDERS:
            found += sorted(Path(folder).glob("*.app"))
        return {norm(app.stem): str(app) for app in found}

    @staticmethod
    def title(app):
        return Path(app).stem

    def watch(self, tell):
        threading.Thread(target=self.windows, args=(tell,), daemon=True).start()

    def windows(self, tell):
        computer, last = start(), None  # its own server, so watching never waits for acting
        while True:
            try:
                seen = [{"id": w["window_id"], "title": w["title"], "app": w["app"], "pid": w["pid"], "x": w["bounds"]["x"], "y": w["bounds"]["y"], "w": w["bounds"]["width"], "h": w["bounds"]["height"],
                         "focused": w["focused"]} for w in computer.call("list_windows")["windows"]]
            except Trouble:
                time.sleep(1)  # not allowed yet
                continue
            if seen != last:
                last = seen
                tell({"t": "desk", "focus": next((w for w in seen if w["focused"]), None), "windows": seen})
            time.sleep(0.12)

    def read(self, win, words=False):
        try:
            got = self.computer.call("get_app_state", window_id=win["id"], visible_only=not (words or self.words))
        except Refused:
            return None  # the window changed meanwhile
        return Look(win, win["id"], got["snapshot_id"], got["accessibility_tree"], got.get("typing"))

    def picture(self, look):
        """Add a picture to a look. It passes through memory only."""
        look.picture = None
        if not look.wid:
            return  # without a window it would be the whole screen
        try:
            got = self.computer.rpc("tools/call", {"name": "screenshot", "arguments": {"window_id": look.wid, "max_size": View.LONG}})
        except Refused:
            return
        image, facts = next(c["data"] for c in got["content"] if c["type"] == "image"), got["structuredContent"]
        box = facts["bounds"]
        look.picture = View(image, facts["width"], facts["height"], {"x": box["x"], "y": box["y"], "w": box["width"], "h": box["height"]})

    def place(self, node, look):
        box = node["bounds"]
        return {"x": box["x"], "y": box["y"], "w": box["width"], "h": box["height"]} if box["width"] > 0 and box["height"] > 0 else None

    box = place

    def use(self, node, look, action):
        try:
            return self.computer.call("perform_action", action=action, element_index=node["index"], snapshot_id=look.snapshot)["ok"]
        except Refused:
            return False

    def press(self, node, look):
        return self.use(node, look, "press")

    def focus(self, node, look, at):
        if not self.use(node, look, "focus") and at:
            self.tap(at["x"] + at["w"] / 2, at["y"] + at["h"] / 2)
        self.pause(0.12)

    def send(self, kind, **args):
        if kind == "open":
            return subprocess.run([OPEN, args["app"]], check=False).returncode == 0
        if kind == "secret":
            try:
                self.computer.call("type_text", text="")  # types nothing, but is refused in a password field
            except Refused as err:
                return err.why == "password field"
            return False
        if kind == "type" and len(parts := pieces(args["text"])) > 1:
            for part in parts:
                self.alive()
                self.send("type", text=part)
            return True
        # If another window comes to the front in between, the words must not land there.
        here = {"window_id": self.desk["focus"]["id"]} if self.desk["focus"] else {}
        name, args = {
            "type": lambda text: ("type_text", {"text": text, **here}),
            "key": lambda keys: ("press_key", {"key": "+".join(KEYS.get(k, k) for k in keys), **here}),
            "click": lambda x, y, times, button: ("click", {"x": x, "y": y, "click_count": times, "button": button, **here}),
            "drag": lambda x, y, x2, y2: ("drag", {"start_x": x, "start_y": y, "end_x": x2, "end_y": y2, **here}),
            "focus": lambda win: ("activate_window", {"window_id": win}),
            "scroll": lambda x, y, dy: ("scroll", {"x": x, "y": y, "pixels": dy}),
        }[kind](**args)
        try:
            return self.computer.call(name, **args)["ok"]
        except Refused as err:
            raise Trouble("I don’t type passwords." if err.why == "password field" else str(err)) from None

    def url(self, address):
        subprocess.run([os.getenv("SOFTFALL_BROWSER", OPEN), hands.web(address)], check=False)  # tests name their own browser
