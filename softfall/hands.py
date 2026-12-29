"""Look at windows and touch them. Everything here is one short, cancellable step.

What differs between the desktops is in linux.py, gnome.py and mac.py.
"""

import base64
import contextlib
import io
import math
import re
import threading
import time

import intent
from intent import BROWSER, CMD, LEAVE, LOSES, RISKY, TERMINAL, closes, line_break, norm
from models import Trouble

PASTE_MIN = 40  # longer non-terminal dictation, multiline text, or non-ASCII/RTL/emoji goes in atomically via clipboard
PASTE_WAIT = 0.06  # seconds for the target app to consume the clipboard before restoring the original contents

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


class TypingInterrupted(Trouble):
    """The target changed between pieces, before the next one was sent."""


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


def same(one, two, caret):
    """Are these the same control across two snapshots? Only the current one has valid numbers."""
    if one.get("object_ref") or two.get("object_ref"):
        return one.get("object_ref") == two.get("object_ref")
    role, name = (one.get(k) == two.get(k) for k in ("role", "name"))
    here, there = (n.get("bounds") or {} for n in (one, two))
    corner = all(here.get(k) == there.get(k) for k in "xy")
    return role and (name and corner or caret and (name or corner))


def rematch(node, look):
    # A structural object reference can be reused when a sibling moves into its slot.
    matches = [n for n in look.nodes if n.get("role") == node.get("role")
               and n.get("name") == node.get("name") and same(node, n, False)]
    return matches[0] if len(matches) == 1 else None


def vertical_bar(look):
    """A unique vertical scroll position with a usable range, if the app exposes one."""
    bars = [n for n in look.nodes if n.get("role") == "scroll bar" and "vertical" in (n.get("states") or ())]
    if len(bars) != 1:
        return None
    bar = bars[0]
    value = bar.get("value") or {}
    low, high, current = (value.get(k) for k in ("minimum", "maximum", "current"))
    if (all(type(x) in (int, float) and math.isfinite(x) for x in (low, high, current))
            and low < high and low <= current <= high):
        return bar


def accepted(reply):
    """A fallback can repeat an input. Only use one after an explicit safe failure."""
    if reply.get("ok") is True:
        return True
    if reply.get("retry_safe") is True:
        return False
    raise Trouble("I couldn’t verify that input. I didn’t repeat it.")


class View:
    """What the focused window looks like. at() turns a place in the picture into a place on the screen."""

    LONG = 1568  # more detail than this is scaled away by the models anyway

    def __init__(self, data, w, h, box):
        self.data, self.w, self.h, self.box = data, w, h, box

    def at(self, x, y):
        if not (0 <= x <= self.w and 0 <= y <= self.h):
            raise Trouble("that place is outside the picture")
        return self.box["x"] + x * self.box["w"] / self.w, self.box["y"] + y * self.box["h"] / self.h


_ICON_CLOSE = re.compile(r"[×✕✖✗✘]")
_ICON_DELETE = re.compile(r"[🗑🚮]")
_IDE_APP = re.compile(
    r"visual studio code|vs\s?code|^(?:code|vscodium|codium)(?:\s*-\s*insiders)?$|\bcursor\b|\bzed\b|windsurf|"
    r"pycharm|intellij|webstorm|clion|goland|rustrover|rubymine|phpstorm|datagrip|rider|android studio|jetbrains",
    re.IGNORECASE,
)


def label(node):
    """What a control says it does. One without a name goes by its text, as a list item often does. What stands in a field is no name."""
    role = (node.get("role") or "").lower()
    is_editable = "editable" in node.get("states", []) or role in EDITABLE
    text = (node.get("text") or {}).get("content") if not is_editable else ""
    raw_name = (node.get("name") or "").strip()
    said = next((t for t in (raw_name, (text or "").strip()[:200]) if re.search(r"\w", t or "")), "")
    if not said and not is_editable and raw_name:
        if _ICON_DELETE.search(raw_name):
            return "Delete"
        if _ICON_CLOSE.search(raw_name):
            return "Close"
    # A row with more words than a button has shows a message or a file. Clicking it opens that, whatever it is about.
    # Only one that contains a risky order counts for safety classification: "Permanently delete this repository and data".
    row = role in ("list item", "tree item", "table cell") and len(said.split()) > 4
    if row:
        clean = re.sub(r"\s+", " ", said).strip()
        hit = LOSES.search(clean) or RISKY.search(clean)
        if not hit:
            for word in (*intent.ask_words, *intent.hold_words):
                if word and (m := re.search(rf"\b{re.escape(word)}\b", clean, re.IGNORECASE)):
                    hit = m
                    break
        if not hit:
            return ""
        return clean[:80] if hit.end() <= 80 else clean[hit.start() : hit.start() + 80]
    return said


