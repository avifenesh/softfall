"""Softfall's brain. The GNOME extension or the Mac app starts it when the orb opens and ends it when the orb closes.

One thread reads events, one does things. Speech that arrives while something is
being done steers it: a stop ends it, a new request follows it.
"""

import contextlib
import json
import math
import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
from collections import deque
from pathlib import Path

import decide
import gate
import intent
import models
import settings
import speech
from hands import CLICKABLE, Elsewhere, Stopped, Unsure, another, kin, label, stays
from intent import (
    HANGING,
    CLOSE,
    HEAD,
    MAC,
    NOW,
    STOP,
    WHERE_ONLY,
    WRITE,
    Intent,
    World,
    agrees,
    app_for,
    bare,
    closes,
    dangles,
    danger,
    norm,
    refuses,
    selects_nothing,
)
from models import Trouble
from planner import Planner, Talk, describe

if MAC:
    from mac import Hands
elif os.getenv("SOFTFALL_OVERLAY"):
    from linux import Hands
else:
    from gnome import Hands

here = Path(__file__).resolve().parent
VOICE = Path.home() / ".local/share/softfall/voice/bin/python"
HEARING = ("model", "microphone", "pause", "threads", "match")  # the voice settings that ears.py uses

# A sentence that begins like this goes on with the one before.
GOES_ON = re.compile(r"\W*(?:and|or|then|to|about|in|into|on|at|with|for|from|that|which|so|but|because|also)\b", re.IGNORECASE)
SOON = 8  # seconds in which the next words still belong to the sentence before
SEND = re.compile(r"\b(?:send|submit|post)(?: (?:it|that|this))?[.!\s]*$", re.IGNORECASE)

ESC = not os.getenv("SOFTFALL_OVERLAY") or os.getenv("XDG_SESSION_TYPE") == "x11"  # elsewhere on Wayland nobody but the focused window hears it

LOG = os.getenv("SOFTFALL_LOG")  # tests only: what happened and when


def log(kind, /, **more):
    if LOG:
        with open(LOG, "a") as f:
            f.write(json.dumps({"t": kind, "at": time.monotonic(), **more}) + "\n")


def caption(kind, what):
    if kind == "scroll":
        return f"Scrolling {what.replace('to ', 'to the ')}"
    if kind == "key":
        if closes(what.split("+")):
            return "Quitting" if what.endswith("+q") else "Closing the window" if what.endswith("F4") else "Closing it"
        names = {"Control_L": "Ctrl", "Shift_L": "Shift", "Alt_L": "Alt", "Super_L": "Super", "Return": "Enter", **({"Super_L": "Cmd", "Alt_L": "Option"} if MAC else {})}
        return "Pressing " + "+".join(names.get(k, k.replace("_", " ").capitalize()) for k in what.split("+"))
    verb = {"open": "Opening", "url": "Opening", "click": "Clicking", "point": "Here is", "menu": "Right-clicking", "drag": "Dragging", "window": "Switching to"}[kind]
    return f"{verb} {re.sub(r'^https?://(?:www[.])?|[/?#].*$', '', what) if kind == 'url' else what}"


WEB_APP = re.compile(r"(?:google-)?(?:chrome|chromium|msedge|brave|vivaldi)-.*(?:__|-default$|-profile)", re.I)  # what a browser calls the window of a page opened as an app


def question(kind, what, app):
    """What to ask, and the words that answer it. Two words are heard far more reliably than a yes."""
    app = "web app" if WEB_APP.match(app) else app
    if kind == "key" and closes(what.split("+")):
        return f"Quit {app}?" if what.endswith("+q") else f"Close this {app} window?" if what.endswith("F4") else f"Close this in {app}?", "close it"
    line = caption(kind, what).replace("Pressing", "Press").replace("Clicking", "Click")
    return f"{line} in {app}?", next((f"{w} it" for w in ("close", "delete") if w in norm(what).split()), "yes, do it")


class Shell:
    """The extension at the other end of stdin and stdout."""

    def __init__(self):
        self.lock, self.seq, self.waiting = threading.Lock(), 0, {}
        # A private way out. Programs started from here, such as a browser, print to stderr instead of into it.
        self.out = os.fdopen(os.dup(1), "w")
        os.dup2(2, 1)

    def send(self, **msg):
        with self.lock:
            print(json.dumps(msg), file=self.out, flush=True)

    def ask(self, **msg):
        with self.lock:
            self.seq += 1
            seq, slot = self.seq, queue.Queue()
            self.waiting[seq] = slot
        self.send(id=seq, **msg)
        try:
            return slot.get(timeout=2)
        except queue.Empty:
            raise Trouble("The desktop did not answer.") from None

    def answered(self, msg):
        slot = self.waiting.pop(msg["id"], None)
        if slot:
            slot.put(msg["ok"])


class Watch:
    """Something to wait for in one window, and what to do then."""

    def __init__(self, what, then, win, until):
        self.what, self.then, self.win, self.until = what, then, win, until
        self.at = self.asked = 0.0
        self.failed, self.later = 0, 0.0  # how often no model could be asked, and when to try again
        self.seen, self.since = "", 0.0  # the window's text, and since when it says that
        self.no = set()  # texts and pictures the model said no to. Kept in memory only
        self.gap = 5  # seconds between questions while the window keeps changing
        self.checked, self.calm = set(), 60  # texts the planner judged itself, and how long a window must be still for that

    def due(self):
        return time.monotonic() - self.at > 2 and time.monotonic() > self.later

    def ask(self, seen):
        """Whether to ask the model about this text now. It costs the user, so never twice about the same."""
        now = time.monotonic()
        if seen != self.seen:
            self.seen, self.since = seen, now
        quiet = now - self.asked
        return seen not in self.no and quiet > 5 and (quiet > self.gap or now - self.since > self.gap / 2)


