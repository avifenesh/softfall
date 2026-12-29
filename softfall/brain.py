"""Softfall's brain. The GNOME extension or the Mac app starts it when the orb opens and ends it when the orb closes.

One thread reads events, one does things. Speech that arrives while something is
being done steers it: a stop ends it, a new request follows it.
"""

import contextlib
import inspect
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
from dataclasses import dataclass
from pathlib import Path

import decide
import gate
import intent
import models
import settings
import speech
import undo
from hands import CLICKABLE, EDITABLE, SECRET, Elsewhere, Stopped, TypingInterrupted, Unsure, another, kin, label, rematch, stays, vertical_bar
from intent import (
    BROWSER,
    CHAT,
    CLOSE,
    FORM,
    HANGING,
    HEAD,
    MAC,
    MAIL,
    NOW,
    STOP,
    TERMINAL,
    VAGUE,
    WHERE_ONLY,
    WRITE,
    Intent,
    World,
    agrees,
    app_for,
    bare,
    close_keys,
    close_target,
    closes,
    dangles,
    danger,
    is_activate_key,
    norm,
    parse_chord,
    refuses,
    selects_nothing,
)
from models import Trouble
from planner import (
    EditorDocument, Observation, Planner, Talk, already_set, assess, button_list, describe, edit_held, editor_document, field_text,
    form_request, is_window_chrome, keys_from, literal_edit, page_field, page_labels, page_status, same as same_node, saving, search_focus,
    same_address, selected_file, selection_target,
)

try:
    import lexicon
except ImportError:
    lexicon = None
try:
    import gsr
except ImportError:
    gsr = None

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
_CODE_APP = re.compile(
    r"code|vscode|vscodium|cursor|zed|pycharm|intellij|idea|webstorm|clion|goland|xcode|neovim|nvim|vim|emacs|sublime",
    re.IGNORECASE,
)
_SPECULATIVE_NAV = re.compile(
    r"^\s*(?:(?:hey|hi|ok|okay|please|so|now|just)\b[\s,.]*)*(?:softfall\b[\s,.]*)?(?:(?:please|can you|could you)\b[\s,.]*)*"
    r"(?:open(?: up)?|launch|start|switch (?:over )?to|focus(?: on)?|bring up|scroll)\b",
    re.IGNORECASE,
)
_SPEC_FILLER = frozenset({"hey", "hi", "ok", "okay", "please", "softfall", "so", "now", "just", "the", "a", "an", "my"})


def _speculative_safe_prefix(text, world=None):
    """True when an utterance opens with a safe, reversible navigation action (open or scroll)."""
    if not text or not _SPECULATIVE_NAV.match(text):
        return False
    return not danger("click", text, "", text)


def _transcript_diverged(heard, reread):
    """True when a secondary speech.Reader reread materially changes the locally heard command."""
    a_tokens = [w for w in norm(heard).split() if w not in _SPEC_FILLER]
    b_tokens = [w for w in norm(reread).split() if w not in _SPEC_FILLER]
    if not a_tokens or not b_tokens or a_tokens == b_tokens:
        return False
    if a_tokens[:2] != b_tokens[:2]:
        return True
    a_set, b_set = set(a_tokens), set(b_tokens)
    overlap = len(a_set & b_set) / max(len(a_set), len(b_set))
    return overlap < 0.65


def _call_reader(reader, sound, alive, hints):
    """Invoke reader.read with hints when supported, falling back cleanly to 2-arg read()."""
    if hints:
        try:
            sig = inspect.signature(reader.read)
            params = sig.parameters
            if "hints" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
                return reader.read(sound, alive, hints=hints)
        except (TypeError, ValueError):
            pass
    return reader.read(sound, alive)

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


def question(kind, what, app, target=""):
    """What to ask, and the words that answer it. Two words are heard far more reliably than a yes."""
    app = "web app" if WEB_APP.match(app) else app
    if kind == "key" and closes(what.split("+")):
        if what.endswith("+q"):
            return f"Quit {app}?", "close it"
        if what == "Super_L+Shift_L+w":
            return f"Close this {app} window and its tabs?", "close it"
        if what.endswith("F4") or target == "window":
            return f"Close this {app} window?", "close it"
        if target in ("document", "file", "tab"):
            return f"Close this {target} in {app}?", "close it"
        return f"Close this in {app}?", "close it"
    line = caption(kind, what).replace("Pressing", "Press").replace("Clicking", "Click")
    return f"{line} in {app}?", next((f"{w} it" for w in ("close", "delete") if w in norm(what).split()), "yes, do it")


_MOD_NAMES = {
    "Control_L": r"(?:ctrl|control)",
    "Shift_L": r"shift",
    "Alt_L": r"(?:alt|opt|option)",
    "Super_L": r"(?:cmd|command|super|meta|win|windows)",
}
_KEY_NAMES = {
    "delete": r"(?:delete|del)",
    "backspace": r"(?:backspace|back space)",
    "backslash": r"(?:backslash|\\)",
    "\\": r"(?:backslash|\\)",
    "return": r"(?:return|enter)",
}


def explicit_typed(talk, kind, what, app):
    """Whether a typed orb request unambiguously names this destructive action on a non-browser/mail/chat window."""
    if not talk.typed or not talk.own or BROWSER.search(app) or MAIL.search(app) or CHAT.search(app):
        return False
    said = norm(talk.text)
    if not said:
        return False
    if kind == "click":
        target = norm(what)
        if not target or target == "there" or VAGUE.fullmatch(target):
            return False
        return bool(re.search(rf"\b{re.escape(target)}\b", said)) and danger("click", talk.text, app, talk.text) == "ask"
    if kind == "key":
        keys = what.split("+")
        mods, primaries = parse_chord(keys)
        if not primaries:
            return False
        if closes(keys):
            target = close_target(talk.text, app)
            names_close = target in ("window", "app") and close_keys(target, app) == tuple(keys)
            names_chord = bool(re.match(r"^(?:press|hit|tap) ", bare(talk.text))) and all(
                re.search(rf"\b{_MOD_NAMES[m]}\b", said) for m in mods if m in _MOD_NAMES
            ) and all(re.search(rf"\b{re.escape(k)}\b", said) for k in primaries)
            return names_close or names_chord
        if not mods:
            return False
        mods_ok = all(re.search(rf"\b{_MOD_NAMES[m]}\b", said) for m in mods if m in _MOD_NAMES)
        keys_ok = all(
            bool(re.search(rf"(?<!\w){_KEY_NAMES[k]}(?!\w)", talk.text, re.IGNORECASE))
            if k in _KEY_NAMES
            else bool(re.search(rf"\b{re.escape(k)}\b", said))
            for k in primaries
        )
        return mods_ok and keys_ok
    if kind == "drag":
        if danger("drag", talk.text, app, talk.text) != "ask":
            return False
        src, _, dst = what.partition(" to ")
        src_norm = norm(src)
        if not src_norm or src_norm == "there" or VAGUE.fullmatch(src_norm):
            return False
        if not re.search(rf"\b{re.escape(src_norm)}\b", said):
            return False
        dst_norm = norm(dst)
        return not dst_norm or dst_norm == "there" or bool(re.search(rf"\b{re.escape(dst_norm)}\b", said)) or danger("drag", dst) == "ask"
    return False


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


@dataclass
class FieldTurn:
    """One reply about a form. Keep only the user's literal and control identities."""
    at: float
    turn: int
    who: str | None
    page: tuple
    labels: tuple
    text: str
    source: str
    repeated: bool = False  # asked once more already, so another word is a new request

    def answer(self, text):
        key = norm(text)
        return key if key in self.labels else key.removeprefix("the ").removesuffix(" field")

    def mentions(self, text):
        key = self.answer(text)
        return not self.source and any(key == label or key.startswith(label + " ") for label in self.labels)