class Look:
    """One window and what is in it, at one moment."""

    def __init__(self, win, wid=None, snapshot=None, nodes=(), typing=None):
        self.win, self.wid, self.snapshot = win, wid, snapshot
        self.picture = None
        self.unavailable = False  # distinguish an unreadable window from a genuinely empty tree
        self.stale, self.at = False, time.monotonic()  # stale: something was done since
        self.replaced = False  # a later one was taken in the middle of an answer, so its numbers no longer count
        self.typing = typing or {}  # which field takes text, as Computer Use sees it
        self.other_frames = set()
        self.ambiguous = ""  # why nothing in it can be told apart, so only what needs no control is safe
        self.trusted = None  # the last view that did tell this window from the others
        self.nodes = [n for n in nodes if "showing" in n.get("states", ["showing"])]

    def names(self):
        return [n["name"] for n in self.nodes if n.get("name") and self.clickable(n)]

    @staticmethod
    def clickable(n):
        return n.get("role") in CLICKABLE and "sensitive" in n.get("states", ["sensitive"])

    def readable(self):
        if self.ambiguous:
            raise Trouble(self.ambiguous)

    def find(self, name):
        self.readable()
        hits = [n for n in self.nodes if self.clickable(n) and norm(n.get("name") or "") == norm(name)]
        # GTK nests a toggle inside its menu button under one name. Either one is the control.
        if len(hits) > 1 and len({n.get("role") for n in hits}) == len(hits):
            hits = hits[:1]
        if len(hits) != 1:
            raise Trouble(f"I can’t see one “{name}” here.")
        return hits[0]

    def scope_browser(self, previous, tree=None):
        """AT-SPI can return every browser window when two frame titles tie."""
        if not self.win or not BROWSER.search(self.win.get("app") or ""):
            return
        frames = [n for n in self.nodes if n.get("role") == "frame" and n.get("name")]
        if len(frames) < 2 or len({n["name"] for n in frames}) == len(frames):
            return
        same_window = (previous and previous.win and self.win.get("id") is not None
                       and all(previous.win.get(k) == self.win.get(k) for k in ("id", "app")))
        if same_window:
            previous = previous.trusted or previous

        def hide():
            """Never show the controls of a window that may be the other one."""
            self.ambiguous = "I couldn’t distinguish the browser windows. I stopped there."
            self.nodes = []
            self.typing = {"secret": True} if self.typing.get("secret") else {}
            if same_window:
                self.trusted, self.other_frames = previous, previous.other_frames

        if not same_window or self.typing.get("secret"):
            return hide()
        old = [n for n in previous.nodes if n.get("role") == "frame" and n.get("name") and n.get("object_ref")]
        bar = next((n for n in previous.nodes if n.get("index") == previous.typing.get("address_bar")), None)
        if len(old) != 1 or not bar or not bar.get("object_ref"):
            return hide()
        matches = [n for n in frames if n.get("object_ref") == old[0]["object_ref"]]
        if len(matches) != 1:
            return hide()

        # Parents precede their children. Keep this snapshot's original numbers
        # so the helper can still validate each input against the same tree.
        keep = {matches[0]["index"]}
        for n in tree or self.nodes:
            if n.get("parent_index") in keep:
                keep.add(n["index"])
        nodes = [n for n in self.nodes if n.get("index") in keep]
        address = rematch(bar, self)
        fields = [i for i in self.typing.get("page_fields") or () if i in keep]
        focused = [n for n in nodes if n.get("index") in fields and "focused" in (n.get("states") or ())]
        if (not address or address["index"] not in keep or len(focused) != 1
                or not focused[0].get("object_ref") or not (original := rematch(focused[0], previous))
                or original["index"] not in (previous.typing.get("page_fields") or ())):
            return hide()
        self.nodes = nodes
        self.other_frames = {n["object_ref"] for n in frames if n.get("object_ref")
                             and n["index"] not in keep and n["name"] == matches[0]["name"]}
        self.typing = dict(address_bar=address["index"], page_fields=fields,
                           focused=focused[0]["index"], target=focused[0]["index"])

    def field(self, text=""):
        """Where typing goes when nobody said where. None leaves it to the caret."""
        self.readable()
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
        self.readable()
        for n in self.nodes:
            if n["index"] == i:
                return n
        raise Trouble("That control is gone.")