class Brain:
    def __init__(self, shell):
        self.shell = shell
        self.jobs = queue.Queue()
        self.turn = 0  # raised by every stop, so work from an earlier turn ends
        self.mine = threading.local()
        self.typed = False  # whether the last step was typing
        self.board, self.late = threading.Lock(), ""  # who writes beside the orb, and what waits until a hold is over
        self.touched = 0.0
        self.last = None  # the window in front, or the one before while there is none
        self.came = None, 0.0  # the last window that came to the front without your hands, and when
        self.opened = time.monotonic()
        self.holding = False
        self.asked, self.answer, self.wanted, self.spoke = 0.0, None, "", 0.0  # a question on screen, what came back, the words it asked for, when speech last began
        self.busy, self.told = False, False  # doing something, and whether it said something in words meanwhile
        self.fresh = threading.Event()
        self.intent = Intent()
        self.carry = ""
        self.heard = ""
        self.talk = Talk()
        self.whose, self.keep = None, 0.0  # whose words are waiting in carry, and until when
        self.clear_now = False  # whether they are a request by themselves
        self.stray = self.awaits = False  # other talk, or a request that Esc can still end
        self.since = 0.0  # when that pause began
        self.short = False  # they wait only because more may follow, not because they sound unfinished
        self.rest = 0  # raised by new speech, so a long text that was only paused is not finished yet
        self.deaf = False  # after a stop, until you start a new sentence
        self.ear, self.who, self.acted = None, None, -math.inf  # acted: when it last did something this person asked for
        self.took, self.lost = -math.inf, ("", 0.0)  # when a request was last accepted, and the last words that were not, with their time
        self.hears = True  # False once the microphone or its model failed
        self.steps = deque(maxlen=20)  # what was done lately: (when, what, in which window). Kept in memory only
        self.report = None  # what was done, while another agent waits for it
        self.marks = []  # what it drew on the screen
        self.light, self.shown, self.showing, self.hush = None, "", False, 0.0  # the window with light around it, your words so far, whether they stand beside the orb now, and until when other lines go first
        self.watches = []  # what it waits for: Watch
        self.muted = False
        self.hinting = None
        self.tour, self.moved, self.greeted = 0, False, False  # the first minute: which hint is next, and whether they did something since the last one
        self.glancing = self.yielded = False  # checking on a watch, which gives way to anything you say
        self.hands = Hands(self.shell, self.alive)
        self.hands.note = self.note
        self.planner = Planner(self.hands, self)
        self.decider = decide.Decider(self)
        self.reader = None  # another speech model, which reads finished sentences again
        self.ago = 0.0  # seconds that a sentence was already waiting for it
        self.vouched = 0, False  # what the words heard here said about that sentence: how surely it is for Softfall, and whether it names it
        self.unread, self.later, self.misread = None, [], False  # the sentence it reads now, what was heard since, and whether its trouble was told

    # ---- settings

    def start(self):
        self.conf = None
        self.configure()
        if self.wrong:
            # Plain commands still work. Nothing goes to a planner the user may not have chosen.
            self.conf = {**settings.DEFAULTS, "planner": ""}
            self.planner.trouble = Trouble(self.wrong)
            threading.Thread(target=self.ears, args=(self.conf,), daemon=True).start()

    def configure(self):
        """Read the settings, now and whenever the file changes."""
        try:
            conf, self.wrong = settings.load(), ""
        except settings.Wrong as err:
            self.wrong = str(err)
            self.say(self.wrong)
            return
        old, self.conf = self.conf, conf
        old = old if old and old["planner"] else None
        intent.hold_words[:], intent.ask_words[:] = conf["behavior"]["hold_words"], conf["behavior"]["ask_words"]
        self.shell.send(t="orb", position=conf["orb"]["position"])
        self.hands.pace = settings.PACES[conf["behavior"]["pace"]]
        self.hands.words = not conf["behavior"]["see"]
        name = conf["planner"]
        if not old or (old["planner"], old.get(name)) != (name, conf.get(name)):
            self.do(self.planner.connect, always=True)
        self.do(self.decider.follow, always=True)
        if not old or old["speech"] != conf["speech"]:
            last, self.reader = self.reader, speech.Reader(conf) if conf["speech"]["use"] != "here" else None
            self.misread = False
            threading.Thread(target=self.reading, args=(last,), daemon=True).start()
        # The ears take seconds to start, so only for what they use themselves.
        keep = [c["speech"]["use"] != "here" for c in (old, conf) if c]
        if (not old or keep[0] != keep[1] or any(old["voice"][k] != conf["voice"][k] for k in HEARING)) and not self.muted:
            self.listen()

    def listen(self, on=True):
        """Start hearing again with the current settings, or let go of the microphone."""
        ear, self.ear = self.ear, None
        if ear:
            ear.terminate()
            self.drop()
        if on:
            threading.Thread(target=self.ears, args=(self.conf,), daemon=True).start()

    def mute(self, on):
        """The orb stays, the microphone closes. Typing still works."""
        if on == self.muted:
            return
        self.muted = on
        self.drop()
        self.listen(not self.muted)
        self.shell.send(t="level", v=0)
        self.shell.send(t="muted", on=self.muted)
        self.rested()
        self.say("The microphone is off. Click the orb to type, right-click it to unmute." if self.muted else "Listening again.")

    def drop(self):
        """Forget a sentence whose end will not be heard, and stop who waits for it."""
        self.hurry()
        if self.talk.planned:
            self.turn += 1
        self.unread, self.later = None, []
        self.intent, self.heard, self.carry, self.talk = Intent(), "", "", Talk()

    def hurry(self):
        """A finished sentence that another speech model still reads goes on now, with the words heard here."""
        if not self.unread:
            return
        self.later = [{k: v for k, v in e.items() if k != "sound"} for e in self.later]
        self.was_read({"mine": self.unread, "event": self.unread, "why": "", "since": time.monotonic()})
        if self.carry and not self.stray:
            self.hear("", True, self.whose, settled=True)

    def rested(self):
        """What the orb shows when nothing is going on."""
        if not self.busy:
            self.light = None
            self.shell.send(t="state", state="muted" if self.muted or not self.hears else "thinking" if self.carry and self.awaits else "watching" if self.watches else "listening")

    def watch(self):
        def stamp():
            return settings.path.stat().st_mtime_ns if settings.path.exists() else 0

        seen = stamp()
        while True:
            time.sleep(0.5)
            if stamp() != seen:
                seen = stamp()
                self.events.put({"t": "settings"})

    # ---- the first minute

    def greet(self):
        """Somebody new gets one thing to say, then a longer one. Whoever does not care is asked three times at most."""
        if self.greeted:
            return
        self.greeted = True
        times = settings.welcome.read_text().strip() if settings.welcome.exists() else "0"
        if times not in ("0", "1", "2"):
            return
        self.greeting(str(int(times) + 1))
        self.tour = 1
        self.hint(0)

    @staticmethod
    def greeting(text):
        with contextlib.suppress(OSError):
            settings.welcome.parent.mkdir(parents=True, exist_ok=True)
            settings.welcome.write_text(text)

    def hint(self, wait):
        if self.hinting:
            self.hinting.cancel()  # several steps in a row lead to one hint
        self.hinting = threading.Timer(wait, self.events.put, [{"t": "hint"}])
        self.hinting.start()

    def easy(self):
        """An app that is here and that nobody minds opening."""
        found = next((x for x in (app_for(name, self.hands.apps, True) for name in ("calculator", "files", "text editor", "notes")) if x), None)
        return found and self.hands.title(found)

    def show_hint(self):
        if self.tour > 1 and not self.moved:
            return  # it was for a step that the last hint answered already
        if self.busy or self.heard or self.carry or self.asked or not self.hands.apps:
            self.hint(1)
            return
        name = "Softfall, " if self.conf["voice"]["attention"] == "name" else ""
        app = self.easy()
        first = f"open {app}" if app else "scroll down"
        longer = "work out 15 times 4" if app and "calc" in app.lower() else "show me how to search in this window"
        text = {1: f"Hi. To try me, say “{name}{first}”.", 2: f"Good. Now something longer: “{name}{longer}”.", 3: f"That’s it. “Stop” or {'Esc' if ESC else 'a click on me'} ends anything. Ask “what can you do” for more."}[self.tour]
        log("hint", tour=self.tour)
        self.shell.send(t="say", text=text, ms=15000 if self.tour < 3 else 8000)
        self.tour, self.moved = (self.tour + 1) % 4, False
        if not self.tour:
            self.greeting("done")

    def help(self):
        app = self.easy() or "the browser"
        self.say(f"Say “open {app}”, “click save”, “write a mail that I’m late”, “show me how to print this” or “when the download is done, open it”. “Again” and “undo that” work too.")

    # ---- the doing thread

    def alive(self):
        if self.mine.turn != self.turn or self.glancing and self.yielded:
            raise Stopped

    def work(self):
        while True:
            try:
                turn, job, talk = self.jobs.get(timeout=0.5 if self.watches else None)
            except queue.Empty:
                turn, job, talk = self.turn, self.glance, Talk()
                if self.talk.text or not any(w.due() for w in self.watches):
                    continue
            turn = self.turn if turn is None else turn
            self.mine.turn, self.mine.talk = turn, talk
            if turn != self.turn:
                if self.jobs.empty():
                    self.rested()
                continue
            self.busy, self.told, before = True, False, self.steps and self.steps[-1]
            try:
                job()
                # An answer in words, or why it gave up, needs no tick.
                if self.steps and self.steps[-1] is not before and not self.told and self.jobs.empty() and turn == self.turn and not self.heard:
                    self.shell.send(t="tick")
            except Stopped:
                log("stopped")
            except Trouble as err:
                self.say(str(err))
            except Exception as err:
                log("crash", error=repr(err))
                print(f"Softfall: {err!r}", file=sys.stderr)
                self.say("The planner isn’t reachable." if isinstance(err, OSError) else "Something went wrong.")
            finally:
                self.busy = self.glancing = False
                if self.jobs.empty():
                    self.rested()
                    log("idle")
                    if self.tour and self.moved:
                        self.hint(1.2)  # after what the step itself said
                    # Words that arrived meanwhile may already hold the next step.
                    if turn == self.turn and self.heard:
                        with contextlib.suppress(Trouble, Stopped):
                            self.see(self.talk)
                        self.events.put({"t": "again"})

    def glance(self):
        """Look once at what it was asked to watch. Looking takes nothing from you: no focus, no pointer."""
        self.glancing, self.yielded = True, False
        for w in [w for w in self.watches if w.due()]:
            win = next((x for x in self.hands.desk["windows"] if x["id"] == w.win), None)
            if not win or time.monotonic() > w.until:
                self.watches.remove(w)
                self.say(f"I stopped watching for {w.what}. " + ("That took too long." if win else "The window is gone."))
                continue
            look = self.hands.read(win, words=True)
            if not look:
                continue
            w.at = time.monotonic()
            seen = describe(look, {"windows": []})
            second = False
            if not w.ask(seen):
                if seen not in w.no:
                    continue
                second = self.decider.model and seen not in w.checked and w.at - w.since > w.calm
                if second:
                    # A small model can be wrong, and a window that stays as it is gives it no other chance.
                    w.checked.add(seen)
                    w.calm *= 2
                elif w.at - w.asked < max(20, w.gap):
                    continue
                # The same words can come with another picture, as in a game or a drawing.
                elif (self.planner.snap(look) or None) in w.no | {None}:
                    w.asked = w.at
                    continue
            w.asked = w.at
            try:
                answer = self.planner.happened(w, look, second)
                w.failed = 0
            except Trouble as err:
                if not w.failed:
                    self.say(str(err))
                w.failed += 1
                w.later = time.monotonic() + min(600, 15 * 2**w.failed)
                continue
            if not answer:
                if answer is False:
                    w.no |= {seen, look.picture and look.picture.data}
                w.gap = min(60, 2 * w.gap)
                continue
            self.watches.remove(w)
            log("happened", what=w.what)
            if not w.then:
                self.say(f"Done waiting: {w.what}.")
                continue
            self.glancing = False
            if (self.hands.desk["focus"] or {}).get("id") != win["id"]:
                self.act("window", lambda win=win: self.hands.switch(win), win["title"])
            talk = self.mine.talk = Talk()
            talk.own = False
            talk.update(w.then, True)
            self.think(talk, str)

    def watch_for(self, what, then):
        focus = self.hands.desk["focus"]
        if not focus:
            raise Trouble("There is no window to watch.")
        if len(self.watches) >= 5:
            raise Trouble("I already watch for five things.")
        self.watches.append(Watch(what, then, focus["id"], time.monotonic() + 60 * self.conf["behavior"]["watch_for"]))
        self.say(f"Watching for {what}. Say “stop watching” to end it.")

    # ---- marks on the screen

    def mark(self, item, win):
        """Draw something. A mark with a place belongs to what the window shows now, so it goes when that changes."""
        self.marks = [m for m in self.marks if not item.get("id") or m[0].get("id") != item["id"]][-11:]
        self.marks.append((item, (win["id"], win["title"], *(win[k] for k in "xywh")) if win and "x" in item else None, time.monotonic()))
        self.draw()
        log("mark", item=item)

    def draw(self):
        self.shell.send(t="marks", items=[m[0] for m in self.marks])

    def clear(self, only_placed=False):
        if self.marks:
            self.marks = [m for m in self.marks if only_placed and not m[1]]
            self.draw()

    def do(self, job, talk=None, always=False):
        """always: a stop does not cancel it."""
        self.jobs.put((None if always else self.turn, job, talk or Talk()))

    def lit(self, win, read=False):
        """Light around the window it works in. read: it looks at it right now."""
        at = {k: win[k] for k in "xywh"} if win and win.get("w") and win.get("h") else None
        if at != self.light or at and read:
            self.light = at
            self.shell.send(t="window", **(at or {}), **({"read": True} if at and read else {}))

    def preview(self, items):
        """Where the next steps will land, faintly, before they happen."""
        self.shell.send(t="plan", items=items)

    def echo(self, text, final=False):
        """Your words beside the orb while you speak. Those that no longer change come out clear, the rest faint."""
        safe = norm(self.conf["behavior"]["safe_word"])
        with self.board:
            if not self.conf["orb"]["captions"] or self.holding or self.asked or time.monotonic() < self.hush or safe and safe in norm(text):
                return
            words, before = text.split(), self.shown.split()
            same = len(words) if final else next((i for i, w in enumerate(words) if i >= len(before) or w != before[i]), len(words))
            self.shown, self.showing = text, True
            start = next((i for i in range(len(words)) if len(" ".join(words[i:])) <= 52), 0)
            sure = " ".join(words[start:same])
            self.shell.send(t="heard", sure=("… " if start else "") + sure, maybe=" ".join(words[max(same, start):]))

    def unheard(self):
        """Take your words away. Any other line stays, above all one that waits for your yes."""
        with self.board:
            self.shown = ""
            if self.showing:
                self.showing = False
                self.shell.send(t="heard", sure="", maybe="")

    def act(self, kind, step, what="", unsure=False, at=lambda: None):
        """Every action passes here: your hands first, then a yes or a pause before anything risky. at tells where it lands."""
        hold = max(0.0, self.conf["behavior"]["hold"])
        while time.monotonic() - self.touched < self.conf["behavior"]["yield_for"]:
            self.shell.send(t="state", state="paused")
            self.alive()
            time.sleep(0.05)
        line = "" if kind == "type" else caption(kind, self.hands.title(what) if kind == "open" else what)
        focus, talk, look = self.hands.desk["focus"] or {}, self.mine.talk, self.hands.look_now
        if kind not in ("open", "url", "window") and look.win and self.touched > look.at and focus.get("id") != look.win["id"]:
            raise Trouble("You switched to another window.")
        if kind not in ("open", "url", "window"):
            stays(self.hands.front, self.hands.desk)
        app = focus.get("app") or "this app"
        if kind == "key" and selects_nothing(what.split("+"), app, talk.text):
            self.say(f"{line.removeprefix('Pressing ')} doesn’t select all in {app}.")
            raise Stopped("Failed: nothing was selected.")  # what else was asked for needs the selection
        need = danger(kind, what, app, talk.text) or ("wait" if unsure else "")
        # Enter on a button is a click on it, whatever the key is called.
        if kind == "key" and need != "ask" and what.split("+")[-1] in ("Return", "space") and (on := self.focused()):
            name = label(on)
            if press := danger("click", name, app, talk.text):
                need, kind, what, line, look = press, "click", name, caption("click", name), self.hands.look_now
                at = lambda: self.hands.place(on, look)
        if need and not focus:
            raise Trouble("No window is in front.")
        spot = need and at() or None
        if spot:
            self.shell.send(t="glide", ms=round(260 * self.hands.pace), **spot)  # the question is asked where it will happen
        # Spoken words may be misheard or meant for somebody else. A request typed into the orb is neither.
        if need == "ask" and self.conf["behavior"]["ask"] and not talk.typed:
            self.confirm(*question(kind, what, app), spot)
        elif need and hold:
            self.pause(hold, f"{line or 'Typing'} · Esc to cancel", spot=spot)
        if need and (self.hands.desk["focus"] or {}).get("id") != focus.get("id"):
            self.say("The window changed, so I left it.")
            raise Stopped
        if kind not in ("open", "url", "window"):
            stays(self.hands.front, self.hands.desk)  # a look at the keys or a question took time
        self.alive()
        self.shell.send(t="state", state="acting")
        # Typing says so itself, once it knows this is not a password.
        if line:
            self.note(line)
        log("start", kind=kind, what=what)
        where = (self.hands.desk["focus"] or {}).get("title", "")
        if kind not in ("type", "scroll", "point"):
            self.hands.leads(kind, what)
        try:
            step()
        except Elsewhere as err:
            # Whatever else was asked for was meant for the other window too.
            self.turn += 1
            self.events.put({"t": "left", "talk": talk})
            self.steps.append((time.monotonic(), f"Typing that stopped in the middle: {what}", where))
            self.say(str(err))
            raise Stopped(str(err)) from None
        if kind not in ("type", "scroll", "point"):
            self.hands.led = time.monotonic()
            self.hands.follow()
        self.engage()
        self.moved = self.moved or self.mine.talk.own
        self.steps.append((time.monotonic(), line or f"Typing {what}", where))
        self.hands.look_now.stale = True
        self.typed = kind == "type"
        if kind in ("scroll", "url", "open", "window"):
            self.clear(only_placed=True)
        log("done", kind=kind, what=what)
        if kind != "point":
            self.fresh.clear()

    def focused(self):
        """The button that the keys are on, if it is one."""
        if self.typed:
            return None  # they are in the field that was just typed in
        if self.hands.look_now.stale:
            self.hands.look_now.replaced = True
            self.hands.pause(0.06)
            self.hands.look()
        return next((n for n in self.hands.look_now.nodes if "focused" in n.get("states", []) and n.get("role") in CLICKABLE), None)

    def engage(self):
        """It just did or answered something, so the next words of this person are likely for it too."""
        if self.mine.talk.own:
            self.acted = time.monotonic()

    def accepted(self):
        """These words were a request, so what follows at once belongs to it, even before anything is done."""
        self.took, self.lost = time.monotonic(), ("", 0.0)

    def held(self, text):
        """The deciding model said no. If they sounded like a request the words are shown, so a wrong no can be seen and said again."""
        self.lost = (text, time.monotonic())
        log("held", text=text)
        if gate.for_me(text, self.conf["voice"]["attention"], False) == 2:
            self.note(f"Not for me: “{text if len(text) < 60 else text[:58] + '…'}”")

    def pause(self, seconds, line, over=lambda: False, spot=None):
        """Show a line while time runs out around the control, or on the orb. Esc, "no" and your own hands end the whole request."""
        with self.board:
            self.holding, self.showing, self.late = True, False, ""  # from here on no other line takes its place
        self.shell.send(t="hold", ms=int(seconds * 1000), **(spot or {}))
        self.shell.send(t="say", text=line, ms=int(seconds * 1000))
        log("hold", what=line)
        began = time.monotonic()
        try:
            # Somebody who is in the middle of answering may finish.
            while not over() and (time.monotonic() - began < seconds or self.asked and self.heard and time.monotonic() - began < seconds + 3):
                self.hands.pause(0.05)
                if self.touched > began:
                    self.late = "Cancelled."
                    raise Stopped
            self.shell.send(t="say", text="")
        finally:
            self.holding = False
            if self.late:
                self.say(self.late)

    def confirm(self, line, answer, spot=None):
        """Go on only after a yes. Silence means no."""
        self.answer, self.wanted, self.asked = None, answer, time.monotonic()
        try:
            self.pause(max(2.0, self.conf["behavior"]["ask_for"]), f"{line} Say {'your safe word' if self.conf['behavior']['safe_word'].strip() else f'“{answer}”'}", lambda: self.answer is not None, spot)
        finally:
            self.asked = 0.0
        if self.answer:
            return
        self.acted = self.took = -math.inf
        if self.answer is None:
            self.say("No answer, so I left it.")
        raise Stopped

    def perform(self, act, look=None):
        h = self.hands
        if act.kind in ("click", "point"):
            look = look or h.look_now
            node = look.find(act.arg)
            self.act(act.kind, lambda: (h.click if act.kind == "click" else h.point)(node, look), act.arg, at=lambda: h.place(node, look))
        elif act.kind == "type":
            look = self.see(self.mine.talk)
            stays(h.front, h.desk)
            try:
                look.field(act.arg)
            except Unsure:
                # Several fields on the page: the planner sees them and picks.
                talk = Talk()
                talk.update(f"Type {json.dumps(act.arg, ensure_ascii=False)}", True)
                self.think(talk, str)
                return
            self.act("type", lambda: h.type(act.arg, look), act.arg)
        elif act.kind == "open":
            self.act("open", lambda: h.open(act.arg), act.arg)
        elif act.kind == "scroll":
            self.act("scroll", lambda: h.scroll(act.arg, act.amount), act.arg)
        elif act.kind == "key":
            self.act("key", lambda: h.key(act.keys), "+".join(act.keys))
        elif act.kind == "url":
            self.act("url", lambda: h.url(act.arg), act.arg)

    def see(self, talk=None):
        """Look at the window in front. talk: words that wait for a window. One that came by itself since they began is not theirs."""
        if not self.fresh.is_set() or not self.hands.look_now.win:
            self.hands.pause(0.06)
            self.fresh.set()
            self.hands.look()
            was, win, (new, at) = self.hands.front, self.hands.look_now.win, self.came
            # What a click or Return of its own opened a moment ago may belong to any app.
            strange = talk and talk.first and win and win["id"] == new and max(talk.first, self.touched) < at and not -1 < at - self.hands.led < 1
            if not (strange and another(was, self.hands.desk) and not kin(was, win)):
                self.hands.front = win
        return self.hands.look_now

    def world(self):
        return World(self.hands.apps, self.hands.look_now.names())

    def think(self, talk, left):
        self.shell.send(t="state", state="thinking")
        self.lit(self.hands.desk["focus"])
        log("plan", text=left(talk.text), final=talk.final)
        self.planner.run(talk, left, self.see(talk))

    def begin(self, talk, left):
        """Think while the sentence is still going. When that fails, its end must not get lost."""
        turn = self.turn
        try:
            self.think(talk, left)
        except Trouble:
            self.events.put({"t": "broke", "talk": talk, "turn": turn})
            raise

    def finish(self, talk, intent):
        """The utterance is over: do what is left of it, then give the planner the rest."""
        text = talk.text
        for _ in range(20):
            acts, rest = intent.feed(text, True, World(self.hands.apps, self.see(talk).names()))
            for a in acts:
                if a.kind in ("stop", "close"):
                    return
                if a.kind == "mute":
                    self.events.put({"t": "mute", "on": a.arg == "on"})
                    return
                if a.kind == "help":
                    self.help()
                    self.engage()
                    return
                if a.kind == "clear":
                    # Without a mark of its own, the person means something in the window.
                    self.clear() if self.marks else self.think(talk, str)
                    return
                self.perform(a)
            if rest:
                head = HEAD.match(rest)
                if head and not head[2].strip(" .,") or norm(rest) in ("open the", "click the", "go to the", "click on the"):
                    self.carry, self.whose, self.keep, self.short = rest.rstrip(" .,"), talk.who, time.monotonic() + 12, False
                    return
                if WHERE_ONLY.fullmatch(norm(rest)):
                    self.carry, self.whose, self.keep, self.short = rest.rstrip(" .,") + ":", talk.who, time.monotonic() + 12, False
                    self.say("What should I type?")
                    return
                self.think(talk, lambda _, rest=rest: rest)
                return
            if not acts:
                return

    def request(self, to, text):
        """Another agent asks, through mcp.py. It gets back what was done."""
        if not self.conf["behavior"]["accept_requests"]:
            self.shell.send(t="answer", to=to, text="Requests from other agents are off. The user can allow them in Softfall's settings.")
            return
        if self.busy and not self.glancing or not self.jobs.empty() or self.talk.text:
            self.shell.send(t="answer", to=to, text="Softfall is busy with the user. Try again later.")
            return

        self.yielded = True
        self.fresh.clear()
        turn = self.turn

        def job():
            self.report = []
            talk = self.mine.talk = Talk()
            talk.own = False
            talk.update(text, True)
            end = "Stopped by the user."
            try:
                if turn == self.turn:  # a stop may have come while it waited
                    self.finish(talk, Intent())
                    end = "Finished."
            except Stopped as err:
                end = str(err) or end
                raise
            except Trouble as err:
                end = f"Failed: {err}"
                raise
            except Exception:
                end = "Failed: something went wrong."
                raise
            finally:
                self.shell.send(t="answer", to=to, text="\n".join([*self.report, end]))
                self.report = None

        self.do(job, always=True)  # also after a stop, because the other agent waits for an answer

    # ---- the listening thread

    log = staticmethod(log)

    def note(self, text, ms=2200, short=""):
        """What is happening right now, beside the orb. short is all that is shown when the rest is on screen anyway."""
        if self.report is not None and text:
            self.report.append(text)
        if self.conf["orb"]["captions"] and not self.holding:
            self.hush, self.showing = time.monotonic() + 1, False
            log("note", text=text)
            self.shell.send(t="say", text=short or (text if len(text) < 90 else text[:88] + "…"), ms=ms)

    def say(self, text):
        if self.holding:
            self.late = text
            return
        if self.report is not None:
            self.report.append(f"Told the user: {text}")
        log("say", text=text)
        self.hush, self.showing, self.told = time.monotonic() + 1, False, True
        self.shell.send(t="say", text=text, ms=max(2200, 60 * len(text)))

    def stop(self):
        if (not self.busy or self.glancing) and self.jobs.empty():
            # Nothing is under way, so it is about what stays: the waiting and the drawings.
            self.watches.clear()
            self.clear()
        self.turn += 1
        self.acted = self.took = -math.inf
        self.lost = ("", 0.0)
        self.unread, self.later = None, []
        self.intent, self.heard, self.carry, self.talk, self.deaf = Intent(), "", "", Talk(), True
        log("stop")
        self.light, self.shown, self.showing = None, "", False
        self.shell.send(t="state", state="muted" if self.muted or not self.hears else "watching" if self.watches else "listening")
        self.shell.send(t="say", text="")

    def ears(self, conf):
        try:
            proc = self.ear = subprocess.Popen(
                [VOICE, here / "ears.py", json.dumps(settings.listener(conf))], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
            )
        except OSError:
            self.events.put({"t": "error", "text": "The voice part is not installed, so I can’t hear you. Run softfall setup, or click the orb to type."})
            return
        told = False
        for line in proc.stdout:
            if proc is not self.ear:
                return
            self.events.put(json.loads(line))
            told = '"t": "error"' in line
        if not told and proc is self.ear:
            self.events.put({"t": "error", "text": "I can’t hear you. Click the orb to type."})

    # ---- another speech model

    def reading(self, last=None):
        """Have it ready before the first sentence. It takes seconds to start."""
        if last:
            last.close()
        if reader := self.reader:
            with contextlib.suppress(Trouble), reader.lock:
                reader.ready()

    def matters(self, text, who):
        """Is it worth reading again? Plain orders, answers and stops are clear already, and talk that is not for Softfall stays here."""
        raw = gate.named(text)
        whole = f"{self.carry} {raw}".strip()
        if not raw or who == "" or self.deaf or self.asked or self.holding or self.talk.planned or any(a.kind == "type" for a in self.intent.done):
            return False
        if bare(raw) in NOW or bare(raw) in STOP or norm(raw) in CLOSE or self.whole(raw) or self.whole(whole):
            return False
        return bool(self.sure_of(whole)[0])

    def sure_of(self, whole):
        """How surely these words are for Softfall, as heard here, and whether they name it. A pause in other talk does not make what follows a request."""
        engaged = self.engaged()
        level = max(int(engaged), gate.for_me(whole, self.conf["voice"]["attention"], engaged), 1 if self.carry and not self.stray or gate.NAME.match(whole.removeprefix(self.carry).strip()) else 0)
        return level, engaged or bool(gate.NAME.search(whole))

    def reread(self, e, sound):
        # What was decided here stands, however the other model spells the name.
        self.unread = mine = {**e, "vouched": self.sure_of(f"{self.carry} {gate.named(e['text'])}".strip())}
        reader, end = self.reader, time.monotonic() + self.conf["speech"]["wait"]
        self.shell.send(t="state", state="thinking") if not self.busy else None

        def alive():
            if self.unread is not mine:
                raise Trouble("Nobody waits for it any more.")
            if time.monotonic() > end:
                raise Trouble("The speech model took too long, so I went by what this computer heard.")

        def job():
            began, text, why = time.monotonic(), "", ""
            try:
                text = speech.sane(reader.read(sound, alive), e["text"])
            except Trouble as err:
                why = str(err)
            except Exception:
                why = "The speech model answered in a way I don’t know."
                log("crash", error=traceback.format_exc())
            log("reread", heard=e["text"], text=text, why=why, ms=round(1000 * (time.monotonic() - began)))
            self.events.put({"t": "read", "mine": mine, "event": {**e, "text": text or e["text"]}, "why": why, "since": began})
            with contextlib.suppress(Trouble), reader.lock:
                if reader is self.reader:
                    reader.ready()

        threading.Thread(target=job, daemon=True).start()

    def was_read(self, e):
        if e["mine"] is not self.unread:
            return  # stopped meanwhile
        later, self.unread, self.later = self.later, None, []
        if e["why"] and not self.misread:
            self.say(e["why"])
        self.misread = bool(e["why"])
        if not self.intent.begins(f"{self.carry} {gate.named(e['event']['text'])}"):
            e["event"]["text"] = e["mine"]["text"]  # its beginning is done already, and this one reads another beginning
        self.ago, self.vouched = time.monotonic() - e["since"], e["mine"]["vouched"]  # the pause after the sentence is partly over
        try:
            self.take({k: v for k, v in e["event"].items() if k != "vouched"})
        finally:
            self.ago, self.vouched = 0.0, (0, False)
        for one in later:
            self.take(one)

    def meanwhile(self, e, sound):
        """While another model reads a sentence, what follows waits its turn. Only an answer to what is on screen cannot wait."""
        kind, text, who = e["t"], gate.named(e.get("text", "")), e.get("who")
        if kind == "speech":
            self.spoke = e.get("at", time.monotonic())
        working = kind == "final" or self.holding or self.busy and not self.glancing or not self.jobs.empty()  # else it may become "stop the timer"
        if kind in ("partial", "final") and who != "" and (working and bare(text) in NOW or self.holding and refuses(text, kind == "final")):
            self.stop()
            return
        if self.asked and self.spoke > self.asked and who != "":
            if kind == "partial":
                self.heard = text  # the question stays while somebody answers it
            elif kind == "final" and self.agreed(text):
                began = max((i for i, x in enumerate(self.later) if x["t"] == "speech"), default=len(self.later))
                self.later = self.later[:began] + [x for x in self.later[began:] if x["t"] not in ("speech", "partial")]
                self.hear(e["text"], True, who)
                return
        self.later.append(e | ({"sound": sound} if sound else {}))

    def agreed(self, raw):
        """Is this the yes that the question on screen asks for?"""
        safe = norm(self.conf["behavior"]["safe_word"])
        return bool(re.fullmatch(rf"(?:(?:yes|yeah) )?{re.escape(safe)}(?: please)?", norm(raw)) if safe else agrees(raw, self.wanted))

    def stdin(self):
        for line in sys.stdin:
            self.events.put(json.loads(line))
        self.events.put({"t": "bye"})

    def whole(self, text):
        """Is this all there is to a plain order, with nothing left for the planner?"""
        intent = Intent()
        acts, rest = intent.feed(text, True, self.world() if self.fresh.is_set() else World(self.hands.apps))
        return bool(acts) and not rest and not intent.left(text)

    def settle(self, wait, rest=None):
        """Come back to the waiting words after that time, unless there is new speech."""
        threading.Timer(max(0.0, wait), self.events.put, [{"t": "settle", "rest": self.rest if rest is None else rest}]).start()

    def enough(self, talk):
        """The pause sounded or read unfinished, but the planner can act on the words as they are, so it need not be twice as long."""
        rest = self.rest  # read first: speech that begins meanwhile makes it an old one
        if talk is self.talk and self.carry and talk.paused:
            log("enough", text=self.carry)
            self.settle(self.since + self.conf["voice"]["write_pause"] - time.monotonic(), rest)

    def engaged(self):
        """After a request the next words are likely for Softfall too, so for a while the planner itself hears them.

        Not while a question is on screen: other talk must not take its place.
        """
        follow = self.conf["voice"]["follow"]
        return not self.asked and (time.monotonic() - self.acted < follow or follow > 0 and self.spoke - self.took < SOON)

    def unfinished(self, text, settled, over, who):
        """Was that only a pause? The voice says so when it stays up, and so does a sentence that hangs.

        Dictation gets a moment in any case: what is clear may be typed meanwhile, but nothing is sent.
        So does any other request, for a shorter time, except a plain order that is whole. Many people pause
        after words that sound finished: "find the message from Dana ... about the meeting".
        """
        if settled or not text or who == "":
            return False
        hangs = bool(HANGING.search(text)) or dangles(text) or over is not None and over < 0.5
        writes = len(text.split()) >= 5 and WRITE.search(text) and not SEND.search(text)
        short, mine = not hangs and not writes, max(self.talk.sure, gate.for_me(text, self.conf["voice"]["attention"], self.engaged()))
        if short and (self.conf["voice"]["write_pause"] <= 0 or not mine or self.whole(text)):
            return False
        self.clear_now = gate.clear(text)
        self.short, self.stray, self.awaits = short, not mine, mine == 2
        if mine == 2 and not self.busy:
            self.shell.send(t="state", state="thinking")  # Esc ends it from here on
        wait = max(0.0, self.conf["voice"]["write_pause"] * (2 if hangs else 1 if writes else 0.5) - self.ago)
        self.carry, self.rest, self.whose, self.keep = text, self.rest + 1, who, time.monotonic() + 60
        self.since = time.monotonic()
        self.talk.update(text, False)  # the planner must not take the words before these for all of it
        self.talk.paused = True
        log("pause", text=text, over=over, wait=wait)
        self.settle(wait)
        return True

    def hear(self, text, final, who=None, typed=False, settled=False, over=None):
        """who is None when anybody may speak, "" for a stranger, or the name of a person it knows."""
        (sure, direct), self.vouched = self.vouched, (0, False)
        if self.deaf:
            return
        if self.carry and time.monotonic() > self.keep and not self.heard:
            self.carry = ""
        if self.carry and who == "":
            # A stranger or a noise in the pause adds nothing and ends nothing.
            if not final:
                return
            text, who, over = "", self.whose, None
        text = raw = gate.named(text)
        if self.carry and text and not typed and not self.asked and (
            self.whose is not None and who != self.whose or final and not self.talk.planned and not self.intent.done and ((self.stray or not WRITE.search(self.carry)) and gate.NAME.match(text) or self.short and self.whole(text))
        ):
            # Somebody else speaks, or a new order follows: the words before were all of it.
            self.hear("", True, self.whose, settled=True)
        self.talk.sure, self.talk.direct = max(self.talk.sure, sure), self.talk.direct or direct
        if final and (bare(raw) in NOW or self.carry and not self.asked and bare(raw) in STOP and not WRITE.search(self.carry)):
            if bare(raw) == "stop watching":
                self.watches.clear()
            self.stop()
            return
        text = f"{self.carry} {text}".strip() if self.carry else text
        # The end of a sentence whose beginning was not taken for a request. Together they may be one.
        if self.lost[0] and not self.carry and not typed and self.spoke - self.lost[1] < SOON and GOES_ON.match(text) and who != "" and not text.startswith(self.lost[0]):
            both = f"{self.lost[0]} {text}"
            if not gate.clear(text) and gate.for_me(both, self.conf["voice"]["attention"], False) and not self.whole(text):
                text = both
        ended = final  # what was said has an end, even when more of the request may follow
        if final and not typed and not self.asked and self.unfinished(text, settled, over, who):
            final = False
        self.heard = "" if final else text
        working = self.busy and not self.glancing or not self.jobs.empty()
        # Before the sentence is over, "stop" may still become "stop the timer". While something runs it cannot wait for that.
        if (working or self.holding) and bare(raw) in NOW or (self.holding and (refuses(raw, ended) or refuses(text))) or (
            working and re.search(r"[.,;!?]\s+(?:no,?\s+)?(?:stop|cancel|never ?mind)[.!]?$", text, re.IGNORECASE)
        ):
            self.stop()
            return
        # A yes counts only as the whole sentence, begun after the question, from somebody it may listen to.
        # Any other single word, such as "yeah", settles nothing: the question stays.
        safe = norm(self.conf["behavior"]["safe_word"])
        yes = self.agreed(raw) and who != "" and (typed or self.spoke > self.asked)
        if self.asked and final and (yes or len(norm(raw).split()) < 2 or safe and agrees(raw)):
            self.heard = ""
            if self.carry:
                self.talk.update(self.carry, False)  # a request that waits for its end is no part of the answer
                self.settle(0.5)
            else:
                self.intent, self.talk = Intent(), Talk()
            log("yes" if yes else "unclear", text=raw)
            if yes:
                self.answer = True
            return
        talk, engaged = self.talk, self.engaged()
        talk.typed, talk.who = typed, who
        talk.direct = talk.direct or typed or engaged or bool(gate.NAME.search(text))
        talk.update(text, final)
        # Who is it, and is it for me? Both are settled here, before any planner hears about it.
        sure = 2 if typed or self.intent.done or talk.planned else 0 if who == "" else max(talk.sure, int(engaged), gate.for_me(talk.text, self.conf["voice"]["attention"], engaged))
        if sure:
            self.yielded = True
        if final:
            if who != "" and norm(raw) in CLOSE and (sure or "that" not in norm(raw)):
                if working and "that" in norm(raw):
                    self.intent, self.carry, self.talk = Intent(), "", Talk()
                    return  # it ends the request, which still has to be done
                self.shell.send(t="say", text="")
                sys.exit(0)
            intent, self.intent, self.carry, self.talk, self.awaits = self.intent, Intent(), "", Talk(), False
            if sure and talk.text and not typed:
                self.echo(talk.text, True)
                self.shown = ""
            else:
                self.unheard()
            if not sure and talk.text:
                log("ignored", text=talk.text, who=who)
                self.rested()
                self.lost = (talk.text, time.monotonic()) if who != "" else ("", 0.0)
                if who == "" and gate.for_me(talk.text, self.conf["voice"]["attention"], engaged) == 2:
                    self.note("I don’t know this voice")
            # When the planner started on the first half, it gets the rest through talk.
            elif talk.text and not talk.planned:
                talk.doubt = not talk.direct and not gate.certain(talk.text, self.conf["voice"]["attention"])
                # Only words that are a request by themselves count. Else talk soon after one would keep this open forever.
                if typed or gate.clear(raw) or settled and self.clear_now:
                    self.accepted()
                if self.asked:
                    self.answer = False  # a new request instead of an answer
                self.do(lambda: self.finish(talk, intent), talk)
            return
        if not sure:
            self.unheard()
            return
        self.echo(text)
        # While something is under way, the words wait. They are read again when it ends.
        # New words after a pause may be an order of their own, which shows at their end.
        if working or talk.planned or self.carry and self.short and text != self.carry:
            return
        rests = ended and over is not None and over >= 0.5
        acts, _ = self.intent.feed(text, False, self.world() if self.fresh.is_set() else World(self.hands.apps), rests)
        for a in acts:
            self.do(lambda a=a: self.perform(a), talk)
        now = self.intent
        if now.held:
            talk.sure = max(talk.sure, sure)  # it was for me when the dictation began, whatever its words sound like by the end
        # With another speech model the planner waits for its words.
        if not acts and sure == 2 and not talk.broke and not self.reader and self.conf["behavior"]["start_early"] and self.fresh.is_set() and now.beyond(text, self.world()):
            talk.planned = True
            talk.doubt = not talk.direct and not gate.certain(text, self.conf["voice"]["attention"])
            talk.intent = now
            self.do(lambda: self.begin(talk, now.left), talk)

    def run(self):
        self.events = queue.Queue()
        self.conf = settings.DEFAULTS
        self.start()
        for target in (self.work, self.stdin, self.watch):
            threading.Thread(target=target, daemon=True).start()
        self.hands.watch(self.events.put)
        while (e := self.events.get())["t"] != "bye":
            try:
                self.take(e)
            except Exception:
                log("crash", error=traceback.format_exc())
                traceback.print_exc()
                self.stop()
        self.stop()
        if self.ear:
            self.ear.terminate()

    def keep_marks(self, desk):
        """A mark on a window that moved, changed its page or went behind another would point at nothing."""
        focus = desk["focus"]
        now = (focus["id"], focus["title"], *(focus[k] for k in "xywh")) if focus else None
        kept = [m for m in self.marks if not m[1] or m[1] == now]
        if len(kept) != len(self.marks):
            self.marks = kept
            self.draw()

    def take(self, e):
        kind, sound = e["t"], e.pop("sound", None)
        if kind not in ("level", "desk", "broke", "read"):
            log("event", event=e)
        if self.unread and kind in ("speech", "partial", "final", "again", "settle"):
            self.meanwhile(e, sound)
        elif kind == "read":
            self.was_read(e)
        elif kind == "final" and sound and self.reader and self.matters(e["text"], e.get("who")):
            self.reread(e, sound)
        elif kind == "level":
            self.shell.send(t="level", v=e["v"])
        elif kind == "desk":
            was, now = self.hands.desk["focus"], time.monotonic()
            if e["focus"] and self.last != e["focus"]["id"]:
                self.last = e["focus"]["id"]
                own = self.hands.awaited(e["focus"])
                self.came = (None, 0.0) if own or now - self.touched < 1.5 else (e["focus"]["id"], now)
                if own:
                    self.hands.front = e["focus"]
            self.hands.set_desk(e)
            self.keep_marks(e)
            if self.busy and self.light:
                self.lit(e["focus"])
            # A new title in the same window is a new page or tab.
            if e["focus"] and (not was or (was["id"], was["title"]) != (e["focus"]["id"], e["focus"]["title"])) and not self.busy:
                self.fresh.clear()
                self.do(lambda talk=self.talk: self.see(talk))  # these words, also when the sentence is over by then
        elif kind == "settings":
            self.configure()
        elif kind == "mute":
            self.mute(e.get("on", not self.muted))
        elif kind == "clear":
            self.clear()
        elif kind == "left":
            if e["talk"] is self.talk:  # they are still speaking, and would see their words appear as if it went on
                self.drop()
                self.deaf = True
                self.rested()
        elif kind == "broke":
            talk = e["talk"]
            if e["turn"] != self.turn:
                return  # stopped meanwhile
            talk.broke, talk.planned = True, talk.final
            if talk.final and not talk.whole:
                self.do(lambda: self.finish(talk, talk.intent), talk)
        elif kind == "ready":
            if self.conf["voice"]["attention"] != "name" and (not self.hears or self.acted == -math.inf):
                # Who opens it is about to ask something. With "name" only the name counts.
                self.acted = time.monotonic() - self.conf["voice"]["follow"] + min(15, self.conf["voice"]["follow"])
            self.hears = True
            self.rested()
            self.greet()
        elif kind == "hint":
            self.show_hint() if self.tour else None
        elif kind == "speech":
            self.talk.paused = False
            self.deaf, self.spoke, self.rest = False, e.get("at", time.monotonic()), self.rest + 1  # when it was said, which may be a while ago
            self.talk.first = self.talk.first if self.talk.text else self.spoke
            self.shell.send(t="state", state="hearing") if not self.busy else None
            if not self.busy and (not self.fresh.is_set() or time.monotonic() - self.hands.look_now.at > 1 or another(self.hands.front, self.hands.desk)):
                self.fresh.clear()
                self.do(lambda talk=self.talk: self.see(talk))
        elif kind == "partial":
            self.who = e.get("who", self.who)
            self.hear(e["text"], False, self.who)
        elif kind == "again":
            self.hear(self.heard.removeprefix(self.carry).strip(), False, self.who)
        elif kind == "settle":
            if e["rest"] == self.rest and self.carry and self.asked:
                self.settle(0.5)  # first the question on screen
            elif e["rest"] == self.rest and self.carry:
                self.hear("", True, self.whose, settled=True)
        elif kind == "final":
            if e["text"] and e.get("who") != "":
                self.who = e.get("who")
            self.hear(e["text"], True, e.get("who"), over=e.get("over"))
        elif kind == "text":
            self.yielded = True
            # Typing the request is not a takeover either.
            self.opened, self.touched, self.deaf = time.monotonic() - 1.0, 0.0, False
            if self.talk.text or self.unread:
                self.drop()  # half a sentence they said before
            self.talk.first = time.monotonic()
            self.fresh.clear()
            self.hear(e["text"], True, typed=True)
        elif kind == "request":
            self.request(e["id"], e["text"])
        elif kind == "user":
            # The click or shortcut that opened the orb is not a takeover.
            if time.monotonic() - self.opened > 1.5:
                self.touched = time.monotonic()
        elif kind == "stop" or kind == "escape" and (self.busy or self.holding or self.carry or self.talk.text or self.unread):
            self.stop()
        elif kind == "error":
            self.hears = False
            self.drop()
            self.rested()
            self.say(e["text"])


if __name__ == "__main__":
    shell = Shell()
    models.meter = lambda name, usage: log("used", name=name, **{k: v for k, v in usage.items() if isinstance(v, int)})
    try:
        brain = Brain(shell)
    except Trouble as err:
        shell.send(t="say", text=str(err), ms=8000)
        time.sleep(8)
        os._exit(1)
    # Answers from the extension go straight to whoever asked, not through the event queue.
    lines = sys.stdin

    class Inbox:
        def __iter__(self):
            for line in lines:
                if line.startswith('{"t":"done"'):
                    brain.shell.answered(json.loads(line))
                else:
                    yield line

    sys.stdin = Inbox()
    try:
        brain.run()
    except SystemExit:
        pass
    except BaseException:
        traceback.print_exc()
    finally:
        sys.stderr.flush()
        os._exit(0)
