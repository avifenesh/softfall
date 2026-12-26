"""Look at windows and touch them. Everything here is one short, cancellable step.

What differs between the desktops is in linux.py, gnome.py and mac.py.
"""

import re
import threading
import time

from intent import BROWSER, CMD, LEAVE, LOSES, RISKY, TERMINAL, closes, line_break, norm
from models import Trouble

CLICKABLE = {
    "button", "push button", "toggle button", "check box", "link", "menu item", "radio button", "check menu item",
    "radio menu item", "page tab", "tab", "list item", "tree item", "combo box", "menu", "switch", "menu button", "table cell",
}
SECRET = re.compile(r"\bpass(?:word|phrase|code|wort)(?![a-z])|\bpin\b|\bcontraseñ|\bmot de passe|\bsenha\b|\bпарол|סיסמ|密码|パスワード", re.IGNORECASE)  # names of fields that nobody else should read
EDITABLE = {"text", "entry", "text box", "paragraph", "document web", "terminal", "editbar", "search box"}


# What belongs in the address bar: wikipedia.org, https://a.b/c, localhost:8000/x. A time such as 4.30 does not.
ADDRESS = re.compile(r"https?://\S+|(?:localhost|(?:[\w-]+\.)+[a-z]{2,})(?::\d+)?(?:[/?#]\S*)?", re.IGNORECASE)


class Stopped(Exception):
    pass


class Unsure(Trouble):
    """Several places could be meant."""


class Elsewhere(Trouble):
    """Another window came to the front in the middle of a text."""

    def __init__(self):
        super().__init__("Another window came to the front, so I stopped typing.")


GOES = re.compile(r"(?:close|quit|exit|minimi[sz]e|hide)\b")  # what uncovers the window below
COMES = 2.0  # seconds in which a window that a step opens may still come to the front
OPENS = 10.0  # the same for the first window after an order to open an app or a page
LAUNCHER = re.compile(r"launcher|krunner|rofi|wofi|fuzzel|albert|alfred|raycast|spotlight", re.IGNORECASE)


def another(win, desk):
    """Is another window than this one in front? None at all is no change."""
    now = desk["focus"]
    if not win or not now or now["id"] == win["id"]:
        return False
    # Some desktops number a window by its title. There the same window goes on under a new number.
    return not now.get("by_title") or any(now.get(k) != win.get(k) for k in ("app", "pid", *"xywh")) or any(w["id"] == win["id"] for w in desk["windows"])


def kin(one, two):
    """Do both windows belong to the same app?"""
    return any(one.get(k) and one.get(k) == two.get(k) for k in ("app", "pid"))


def stays(win, desk):
    """What was meant for one window does not go to another."""
    if another(win, desk):
        raise Trouble(f"Another window came to the front. This was for “{(win.get('title') or win.get('app') or 'the one before')[:60]}”, so I left it.")


class View:
    """What the focused window looks like. at() turns a place in the picture into a place on the screen."""

    LONG = 1568  # more detail than this is scaled away by the models anyway

    def __init__(self, data, w, h, box):
        self.data, self.w, self.h, self.box = data, w, h, box

    def at(self, x, y):
        if not (0 <= x <= self.w and 0 <= y <= self.h):
            raise Trouble("that place is outside the picture")
        return self.box["x"] + x * self.box["w"] / self.w, self.box["y"] + y * self.box["h"] / self.h


def label(node):
    """What a control says it does. One without a name goes by its text, as a list item often does. What stands in a field is no name."""
    text = (node.get("text") or {}).get("content") if node.get("role") in CLICKABLE and "editable" not in node.get("states", []) else ""
    said = next((t for t in (node.get("name"), (text or "").strip()[:200]) if re.search(r"\w", t or "")), "")  # an icon says nothing
    # A row with more words than a button has shows a message or a file. Clicking it opens that, whatever it is about.
    # Only one that begins with a risky order may be a choice in a menu: "Delete conversation with Dana for everyone".
    row = node.get("role") in ("list item", "tree item", "table cell") and len(said.split()) > 4
    return "" if row and not (LOSES.match(said) or RISKY.match(said)) else said