def web(address):
    return address if re.match(r"https?://", address) else "https://" + address


def should_paste(text, app="", node=None):
    """True when text should be inserted atomically via clipboard instead of keystrokes."""
    if not text:
        return False
    app_str = app or ""
    if TERMINAL.search(app_str):
        return False
    if node:
        role = (node.get("role") or "").lower()
        name = (node.get("name") or "").strip()
        if role == "terminal" or TERMINAL.search(name):
            return False
    elif _IDE_APP.search(app_str):
        # When node is unknown (e.g. look.stale) in an IDE, caret may be in an integrated terminal.
        return False
    return len(text) > PASTE_MIN or "\n" in text or not text.isascii()


def _box_from(node, look, place=None):
    box = None
    if callable(place):
        with contextlib.suppress(Exception):
            box = place(node, look)
    if not box:
        raw = node.get("bounds") or node.get("at")
        if isinstance(raw, dict):
            w, h = raw.get("width", raw.get("w")), raw.get("height", raw.get("h"))
            if raw.get("x") is not None and raw.get("y") is not None and w and h and w > 0 and h > 0:
                box = {"x": float(raw["x"]), "y": float(raw["y"]), "w": float(w), "h": float(h)}
    return box


def som_marks(look, place=None, max_marks=48):
    """Build compact (tag, x, y, w, h) Set-of-Marks boxes in image pixel coordinates."""
    pic = getattr(look, "picture", None)
    if not pic or not getattr(pic, "w", 0) or not getattr(pic, "h", 0):
        return []
    win_box = getattr(pic, "box", None) or {}
    bw, bh = float(win_box.get("w") or 0), float(win_box.get("h") or 0)
    if bw <= 0 or bh <= 0:
        return []
    bx, by = float(win_box.get("x") or 0), float(win_box.get("y") or 0)
    sx, sy = pic.w / bw, pic.h / bh
    marks = []
    for node in getattr(look, "nodes", None) or ():
        if len(marks) >= max_marks:
            break
        role = (node.get("role") or "").lower()
        states = node.get("states") or ()
        if not (Look.clickable(node) or role in EDITABLE or "editable" in states):
            continue
        box = _box_from(node, look, place)
        if not box:
            continue
        ix = (box["x"] - bx) * sx
        iy = (box["y"] - by) * sy
        iw = box["w"] * sx
        ih = box["h"] * sy
        if iw < 4 or ih < 4 or ix + iw <= 0 or iy + ih <= 0 or ix >= pic.w or iy >= pic.h:
            continue
        ix0, iy0 = max(0.0, ix), max(0.0, iy)
        ix1, iy1 = min(float(pic.w), ix + iw), min(float(pic.h), iy + ih)
        if ix1 - ix0 < 4 or iy1 - iy0 < 4:
            continue
        tag = str(node.get("index", len(marks)))
        marks.append((tag, ix0, iy0, ix1 - ix0, iy1 - iy0))
    # Sparse/canvas windows get lightweight 3x3 coordinate anchors so vision clicks have spatial landmarks.
    if len(marks) < 4:
        cols, rows = 3, 3
        for r in range(rows):
            for c in range(cols):
                gx = (c + 0.5) * pic.w / cols
                gy = (r + 0.5) * pic.h / rows
                marks.append((f"G{r * cols + c + 1}", gx, gy, 0.0, 0.0))
    return marks