class Brain:
    def __init__(self, shell):
        self.shell = shell
        self.jobs = queue.Queue()
        self.turn = 0  # raised by every stop, so work from an earlier turn ends
        self.mine = threading.local()
        self.typed = False  # whether the last step was typing
        self.board, self.late = threading.Lock(), ""  # who writes beside the orb, and what waits until a hold is over
        self.touched = 0.0
        self.sent = 0.0  # when its last input began
        self.last = None  # the window in front, or the one before while there is none
        self.came = None, 0.0  # the last window that came to the front without your hands, and when
        self.opened = time.monotonic()
        self.holding = False
        self.replying, self.last_sound = False, 0.0
        self.speaking = None  # since when somebody has been speaking, as far as the listener has said
        self.closed = -math.inf  # when a spoken sentence last ended
        self.asked, self.answer, self.wanted, self.spoke = 0.0, None, "", 0.0  # a question on screen, what came back, the words it asked for, when speech last began
        self.close_target = ""
        self.field_turn = None
        self.busy, self.told = False, False  # doing something, and whether it said something in words meanwhile
        self.fresh = threading.Event()
        self.view_revision = 0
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
        self.said_until = 0.0  # when the last answer goes away
        self.light, self.shown, self.showing, self.hush = None, "", False, 0.0  # the window with light around it, your words so far, whether they stand beside the orb now, and until when other lines go first
        self.watches = []  # what it waits for: Watch
        self.watch_lock = threading.Lock()
        self.muted = False
        self.hinting = None
        self.settling = None
        self._settle_lock_obj = threading.Lock()
        self._ear_lock_obj = threading.Lock()
        self._ear_gen = 0
        self._work_thread = None
        self._shut_down = False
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
        self.undo = undo.UndoJournal()
        self.screen_hints = []
        self._words_cache = (0, [])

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
            if last is not None:
                self.unread = None
            threading.Thread(target=self.reading, args=(last,), daemon=True).start()
        # The ears take seconds to start, so only for what they use themselves.
        keep = [c["speech"]["use"] != "here" for c in (old, conf) if c]
        if (not old or keep[0] != keep[1] or any(old["voice"][k] != conf["voice"][k] for k in HEARING)) and not self.muted:
            self.listen()

    def _watch_lock(self):
        lock = getattr(self, "watch_lock", None)
        if lock is None:
            lock = self.watch_lock = threading.Lock()
        return lock

    def _remove_watch(self, watch):
        with self._watch_lock():
            if watch in self.watches:
                self.watches.remove(watch)
                return True
            return False

    def _ear_lock(self):
        lock = getattr(self, "_ear_lock_obj", None)
        if lock is None:
            lock = self._ear_lock_obj = threading.Lock()
        return lock

    def _settle_lock(self):
        lock = getattr(self, "_settle_lock_obj", None)
        if lock is None:
            lock = self._settle_lock_obj = threading.Lock()
        return lock

    def _cancel_settling(self):
        with self._settle_lock():
            if timer := getattr(self, "settling", None):
                timer.cancel()
                self.settling = None

    @staticmethod
    def _reap_ear(proc):
        if not proc:
            return
        polled = proc.poll() if callable(getattr(proc, "poll", None)) else None
        if polled is None or not isinstance(polled, int):
            with contextlib.suppress(OSError):
                proc.terminate()
            try:
                proc.wait(timeout=1)
            except Exception:
                with contextlib.suppress(OSError):
                    proc.kill()
                with contextlib.suppress(Exception):
                    proc.wait(timeout=1)
        else:
            with contextlib.suppress(Exception):
                proc.wait(timeout=0.5)
        for pipe in (getattr(proc, "stdin", None), getattr(proc, "stdout", None), getattr(proc, "stderr", None)):
            if pipe:
                with contextlib.suppress(OSError, ValueError, RuntimeError):
                    pipe.close()

    def _close_ear(self):
        with self._ear_lock():
            self._ear_gen = getattr(self, "_ear_gen", 0) + 1
            ear, self.ear = getattr(self, "ear", None), None
        if not ear:
            return False
        self._reap_ear(ear)
        return True

    def listen(self, on=True):
        """Start hearing again with the current settings, or let go of the microphone."""
        with self._ear_lock():
            self._ear_gen = getattr(self, "_ear_gen", 0) + 1
            gen = self._ear_gen
            ear, self.ear = getattr(self, "ear", None), None
        if ear:
            self._reap_ear(ear)
            self.drop()
        if on and not getattr(self, "_shut_down", False) and not getattr(self, "muted", False):
            threading.Thread(target=self.ears, args=(self.conf, gen), daemon=True).start()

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
        self.field_turn = None
        self.speaking = None
        self._cancel_settling()
        self.turn += 1
        self.rest += 1
        self.unread, self.later = None, []
        self.intent, self.heard, self.carry, self.talk = Intent(), "", "", Talk()
        self.awaits = False
        self.typed = False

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
            with self._watch_lock():
                has_watches = bool(self.watches)
            self.shell.send(t="state", state="muted" if self.muted or not self.hears else "thinking" if self.carry and self.awaits else "watching" if has_watches else "listening")

    def shutdown(self):
        """Close every background process and timer cleanly on exit."""
        if getattr(self, "_shut_down", False):
            return
        self._shut_down = True
        if timer := getattr(self, "hinting", None):
            timer.cancel()
            self.hinting = None
        self._cancel_settling()
        with contextlib.suppress(Exception):
            self.stop()
        with contextlib.suppress(Exception):
            self._close_ear()
        if jobs := getattr(self, "jobs", None):
            with contextlib.suppress(Exception):
                jobs.put((None, None, None))
        wt = getattr(self, "_work_thread", None)
        if wt and wt is not threading.current_thread() and wt.is_alive():
            wt.join(timeout=0.5)
        if planner := getattr(self, "planner", None):
            if hasattr(planner, "close"):
                with contextlib.suppress(Exception):
                    planner.close()
            else:
                model, planner.model = getattr(planner, "model", None), None
                if model and hasattr(model, "close"):
                    with contextlib.suppress(Exception):
                        model.close()
        if decider := getattr(self, "decider", None):
            if hasattr(decider, "close"):
                with contextlib.suppress(Exception):
                    decider.close()
            else:
                model, decider.model = getattr(decider, "model", None), None
                if model and hasattr(model, "close"):
                    with contextlib.suppress(Exception):
                        model.close()
        reader, self.reader = getattr(self, "reader", None), None
        if reader and hasattr(reader, "close"):
            with contextlib.suppress(Exception):
                reader.close()
        if hands := getattr(self, "hands", None):
            if hasattr(hands, "close"):
                with contextlib.suppress(Exception):
                    hands.close()
            if (comp := getattr(hands, "computer", None)) and hasattr(comp, "close"):
                with contextlib.suppress(Exception):
                    comp.close()
            elif (comp := getattr(hands, "computer", None)) and (proc := getattr(comp, "proc", None)):
                with contextlib.suppress(OSError):
                    proc.kill()
                with contextlib.suppress(Exception):
                    proc.wait(timeout=1)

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
        turn = getattr(self.mine, "turn", None)
        if getattr(self, "_shut_down", False) or (turn is not None and turn != self.turn) or self.glancing and self.yielded:
            raise Stopped

    def work(self):
        while not getattr(self, "_shut_down", False):
            try:
                with self._watch_lock():
                    has_watches = bool(self.watches)
                turn, job, talk = self.jobs.get(timeout=0.5 if has_watches else None)
            except queue.Empty:
                turn, job, talk = self.turn, self.glance, Talk()
                with self._watch_lock():
                    due = any(w.due() for w in self.watches)
                if self.talk.text or not due:
                    continue
            if job is None:
                break
            turn = self.turn if turn is None else turn
            self.mine.turn, self.mine.talk = turn, talk
            if turn != self.turn or talk.outcome and talk.outcome.problem:
                if self.jobs.empty():
                    self.rested()
                continue
            self.busy, self.told, before = True, False, self.steps and self.steps[-1]
            try:
                job()
                # An answer in words, or why it gave up, needs no tick.
                if self.steps and self.steps[-1] is not before and not self.told and self.jobs.empty() and turn == self.turn and not self.heard:
                    if talk.outcome and talk.outcome.status == "submitted":
                        self.note("Input sent. I couldn’t verify the result.")
                    elif not talk.outcome or talk.outcome.status in ("ok", "changed"):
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
        with self._watch_lock():
            pending = [w for w in self.watches if w.due()]
        for w in pending:
            win = next((x for x in self.hands.desk["windows"] if x["id"] == w.win), None)
            if not win or time.monotonic() > w.until:
                if self._remove_watch(w):
                    self.say(f"I stopped watching for {w.what}. " + ("That took too long." if win else "The window is gone."))
                continue
            look = self.hands.read(win, words=True)
            if not look:
                continue
            w.at = time.monotonic()
            if look.ambiguous:
                self.later_for(w, look.ambiguous)
                continue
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
                self.later_for(w, str(err))
                continue
            if not answer:
                if answer is False:
                    w.no |= {seen, look.picture and look.picture.data}
                w.gap = min(60, 2 * w.gap)
                continue
            if not self._remove_watch(w):
                continue
            log("happened", what=w.what)
            if not w.then:
                self.say(f"Done waiting: {w.what}.")
                continue
            self.glancing = False
            talk = self.mine.talk = Talk()
            talk.own = False
            if (self.hands.desk["focus"] or {}).get("id") != win["id"]:
                self.act("window", lambda win=win: self.hands.switch(win), win["title"])
            talk.update(w.then, True)
            self.think(talk, str)

    def later_for(self, watch, why):
        """It could not be checked this time. Say so once and leave more time between tries."""
        if not watch.failed:
            self.say(why)
        watch.failed += 1
        watch.later = time.monotonic() + min(600, 15 * 2**watch.failed)

    def watch_for(self, what, then):
        focus = self.hands.desk["focus"]
        if not focus:
            raise Trouble("There is no window to watch.")
        with self._watch_lock():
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

    @staticmethod
    def hold_line(line):
        return f"{line} · Esc to cancel" if ESC else line

    def act(self, kind, step, what="", unsure=False, at=lambda: None, *, meta=None):
        """Every action passes here: your hands first, then a yes or a pause before anything risky. at tells where it lands."""
        meta = meta or {}
        hold = max(0.0, self.conf["behavior"]["hold"])
        revision = self.view_revision
        while time.monotonic() - self.touched < self.conf["behavior"]["yield_for"]:
            self.shell.send(t="state", state="paused")
            self.alive()
            time.sleep(0.05)
        line = "" if kind == "type" else caption(kind, self.hands.title(what) if kind == "open" else what)
        focus, talk, look = self.hands.desk["focus"] or {}, self.mine.talk, self.hands.look_now
        if self.view_revision != revision:
            self.say("The window changed while I was waiting. I left it alone.")
            raise Stopped
        if kind not in ("open", "url", "window") and look.win and self.touched > look.at and focus.get("id") != look.win["id"]:
            raise Trouble("You switched to another window.")
        if kind not in ("open", "url", "window"):
            if talk.destination and not meta.get("from_undo"):
                # A partial command may already have opened a page or window.
                # Recheck the current view before using the rest of the words.
                window, address = talk.destination
                if (not self.fresh.is_set() or look.stale or look.replaced
                        or focus.get("id") != window["id"] or (look.win or {}).get("id") != window["id"]
                        or (address and page_status(look, self.hands.desk, address)[0] != "ok")
                        or (not address and focus.get("title") != window.get("title"))):
                    target = "page" if address else "window"
                    talk.outcome = Observation(look, "unverified", f"I couldn’t confirm the same {target} was still open.")
                    return talk.outcome
            stays(self.hands.front or look.win, self.hands.desk)
            if ((look.win or {}).get("id") == focus.get("id") and (kind not in ("key", "scroll")
                    or kind == "key" and is_activate_key(what.split("+")))):
                look.readable()  # what it would land on is not known
        app = focus.get("app") or "this app"
        if kind == "key" and selects_nothing(what.split("+"), app, talk.text):
            self.say(f"{line.removeprefix('Pressing ')} doesn’t select all in {app}.")
            raise Stopped("Failed: nothing was selected.")  # what else was asked for needs the selection
        need = danger(kind, what, app, talk.text) or ("wait" if unsure else "")
        if kind in ("click", "drag") and unsure and need != "ask":
            if any(
                not is_window_chrome(n, look)
                and danger(kind, label(n) or (n.get("name") or ""), app, talk.text) == "ask"
                for n in look.nodes
            ):
                need = "ask"
        # Enter on a button is a click on it, whatever the key is called.
        if kind == "key" and need != "ask" and is_activate_key(what.split("+")) and (on := self.focused()):
            name = label(on)
            if press := danger("click", name, app, talk.text):
                need, kind, what, line, look = press, "click", name, caption("click", name), self.hands.look_now
                meta = {**meta, "node": on}
                at = lambda: self.hands.place(on, look)
        if need and not focus:
            raise Trouble("No window is in front.")
        if kind == "click" and already_set(meta.get("node"), talk.text):
            talk.outcome = Observation(look, "ok", "already in the requested state")
            self.note(f"{what} is already set that way.")
            return talk.outcome
        if kind == "type":
            node = meta.get("node")
            if talk.search:
                win, field = talk.search
                target = search_focus(look)
                if (not target or not node or (look.win or {}).get("id") != win
                        or rematch(field, look) is not target or rematch(node, look) is not target):
                    talk.outcome = Observation(look, "unverified", "The search field changed. I didn’t type the query.")
                    return talk.outcome
            pending = talk.pending_for(look, node)
            field = (node or {}).get("name") or ""
            blank = bool(talk.pending_edits) and self.field_value(look, node) == ""
            if any(not p.allows(talk.text if talk.final else "", what, bool(meta.get("replace")), blank, field) for p in pending):
                talk.outcome = Observation(look, "unverified", "The edit changed while you spoke. I stopped before typing.")
                return talk.outcome
            pending += talk.settled_by(look, what, bool(meta.get("replace")), blank, field)
        if (talk.unchecked_edit or talk.pending_edits) and kind in ("click", "key") and (
                need or saving(kind, what) or kind == "key" and is_activate_key(what.split("+"))):
            talk.outcome = Observation(look, "unverified", "I couldn’t verify the text, so I stopped before the next action.")
            return talk.outcome
        guarded = (focus.get("id"), kind, norm(what)) if need and talk.text else None
        submit = (focus.get("id"), "submit")
        if talk.text and (kind == "click" and intent.RISKY.search(what)
                          or kind == "key" and not TERMINAL.search(app) and (
                              intent.sends(what.split("+"), app) or submit in talk.dispatched and is_activate_key(what.split("+")))):
            guarded = submit  # a button can be renamed or reached by Enter
        if guarded and guarded in talk.dispatched:
            talk.outcome = Observation(look, "unverified", "I already tried that action once. I didn’t repeat it.")
            return talk.outcome
        spot = need and at() or None
        if spot:
            self.shell.send(t="glide", ms=round(260 * self.hands.pace), **spot)  # the question is asked where it will happen
        # Typed requests still confirm destructive actions unless they unambiguously name the target on a trusted app.
        if need == "ask" and self.conf["behavior"]["ask"] and not (talk.typed and not unsure and explicit_typed(talk, kind, what, app)):
            target = close_target(talk.text, app) if kind == "key" and closes(what.split("+")) else ""
            if target and "+".join(close_keys(target, app)) != what:
                target = ""
            self.confirm(*question(kind, what, app, target), spot, target)
        elif need and hold:
            self.pause(hold, self.hold_line(line or "Typing"), spot=spot)
        if self.view_revision != revision or (need and (self.hands.desk["focus"] or {}).get("id") != focus.get("id")):
            self.say("The window changed, so I left it.")
            raise Stopped
        if kind not in ("open", "url", "window"):
            stays(self.hands.front or look.win, self.hands.desk)  # a look at the keys or a question took time
        self.alive()
        # From the first actual input through readback, any user action is
        # a takeover. The shortcut which opened the orb has already passed.
        self.opened = -math.inf
        self.sent = time.monotonic()
        self.shell.send(t="state", state="acting")
        from_undo = bool(meta and meta.get("from_undo"))
        # Typing says so itself, once it knows this is not a password.
        if line:
            self.note(line)
        log("start", kind=kind, what="" if kind == "type" else what)
        where = (self.hands.desk["focus"] or {}).get("title", "")
        if kind not in ("type", "scroll", "point"):
            self.hands.leads(kind, what)
        prev_in_undo = getattr(self.mine, "in_undo", False)
        self.mine.in_undo = from_undo
        self.hands.after = None
        self.hands.observing = None if from_undo else (kind, what, meta.get("canvas", False))
        self.hands.bound_window = look.win if kind == "type" and talk.destination and not from_undo else None
        check_result = not from_undo and kind in ("click", "menu", "key", "type", "scroll", "drag", "url")
        try:
            # Never infer an empty original from missing content. Ask for the
            # length of just the selected control, leaving the shared view intact.
            if kind == "type" and (node := meta.get("node")) and self.field_value(look, node) == "":
                empty = {**(node.get("text") or {}), "character_count": 0, "content": ""}
                meta = {**meta, "node": {**node, "text": empty}, "previous_text": ""}
            if kind == "scroll" and (main_bar := getattr(self.hands, "main_bar", None)):
                meta = {**meta, "bar": main_bar(look)}  # another bar says nothing about what was scrolled
            if guarded:
                talk.dispatched.add(guarded)
            opened = step()
            if kind == "key" and isinstance(opened, dict) and "id" in opened:
                meta = {**meta, "opened": opened, "origin": focus.get("id")}
        except Elsewhere as err:
            # Whatever else was asked for was meant for the other window too.
            self.turn += 1
            self.events.put({"t": "left", "talk": talk})
            self.did("Typing that stopped in the middle" if from_undo else f"Typing that stopped in the middle: {what}", where)
            self.say(str(err))
            raise Stopped(str(err)) from None
        except Trouble as err:
            self.fresh.clear()
            talk.outcome = Observation(self.hands.look_now, "failed", str(err))
            if check_result:
                # A timeout may come after more input landed. Resume only
                # when we stopped between two pieces before sending the next.
                if kind == "type" and self.hands.there and isinstance(err, TypingInterrupted):
                    talk.unchecked_edit = True
                    raise
                self.typed = False
                log("observed", kind=kind, status="failed")
                return talk.outcome
            raise
        finally:
            self.hands.observing = None
            self.hands.bound_window = None
            self.mine.in_undo = prev_in_undo
        if kind not in ("type", "scroll", "point"):
            self.hands.led = time.monotonic()
            self.hands.follow()
        self.engage()
        self.moved = self.moved or self.mine.talk.own
        self.typed = kind == "type"
        if kind != "point":
            self.hands.look_now.stale = True
            self.fresh.clear()
        if kind in ("scroll", "url", "open", "window"):
            self.clear(only_placed=True)
        result = None
        if check_result:
            try:
                result = self.observe(look, kind, what, meta, talk, bool(need))
            except Trouble as err:
                self.fresh.clear()
                result = Observation(self.hands.look_now, "unverified", f"I couldn’t check the result. {err}")
            talk.outcome = result
            if result.status == "ok" and (kind == "url" or meta.get("opened")):
                talk.destination = result.look.win, what if kind == "url" else None
            if kind == "key" and result.status == "ok":
                if what == f"{intent.CMD}+f" and (field := search_focus(result.look)):
                    talk.search = (result.look.win["id"], field)
                elif what == "Escape":
                    talk.search = None
            if kind == "type":
                if result.status == "ok":
                    talk.search = None
                    talk.pending_edits = [p for p in talk.pending_edits if p not in pending]
                # A literal dictation and keystroke at the caret may have no field to
                # inspect. A selected field or a model-directed edit needs evidence.
                if result.status != "ok" and (meta.get("node") is not None or meta.get("planned")):
                    talk.unchecked_edit = True
            log("observed", kind=kind, status=result.status)
            if result.problem:
                self.typed = False
                if line:
                    self.did(f"{line} ({result.status})", where)
                if need or result.status == "unverified" and kind == "type":
                    # Never undo an earlier action across a potentially irreversible input.
                    self.undo.record_irreversible(line or "unverified edit", reason=result.detail, window=focus)
                return result
        if kind in ("window", "open"):
            talk.destination = None
        self.did("Undid previous action" if from_undo else (line or f"Typing {what}"), where)
        if not from_undo and hasattr(self, "undo"):
            if need in ("ask", "wait"):
                irrev_what = "typing into the terminal" if kind == "type" else (line or what)
                self.undo.record_irreversible(irrev_what, reason="It cannot be undone.", window=focus)
            elif kind == "type" and talk.unchecked_edit:
                self.undo.record_irreversible("Unverified edit", reason="I couldn’t check the field.", window=focus)
            elif kind == "type":
                self.undo.record_type(
                    window=focus,
                    text=what,
                    node=(meta or {}).get("node"),
                    replace=bool((meta or {}).get("replace")),
                    previous_text=(meta or {}).get("previous_text"),
                )
            elif kind in ("window", "open"):
                if focus:
                    self.undo.record_window(
                        prior_app=focus.get("app", ""),
                        prior_title=focus.get("title", ""),
                        prior_id=focus.get("id"),
                    )
            elif kind == "scroll":
                self.undo.record_scroll(
                    direction=what,
                    amount=(meta or {}).get("amount", 0.5),
                    window=focus,
                    node=(meta or {}).get("node"),
                )
        log("done", kind=kind, what="" if from_undo or kind == "type" else what)
        return result

    def after_page_input(self, before, after, talk, held=lambda look: False):
        """AT-SPI may already show the new title while the shell still has the old one."""
        if before.win and after.win == before.win:
            frames = [n for n in before.nodes if n.get("role") == "frame" and n.get("object_ref")
                      and n.get("name") == before.win.get("title")]
            if len(frames) == 1:
                updated = [n.get("name") for n in after.nodes if n.get("role") == "frame"
                           and n.get("object_ref") == frames[0]["object_ref"]]
                title = updated[0] if len(updated) == 1 else None
                if title and title != before.win["title"]:
                    # Wait on the existing window event, not another input or a polling loop.
                    revision = self.view_revision
                    focus = self.hands.wait_for_focus(
                        lambda win: win.get("id") != before.win["id"] or win.get("title") == title)
                    if (not focus or focus.get("id") != before.win["id"] or self.touched > before.at
                            or self.view_revision > revision + 1):
                        raise Trouble("The window changed while I checked the page.")
                    self.fresh.clear()
                    after = self.see(talk)
                    if after.win != focus or self.touched > before.at or self.view_revision > revision + 1:
                        raise Trouble("The page changed again.")
        if self.touched > before.at:
            raise Trouble("You took over, so I stopped editing the page.")
        if before.typing.get("address_bar") is not None and not same_address(before, after, held(after)):
            raise Trouble("The page changed after typing.")
        return after

    def observe(self, before, kind, what, meta, talk, risky):
        """Read back once. Give a slow app a second chance to update, without repeating the input."""
        inline, self.hands.after = self.hands.after, None
        if kind == "url" and not self.hands.wait_for_focus(lambda win: BROWSER.search(win.get("app") or "")):
            return Observation(before, "unverified", "I couldn’t confirm the browser opened.")
        if inline and (inline.win != self.hands.desk["focus"] or self.touched > before.at):
            inline = None
        waiting_for_tab = False
        for retry in (False, True):
            if waiting_for_tab:
                # An already focused browser may still show its previous tab.
                # Wait for the title change instead of scanning that page again.
                self.hands.wait_for_focus(lambda win: (win.get("id"), win.get("title")) != (before.win.get("id"), before.win.get("title")))
            elif retry:
                wait = getattr(self.hands, "wait_for_notice", None)
                if not (kind == "click" and saving(kind, what) and wait and wait(meta.get("node"), before)):
                    self.hands.pause(0.12)
                # The action itself can change the title meanwhile. The second
                # reading judges that. Only the person's own input ends it here.
                if self.touched > before.at:
                    return Observation(self.hands.look_now, "unverified", "The window changed while I was checking. I stopped there.")
            elif not inline and kind in ("click", "menu", "scroll"):
                self.hands.pause(0.06)
            if kind == "url" and not BROWSER.search((self.hands.desk["focus"] or {}).get("app") or ""):
                return Observation(before, "unverified", "The browser is no longer in front.")
            self.fresh.clear()
            after = self.see(talk, inline=None if retry else inline)
            if kind == "type" and (meta.get("node") or {}).get("index") in (before.typing.get("page_fields") or ()):
                after = self.after_page_input(before, after, talk, lambda look: edit_held(
                    before, look, meta["node"], what, bool(meta.get("replace"))))
            status, detail = assess(before, after, self.hands.desk, kind, what, meta, talk.text)
            if (meta.get("canvas") and status in ("unverified", "submitted")
                    and before.picture and after.win == before.win and not saving(kind, what)):
                if not after.picture:
                    self.hands.picture(after)
                if after.picture and after.picture.data != before.picture.data:
                    status, detail = "changed", "picture changed"
            can_replan = not risky and kind == "click" and not saving(kind, what)
            result = Observation(after, status, detail, can_replan)
            if (not result.problem or status == "failed" and kind in ("key", "click") and not can_replan
                    or (kind != "url" and another(before.win, self.hands.desk)) or self.touched > before.at):
                break
            waiting_for_tab = kind == "url" and before.win and after.win == before.win and status == "unverified"
        return result

    def focused(self):
        """The button that the keys are on, if it is one."""
        last = getattr(self.mine.talk, "outcome", None)
        if self.hands.look_now.stale or last and last.problem:
            self.hands.look_now.replaced = True
            self.hands.pause(0.06)
            self.hands.look()
        nodes = [n for n in self.hands.look_now.nodes if "focused" in n.get("states", [])]
        if self.typed and any(n.get("role") in EDITABLE or "editable" in n.get("states", []) for n in nodes):
            return None  # they are in an editable text field that was just typed in
        return next((n for n in nodes if n.get("role") in CLICKABLE and n.get("role") not in EDITABLE and "editable" not in n.get("states", [])), None)

    def did(self, what, where):
        """A step was taken. What a watch or another agent wanted is no part of the person's task."""
        self.steps.append((time.monotonic(), what, where))
        if self.mine.talk.own:
            self.planner.task.step(what, where, self.mine.talk)

    def engage(self):
        """It just did or answered something, so the next words of this person are likely for it too."""
        if self.mine.talk.own:
            self.acted = time.monotonic()
            self.planner.task.touch()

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
        own = getattr(self.mine, "talk", None)
        with self.board:
            # What somebody began to say just before this may be the answer to
            # it, unless it is still the request itself.
            asking = own is not None and not own.final and self.closed < own.first
            self.replying, self.last_sound = self.speaking is not None and not asking, 0.0
            self.holding, self.showing, self.late = True, False, ""  # from here on no other line takes its place
        self.shell.send(t="hold", ms=int(seconds * 1000), **(spot or {}))
        self.shell.send(t="say", text=line, ms=int(seconds * 1000))
        log("hold", what=line)
        began = time.monotonic()
        deadline = extended = began + seconds
        try:
            # Somebody who is in the middle of answering may finish.
            while not over():
                now = time.monotonic()
                if now >= deadline:
                    answering = self.replying or self.asked and self.heard
                    # A level frame arrives before speech detection. Allow the
                    # recognizer's pre-roll for a last-moment onset. Continuous
                    # noise cannot keep moving the end of the countdown.
                    until = deadline + 3 if answering else min(self.last_sound, deadline) + settings.SPEECH_PRE_ROLL
                    if now >= until:
                        if self.replying and not self.asked:
                            self.late = "I stopped because you were still speaking."
                            raise Stopped
                        break
                    if until > extended:
                        extended = until
                        self.shell.send(t="hold_extend", ms=max(1, round((until - now) * 1000)))
                self.hands.pause(0.05)
                if self.touched > began:
                    self.late = "Cancelled."
                    raise Stopped
            self.shell.send(t="say", text="")
        finally:
            self.holding = False
            self.replying, self.last_sound = False, 0.0
            if self.late:
                self.say(self.late)

    def full_reply(self, active):
        """Keep the whole audio tail while we are waiting for permission."""
        ear = self.ear
        if ear and ear.stdin:
            with contextlib.suppress(OSError, ValueError):
                ear.stdin.write("1" if active else "0")
                ear.stdin.flush()

    def confirm(self, line, answer, spot=None, target=""):
        """Go on only after a yes. Silence means no."""
        self.close_target = target
        self.full_reply(True)
        self.answer, self.wanted, self.asked = None, answer, time.monotonic()
        try:
            self.pause(max(2.0, self.conf["behavior"]["ask_for"]), f"{line} Say {'your safe word' if norm(self.conf['behavior']['safe_word']) else f'“{answer}”'}", lambda: self.answer is not None, spot)
        finally:
            self.asked = 0.0
            self.close_target = ""
            self.full_reply(False)
        if self.answer:
            return
        self.acted = self.took = -math.inf
        if self.answer is None:
            self.say("No answer, so I left it.")
        raise Stopped

    def _user_words(self):
        words_file = settings.home / "words.txt"
        try:
            mtime = words_file.stat().st_mtime_ns
        except OSError:
            return []
        if self._words_cache[0] == mtime:
            return self._words_cache[1]
        try:
            lines = [
                line.strip()
                for line in words_file.read_text(encoding="utf-8", errors="ignore").splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            ]
        except OSError:
            lines = []
        self._words_cache = (mtime, lines)
        return lines

    def harvest_hints(self, look=None):
        """Extract local screen vocabulary hints for speech biasing and GSR cleanup."""
        if lexicon is None or not callable(getattr(lexicon, "extract", None)):
            return []
        look = look or self.hands.look_now
        try:
            hints = lexicon.extract(look, self.hands.desk, self._user_words())
        except Exception:
            return []
        self.screen_hints = list(hints) if hints else []
        return self.screen_hints

    def selected_hints(self, transcript, limit=32):
        """Select up to limit acoustically plausible hints from harvested screen vocabulary."""
        if not self.screen_hints:
            return []
        if lexicon is not None and callable(getattr(lexicon, "select", None)):
            try:
                return list(lexicon.select(transcript, self.screen_hints, limit=limit))
            except TypeError:
                with contextlib.suppress(Exception):
                    return list(lexicon.select(transcript, self.screen_hints))[:limit]
            except Exception:
                return []
        return list(self.screen_hints[:limit])

    def _app_kind(self, look=None):
        win = (look.win if look and look.win else None) or (self.hands.desk.get("focus") or {})
        app = str(win.get("app") or "")
        title = str(win.get("title") or "")
        if gsr is not None and callable(getattr(gsr, "app_kind", None)):
            return gsr.app_kind(app, title)
        if TERMINAL.search(app):
            return "terminal"
        if _CODE_APP.search(app):
            return "code"
        if MAIL.search(app):
            return "mail"
        if CHAT.search(app):
            return "chat"
        return "prose"

    def clean_dictation(self, text, look=None):
        """Apply conservative local lexicon snapping and GSR dictation cleanup on utterance commit."""
        if not text:
            return text
        hints = self.selected_hints(text)
        cleaned = text
        if lexicon is not None and hints and callable(getattr(lexicon, "snap", None)):
            with contextlib.suppress(Exception):
                cleaned = lexicon.snap(cleaned, hints) or cleaned
        if gsr is not None and callable(getattr(gsr, "clean", None)):
            app_kind = self._app_kind(look)
            polish_model = None
            conf = self.conf or {}
            if conf.get("behavior", {}).get("polish") and conf.get("planner"):
                with contextlib.suppress(Exception):
                    polish_model = models.connect(conf, getattr(gsr, "POLISH_SYSTEM", ""))
            try:
                cleaned = gsr.clean(cleaned, app_kind, hints, model=polish_model, alive=self.alive) or cleaned
            except Stopped:
                raise
            except Exception:
                pass
            finally:
                if polish_model is not None and hasattr(polish_model, "close"):
                    with contextlib.suppress(Exception):
                        polish_model.close()
        return cleaned

    @staticmethod
    def _rematch_node(old_node, look, *, editable_only=False):
        if not old_node or not look or not getattr(look, "nodes", None):
            return None
        for n in look.nodes:
            states = n.get("states") or []
            if same_node(old_node, n, "focused" in states):
                role = (n.get("role") or "").lower()
                if editable_only:
                    if not (role in EDITABLE or "editable" in states):
                        continue
                    if "password" in role or SECRET.search(n.get("name") or ""):
                        return None
                return n
        return None

    def perform_undo(self):
        """Reverse the last Softfall mutation recorded in UndoJournal, or warn if irreversible."""
        talk = getattr(getattr(self, "mine", None), "talk", None)
        if talk is not None and not getattr(talk, "own", True):
            self.say("Only you can undo recent actions.")
            return
        entry = self.undo.peek()
        if not entry:
            self.say("There is nothing recent to undo.")
            return
        steps = self.undo.inverse_steps(entry)
        if not steps:
            self.undo.pop_undo()
            self.say("There is nothing recent to undo.")
            return
        h = self.hands
        # Validate focus and target node BEFORE popping the journal entry.
        validated = []
        for st in steps:
            do = st.get("do")
            if do in ("scroll", "type", "backspace", "key"):
                if not undo.window_matches(st.get("window"), h.desk.get("focus")):
                    self.say("You switched to another window, so I didn't undo that.")
                    return
            look = None
            matched_node = None
            if entry["kind"] == "type" and do in ("type", "backspace", "key"):
                # Read again after any pause for confirmation or user input. A cached
                # look can still describe the field before the last edit.
                def reverse_text(st=st, do=do):
                    current = h.desk.get("focus")
                    fresh = h.read(current) if current and undo.window_matches(entry.get("window"), current) else None
                    field = self._rematch_node(entry.get("node"), fresh, editable_only=True)
                    if (not field or "focused" not in field.get("states", [])
                            or not undo.window_matches(entry.get("window"), h.desk.get("focus"))
                            or not undo.text_unchanged(entry, field)):
                        self.say("I couldn't verify the same text field and contents, so I didn't undo that.")
                        raise Stopped
                    if do == "type":
                        h.type(st["text"], fresh, field, True)
                    elif do == "backspace":
                        for _ in range(min(st["count"], undo.MAX_BACKSPACE)):
                            self.alive()
                            h.key(("BackSpace",))
                    else:
                        h.key(keys_from(st["keys"]))

                try:
                    self.act("type" if do == "type" else "key", reverse_text,
                             st.get("text", "") if do == "type" else st.get("keys", "BackSpace"), meta={"from_undo": True})
                except Stopped:
                    return
                self.undo.pop_undo()
                return
            if do == "scroll" and st.get("node") is not None:
                look = self.see(self.mine.talk)
                matched_node = self._rematch_node(st.get("node"), look, editable_only=False)
            validated.append((st, look, matched_node))
        self.undo.pop_undo()
        for st, look, matched_node in validated:
            do = st.get("do")
            if do == "say":
                self.say(st["text"])
                return
            if do == "window":
                wins = h.desk.get("windows") or []
                wid, title, app = st.get("window_id"), norm(st.get("title") or ""), norm(st.get("app") or "")
                win = next((w for w in wins if wid is not None and w.get("id") == wid), None)
                if not win and title:
                    win = next((w for w in wins if norm(w.get("title") or "") == title), None)
                if not win and app:
                    win = next((w for w in wins if norm(w.get("app") or "") == app), None)
                if win:
                    if win.get("id") != (h.desk.get("focus") or {}).get("id"):
                        self.act("window", lambda w=win: h.switch(w), win["title"], meta={"from_undo": True})
                elif st.get("app") and (found := app_for(st["app"], h.apps, True)):
                    self.act("open", lambda a=found: h.open(a), found, meta={"from_undo": True})
                else:
                    self.say("The previous window is no longer open.")
            elif do == "open":
                found = app_for(st.get("app", ""), h.apps, True) or st.get("app", "")
                if found:
                    self.act("open", lambda a=found: h.open(a), found, meta={"from_undo": True})
            elif do == "scroll":
                if matched_node is not None and look is not None:
                    scroll_fn = lambda s=st, n=matched_node, lk=look: h.scroll(s["way"], s.get("amount", 0.5), over=n, look=lk)
                else:
                    scroll_fn = lambda s=st: h.scroll(s["way"], s.get("amount", 0.5))
                self.act("scroll", scroll_fn, st["way"], meta={"from_undo": True})

    def perform(self, act, look=None, *, already_cleaned=False):
        h = self.hands
        if act.kind in ("click", "point"):
            look = look or self.see(self.mine.talk)
            node = look.find(act.arg)
            result = self.act(act.kind, lambda: (h.click if act.kind == "click" else h.point)(node, look), act.arg,
                              at=lambda: h.place(node, look), meta={"node": node})
        elif act.kind == "type":
            look = self.see(self.mine.talk)
            stays(h.front, h.desk)
            text = act.arg if (self.mine.talk.typed or already_cleaned) else self.clean_dictation(act.arg, look)
            try:
                destination = look.field(text)
            except Unsure:
                if self.offer_fields(self.mine.talk, look, text):
                    return
                talk = Talk()
                talk.own, talk.who = self.mine.talk.own, self.mine.talk.who
                talk.update(f"Type {json.dumps(text, ensure_ascii=False)}", True)
                self.think(talk, str)
                return
            result = self.act("type", lambda: h.type(text, look), text, meta={"node": destination or Planner.field(None, look, text)})
        elif act.kind == "open":
            result = self.act("open", lambda: h.open(act.arg), act.arg)
        elif act.kind == "scroll":
            result = self.act("scroll", lambda: h.scroll(act.arg, act.amount), act.arg, meta={"amount": act.amount})
        elif act.kind == "key":
            result = self.act("key", lambda: h.key(act.keys), "+".join(act.keys))
        elif act.kind == "url":
            result = self.act("url", lambda: h.url(act.arg), act.arg)
        else:
            return
        if result and result.problem:
            raise Trouble(result.detail)

    def prepare_view(self):
        """Reuse a recent view only while the person and the foreground window left it alone."""
        view = self.hands.look_now
        if (view.stale or view.replaced or view.unavailable or not view.win or time.monotonic() - view.at > 1
                or self.touched > view.at or another(view.win, self.hands.desk)
                or not self.hands.desk["focus"] or another(self.hands.front, self.hands.desk)):
            self.fresh.clear()

    def invalidate_view(self):
        self.hands.look_now.replaced = True
        self.view_revision += 1
        self.fresh.clear()

    def prefetch(self, talk):
        """A partial 'stop' can still grow into 'stop the timer' during a background read."""
        talk.reading = self.jobs.empty()

        def read():
            try:
                self.see(talk)
            finally:
                talk.reading = False

        self.do(read, talk)

    def see(self, talk=None, *, inline=None):
        """Look at the window in front. talk: words that wait for a window. One that came by itself since they began is not theirs."""
        if talk and self.fresh.is_set() and self.hands.look_now.at < talk.first:
            # A view inherited at speech onset may expire before the request is clear.
            self.prepare_view()
        if not self.fresh.is_set() or not self.hands.look_now.win:
            previous = self.hands.look_now
            self.fresh.clear()
            for attempt in range(3):
                self.alive()
                revision = self.view_revision
                if not attempt and inline and inline.win == self.hands.desk["focus"]:
                    self.hands.look_now = inline
                else:
                    self.hands.look()
                self.fresh.set()
                if self.view_revision == revision:
                    break
                self.fresh.clear()
            else:
                raise Trouble("The window kept changing, so I stopped.")
            if self.hands.look_now is not previous:
                previous.replaced = True
            was, win, (new, at) = self.hands.front, self.hands.look_now.win, self.came
            # What a click or Return of its own opened a moment ago may belong to any app.
            strange = talk and talk.first and win and win["id"] == new and max(talk.first, self.touched) < at and not -1 < at - self.hands.led < 1
            if not (strange and another(was, self.hands.desk) and not kin(was, win)):
                self.hands.front = win
            self.harvest_hints(self.hands.look_now)
        return self.hands.look_now

    def world(self, look=None):
        look = look or self.hands.look_now
        target = look.typing.get("target")
        editable = ""
        # A form can have several destinations and no caret until the
        # first click. A partial request still has to wait for their names.
        has_editor = bool(look.typing.get("page_fields") and not look.stale and not look.typing.get("secret"))
        if target is not None and not look.stale and not look.typing.get("secret"):
            node = next((n for n in look.nodes if n.get("index") == target and n.get("role") in EDITABLE), None)
            if node and "editable" in node.get("states", ()) and not SECRET.search(node.get("name") or ""):
                has_editor = True
                editable = node.get("name") or ""
        return World(self.hands.apps, look.names(), editable, (look.win or {}).get("app") or "", has_editor, page_labels(look))

    def think(self, talk, left):
        self.field_turn = None
        self.shell.send(t="state", state="thinking")
        self.lit(self.hands.desk["focus"])
        log("plan", text=left(talk.text), final=talk.final)
        self.planner.run(talk, left, self.see(talk))

    def begin(self, talk, left):
        """Think while the sentence is still going. When that fails, its end must not get lost."""
        self.typed = False
        turn = self.turn
        try:
            self.think(talk, left)
        except Trouble:
            self.events.put({"t": "broke", "talk": talk, "turn": turn})
            raise

    def field_value(self, look, node):
        if node and node.get("text") is None and (measure := getattr(self.hands, "character_count", None)):
            empty = {**node, "text": {"character_count": 0}}
            if field_text(look, empty) == "" and type(count := measure(node)) is int and count == 0:
                return ""
        return field_text(look, node)

    def field_context(self, talk, look, text, source=""):
        """Bind a short follow-up to one visible form, without storing its contents."""
        if (not talk.own or not talk.final or talk.who == "" or talk.doubt and not talk.direct
                or not text or not look.win or not BROWSER.search(look.win.get("app") or "")):
            return None
        labels = page_labels(look)
        if len(labels) < 2 or len(labels) != len(look.typing.get("page_fields") or ()):
            return None
        fields = [page_field(look, key) for key in labels]
        if not all(fields) or len({n["object_ref"] for n in fields}) != len(fields):
            return None
        bar = next((n for n in look.nodes if n.get("index") == look.typing.get("address_bar")), None)
        address = field_text(look, bar)
        if not address or not bar.get("object_ref") or ("focused" in bar.get("states", ()) and not selected_file(look, bar, address)):
            return None
        page = (look.win.get("id"), look.win.get("app"), look.win.get("title"), bar["object_ref"], address,
                tuple((key, n["object_ref"]) for key, n in zip(labels, fields)))
        return FieldTurn(time.monotonic(), self.turn, talk.who, page, labels, text, source)

    def offer_fields(self, talk, look, text):
        if (talk.did or talk.outcome or talk.pending_edits or talk.unchecked_edit
                or len(intent.split(talk.text)) != 1 or not (choice := self.field_context(talk, look, text))):
            return False
        fields = [page_field(look, key) for key in choice.labels]
        names = [n["name"] for n in fields]
        if (any(not re.fullmatch(r"[\w -]+", name) or bare(name) in STOP or intent.DOES.match(bare(name)) for name in names)
                or any(self.field_value(look, n) != "" for n in fields)):
            return False
        question = "Which field, " + ", ".join(names[:-1]) + " or " + names[-1] + "?"
        if len(question) > 220:
            return False
        # Character counts may require blocking reads. A cancelled request
        # must not leave a new question behind once those reads finish.
        self.alive()
        if choice.turn != self.turn or look.replaced or self.touched > look.at:
            raise Stopped
        choice.at = time.monotonic()
        self.field_turn = choice
        self.say(question)
        self.engage()
        return True

    def answer_field(self, talk, prior):
        """A label can answer a pending question. Only a verified edit can be repeated."""
        if prior.turn != self.turn:
            raise Stopped
        if prior.source:
            match = re.fullmatch(r"(?:now )?put (?:the )?same text (?:in|into) (?:the )?(.+?) field", norm(talk.text))
            if not match:
                return False
            key = match[1]
            limit = self.conf["voice"]["follow"]
        else:
            key = prior.answer(talk.text)
            limit = self.conf["behavior"]["ask_for"]
        if key not in prior.labels:
            if (not prior.source and time.monotonic() - prior.at <= limit and talk.who == prior.who
                    and not prior.repeated and norm(talk.text) not in intent.HELP
                    and not intent.DOES.match(bare(talk.text)) and not refuses(talk.text, True)
                    and (prior.mentions(talk.text) or len(key.split()) == 1)):
                self.field_turn, prior.repeated = prior, True
                self.say("I didn’t catch the field name. Please repeat just the name.")
                return True
            return False
        if (not talk.own or not talk.final or talk.did or talk.outcome or talk.who != prior.who
                or not talk.typed and talk.first < prior.at or time.monotonic() - prior.at > limit
                or self.touched > prior.at):
            raise Trouble("I need a new request for that field.")
        # Either the source or the destination can change during speech.
        self.fresh.clear()
        look = self.see(talk)
        current = self.field_context(talk, look, prior.text)
        if not current or current.page != prior.page:
            raise Trouble("The page changed. I left the fields alone.")
        target = page_field(look, key)
        if (self.field_value(look, target) != "" or prior.source
                and self.field_value(look, page_field(look, prior.source)) != prior.text):
            raise Trouble("The field contents changed. I left them alone.")
        return self.form(talk, look, "type", [(target, prior.text)])

    def edit_field(self, look, node, value, replace):
        result = self.act("type", lambda: self.hands.type(value, look, node, replace), value,
                          meta={"node": node, "replace": replace, "previous_text": field_text(look, node) if replace else None})
        if not result or result.status != "ok":
            raise Trouble(result.detail if result else "I couldn’t check the text.")

    def form(self, talk, look, kind, fields):
        """Resolve the full form first. Rematch each field after earlier inputs can change the page."""
        first = fields[0][0]
        if kind == "focus":
            result = self.act("click", lambda: self.hands.click(first, look), first["name"],
                              at=lambda: self.hands.place(first, look), meta={"node": first})
            if result and result.problem:
                raise Trouble(result.detail)
            return True
        originals = [self.field_value(look, n) for n, _ in fields]
        if None in originals:
            return False
        if kind == "read":
            if len(originals[0]) > 220 or SECRET.search(originals[0]):
                return False
            self.say(originals[0] or "The field is empty.")
            self.engage()
            return True
        bar = next((n for n in look.nodes if n.get("index") == look.typing["address_bar"]), None)
        address = field_text(look, bar)
        if not address or ("focused" in bar.get("states", ()) and not selected_file(look, bar, address)):
            return False

        written = []

        def checked(current, node, expected):
            # A page can keep what was entered in its address. It is the same
            # page as long as all of that is still in its fields.
            held = bool(written) and all(self.field_value(current, rematch(n, current)) == v for n, v in written)
            if self.touched > look.at:
                raise Trouble("You took over, so I stopped editing the page.")
            field = page_field(current, norm(node["name"]))
            if (not field or rematch(node, current) is not field or not same_address(look, current, held)
                    or self.field_value(current, field) != expected):
                raise Trouble("The page or field changed. I stopped there.")
            return field

        for (node, value), old in zip(fields, originals):
            current = self.see(talk)
            field = checked(current, node, old)
            if old != value:
                self.edit_field(current, field, value, bool(old))
                written.append((node, value))
        # Later inputs can reset an earlier field, or navigate away.
        final = self.see(talk)
        for node, value in fields:
            checked(final, node, value)
        if len(fields) == 1 and originals[0] != fields[0][1]:
            self.alive()
            self.field_turn = self.field_context(talk, final, fields[0][1], norm(fields[0][0]["name"]))
        return True

    def local(self, talk, text):
        """Resolve a complete request against the current window without a planning turn."""
        if not talk.final or not talk.own or talk.did or talk.outcome or talk.pending_edits or talk.unchecked_edit:
            return False
        h = self.hands
        certain = talk.direct or not talk.doubt

        def resolve(look):
            answer = button_list(text, look)
            form = form_request(text, look) if certain else None
            edit = literal_edit(text, look, h.desk) if not answer and certain and not form else None
            select = (norm(text) in ("select all", "select all text", "select all the text")
                      and certain and selection_target(look)
                      and not any("select all" in norm(n.get("name") or "") for n in look.nodes if n.get("role") in CLICKABLE))
            aims = [n for n, _ in form[1]] if form else [edit.field] if edit else [selection_target(look)] if select else []
            kind = "answer" if answer else form[0] if form else "edit" if edit else "select"
            return answer, form, edit, select, (kind, [(n.get("object_ref"), self.field_value(look, n)) for n in aims])

        look = self.see(talk)
        answer, form, edit, select, aim = resolve(look)
        if not answer and not edit and not select and not form:
            return False
        if not self.planner.needed(text, True, False, talk, []):
            self.held(text)
            return True
        self.alive()
        if not self.fresh.is_set() or h.look_now is not look or look.replaced or look.stale:
            # A counter or a clock in the title is not another window. Only go
            # on when the words still mean the same control on this page, with the same text.
            was, look = look, self.see(talk)
            answer, form, edit, select, now = resolve(look)
            if (self.touched > was.at or not was.win or (look.win or {}).get("id") != was.win.get("id") or now != aim or not all(ref and value is not None for ref, value in now[1])
                    or was.typing.get("address_bar") is not None and not same_address(was, look)):
                raise Trouble("The window changed. I left it alone.")
        stays(look.win, h.desk)
        if answer:
            self.say(answer)
            self.engage()
            return True
        if select:
            self.perform(intent.Act("key", keys=(intent.CMD, "a")), look)
            return True
        if form:
            return self.form(talk, look, *form)
        node, value, save = edit.field, edit.value, edit.save
        self.edit_field(look, node, value, edit.replace)
        if save:
            current = self.see(talk)
            if self.touched > look.at:
                raise Trouble("You took over. I stopped before saving.")
            if isinstance(save, EditorDocument):
                updated = editor_document(current)
                if not updated or updated.identity != save.identity or updated.value != value:
                    raise Trouble("The document changed. I stopped before saving.")
                if updated.modified:
                    self.perform(intent.Act("key", keys=(intent.CMD, "s")), current)
                elif save.modified or value != save.value:
                    raise Trouble("The editor didn’t mark the change. I couldn’t confirm a save.")
            else:
                if (current.win != look.win or rematch(save, current) is not current.find("Save")
                        or field_text(current, rematch(node, current)) != value):
                    raise Trouble("The field or Save button changed. I stopped before saving.")
                self.perform(intent.Act("click", save["name"]), current)
        if edit.scroll:
            current = self.see(talk)
            bar = vertical_bar(current)
            if (self.touched > look.at or current.win != look.win or not bar or "sensitive" not in bar["states"]
                    or rematch(vertical_bar(look), current) is not bar
                    or field_text(current, rematch(node, current)) != value):
                raise Trouble("The window changed. I stopped before scrolling.")
            self.perform(intent.Act("scroll", edit.scroll), current)
        return True

    def finish(self, talk, intent):
        """The utterance is over: do what is left of it, then give the planner the rest."""
        self.typed = False
        text = talk.text
        prior, self.field_turn = self.field_turn, None
        if prior and self.answer_field(talk, prior):
            return
        if undo.is_undo_intent(text):
            if not getattr(talk, "own", True):
                self.say("Only you can undo recent actions.")
                return
            if self.undo.can_undo():
                self.perform_undo()
                return
            if not undo.is_plain_undo(text):
                self.say("There is nothing recent to undo.")
                return
        for _ in range(20):
            # Opening an installed app waits for a matching foreground event.
            # Only a following clause needs the new window's controls.
            world = World(self.hands.apps)
            if not intent.launches(text, world):
                world = self.world(self.see(talk))
            acts, rest = intent.feed(text, True, world)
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
                if not intent.done and self.local(talk, rest):
                    return
                head = HEAD.match(rest)
                if head and not head[2].strip(" .,") or norm(rest) in ("open the", "click the", "go to the", "click on the"):
                    self.carry, self.whose, self.keep, self.short = rest.rstrip(" .,"), talk.who, time.monotonic() + 12, False
                    return
                if WHERE_ONLY.fullmatch(norm(rest)):
                    self.carry, self.whose, self.keep, self.short = rest.rstrip(" .,") + ":", talk.who, time.monotonic() + 12, False
                    self.say("What should I type?")
                    return
                if not talk.typed and gsr is not None and head and norm(head[1]) in ("type", "dictate") and head[2].strip(" .,"):
                    cleaned_body = self.clean_dictation(head[2].strip(), self.hands.look_now)
                    if cleaned_body and cleaned_body != head[2].strip():
                        retry = Intent()
                        r_acts, r_rest = retry.feed(f"{head[1]} {cleaned_body}", True, self.world(self.see(talk)))
                        if len(r_acts) == 1 and r_acts[0].kind == "type" and not r_rest:
                            self.perform(r_acts[0], already_cleaned=True)
                            return
                self.think(talk, lambda _, rest=rest: rest)
                return
            if not acts or not intent.left(text):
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
        self.prepare_view()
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
                    result = talk.outcome
                    if result and result.problem:
                        end = result.detail
                    elif talk.unchecked_edit:
                        end = "Text sent. I couldn’t verify the field."
                    elif talk.pending_edits:
                        end = "I didn’t enter the text."
                    elif result and result.status == "submitted":
                        end = "Input sent. I couldn’t verify the result."
                    elif result and result.status == "changed":
                        end = "The window changed. I couldn’t verify the result."
                    else:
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
        in_undo = getattr(getattr(self, "mine", None), "in_undo", False)
        if self.report is not None and text and not in_undo:
            self.report.append(text)
        if self.conf["orb"]["captions"] and not self.holding:
            self.hush, self.showing = time.monotonic() + 1, False
            if not in_undo:
                log("note", text=text)
            self.shell.send(t="say", text=short or (text if len(text) < 90 else text[:88] + "…"), ms=ms)

    def waiting(self, why):
        """Why nothing happens yet. It goes by itself, never covers an answer, and is no result for another agent."""
        if self.conf["orb"]["captions"] and not self.holding and time.monotonic() >= self.said_until:
            log("waiting", text=why)
            self.hush, self.showing = time.monotonic() + 1, False
            self.shell.send(t="say", text=why, ms=8000)

    def say(self, text):
        if self.holding:
            self.late = text
            return
        if self.report is not None:
            self.report.append(f"Told the user: {text}")
        log("say", text=text)
        self.hush, self.showing, self.told = time.monotonic() + 1, False, True
        ms = max(2200, 60 * len(text))
        self.said_until = time.monotonic() + ms / 1000
        self.shell.send(t="say", text=text, ms=ms)

    def stop(self):
        self.field_turn = None
        if (not self.busy or self.glancing) and self.jobs.empty():
            # Nothing is under way, so it is about what stays: the waiting and the drawings.
            with self._watch_lock():
                self.watches.clear()
            self.clear()
        self._cancel_settling()
        self.turn += 1
        self.rest = getattr(self, "rest", 0) + 1
        self.typed = False
        self.acted = self.took = -math.inf
        self.lost = ("", 0.0)
        self.unread, self.later = None, []
        self.intent, self.heard, self.carry, self.talk, self.deaf = Intent(), "", "", Talk(), True
        log("stop")
        self.light, self.shown, self.showing, self.said_until = None, "", False, 0.0
        with self._watch_lock():
            has_watches = bool(self.watches)
        self.shell.send(t="state", state="muted" if self.muted or not self.hears else "watching" if has_watches else "listening")
        self.shell.send(t="say", text="")

    def ears(self, conf, gen=None):
        with self._ear_lock():
            if getattr(self, "_shut_down", False) or getattr(self, "muted", False) or (gen is not None and gen != getattr(self, "_ear_gen", 0)):
                return
        try:
            proc = subprocess.Popen(
                [VOICE, here / "ears.py", json.dumps(settings.listener(conf))], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
            )
        except OSError:
            self.events.put({"t": "error", "text": "The voice part is not installed, so I can’t hear you. Run softfall setup, or click the orb to type."})
            return
        with self._ear_lock():
            if getattr(self, "_shut_down", False) or getattr(self, "muted", False) or (gen is not None and gen != getattr(self, "_ear_gen", 0)):
                stale = True
            else:
                self.ear = proc
                stale = False
        if stale:
            self._reap_ear(proc)
            return
        told = False
        try:
            for line in proc.stdout:
                if proc is not self.ear:
                    return
                self.events.put(json.loads(line))
                told = '"t": "error"' in line
            if not told and proc is self.ear:
                self.events.put({"t": "error", "text": "I can’t hear you. Click the orb to type."})
        except (OSError, ValueError, RuntimeError):
            pass
        finally:
            with self._ear_lock():
                if self.ear is proc:
                    self.ear = None
            self._reap_ear(proc)

    # ---- another speech model

    def reading(self, last=None):
        """Have it ready before the first sentence. It takes seconds to start."""
        if last:
            if hasattr(last, "closed"):
                with contextlib.suppress(Exception):
                    last.closed = True
            threading.Thread(target=last.close, daemon=True).start()
        if reader := self.reader:
            with contextlib.suppress(Trouble), reader.lock:
                reader.ready()

    def matters(self, text, who):
        """Is it worth reading again? Plain orders, answers and stops are clear already, and talk that is not for Softfall stays here."""
        raw = gate.named(text)
        whole = f"{self.carry} {raw}".strip()
        if not raw or who == "" or self.deaf or self.asked or self.holding or (self.talk.planned and not self.talk.speculative) or any(a.kind == "type" for a in self.intent.done):
            return False
        if bare(raw) in NOW or bare(raw) in STOP or norm(raw) in CLOSE or self.whole(raw) or self.whole(whole):
            return False
        return bool(self.sure_of(whole)[0])

    def sure_of(self, whole):
        """How surely these words are for Softfall, as heard here, and whether they name it. A pause in other talk does not make what follows a request."""
        engaged = self.engaged()
        level = max(int(engaged), gate.for_me(whole, self.conf["voice"]["attention"], engaged), 1 if self.carry and not self.stray or gate.NAME.match(whole.removeprefix(self.carry).strip()) else 0)
        return level, engaged or bool(gate.NAME.search(whole))

    def check_during_pause(self, talk, text):
        """Use the recognizer's trailing silence for a text-only OpenCode decision."""
        conf = self.conf
        if (talk is not self.talk or talk.text != text or talk.who != self.who
                or self.busy or not self.jobs.empty() or not conf["behavior"]["start_early"]
                or self.reader or self.carry or self.intent.done or self.intent.held or talk.planned or talk.direct
                or talk.early_check or getattr(self.decider.model, "kind", None) != "opencode"):
            return
        if (HANGING.search(text) or dangles(text) or WRITE.search(text)
                or gate.certain(text, conf["voice"]["attention"]) or not self.matters(text, talk.who)):
            return
        check = talk.early_check = decide.SpeechCheck(text, talk.who, conf)

        def current():
            self.alive()
            if (talk.early_check is not check or not check.matches(talk.text, talk.who, self.conf)
                    or talk.direct or talk.planned or self.asked or self.holding):
                raise Stopped

        def run():
            current()
            if talk.final:
                return  # the ordinary final request is already queued
            try:
                passed = self.decider.ask(f"SPEECH THAT ENDED: {text}", current, preview=True)
            except Trouble as err:
                current()
                if talk.final:
                    # The real request waited for this check. Don't spend its timeout twice.
                    check.error = str(err)
                return
            current()
            check.passed = passed

        self.do(run, talk)

    def reread(self, e, sound):
        # What was decided here stands, however the other model spells the name.
        spec_talk = self.talk if self.talk.speculative and self.talk.planned else None
        self.unread = mine = {
            **e,
            "vouched": self.sure_of(f"{self.carry} {gate.named(e['text'])}".strip()),
            "speculative": bool(spec_talk),
            "speculative_talk": spec_talk,
            "prior_carry": self.carry,
            "spec_began": getattr(spec_talk, "began", None) if spec_talk else None,
        }
        hints = self.selected_hints(e["text"])
        reader, end = self.reader, time.monotonic() + self.conf["speech"]["wait"]
        self.shell.send(t="state", state="thinking") if not self.busy else None

        def alive():
            if self.unread is not mine or getattr(reader, "closed", False) is True:
                raise Trouble("Nobody waits for it any more.")
            if time.monotonic() > end:
                raise Trouble("The speech model took too long, so I went by what this computer heard.")

        def job():
            began, text, why = time.monotonic(), "", ""
            try:
                text = speech.sane(_call_reader(reader, sound, alive, hints), e["text"])
            except Trouble as err:
                why = str(err)
            except Exception:
                why = "The speech model answered in a way I don’t know."
                log("crash", error=traceback.format_exc())
            log("reread", heard=e["text"], text=text, why=why, ms=round(1000 * (time.monotonic() - began)))
            self.events.put({"t": "read", "mine": mine, "event": {**e, "text": text or e["text"]}, "why": why, "since": began})
            with contextlib.suppress(Trouble), reader.lock:
                if reader is self.reader and getattr(reader, "closed", False) is not True:
                    reader.ready()

        threading.Thread(target=job, daemon=True).start()

    def was_read(self, e):
        if e["mine"] is not self.unread:
            return  # stopped meanwhile
        later, self.unread, self.later = self.later, None, []
        if e["why"] and not self.misread:
            self.say(e["why"])
        self.misread = bool(e["why"])
        clear_spec_talk = None
        if e["mine"].get("speculative"):
            spec_talk = e["mine"].get("speculative_talk")
            if spec_talk is self.talk and self.talk.planned:
                if _transcript_diverged(e["mine"]["text"], e["event"]["text"]):
                    # Reread materially changed the command: cancel speculative turn, revert speculative nav, and replan fresh.
                    self.turn += 1
                    prior_carry = e["mine"].get("prior_carry", "")
                    spec_began = e["mine"].get("spec_began") or 0.0
                    self.intent, self.carry, self.talk = Intent(), prior_carry, Talk()
                    self.awaits = False
                    top = self.undo.peek() if hasattr(self, "undo") else None
                    if top and top.get("kind") in ("window", "scroll") and (not spec_began or top.get("at", 0.0) >= spec_began):
                        self.do(self.perform_undo)
                else:
                    # Keep speculative=True until self.take() updates talk.text/talk.final to prevent stale-text wakeups.
                    clear_spec_talk = spec_talk
        elif not self.intent.begins(f"{self.carry} {gate.named(e['event']['text'])}"):
            e["event"]["text"] = e["mine"]["text"]  # its beginning is done already, and this one reads another beginning
        self.ago, self.vouched = time.monotonic() - e["since"], e["mine"]["vouched"]  # the pause after the sentence is partly over
        try:
            self.take({k: v for k, v in e["event"].items() if k not in ("vouched", "speculative", "speculative_talk", "prior_carry", "spec_began")})
        finally:
            if clear_spec_talk is not None and clear_spec_talk.final:
                clear_spec_talk.speculative = False
            self.ago, self.vouched = 0.0, (0, False)
        for one in later:
            self.take(one)

    def meanwhile(self, e, sound):
        """While another model reads a sentence, what follows waits its turn. Only an answer to what is on screen cannot wait."""
        kind, text, who = e["t"], gate.named(e.get("text", "")), e.get("who")
        if kind == "speech":
            self.spoke = e.get("at", time.monotonic())
        working = kind == "final" or self.holding or not self.talk.reading and (self.busy and not self.glancing or not self.jobs.empty())
        if kind in ("partial", "final") and who != "" and (working and bare(text) in NOW or self.holding and refuses(text, kind == "final")):
            self.stop()
            return
        if self.asked and self.spoke > self.asked and who != "":
            if kind == "partial":
                self.heard = text  # the question stays while somebody answers it
            elif kind == "final" and self.agreed(text):
                began = max((i for i, x in enumerate(self.later) if x["t"] == "speech"), default=len(self.later))
                self.later = self.later[:began] + [x for x in self.later[began:] if x["t"] not in ("speech", "partial")]
                self.hear(e["text"], True, who, shortened=e.get("segmented", False))
                return
        self.later.append(e | ({"sound": sound} if sound else {}))

    def agreed(self, raw):
        """Is this the yes that the question on screen asks for?"""
        safe = norm(self.conf["behavior"]["safe_word"])
        if safe:
            return bool(re.fullmatch(rf"(?:(?:yes|yeah) )?{re.escape(safe)}(?: please)?", norm(raw)))
        return self.ordinary_reply(raw)

    def ordinary_reply(self, raw):
        app = (self.hands.desk.get("focus") or {}).get("app", "") if self.close_target else ""
        return agrees(raw, self.wanted, self.close_target, app)

    def stdin(self):
        for line in sys.stdin:
            self.events.put(json.loads(line))
        self.events.put({"t": "bye"})

    def whole(self, text, *, ends_edit=False):
        """Is this all there is to a plain order, with nothing left for the planner?"""
        if undo.is_undo_intent(text) and self.undo.can_undo():
            return not ends_edit
        intent = Intent()
        acts, rest = intent.feed(text, True, self.world() if self.fresh.is_set() else World(self.hands.apps))
        if ends_edit and not (len(acts) == 2 and acts[0].kind == "type" and acts[1].kind in ("click", "key", "scroll")):
            return False
        return bool(acts) and not rest and not intent.left(text)

    def settle(self, wait, rest=None):
        """Come back to the waiting words after that time, unless there is new speech."""
        with self._settle_lock():
            if timer := getattr(self, "settling", None):
                timer.cancel()
            if getattr(self, "_shut_down", False):
                self.settling = None
                return
            self.settling = threading.Timer(max(0.0, wait), self.events.put, [{"t": "settle", "rest": self.rest if rest is None else rest}])
            self.settling.start()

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

    def unfinished(self, text, settled, over, who, pause_ms=None, fast_final=False, command_end=False):
        """Was that only a pause? The voice says so when it stays up, and so does a sentence that hangs.

        Dictation gets a moment in any case: what is clear may be typed meanwhile, but nothing is sent.
        So does any other request, for a shorter time, except a plain order that is whole. Many people pause
        after words that sound finished: "find the message from Dana ... about the meeting".
        """
        if settled or not text or who == "":
            return False
        if (self.field_turn and self.field_turn.who == who and self.field_turn.mentions(text)
                and time.monotonic() - self.field_turn.at <= self.conf["behavior"]["ask_for"]
                and over is not None and over >= 0.85):
            return False  # a field choice gets an answer or a clarification, never a dictation timer
        hangs = bool(HANGING.search(text)) or dangles(text) or over is not None and over < 0.5
        writes = len(text.split()) >= 5 and WRITE.search(text) and not SEND.search(text)
        short, mine = not hangs and not writes, max(self.talk.sure, gate.for_me(text, self.conf["voice"]["attention"], self.engaged()))
        if short and (self.conf["voice"]["write_pause"] <= 0 or not mine or self.whole(text)):
            return False
        # A complete follow-up action closes the text. The input can already run
        # at this point. Keeping it as dictation absorbs the next independent order.
        if (writes and not hangs and mine and (fast_final or command_end) and pause_ms is not None and pause_ms >= 280
                and over is not None and over >= 0.85 and self.whole(text, ends_edit=True)):
            return False
        base_wait = max(0.0, self.conf["voice"]["write_pause"] * (2 if hangs else 1 if writes else 0.5) - self.ago)
        # Dual-mode EoT: short imperatives with high turn-end confidence fire in <300ms without cutting off dictation.
        complete = short and mine and pause_ms is not None and over is not None and over >= 0.85
        # A concrete edit ending in Save has a definite boundary, even when
        # the last syllable is too level for a fast prosodic endpoint.
        if complete and (not fast_final or command_end) and len(text.split()) > 5:
            look = self.hands.look_now
            edit = self.fresh.is_set() and literal_edit(text, look, self.hands.desk)
            complete = bool(edit and (edit.save or edit.scroll) or self.fresh.is_set() and form_request(text, look))
            # The listener confirmed the boundary twice and the entire edit
            # resolves here. A second timer can absorb the next instruction.
            if complete and command_end:
                return False
        if complete:
            already = max(0.0, float(pause_ms) / 1000.0)
            # The turn detector already waited in silence. Longer imperatives still get the full
            # ordinary pause, counted from the end of speech. Dictation keeps its separate grace.
            target = 0.28 if len(text.split()) <= 5 else base_wait
            if already >= target:
                return False
            wait = max(0.0, min(base_wait, target - already))
        else:
            wait = base_wait
        self.clear_now = gate.clear(text)
        self.short, self.stray, self.awaits = short, not mine, mine == 2
        if mine == 2 and not self.busy:
            self.shell.send(t="state", state="thinking")  # Esc ends it from here on
        self.carry, self.rest, self.whose, self.keep = text, self.rest + 1, who, time.monotonic() + 60
        self.since = time.monotonic()
        self.talk.update(text, False)  # the planner must not take the words before these for all of it
        self.talk.paused = True
        # If the pause will outlast the recognizer's deadline, the planner
        # can already work with these words as a partial request.
        if self.since + wait >= self.talk.final_due:
            self.talk.final_due = 0.0
        log("pause", text=text, over=over, wait=wait)
        self.settle(wait)
        return True

    def hear(self, text, final, who=None, typed=False, settled=False, over=None, pause_ms=None, fast_final=False, command_end=False, shortened=False):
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
            self.whose is not None and who != self.whose
            or final and not self.talk.planned and (
                not self.intent.done and ((self.stray or not WRITE.search(self.carry)) and gate.NAME.match(text) or self.short and self.whole(text))
                or self.intent.done and self.intent.done[-1].kind in ("click", "key") and not self.intent.left(self.carry) and WRITE.match(text)
            )
        ):
            # Somebody else speaks, or a new order follows: the words before were all of it.
            self.hear("", True, self.whose, settled=True)
            self.talk.first = self.spoke
        self.talk.sure, self.talk.direct = max(self.talk.sure, sure), self.talk.direct or direct
        working = self.busy and not self.glancing or not self.jobs.empty()
        is_idle_undo = (
            final
            and not working
            and not self.holding
            and not self.asked
            and not self.carry
            and undo.is_undo_intent(raw)
            and hasattr(self, "undo")
            and self.undo.can_undo()
        )
        # A short spoken "stop" can acquire a past-tense ending. Only act on
        # the whole isolated word during work, never on a fragment of speech.
        stopped = not typed and not self.carry and (working or self.holding) and norm(raw) == "stopped"
        if self.holding and refuses(raw, final):
            self.stop()
            return
        if final and not is_idle_undo and (stopped or bare(raw) in NOW or (
                self.carry and not self.asked and bare(raw) in STOP and not WRITE.search(self.carry))):
            if bare(raw) == "stop watching":
                with self._watch_lock():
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
        if final and not typed and not self.asked and self.unfinished(
                text, settled, over, who, pause_ms=pause_ms, fast_final=fast_final, command_end=command_end):
            final = False
        self.heard = "" if final else text
        working = not self.talk.reading and (self.busy and not self.glancing or not self.jobs.empty())
        # Before the sentence is over, "stop" may still become "stop the timer". While something runs it cannot wait for that.
        if (working or self.holding) and bare(raw) in NOW or self.holding and refuses(text) or (
            working and re.search(r"[.,;!?]\s+(?:no,?\s+)?(?:stop|cancel|never ?mind)[.!]?$", text, re.IGNORECASE)
        ):
            self.stop()
            return
        # A yes counts only as the whole sentence, begun after the question, from somebody it may listen to.
        # Any other single word, such as "yeah", settles nothing: the question stays.
        safe = norm(self.conf["behavior"]["safe_word"])
        matches = self.asked and final and self.agreed(raw)
        # An endpoint already in flight when the prompt appeared, or a restarted
        # listener, cannot give permission from shortened audio.
        yes = matches and not shortened and who != "" and (typed or self.spoke > self.asked)
        needs_word = self.asked and final and safe and not matches and self.ordinary_reply(raw)
        if self.asked and final and (matches or len(norm(raw).split()) < 2 or needs_word):
            self.heard = ""
            if self.carry:
                self.talk.update(self.carry, False)  # a request that waits for its end is no part of the answer
                self.settle(0.5)
            else:
                self.intent, self.talk = Intent(), Talk()
            log("yes" if yes else "unclear", text=raw)
            if yes:
                self.answer = True
            elif self.holding:
                hint = "I didn’t recognize this voice." if who == "" else "I didn’t catch that."
                reply = "your safe word" if safe else f"“{self.wanted}”"
                message = f"{hint} Say {reply} or “no”."
                if needs_word and who != "":
                    message = "I heard you. Say your safe word to confirm or “no” to cancel."
                left = max(2.0, self.conf["behavior"]["ask_for"]) - (time.monotonic() - self.asked)
                if left > 0:
                    self.shell.send(t="say", text=message, ms=max(1, round(left * 1000)))
            return
        talk, engaged = self.talk, self.engaged()
        prior = talk.text if talk.who == who else ""
        if talk.who != who:
            talk.early_check = None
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
                self.shutdown()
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
        # For direct spoken dictation with GSR enabled, show live partials in the orb caption and commit clean GSR text on utterance end.
        dictation_gsr = (
            gsr is not None
            and not typed
            and (m := HEAD.match(text)) is not None
            and norm(m[1]) in ("type", "dictate")
            and not FORM.search(m[2])
        )
        # With another speech model, speculate only on high-confidence safe reversible navigation actions (open, scroll).
        can_early = not self.reader or (
            sure == 2
            and (talk.direct or gate.certain(text, self.conf["voice"]["attention"]))
            and _speculative_safe_prefix(text, self.world())
        )
        # A continuation or a rewritten prefix can change the whole request.
        # An explicit wake name still lets a clear first partial start work.
        if (not acts and not dictation_gsr and sure == 2 and not talk.broke and can_early
                and self.conf["behavior"]["start_early"] and self.fresh.is_set()
                and (ended or not prior and gate.NAME.search(text) or prior and norm(text).startswith(norm(prior)))
                and now.beyond(text, self.world())):
            talk.planned = True
            talk.speculative = bool(self.reader)
            talk.doubt = not talk.direct and not gate.certain(text, self.conf["voice"]["attention"])
            talk.intent = now
            self.do(lambda: self.begin(talk, now.left), talk)

    def run(self):
        self.events = queue.Queue()
        self.conf = settings.DEFAULTS
        self.start()
        self._work_thread = threading.Thread(target=self.work, daemon=True)
        self._work_thread.start()
        for target in (self.stdin, self.watch):
            threading.Thread(target=target, daemon=True).start()
        self.hands.watch(self.events.put)
        try:
            while (e := self.events.get())["t"] != "bye":
                try:
                    self.take(e)
                except Exception:
                    log("crash", error=traceback.format_exc())
                    traceback.print_exc()
                    self.stop()
        finally:
            self.shutdown()

    def keep_marks(self, desk):
        """A mark on a window that moved, changed its page or went behind another would point at nothing."""
        focus = desk["focus"]
        now = (focus["id"], focus["title"], *(focus[k] for k in "xywh")) if focus else None
        kept = [m for m in self.marks if not m[1] or m[1] == now]
        if len(kept) != len(self.marks):
            self.marks = kept
            self.draw()

    def take(self, e):
        if e["t"] == "speech":
            self.speaking = time.monotonic()
        elif e["t"] in ("final", "ready", "error"):
            self.speaking = None
            if e["t"] == "final":
                self.closed = e.get("at", time.monotonic())  # when it was said, not when it was read
        elif (e["t"] == "partial" and e.get("who") == "" and self.speaking is not None
                and time.monotonic() - self.speaking > 2):
            self.speaking = None  # long enough to know that it is somebody else
        if self.holding:
            if e["t"] == "speech":
                self.replying = True
            elif e["t"] == "level" and (e["v"] > 0 or e.get("audible")):
                self.last_sound = e.get("at", time.monotonic())
            elif e["t"] == "final":
                # Process a refusal before releasing the worker to act.
                try:
                    return self.handle(e)
                finally:
                    self.replying, self.last_sound = False, 0.0
        return self.handle(e)

    def handle(self, e):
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
                self.typed = False
                own = self.hands.awaited(e["focus"])
                self.came = (None, 0.0) if own or now - self.touched < 1.5 else (e["focus"]["id"], now)
                if own:
                    self.hands.front = e["focus"]
            elif not e["focus"] or (was and (was["id"], was["title"]) != (e["focus"]["id"], e["focus"]["title"])):
                self.typed = False
            self.hands.set_desk(e)
            self.keep_marks(e)
            if self.busy and self.light:
                self.lit(e["focus"])
            # A new title in the same window is a new page or tab.
            if not e["focus"] or not was or any(was.get(k) != e["focus"].get(k) for k in ("id", "title", "x", "y", "w", "h")):
                self.invalidate_view()
                # Prime a newly focused window. A changing badge or title can
                # otherwise queue full reads indefinitely while nobody speaks.
                if e["focus"] and not self.busy and (not was or was["id"] != e["focus"]["id"]):
                    self.do(lambda talk=self.talk: self.see(talk))  # a busy worker refreshes before planning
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
            if self.carry and self.short and self.talk.segmented and not self.asked:
                # The final decode can differ from the last preview. The next
                # utterance must not be appended to a live planning request.
                self.hear("", True, self.whose, settled=True)
            self.talk.segmented = False
            self.talk.paused = False
            self.talk.early_check = None
            self.talk.last_partial = None
            self.talk.final_due = 0.0
            self.deaf, self.spoke, self.rest = False, e.get("at", time.monotonic()), self.rest + 1  # when it was said, which may be a while ago
            self.talk.first = self.talk.first if self.talk.text else self.spoke
            self.shell.send(t="state", state="hearing") if not self.busy else None
            if not self.busy:
                self.prepare_view()
            if not self.busy and not self.fresh.is_set():
                self.prefetch(self.talk)
            elif self.fresh.is_set():
                self.harvest_hints(self.hands.look_now)
        elif kind == "partial":
            talk, text, over = self.talk, e["text"], e.get("over")
            self.who = e.get("who", self.who)
            partial = (text, self.who)
            stable = talk.last_partial == partial
            talk.last_partial = partial
            quiet = e.get("quiet") or ("over" in e and e.get("pause_ms"))
            # Keep the first deadline for one pause. Buffered frames can
            # shorten later estimates or change the score without new speech.
            if not stable or not quiet or self.who == "":
                talk.final_due = 0.0
                talk.early_check = None
            if not talk.final_due and self.who != "":
                talk.final_due = e.get("final_due", 0.0)
            # Before the first turn poll, use only a stable transcript or a complete question.
            ending = (stable or text.endswith(("?", "؟", "？"))) if over is None else over >= 0.85
            self.hear(text, False, self.who)
            if self.who != "" and quiet and ending:
                self.check_during_pause(talk, text)
        elif kind == "again":
            self.hear(self.heard.removeprefix(self.carry).strip(), False, self.who)
        elif kind == "settle":
            if e["rest"] == self.rest and self.carry and self.asked:
                self.settle(0.5)  # first the question on screen
            elif e["rest"] == self.rest and self.carry:
                self.hear("", True, self.whose, settled=True)
        elif kind == "final":
            if not e["text"].strip() and not self.carry and not self.talk.planned and not self.intent.done:
                # Talk.update normally retains the last partial for an empty
                # update. Here the recognizer has withdrawn those words.
                self.talk.early_check = None
                self.talk.text = ""
            if e["text"] and e.get("who") != "":
                self.who = e.get("who")
            self.talk.segmented = bool(e.get("segmented") and (e.get("over") or 0) >= 0.85)
            self.hear(e["text"], True, e.get("who"), over=e.get("over"), pause_ms=e.get("pause_ms"),
                      fast_final=bool((e.get("prosody") or {}).get("fast_final")), command_end=e.get("command_end", False), shortened=e.get("segmented", False))
        elif kind == "text":
            self.yielded = True
            self.typed = False
            # Typing the request is not a takeover either.
            self.opened, self.touched, self.deaf = time.monotonic() - 1.0, 0.0, False
            if self.talk.text or self.unread:
                self.drop()  # half a sentence they said before
            self.talk.first = time.monotonic()
            self.prepare_view()
            self.hear(e["text"], True, typed=True)
        elif kind == "request":
            self.typed = False
            self.request(e["id"], e["text"])
        elif kind == "user":
            self.field_turn = None
            self.invalidate_view()
            # A click which opened the orb is not a takeover.
            if self.holding or time.monotonic() - self.opened > 1.5:
                self.touched = time.monotonic()
                self.typed = False
        elif kind == "stop" or kind == "escape" and (self.busy or self.holding or self.carry or self.talk.text or self.unread or self.field_turn):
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