class Look:
    """One window and what is in it, at one moment."""

    def __init__(self, win, wid=None, snapshot=None, nodes=(), typing=None):
        self.win, self.wid, self.snapshot = win, wid, snapshot
        self.picture = None
        self.stale, self.at = False, time.monotonic()  # stale: something was done since
        self.replaced = False  # a later one was taken in the middle of an answer, so its numbers no longer count
        self.typing = typing or {}  # which field takes text, as Computer Use sees it
        self.nodes = [n for n in nodes if "showing" in n.get("states", ["showing"])]

    def names(self):
        return [n["name"] for n in self.nodes if n.get("name") and self.clickable(n)]

    @staticmethod
    def clickable(n):
        return n.get("role") in CLICKABLE and "sensitive" in n.get("states", ["sensitive"])

    def find(self, name):
        hits = [n for n in self.nodes if self.clickable(n) and norm(n.get("name") or "") == norm(name)]
        # GTK nests a toggle inside its menu button under one name. Either one is the control.
        if len(hits) > 1 and len({n.get("role") for n in hits}) == len(hits):
            hits = hits[:1]
        if len(hits) != 1:
            raise Trouble(f"I can’t see one “{name}” here.")
        return hits[0]

    def field(self, text=""):
        """Where typing goes when nobody said where. None leaves it to the caret."""
        if self.stale:  # a click may have moved the caret since
            return None
        t = self.typing
        bar, n = t.get("address_bar"), t.get("target")
        if bar is not None and ADDRESS.fullmatch(text.strip()) and t.get("focused") in (None, bar):
            n = bar
        shown = {i["index"]: i["role"] for i in self.nodes}
        if n is not None and n not in shown:  # scrolled out of sight
            if n == t.get("focused"):
                return None
            n = None
        if n is None and bar is not None:
            # The person means a field they can see.
            seen = [i for i in t.get("page_fields") or [] if "password" not in shown.get(i, "password")]
            if len(seen) != 1:
                raise Unsure("The page has several fields and none is in use. Give the number of the right one." if seen else "I see no field to type in on this page.")
            n = seen[0]
        return None if n is None else self.by_index(n)

    def by_index(self, i):
        for n in self.nodes:
            if n["index"] == i:
                return n
        raise Trouble("That control is gone.")


def web(address):
    return address if re.match(r"https?://", address) else "https://" + address