def annotate_image(data, marks):
    """Draw compact numbered Set-of-Marks badges onto JPEG/PNG image data using Pillow if installed."""
    if not data or not marks:
        return None
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    is_str = isinstance(data, str)
    raw = base64.b64decode(data) if is_str else bytes(data)
    try:
        img = Image.open(io.BytesIO(raw)).convert("RGB")
    except Exception:
        return None
    draw = ImageDraw.Draw(img)
    placed = []
    for tag, x, y, w, h in marks:
        if w > 0 and h > 0:
            draw.rectangle([x, y, x + w, y + h], outline=(37, 99, 235), width=2)
        tw = max(14, len(tag) * 7 + 8)
        th = 16
        lx = max(0, min(img.width - tw - 1, int(x)))
        ly = max(0, min(img.height - th - 1, int(y)))
        for px, py, pw, ph in placed:
            if abs(lx - px) < max(tw, pw) and abs(ly - py) < max(th, ph):
                ly = min(img.height - th - 1, py + ph + 2)
        placed.append((lx, ly, tw, th))
        draw.rectangle([lx, ly, lx + tw, ly + th], fill=(17, 24, 39), outline=(255, 255, 255), width=1)
        draw.text((lx + 4, ly + 2), tag, fill=(255, 255, 255))
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=82)
    encoded = out.getvalue()
    return base64.b64encode(encoded).decode() if is_str else encoded


