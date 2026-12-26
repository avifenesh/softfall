"""The Mac: computer-use-mac reads and uses the desktop, this turns Softfall's words into its calls."""

import os
import re
import subprocess
import threading
import time
import unicodedata
from pathlib import Path

import hands
from computer import Computer, Refused, pieces
from hands import COMES, Look, View
from intent import norm
from models import Trouble

FOLDERS = ("/System/Applications", "/System/Applications/Utilities", "/Applications", "/Applications/Utilities", Path.home() / "Applications")
# With a stand-in for the desktop, as in tests, nothing may open on the real one.
OPEN = "/usr/bin/true" if os.getenv("SOFTFALL_COMPUTER") else "/usr/bin/open"
KEYS = {"Super_L": "cmd", "Control_L": "ctrl", "Alt_L": "alt", "Shift_L": "shift", "bracketleft": "[", "bracketright": "]", "plus": "+", "minus": "-", "equal": "=", "comma": ",", "period": ".",
        "slash": "/", "semicolon": ";", "apostrophe": "'", "grave": "`", "underscore": "_", "backslash": "\\"}


INDIC = re.compile("[क-हক-হક-હଓ-ହక-హഅ-ഹ]")  # consonants that join the one before them after a virama


def letters(text, n):
    """The first n letters as the helper counts them. An accent or a part of an emoji is none of its own."""
    count = flags = 0
    for i, c in enumerate(text):
        flags = flags + 1 if 0x1F1E6 <= ord(c) <= 0x1F1FF else 0  # two make one flag
        joins = unicodedata.category(c)[0] == "M" or "\N{ZERO WIDTH JOINER}" in text[max(0, i - 1) : i + 1] or 0x1F3FB <= ord(c) <= 0x1F3FF or flags and flags % 2 == 0
        joins = joins or c in "\N{ZERO WIDTH NON-JOINER}\N{THAI CHARACTER SARA AM}\N{LAO VOWEL SIGN AM}" or i and INDIC.match(c) and unicodedata.combining(text[i - 1]) == 9
        count += not (i and joins)
        if count > n:
            return text[:i]
    return text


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

    @staticmethod
    def leaves(keys):
        return "Super_L" in keys and bool({"Tab", "space"} & set(keys)) or "Control_L" in keys and bool({"Up", "Down", "Left", "Right"} & set(keys))

    @staticmethod
    def uncovers(keys):
        return "Super_L" in keys and keys[-1] in ("q", "h")  # without its last window an app stays in front

    @staticmethod
    def listed(computer):
        seen = [{"id": w["window_id"], "title": w["title"], "app": w["app"], "pid": w["pid"], "x": w["bounds"]["x"], "y": w["bounds"]["y"], "w": w["bounds"]["width"], "h": w["bounds"]["height"],
                 "focused": w["focused"]} for w in computer.call("list_windows")["windows"]]
        return {"t": "desk", "focus": next((w for w in seen if w["focused"]), None), "windows": seen}

    def windows(self, tell):
        computer, last = start(), None  # its own server, so watching never waits for acting
        while True:
            try:
                desk = self.listed(computer)
            except Trouble:
                time.sleep(1)  # not allowed yet
                continue
            if desk["windows"] != last or desk["windows"] != self.desk["windows"]:  # a refusal may have brought in a list from another moment
                last = desk["windows"]
                tell(desk)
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
                self.stay()
                before = self.there
                self.send("type", text=part)
                self.there = before + part
            return True
        end = time.monotonic() + COMES
        while True:
            try:
                return self.once(kind, **args)
            except Refused as err:
                why = err.why
                if kind == "type" and (part := re.match(r"Typed (\d+) of ", why)):
                    # It stopped in the middle, so only the rest is still to be typed.
                    done = letters(args["text"], int(part[1]))
                    self.there, self.begun, args["text"] = self.there + done, True, args["text"][len(done) :]
                    end = time.monotonic() + COMES
                if not self.into or "not focused" not in why:
                    raise Trouble("I don’t type passwords." if "password field" in why else str(err)) from None
            # Another window is in front, or the app is too busy to say which one is.
            self.set_desk(self.listed(self.computer))
            self.stay()
            if time.monotonic() > end:
                raise Trouble(f"{self.into.get('app') or 'The app'} does not answer, so I stopped typing.")
            self.pause(0.1)

    def once(self, kind, **args):
        # If another window comes to the front in between, the words must not land there.
        win = self.into or self.desk["focus"]
        here = {"window_id": win["id"]} if win else {}
        name, args = {
            "type": lambda text: ("type_text", {"text": text, **here}),
            "key": lambda keys: ("press_key", {"key": "+".join(KEYS.get(k, k) for k in keys), **here}),
            "click": lambda x, y, times, button: ("click", {"x": x, "y": y, "click_count": times, "button": button, **here}),
            "drag": lambda x, y, x2, y2: ("drag", {"start_x": x, "start_y": y, "end_x": x2, "end_y": y2, **here}),
            "focus": lambda win: ("activate_window", {"window_id": win}),
            "scroll": lambda x, y, dy: ("scroll", {"x": x, "y": y, "pixels": dy}),
        }[kind](**args)
        return self.computer.call(name, **args)["ok"]

    def url(self, address):
        subprocess.run([os.getenv("SOFTFALL_BROWSER", OPEN), hands.web(address)], check=False)  # tests name their own browser