class Hands:
    """The part every desktop shares. A desktop adds installed, read, picture, place, press, focus, insert and url."""

    front = None  # the window that its words and keys are for: the one it looked at last, or one that a step of its own brought up since
    led = 0.0  # when its last step ended that can bring a window to the front
    lead = None, None  # the window that step was taken in, and which app it may bring up besides: one of them, "any", "below" for what a closed window uncovers, or "search" for any while a launcher is open
    into = None  # the window that a text belongs to, while it is typed
    there = ""  # what of that text is typed already, as far as it is known
    begun = caret = False  # whether some of it may be there, and whether it goes where the caret is and not to a field that somebody named

    def __init__(self, shell, alive):
        self.shell, self.alive = shell, alive  # alive() raises Stopped once the task is cancelled
        self.note = lambda text, short="": None  # shows a line beside the orb
        self.desk = {"focus": None, "windows": []}
        self.changed = threading.Condition()
        self.look_now = Look(None)
        self.apps = self.installed()
        self.pace = 1.0  # how long moves take
        self.tick = lambda: None  # called while it waits, so what comes next can be shown
        self.words = False  # read a web page's text as well, for a planner that gets no picture

    def send(self, kind, **args):
        """Keys, text, clicks, wheel and opening apps."""
        return self.shell.ask(t=kind, **args)

    def watch(self, tell):
        """Report the windows to the brain. The GNOME extension does this by itself."""

    # ---- seeing

    def set_desk(self, desk):
        with self.changed:
            self.desk = desk
            self.follow()
            self.changed.notify_all()

    # ---- which window is meant

    @staticmethod
    def leaves(keys):
        """Is this a shortcut of the desktop, which can bring any app to the front?"""
        return "Super_L" in keys or "Alt_L" in keys and bool({"Control_L", "Tab", "Escape", "F2"} & set(keys))

    uncovers = staticmethod(closes)  # a shortcut after which the window below may be in front

    def leads(self, kind, what):
        """A step begins that can bring a window to the front."""
        was, app = self.lead
        now, keys = self.desk["focus"] or self.front, what.split("+") if kind == "key" else [""]
        searching = LAUNCHER.search((now or {}).get("app") or "") or app == "search" and not another(was, self.desk)  # nothing came yet, so a launcher may be open
        if kind == "key" and self.uncovers(keys) or kind == "click" and (GOES.match(norm(what)) or LEAVE.search(what)):
            self.lead = now, "below"
        elif kind == "key" and (self.leaves(keys) or searching and keys[-1] in ("Return", "Tab", "Up", "Down", "Left", "Right")):
            self.lead = now, "search"
        elif kind in ("url", "window"):
            self.lead = now, "any"
        else:
            self.lead = now, what if kind == "open" else None

    def follow(self):
        """A window that its last step brought up is the one its next words and keys are for. Any other came by itself."""
        now, (was, app) = self.desk["focus"], self.lead
        if now and time.monotonic() - self.led < COMES and (app in ("any", "below", "search") or was and kin(now, was) or app and self.desk_app(now) in (app, None)):
            self.front = now

    def awaited(self, new):
        """Is this the window that an order to open something still waits for? A browser or an app can take its time. Ask before the desk changes."""
        now, (was, app) = self.desk["focus"], self.lead
        if not new or not was or app in (None, "below") or time.monotonic() - self.led > OPENS or now and (now["id"], now["title"]) != (was["id"], was["title"]):
            return False
        return app == "search" or bool(BROWSER.search(new.get("app") or "")) if app in ("any", "search") else self.desk_app(new) == app

    def look(self):
        """Read the focused window's controls."""
        for _ in range(3):
            win = self.desk["focus"]
            # The listening thread reads look_now at any moment, so it only ever changes from one look to another.
            look = self.read(win) if win else Look(None)
            if look:
                break
            time.sleep(0.05)
        self.look_now = look or Look(win, win["id"])
        return self.look_now

    # ---- moving

    def glide(self, node, look, wait=0.13, tap=False):
        """The cursor leaves for the target. The action lands as it arrives, without waiting for the fade."""
        at = self.place(node, look)
        if at:
            self.shell.send(t="glide", ms=round(190 * self.pace), **at, **({"tap": True} if tap else {}))
            self.pause(wait * self.pace)
        return at

    def pause(self, seconds):
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            self.alive()
            self.tick()
            time.sleep(min(left, 0.03))
        self.alive()

    # ---- doing

    def open(self, app):
        before = {w["id"] for w in self.desk["windows"]}
        was = self.desk["focus"]
        if not self.send("open", app=app):
            raise Trouble("I couldn’t open that.")
        end = time.monotonic() + 8
        with self.changed:
            while time.monotonic() < end:
                self.alive()
                focus = self.desk["focus"]
                if focus and focus["title"] and (focus["id"] not in before or not was or focus["id"] != was["id"]):
                    return
                if focus and was and focus["id"] == was["id"] and self.desk_app(focus) == app:
                    return
                self.changed.wait(0.1)
        raise Trouble("That app hasn’t opened a window yet.")

    def desk_app(self, win):
        return self.apps.get(norm(win.get("app") or ""))

    def click(self, node, look, button="left", times=1):
        at = self.glide(node, look, tap=True)
        self.alive()
        if button != "left" or times > 1:
            self.tap(*self.middle(node, at), times, button)
        elif node.get("role") in EDITABLE:
            # The one action a text field offers is "activate", which is Enter and may send the text.
            self.focus(node, look, at)
        elif not self.press(node, look):
            self.tap(*self.middle(node, at))

    @staticmethod
    def middle(node, at):
        if not at:
            raise Trouble(f"I can’t reach “{node.get('name') or 'that'}”.")
        return at["x"] + at["w"] / 2, at["y"] + at["h"] / 2

    @staticmethod
    def inside(at, win):
        """A point in the part of it that the window shows. A long list starts above the window or ends below it."""
        if not at:
            return None
        left, top = max(at["x"], win["x"]), max(at["y"], win["y"])
        right, low = min(at["x"] + at["w"], win["x"] + win["w"]), min(at["y"] + at["h"], win["y"] + win["h"])
        return (left + (right - left) / 2, top + (low - top) * 0.6) if right > left and low > top else None

    def spot(self, look, x, y):
        """Go to a place the model saw in the picture."""
        x, y = self.on_screen(look, x, y)
        self.shell.send(t="glide", ms=round(190 * self.pace), x=x, y=y, w=0, h=0, tap=True)
        self.pause(0.16 * self.pace)
        return x, y

    def on_screen(self, look, x, y):
        now = self.desk["focus"]
        if not look.picture or (now and now["id"]) != (look.win and look.win["id"]):
            raise Trouble("the window changed since the picture")
        return look.picture.at(x, y)

    def click_at(self, look, x, y, times=1, button="left"):
        x, y = self.spot(look, x, y)
        self.tap(x, y, times, button)

    def tap(self, x, y, times=1, button="left"):
        """A real click. The app needs a moment to move its focus, or the next words land where it was before."""
        self.send("click", x=x, y=y, times=times, button=button)
        self.pause(0.3)

    def drag(self, look, start, end):
        """From one place to another. Each is a control, or a place in the picture."""
        spots = [self.on_screen(look, *p) if isinstance(p, tuple) else self.middle(p, self.place(p, look)) for p in (start, end)]
        (x, y), (x2, y2) = spots
        self.shell.send(t="glide", ms=round(190 * self.pace), x=x, y=y, w=0, h=0)
        self.pause(0.2 * self.pace)
        self.shell.send(t="glide", ms=450, x=x2, y=y2, w=0, h=0)
        self.send("drag", x=x, y=y, x2=x2, y2=y2)
        self.pause(0.6)

    def switch(self, win):
        """Bring one of the open windows to the front."""
        if not self.send("focus", win=win["id"]):
            raise Trouble("I couldn’t bring that window to the front.")
        end = time.monotonic() + 3
        with self.changed:
            while (self.desk["focus"] or {}).get("id") != win["id"]:
                self.alive()
                if time.monotonic() > end:
                    raise Trouble("That window did not come to the front.")
                self.changed.wait(0.1)

    def point(self, node, look):
        if not self.glide(node, look, wait=0):
            raise Trouble("I can’t find where that is.")

    def type(self, text, look, node=None, replace=False):
        # A field is in the window it was seen in. Without one the words go where the caret is.
        self.into, self.there, self.begun = look.win if node else self.front or self.desk["focus"], "", False
        try:
            self.write(text, look, node, replace)
        finally:
            self.into = None

    def stay(self):
        """Before each piece of a text: it goes nowhere else than into its window, or on into one that the step before it opened late."""
        if not another(self.into, self.desk):
            return
        now, own = self.desk["focus"], self.front and not another(self.front, self.desk)
        if own and self.caret and kin(now, self.into):
            self.into = now
        elif not self.begun and not self.there:
            stays(self.into, self.desk)
        elif own:
            raise Trouble(f"“{now.get('title') or now.get('app')}” came to the front, so I stopped typing into “{self.into.get('title') or self.into.get('app')}”.")
        else:
            raise Elsewhere

    def write(self, text, look, node, replace):
        node = node or look.field(text)
        self.caret = not node
        if node:
            at = self.glide(node, look, wait=0.05)
            if "focused" not in node.get("states", []):
                self.focus(node, look, at)
        # GTK 4 calls a password field a plain text box, but it tells the input method what it is.
        if (node and "password" in (node.get("role") or "")) or self.send("secret"):
            raise Trouble("I don’t type passwords.")
        self.alive()
        self.stay()
        self.note(f"Typing {text}", short="Typing")
        if replace:
            self.key((CMD, "a"))
            self.pause(0.05)
        elif node and self.insert(node, look, text):
            self.there = text
            return
        keys = line_break((self.desk["focus"] or {}).get("app") or "")
        lines = text.rstrip("\n").split("\n")
        for i, line in enumerate(lines):
            if i:
                self.stay()
                self.key(keys)
                self.there += "\n"
            if line:
                self.stay()
                self.send("type", text=line)
                self.pause(0.012 * len(line) / 8 + 0.05)
            self.there = "\n".join(lines[: i + 1])

    def insert(self, node, look, text):
        """Put text at the caret in one go. False when it has to be typed."""
        return False

    def key(self, keys):
        was = self.desk["focus"] or {}
        self.send("key", keys=list(keys))
        self.pause(0.04)  # the app sees the keys before the next step looks at it
        if CMD in keys and keys[-1].lower() == "n" and not TERMINAL.search(was.get("app") or ""):
            # Words that follow are for the new window, and the old one would get the first of them.
            end = time.monotonic() + 0.7
            while [(self.desk["focus"] or was).get(k) for k in ("id", "title")] == [was.get(k) for k in ("id", "title")]:
                if time.monotonic() > end:
                    return
                self.pause(0.03)
            self.pause(0.15)  # it takes keys a moment after it is drawn

    def scroll(self, way, amount=0.5, over=None, look=None):
        win = self.desk["focus"]
        if not win:
            raise Trouble("There is no window to scroll.")
        x, y = win["x"] + win["w"] / 2, win["y"] + win["h"] * 0.6
        if over:
            x, y = self.inside(self.box(over, look), win) or self.middle(over, None)
        reach = 200000 if way.startswith("to ") else win["h"] * amount
        self.shell.send(t="glide", ms=round(160 * self.pace), x=x, y=y, w=0, h=0)
        self.pause(0.05)
        self.send("scroll", x=x, y=y, dy=reach if way in ("down", "to bottom") else -reach)