class Hands:
    """The part every desktop shares. A desktop adds installed, read, picture, place, press, focus, insert and url."""

    front = None  # the window that its words and keys are for: the one it looked at last, or one that a step of its own brought up since
    led = 0.0  # when its last step ended that can bring a window to the front
    lead = None, None  # the window that step was taken in, and which app it may bring up besides: one of them, "any", "below" for what a closed window uncovers, or "search" for any while a launcher is open
    into = None  # the window that a text belongs to, while it is typed
    bound_window = None  # a destination already verified for this request
    there = ""  # what of that text is typed already, as far as it is known
    begun = caret = False  # whether some of it may be there, and whether it goes where the caret is and not to a field that somebody named
    clipboard_enabled = None  # override for tests; subclasses auto-detect when None
    observing = None  # the action in progress, when its reply can include an updated window
    after = None
    pace = 1.0  # how long moves take

    def __init__(self, shell, alive):
        self.shell, self.alive = shell, alive  # alive() raises Stopped once the task is cancelled
        self.note = lambda text, short="": None  # shows a line beside the orb
        self.desk = {"focus": None, "windows": []}
        self.changed = threading.Condition()
        self.look_now = Look(None)
        self.apps = self.installed()
        self.tick = lambda: None  # called while it waits, so what comes next can be shown
        self.words = False  # read a web page's text as well, for a planner that gets no picture

    def send(self, kind, **args):
        """Keys, text, clicks, wheel and opening apps."""
        return self.shell.ask(t=kind, **args)

    def deliver(self, kind, **args):
        if self.send(kind, **args) is False:
            raise Trouble("The app didn’t accept that action.")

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
        previous = self.look_now.trusted or self.look_now
        if (win and look and previous.other_frames and previous.win and win.get("id") == previous.win.get("id")
                and any(n.get("role") == "frame" and n.get("object_ref") in previous.other_frames for n in look.nodes)):
            # The browser has renamed our frame, but the shell's old title
            # still selects its sibling. Never publish that tree, even if a
            # cancellation interrupts the wait for the shell event.
            problem = "I couldn’t verify the original browser window."
            original = [n["object_ref"] for n in previous.nodes if n.get("role") == "frame" and n.get("object_ref")]
            if len(original) != 1 or win != previous.win:
                raise Trouble(problem)
            focus = self.wait_for_focus(lambda w: w.get("id") != win["id"] or w.get("title") != win.get("title"))
            if not focus or focus.get("id") != win["id"] or focus.get("app") != win.get("app"):
                raise Trouble(problem)
            look = self.read(focus)
            if (not look or look.win != focus or not any(n.get("role") == "frame" and n.get("object_ref") == original[0]
                                                         and n.get("name") == focus.get("title") for n in look.nodes)):
                raise Trouble(problem)
        self.look_now = look or Look(win, win["id"])
        self.look_now.unavailable = look is None
        return self.look_now

    # ---- moving

    def check_target(self, look):
        """The target can change during the pointer animation."""
        now = self.desk["focus"] or {}
        if look.replaced or (look.win and any(look.win.get(k) != now.get(k) for k in ("id", "title", "x", "y", "w", "h"))):
            raise Trouble("The window changed while I was moving. I left it alone.")

    def glide(self, node, look, wait=0.13, tap=False):
        """The cursor leaves for the target. The action lands as it arrives, without waiting for the fade."""
        at = self.place(node, look)
        if at:
            self.shell.send(t="glide", ms=round(190 * self.pace), **at, **({"tap": True} if tap else {}))
            self.pause(wait * self.pace)
        self.check_target(look)
        return at

    def pause(self, seconds):
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            self.alive()
            self.tick()
            time.sleep(min(left, 0.03))
        self.alive()

    def _desk_sig(self):
        desk = getattr(self, "desk", None) or {}
        focus = desk.get("focus") or {}
        return (focus.get("id"), focus.get("title"), len(desk.get("windows") or ()))

    def settle_after(self, before, max_wait=0.15, min_wait=0.05):
        """Wait briefly for a click/focus change, cutting short once the desktop state already updated."""
        end = time.monotonic() + max_wait
        changed = getattr(self, "changed", None)
        tick = getattr(self, "tick", None)
        while (left := end - time.monotonic()) > 0:
            self.alive()
            if tick:
                tick()
            if self._desk_sig() != before:
                self.pause(min(min_wait, left))
                return
            step = min(left, 0.03)
            if changed is not None:
                with changed:
                    if self._desk_sig() != before:
                        continue
                    changed.wait(step)
            else:
                time.sleep(step)
        self.alive()

    def annotate(self, look):
        """Overlay lightweight Set-of-Marks numbered badges onto look.picture when Pillow is available."""
        pic = getattr(look, "picture", None)
        if not pic or not getattr(pic, "data", None):
            return None
        marks = som_marks(look, getattr(self, "place", None))
        if not marks:
            return None
        annotated = annotate_image(pic.data, marks)
        if not annotated:
            return None
        return View(annotated, pic.w, pic.h, dict(pic.box))

    # ---- doing

    def open(self, app):
        if not self.send("open", app=app):
            raise Trouble("I couldn’t open that.")
        if not self.wait_for_focus(lambda win: self.desk_app(win) == app, 8):
            raise Trouble("That app hasn’t opened a window yet.")

    def wait_for_focus(self, matches, timeout=None):
        """Wait for a foreground event without reading the previous application's tree."""
        end = time.monotonic() + (COMES if timeout is None else timeout)
        with self.changed:
            while time.monotonic() < end:
                self.alive()
                focus = self.desk["focus"]
                if focus and matches(focus):
                    return focus
                self.changed.wait(0.1)
        return None

    def desk_app(self, win):
        return self.apps.get(norm(win.get("app") or ""))

    def approach(self, node, look, button, times):
        return self.glide(node, look, tap=True)

    def click(self, node, look, button="left", times=1):
        at = self.approach(node, look, button, times)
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
        self.check_target(look)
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
        was = self._desk_sig()
        self.deliver("click", x=x, y=y, times=times, button=button)
        self.settle_after(was, max_wait=0.15, min_wait=0.05)

    def drag(self, look, start, end):
        """From one place to another. Each is a control, or a place in the picture."""
        spots = [self.on_screen(look, *p) if isinstance(p, tuple) else self.middle(p, self.place(p, look)) for p in (start, end)]
        (x, y), (x2, y2) = spots
        self.shell.send(t="glide", ms=round(190 * self.pace), x=x, y=y, w=0, h=0)
        self.pause(0.2 * self.pace)
        self.check_target(look)
        self.shell.send(t="glide", ms=450, x=x2, y=y2, w=0, h=0)
        self.check_target(look)
        self.deliver("drag", x=x, y=y, x2=x2, y2=y2)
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
        self.into = self.bound_window or (look.win if node else self.front or self.desk["focus"])
        self.there, self.begun = "", False
        try:
            if self.bound_window:
                self.stay()
            self.write(text, look, node, replace)
        finally:
            self.into = None

    def stay(self, *, after_error=False):
        """Before each piece of a text: it goes nowhere else than into its window, or on into one that the step before it opened late."""
        if self.bound_window:
            now = self.desk["focus"] or {}
            if any(self.bound_window.get(k) != now.get(k) for k in ("id", "title")):
                raise Trouble("The destination changed, so I stopped typing.")
            return
        if not another(self.into, self.desk):
            return
        now, own = self.desk["focus"], self.front and not another(self.front, self.desk)
        if own and self.caret and kin(now, self.into):
            self.into = now
        elif not self.begun and not self.there:
            stays(self.into, self.desk)
        elif own:
            error = Trouble if after_error else TypingInterrupted
            raise error(f"“{now.get('title') or now.get('app')}” came to the front, so I stopped typing into “{self.into.get('title') or self.into.get('app')}”.")
        else:
            raise Elsewhere

    def can_paste(self):
        return bool(self.clipboard_enabled)

    def paste_keys(self):
        return (CMD, "v")

    def clipboard_save(self):
        return None

    def clipboard_set(self, text):
        return False

    def clipboard_restore(self, saved):
        pass

    def paste(self, text):
        """Insert text via Cmd/Ctrl+V while saving and unconditionally restoring the original clipboard."""
        saved = self.clipboard_save()
        if saved is None:
            return False
        dirty = False
        try:
            dirty = True
            if not self.clipboard_set(text):
                dirty = False
                return False
            self.alive()
            self.stay()
            if self.send("secret"):
                raise Trouble("I don’t type passwords.")
            self.begun = True
            self.deliver("key", keys=list(self.paste_keys()))
            self.pause(PASTE_WAIT)
            return True
        finally:
            if dirty:
                with contextlib.suppress(Exception):
                    self.clipboard_restore(saved)

    def select_replacement(self, node, look):
        self.key((CMD, "a"))
        self.pause(0.05)

    def check_field(self, node, look):
        # The Mac password check may have just read the window again after
        # requesting focus. Never type when that read puts the caret elsewhere.
        current = getattr(self, "look_now", None)
        if node and current and current is not look and not current.stale:
            focused = current.typing.get("focused")
            fields = [n for n in current.nodes if n.get("index") == focused or "focused" in (n.get("states") or ())]
            if (focused is not None or fields) and rematch(node, current) not in fields:
                raise Trouble("The cursor is in a different field. I didn’t type anything.")

    def write(self, text, look, node, replace):
        at_caret = node is None
        node = node or look.field(text)
        self.caret = not node or at_caret and "focused" in node.get("states", [])
        if node and ("password" in (node.get("role") or "").lower() or SECRET.search(node.get("name") or "")):
            raise Trouble("I don’t type passwords.")
        if node:
            focused = "focused" in node.get("states", [])
            at = self.glide(node, look, wait=0 if focused and self.pace <= 1 else 0.05)
            if not focused:
                self.focus(node, look, at)
                if getattr(self, "look_now", None) is not None:
                    self.look_now.stale = True
                look.stale = True
        # GTK 4 calls a password field a plain text box, but it tells the input method what it is.
        if self.send("secret"):
            raise Trouble("I don’t type passwords.")
        self.check_field(node, look)
        self.alive()
        self.stay()
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        self.note(f"Typing {text}", short="Typing")
        if replace:
            self.select_replacement(node, look)
        elif node and self.insert(node, look, text):
            self.there = text
            return
        app = (self.desk["focus"] or {}).get("app") or (look.win or {}).get("app") or ""
        body = text.rstrip("\n")
        if replace and not body:
            self.stay()
            self.key(("BackSpace",))
            self.there = ""
            return
        if body and self.can_paste() and should_paste(body, app, node):
            if self.paste(body):
                self.there = body
                return
        keys = line_break(app)
        lines = body.split("\n")
        for i, line in enumerate(lines):
            if i:
                self.stay()
                self.key(keys)
                self.there += "\n"
            if line:
                self.stay()
                self.deliver("type", text=line)
            self.there = "\n".join(lines[: i + 1])

    def insert(self, node, look, text):
        """Put text at the caret in one go. False when it has to be typed."""
        return False

    def key(self, keys):
        was = self.desk["focus"] or {}
        opening = len(keys) == 2 and keys[0] == CMD and keys[1].lower() == "n" and not TERMINAL.search(was.get("app") or "")
        if opening:
            existing = {w.get("id") for w in self.desk.get("windows", ())}
        self.deliver("key", keys=list(keys))
        self.pause(0.04)  # the app sees the keys before the next step looks at it
        if opening:
            # The old editor may still accept every keystroke while the new
            # one opens. A timeout or an unrelated focus change is not success.
            self.after = None
            opened = self.wait_for_focus(lambda win: any(win.get(k) != was.get(k) for k in ("id", "title")))
            if (not opened or opened.get("id") is None or not kin(was, opened)
                    or (opened["id"] != was.get("id") and opened["id"] in existing)):
                raise Trouble("I couldn’t confirm a new window opened in that app.")
            self.pause(0.08)  # it takes keys a moment after it is drawn
            return opened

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
        self.check_target(look or self.look_now)
        self.deliver("scroll", x=x, y=y, dy=reach if way in ("down", "to bottom") else -reach)
