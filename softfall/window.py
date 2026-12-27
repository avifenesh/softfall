"""The settings window. It edits settings.toml, and an open orb follows at once."""

import contextlib
import json
import math
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

import decide
import doctor
import drop
import models
import settings
import speech
from planner import attempt

here = Path(__file__).resolve().parent
VOICE = Path.home() / ".local/share/softfall/voice/bin/python"
PLANNERS = {
    "claude": ("Claude", "your Claude Code login"), "codex": ("ChatGPT", "your Codex login"), "opencode": ("OpenCode", "its own login"),
    "pi": ("Pi", "its own login"), "local": ("Local model", "a server on this computer"), "harness": ("Another agent", "any that speaks ACP"),
    "openai": ("OpenAI API", f"or {len(settings.APIS) - 1} services like it"), "anthropic": ("Anthropic API", f"or {len(settings.MESSAGES) - 1} services like it"),
}
SPEAKERS = {
    "here": ("This computer", "nothing leaves it"), "codex": ("ChatGPT", "your Codex login"), "gemini": ("Google", "your Antigravity login"),
    "openai": ("A speech service", "with a key, or your own server"), "harness": ("Another agent", "one that takes sound"),
}
ICONS = {"planner": "starred", "voice": "audio-input-microphone", "acting": "input-mouse", "you": "avatar-default", "orb": "display-brightness", "checkup": "object-select"}
EFFORTS = {"": "Its default", "none": "Off", "off": "Off", "minimal": "Minimal", "low": "Low", "medium": "Medium", "high": "High", "xhigh": "Extra high", "max": "Max"}
READ = "“The lake was calm this morning, and a thin mist lay over the water. Two boats drifted near the old pier, and somebody was whistling a song I half remembered.”"
CSS = """
window { background: @ground@; color: @ink@; font-family: "Inter", "Adwaita Sans", sans-serif; font-size: 14px; }
.rail { background: @rail@; padding: 18px 14px; }
.brand { font-size: 19px; font-weight: 650; letter-spacing: -0.4px; }
.quiet { color: @quiet@; font-size: 13px; font-weight: 400; }
.tab { background: none; border: none; box-shadow: none; border-radius: 11px; padding: 10px 14px; font-weight: 550; color: @quiet@; }
.tab:hover { background: @lift@; }
.tab:checked { background: @tab@; color: @ink@; }
.page { padding: 6px 40px 40px 40px; }
.title { font-size: 27px; font-weight: 650; letter-spacing: -0.7px; margin-bottom: 4px; }
.group { font-size: 13px; font-weight: 600; color: @accent@; margin-top: 26px; margin-bottom: 4px; }
.name { font-weight: 550; }
.row { padding: 13px 0; border-bottom: 1px solid @line@; }
.tile { background: @lift@; border: 1.5px solid transparent; box-shadow: none; border-radius: 15px; padding: 13px 15px; color: @ink@; }
.tile:hover { border-color: @line@; }
.tile:checked { border-color: @accent@; background: @glow@; }
entry, passwordentry, dropdown > button, .plain { background: @lift@; border: 1.5px solid transparent; box-shadow: none; outline: none; border-radius: 11px;
  padding: 7px 12px; min-height: 22px; color: @ink@; font-weight: 500; }
entry:focus-within, passwordentry:focus-within { border-color: @accent@; }
button:focus-visible, dropdown > button:focus-visible, switch:focus-visible { outline: 2px solid @accent@; outline-offset: 2px; }
.plain:hover, dropdown > button:hover { background: @line@; }
.main { background: @accent@; color: @onaccent@; font-weight: 600; }
.writing { background: @lift@; border-radius: 13px; border: 1.5px solid transparent; } .writing:focus-within { border-color: @accent@; }
.writing textview, .writing text { background: none; color: @ink@; caret-color: @accent@; }
.main:hover { background: @accent@; opacity: 0.88; }
.shut { background: none; border: none; box-shadow: none; border-radius: 99px; min-width: 30px; min-height: 30px; padding: 0; color: @quiet@; }
.shut:hover { background: @lift@; }
popover > contents { background: @pop@; border: 1px solid @line@; border-radius: 14px; padding: 6px; box-shadow: 0 10px 34px rgba(0,0,0,.28); color: @ink@; }
popover listview, popover listbox { background: none; } popover row { border-radius: 9px; padding: 7px 10px; } popover row:hover, popover row:selected { background: @lift@; color: @ink@; }
switch { background: @line@; border: none; border-radius: 99px; min-width: 44px; min-height: 26px; } switch:checked { background: @accent@; }
switch > slider { background: #fff; border: none; box-shadow: 0 1px 3px rgba(0,0,0,.3); min-width: 20px; min-height: 20px; margin: 3px; border-radius: 99px; } switch > image { color: transparent; }
scale trough { background: @line@; border-radius: 9px; min-height: 4px; } scale highlight { background: @accent@; border-radius: 9px; }
scale slider { background: @accent@; border: none; box-shadow: none; min-width: 16px; min-height: 16px; border-radius: 99px; }
progressbar trough { background: @line@; border-radius: 9px; min-height: 5px; } progressbar progress { background: @accent@; border-radius: 9px; min-height: 5px; }
.warn { color: @warn@; font-size: 13px; }
.amount { color: @quiet@; font-size: 13px; font-feature-settings: "tnum"; }
.good { color: @accent@; font-size: 13px; }
.screen { background: @lift@; border: 1.5px solid @line@; border-radius: 13px; padding: 7px; }
.spot { background: none; border: none; box-shadow: none; border-radius: 9px; min-width: 44px; min-height: 28px; padding: 0; }
.spot > box { background: @line@; border-radius: 99px; min-width: 10px; min-height: 10px; }
.near { background: @lift@; border: 1.5px solid @line@; box-shadow: none; border-radius: 11px; padding: 7px 12px; min-height: 22px; font-weight: 500; color: @ink@; } .near:checked { border-color: @accent@; background: @glow@; }
.spot:hover > box { background: @quiet@; } .spot:checked > box { background: @accent@; min-width: 14px; min-height: 14px; }
.more { background: none; border: none; box-shadow: none; padding: 8px 0; margin-top: 18px; color: @quiet@; font-weight: 550; font-size: 13px; } .more:hover { color: @ink@; }
.dot { border-radius: 99px; min-width: 9px; min-height: 9px; } .dot.good { background: @accent@; } .dot.bad { background: @warn@; } .dot.note { background: @quiet@; }
.panel { background: @lift@; border-radius: 20px; padding: 20px 22px; margin-top: 20px; }
.now { font-size: 20px; font-weight: 650; letter-spacing: -0.4px; }
.tile.away .name { color: @quiet@; } .tile .dot { margin-top: 5px; }
.link { background: none; border: none; box-shadow: none; padding: 4px 0; min-height: 0; color: @accent@; font-weight: 550; font-size: 13px; } .link:hover { text-decoration: underline; }
.tab image { color: inherit; -gtk-icon-size: 16px; }
.state { font-size: 12.5px; color: @quiet@; }
.fix { background: @lift@; border-radius: 9px; padding: 7px 11px; font-size: 13px; }
"""
DARK = {"ground": "#14151b", "rail": "#0f1015", "ink": "#eef0f5", "quiet": "#9399a8", "lift": "#1f212a", "line": "#2b2e39", "pop": "#1b1d25",
        "accent": "#8fd8ff", "onaccent": "#0d2230", "glow": "#1a2831", "warn": "#ffc76b", "tab": "#1f212a"}
LIGHT = {"ground": "#fbfcfe", "rail": "#eff3f8", "ink": "#171a22", "quiet": "#5d6575", "lift": "#e9eef5", "line": "#d8dfe9", "pop": "#ffffff",
         "accent": "#0b6fa8", "onaccent": "#ffffff", "glow": "#dff0fa", "warn": "#8a5200", "tab": "#ffffff"}


def label(text, *classes, wrap=False):
    out = Gtk.Label(label=text, xalign=0, css_classes=classes)
    if wrap:
        out.set_wrap(True)
        out.set_max_width_chars(58)
    return out


def told(server):
    """What a tile says about a server."""
    n = len(server["models"])
    return "needs a key" if server["locked"] else "no model yet" if not n else server["models"][0] if n == 1 else f"{n} models"


def background(work, done):
    """Run work off the main thread, then hand its result, or its problem, to done."""
    def go():
        try:
            out = work()
        except (models.Trouble, settings.Wrong) as err:
            out = err
        except Exception as err:
            out = models.Trouble(f"That did not work: {err}")
        GLib.idle_add(done, out)

    threading.Thread(target=go, daemon=True).start()


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Softfall Settings", default_width=1000, default_height=840)
        self.css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        style = Adw.StyleManager.get_default()
        style.connect("notify::dark", self.paint)
        self.paint(style)
        try:
            self.conf, wrong = settings.load(), ""
        except settings.Wrong as err:
            self.conf, wrong = settings.DEFAULTS, str(err)
        self.servers = None  # not looked for yet
        self.mic_list, self._mic_checking, self._mic_proc, self._mic_timer, self._mic_closed = None, False, None, 0, False
        self.connect("close-request", self._stop_mic_watch)
        self.connect("destroy", self._stop_mic_watch)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=140, hexpand=True)
        rail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, css_classes=["rail"], width_request=208)
        orb = Gtk.DrawingArea(content_width=58, content_height=58, halign=Gtk.Align.START, margin_start=4)
        orb.set_draw_func(self.orb)
        orb.add_tick_callback(lambda w, _: w.queue_draw() or GLib.SOURCE_CONTINUE)
        rail.append(orb)
        rail.append(Gtk.Label(label="Softfall", xalign=0, css_classes=["brand"], margin_start=14, margin_bottom=16))
        first = None
        for key, name, build in (("planner", "Model", self.planner), ("voice", "Listening", self.voice), ("acting", "Acting", self.acting), ("you", "You", self.you), ("orb", "Orb", self.look), ("checkup", "Checkup", self.checkup)):
            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["page"])
            self.stack.add_named(Gtk.ScrolledWindow(child=Adw.Clamp(child=page, maximum_size=780, tightening_threshold=700), hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True), key)
            build(page)
            inside = Gtk.Box(spacing=11)
            inside.append(Gtk.Image(icon_name=ICONS[key] + "-symbolic"))
            inside.append(Gtk.Label(label=name, xalign=0))
            tab = Gtk.ToggleButton(child=inside, css_classes=["tab"], group=first)
            first = first or tab
            tab.update_property([Gtk.AccessibleProperty.LABEL], [name])
            tab.connect("toggled", lambda t, key=key: t.get_active() and self.turn(key))
            rail.append(tab)
        first.set_active(True)
        shut = Gtk.Button(icon_name="window-close-symbolic", css_classes=["shut"], halign=Gtk.Align.END, margin_top=12, margin_end=12, tooltip_text="Close")
        shut.connect("clicked", lambda _: self.close())
        self.warn = label(wrong, "warn", wrap=True)
        self.warn.set_margin_start(40)
        self.warn.set_visible(bool(wrong))
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        side.append(Gtk.WindowHandle(child=shut))
        side.append(self.warn)
        side.append(self.stack)
        body = Gtk.Box()
        body.append(Gtk.WindowHandle(child=rail))
        body.append(side)
        self.set_content(body)

    def paint(self, style, *_):
        css = CSS
        for name, color in (DARK if style.get_dark() else LIGHT).items():
            css = css.replace(f"@{name}@", color)
        self.css.load_from_string(css)

    @staticmethod
    def orb(_, cr, w, h):
        t = 0 if not Gtk.Settings.get_default().get_property("gtk-enable-animations") else time.monotonic()
        drop.paint(cr, w / 2, h / 2, 13 + math.sin(t * 1.7) * 0.6, drop.colors("listening"), t=t % 1000)

    def turn(self, key):
        self.stack.set_visible_child_name(key)
        if key == "checkup":
            self.check()
        elif key == "voice":
            self.refresh_mics()

    # ---- pieces

    def save(self, name, value):
        try:
            settings.save(name, value)
            self.conf = settings.load()
            self.warn.set_visible(False)
        except settings.Wrong as err:
            self.warn.set_label(str(err))
            self.warn.set_visible(True)

    def value(self, name):
        table, _, key = name.rpartition(".")
        return self.conf[table][key] if table else self.conf[key]

    def row(self, page, name, about, control):
        row = Gtk.Box(spacing=24, css_classes=["row"])
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True, valign=Gtk.Align.CENTER)
        words.append(label(name, "name"))
        if about:
            words.append(label(about, "quiet", wrap=True))
        control.set_valign(Gtk.Align.CENTER)
        parts = [control] if not isinstance(control, Gtk.Box) else [c for c in list(control) if isinstance(c, (Gtk.Scale, Gtk.Entry, Gtk.PasswordEntry))]
        for part in parts:
            part.update_property([Gtk.AccessibleProperty.LABEL], [name])
        row.append(words)
        row.append(control)
        page.append(row)
        return row

    def switch(self, name):
        out = Gtk.Switch(active=self.value(name))
        out.connect("notify::active", lambda s, _: self.save(name, s.get_active()))
        return out

    def choice(self, name, options):
        now = self.value(name)
        if now not in [v for v, _ in options]:
            options = [*options, (now, str(now))]
        out = Gtk.DropDown.new_from_strings([text for _, text in options])
        out.set_size_request(210, -1)
        out.set_selected([v for v, _ in options].index(now))
        out.connect("notify::selected", lambda d, _: self.save(name, options[d.get_selected()][0]))
        return out

    def entry(self, name, hint="", read=str, show=str, width=300, write=None):
        out = Gtk.Entry(text=show(self.value(name)), placeholder_text=hint, width_request=width)

        def keep(*_):
            try:
                new = read(out.get_text().strip())
            except ValueError as err:
                self.warn.set_label(f"I can’t read that: {err}")
                self.warn.set_visible(True)
                return
            if new != self.value(name):
                (write or self.save)(name, new)

        out.connect("activate", keep)
        focus = Gtk.EventControllerFocus()
        focus.connect("leave", keep)
        out.add_controller(focus)
        hid = self.connect("close-request", lambda _: out.get_root() and keep() or False)
        out.connect("destroy", lambda *_: self.disconnect(hid) if self.handler_is_connected(hid) else None)
        return out

    def scale(self, name, low, high, step, unit="", none=""):
        """A slider with its value in words before it. None is what zero is called."""
        low, high = min(low, self.value(name)), max(high, self.value(name))
        out = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, step)
        out.set_value(self.value(name))
        out.set_size_request(190, -1)
        said = Gtk.Label(xalign=1, width_chars=8, css_classes=["amount"])
        both = Gtk.Box(spacing=8)
        both.append(said)
        both.append(out)

        def tell():
            v = round(out.get_value(), 2)
            text = none if none and not v else f"{v:g}{unit and ' ' + unit}"
            said.set_label(text)
            out.update_property([Gtk.AccessibleProperty.VALUE_TEXT], [text])

        tell()
        wait = []

        def keep():
            wait.clear()
            if not out.get_root():
                return GLib.SOURCE_REMOVE
            v = round(out.get_value(), 2)
            self.save(name, int(v) if v.is_integer() else v)
            return GLib.SOURCE_REMOVE

        hid = self.connect("close-request", lambda _: wait and out.get_root() and keep() or False)

        def cleanup(*_):
            if wait:
                GLib.source_remove(wait.pop())
            if self.handler_is_connected(hid):
                self.disconnect(hid)

        out.connect("destroy", cleanup)

        def moved(_):
            tell()
            if wait:
                GLib.source_remove(wait.pop())
            wait.append(GLib.timeout_add(300, keep))

        out.connect("value-changed", moved)
        return both

    def fold(self, page):
        """What few people need, one click away."""
        inside = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        shown = Gtk.Revealer(child=inside, transition_duration=140)
        button = Gtk.ToggleButton(label="Fine tuning  ▸", css_classes=["more"], halign=Gtk.Align.START)

        def turned(b):
            shown.set_reveal_child(b.get_active())
            b.set_label("Fine tuning  ▾" if b.get_active() else "Fine tuning  ▸")

        button.connect("toggled", turned)
        page.append(button)
        page.append(shown)
        return inside

    # ---- pages

    def tiles(self, page, options, now, chosen, here=lambda key: True, about=None, away=()):
        """Choices as tiles, two in a row. here(key) says whether it can be used right away, away holds what is not installed."""
        grid, first, out = Gtk.Grid(column_spacing=10, row_spacing=10, column_homogeneous=True, margin_top=12), None, {}
        for i, (key, (name, line)) in enumerate(options.items()):
            words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True)
            words.append(label(name, "name"))
            line = label((about or {}).get(key) or line, "quiet")
            line.set_ellipsize(3)
            words.append(line)
            both = Gtk.Box(spacing=10)
            both.append(words)
            dot = Gtk.Box(css_classes=["dot", "good"], valign=Gtk.Align.START, visible=here(key), tooltip_text="Ready to use")
            both.append(dot)
            tile = Gtk.ToggleButton(child=both, css_classes=["tile"] + ["away"] * (key in away), active=key == now)
            if first:
                tile.set_group(first)
            first = first or tile
            tile.key, tile.line, tile.dot = key, line, dot
            tile.update_property([Gtk.AccessibleProperty.LABEL], [name])
            tile.connect("toggled", lambda t: t.get_active() and chosen(t.key))
            grid.attach(tile, i % 2, i // 2, 1, 1)
            out[key] = tile
        page.append(grid)
        return out

    def planner(self, page):
        page.append(label("Model", "title"))
        page.append(label("Plain commands never need one. Everything longer goes to the model you pick here.", "quiet", wrap=True))
        self.card = Gtk.Box(spacing=18, css_classes=["panel"])
        page.append(self.card)
        here, others = doctor.installed(), list(models.agents())
        keys = settings.found_keys()
        about = {k: "not installed" for k, there in here.items() if not there} | ({"harness": f"{', '.join(others[:2])}{f' and {len(others) - 2} more' if len(others) > 2 else ''}"} if others else {})
        about |= {table: f"your {next(v for _, t, v in keys if t == table)} is here" for table in ("openai", "anthropic") if any(t == table for _, t, _ in keys)}
        ready = {**here, "harness": bool(others), "local": False, "openai": False, "anthropic": False}
        near = {k: v for k, v in PLANNERS.items() if k not in ("openai", "anthropic")}
        near = dict(sorted(near.items(), key=lambda x: x[0] in here and not here[x[0]]))  # what is not installed comes last
        page.append(label("On this computer", "group"))
        self.choices = self.tiles(page, near, self.conf["planner"], self.took, ready.get, about, [k for k, there in here.items() if not there])
        page.append(label("With an API key", "group"))
        far = self.tiles(page, {k: PLANNERS[k] for k in ("openai", "anthropic")}, self.conf["planner"], self.took, ready.get, about)
        for tile in far.values():
            tile.set_group(self.choices["claude"])
        self.choices |= far
        self.choices[self.conf["planner"]].set_active(True)
        self.details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.append(self.details)
        self.detail(self.conf["planner"])
        self.inuse()
        background(models.servers, self.servers_found)
        self.connect("notify::is-active", self.back)
        background(doctor.loggedout, self.loggedout)
        page.append(label("The small model in front", "group"))
        page.append(label("It reads your words first and says whether there is anything to do. Only then is the model above asked, which costs far more.", "quiet", wrap=True))
        use = self.choice("decider.use", [("same", "The cheapest there"), ("off", "None, always ask"), ("systemone", "A decision model"), *((k, n) for k, (n, _) in PLANNERS.items())])
        self.row(page, "Which one", "The cheapest model of the same account, unless you choose another", use)
        self.gate = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.append(self.gate)
        use.connect("notify::selected", lambda *_: self.gatekeeper())
        self.gatekeeper()

    def took(self, key):
        if key != self.conf["planner"]:
            self.save("planner", key)
        self.detail(key)
        self.inuse()

    def loggedout(self, names):
        """An agent without a login is here, but cannot answer yet."""
        for name, there in doctor.installed().items() if isinstance(names, list) else []:
            if there:
                self.choices[name].line.set_label("nobody is logged in" if name in names else PLANNERS[name][1])
                self.choices[name].dot.set_visible(name not in names)

    def back(self, *_):
        """They may have logged in somewhere meanwhile."""
        if self.is_active():
            background(doctor.loggedout, self.loggedout)
            self.inuse()
            self.refresh_mics()

    def servers_found(self, found):
        """Say on the tile what runs here, once that is known."""
        self.servers = found if isinstance(found, list) else []
        tile, best = self.choices["local"], next((s for s in self.servers if s["model"]), None)
        if best:
            tile.line.set_label(f"{best['name']}, {best['model']}")
            tile.dot.set_visible(True)
        elif asleep := models.asleep(self.servers):
            tile.line.set_label(f"{asleep[0]['name']} is here, but not running")

    def inuse(self):
        """The model that answers now, and whether it can."""
        box, conf = self.card, self.conf
        self.asked_for = mine = object()

        def show(out):
            if mine is not self.asked_for:
                return  # another one was chosen meanwhile
            while child := box.get_first_child():
                box.remove(child)
            bad = isinstance(out, Exception) or not out["well"]
            face = Gtk.DrawingArea(content_width=56, content_height=56, valign=Gtk.Align.CENTER)
            face.set_draw_func(lambda _, cr, w, h: drop.paint(cr, w / 2, h / 2, 15, drop.colors("hold" if bad else "done")))
            box.append(face)
            words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True, valign=Gtk.Align.CENTER)
            words.append(label("Model" if isinstance(out, Exception) else out["name"], "now", wrap=True))
            said = label(str(out) if isinstance(out, Exception) else out["text"], "warn" if bad else "quiet", wrap=True)
            words.append(said)
            box.append(words)
            if not bad:
                test = Gtk.Button(label="Try it", css_classes=["plain", "main"], valign=Gtk.Align.CENTER)
                test.connect("clicked", lambda _: self.tried(test, said, "Asking it to open the calculator…", lambda: attempt(self.conf)))
                box.append(test)

        background(lambda: doctor.inuse(conf), show)

    def gatekeeper(self):
        box, use = self.gate, self.conf["decider"]["use"]
        while child := box.get_first_child():
            box.remove(child)
        if use == "off":
            return
        if use != "same":
            conf = decide.SYSTEMONE if use == "systemone" else self.conf[use]
            if use == "harness":
                self.row(box, "Command", "What starts the agent in ACP mode", self.entry("decider.command", "qwen --acp", shlex.split, shlex.join))
            if "url" in conf:
                aside = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

                def keys(aside=aside):
                    while child := aside.get_first_child():
                        aside.remove(child)
                    self.secret(aside, lambda: decide.chosen(self.conf)[1])

                def save_url(name, value, keys=keys):
                    self.save(name, value)
                    keys()

                self.row(box, "Address", "One that answers at /systemone, such as llama-server" if use == "systemone" else "Empty means the one set for that model above", self.entry("decider.url", conf["url"], write=save_url))
                box.append(aside)
                keys()
            hint = conf["model"] or ("The one it serves" if use == "systemone" else "The one it has loaded" if use == "local" else "Its own quick model")
            self.row(box, "Model", "The smaller the better", self.entry("decider.model", hint, width=250) if use == "systemone" else self.pick("decider.model", hint, self.small))
            if settings.EFFORTS[use]:
                self.row(box, "Thinking", "It answers with one word, so little is enough", self.effort("decider.effort", use))
        self.trial(box, "Asking it three questions…", lambda: decide.attempt(self.conf))

    def small(self):
        name, mine = decide.chosen(self.conf)
        return {"planner": name, name: mine}

    def detail(self, key):
        """What there is to set about the chosen one."""
        box = self.details
        while child := box.get_first_child():
            box.remove(child)
        box.append(label(PLANNERS[key][0], "group"))
        if key in doctor.AGENTS and not doctor.installed()[key]:
            get = Gtk.LinkButton(uri=doctor.AGENTS[key][2], label=f"Get {doctor.AGENTS[key][1]}", css_classes=["link"], halign=Gtk.Align.START)
            box.append(get)
        if key == "harness":
            self.agents(box, "harness.command", lambda: self.took("harness"))
        if key == "local":
            tiles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=14)
            box.append(tiles)
            self.find(tiles)
        hint = "The one it has loaded" if key == "local" else "Choose one" if "url" in self.conf[key] else "Its own quick model"
        model = self.pick(f"{key}.model", hint, lambda: {**self.conf, "planner": key})
        if "url" in self.conf[key]:
            self.service(box, key, {"openai": settings.APIS, "anthropic": settings.MESSAGES}.get(key, {}), list(model)[0], (lambda: self.find(tiles)) if key == "local" else self.inuse)
        self.row(box, "Model", "Small models answer faster", model)
        self.row(box, "Thinking", "More is slower", self.effort(f"{key}.effort", key))

    def agents(self, box, name, then):
        """The agents that are here, one click each, and a field for any other command."""
        there = models.agents()
        entry = self.entry(name, "qwen --acp", shlex.split, shlex.join, write=lambda n, v: (self.save(n, v), then()))
        if there:
            now = next((n for n, c in there.items() if c == self.value(name)), None)

            def chosen(key):
                if there[key] != self.value(name):
                    self.save(name, there[key])
                    entry.set_text(shlex.join(there[key]))
                    self.inuse()

            self.tiles(box, {n: (n, shlex.join(c)) for n, c in there.items()}, now, chosen)
        self.row(box, "Command", "What starts the agent in ACP mode", entry)

    def service(self, box, key, known, field, then=lambda: None):
        """Which service, at which address, with which key. field holds the model, which belongs to the service."""
        urls = [*known.values()]
        service = Gtk.DropDown.new_from_strings([*known, "Another address"])
        aside = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        def shown():
            now = self.conf[key]
            service.set_selected(urls.index(now["url"]) if now["url"] in urls else len(urls))
            address.set_text(now["url"])
            field.set_text(now["model"])
            keys()
            then()

        def chosen(d, _):
            if d.get_selected() == len(urls):
                address.grab_focus()
            else:
                self.move(key, urls[d.get_selected()])
                shown()

        def typed(_, url):
            if self.move(key, url):
                service.handler_block(watch)
                shown()
                service.handler_unblock(watch)

        def keys():
            while child := aside.get_first_child():
                aside.remove(child)
            self.secret(aside, lambda: self.conf[key], then)

        address = self.entry(f"{key}.url", "Found by itself" if key == "local" else "https://", write=typed)
        if known:
            service.set_size_request(210, -1)
            self.row(box, "Service", "Each has its own key and its own models", service)
        service.set_selected(urls.index(self.conf[key]["url"]) if self.conf[key]["url"] in urls else len(urls))
        watch = service.connect("notify::selected", chosen)
        self.row(box, "Address", "Empty means the server that runs here" if key == "local" else "", address)
        box.append(aside)
        keys()

    def move(self, key, url):
        """Another server. True when it could be saved."""
        try:
            settings.move(key, url)
            self.conf = settings.load()
        except settings.Wrong as err:
            self.warn.set_label(str(err))
            self.warn.set_visible(True)
            return False
        self.warn.set_visible(False)
        return True

    def find(self, box, again=False):
        """The model servers that run on this machine, as tiles."""
        def show(found):
            while child := box.get_first_child():
                box.remove(child)
            self.servers = found if isinstance(found, list) else []
            now = self.conf["local"]["url"]
            grid = Gtk.Grid(column_spacing=10, row_spacing=10, column_homogeneous=True)
            first = None
            best = next((f"{s['name']}, {s['model']}" for s in self.servers if s["model"]), "whichever runs here")
            several = [("Automatic", best, "")] * bool(self.servers)
            for i, (name, about, url) in enumerate(several + [(s["name"], told(s), s["url"]) for s in self.servers]):
                words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
                words.append(label(name, "name"))
                line = label(about, "quiet")
                line.set_ellipsize(3)
                words.append(line)
                tile = Gtk.ToggleButton(child=words, css_classes=["tile"], group=first, active=url == now)
                first = first or tile
                tile.update_property([Gtk.AccessibleProperty.LABEL], [name])
                tile.connect("toggled", lambda t, url=url: t.get_active() and self.move("local", url) and GLib.idle_add(self.took, "local") and None)
                grid.attach(tile, i % 2, i // 2, 1, 1)
            if self.servers:
                box.append(grid)
            else:
                box.append(label(f"{asleep[0]['name']} is installed but does not run. Start it: {asleep[0]['start']}" if (asleep := models.asleep([])) else "No model server runs on this computer. Start Ollama, LM Studio, llama-server, vLLM or SGLang, then look again.", "warn", wrap=True))
            more = Gtk.Button(label="Look again", css_classes=["plain"], halign=Gtk.Align.START)
            more.connect("clicked", lambda _: self.find(box, True))
            box.append(more)

        if self.servers is not None and not again:
            return show(self.servers)
        while child := box.get_first_child():
            box.remove(child)
        box.append(label("Looking for model servers…", "quiet"))
        background(models.servers, show)

    def effort(self, name, kind):
        return self.choice(name, [("", EFFORTS[""]), *((e, EFFORTS[e]) for e in settings.EFFORTS[kind])])

    def secret(self, box, conf, then=lambda: None):
        """The key for the address in conf(): whether there is one, where to get one, and a field for it. The key itself is never shown."""
        secret = Gtk.PasswordEntry(placeholder_text="Paste it here", width_request=190, show_peek_icon=True)
        keep = Gtk.Button(label="Save", css_classes=["plain"])
        gone = Gtk.Button(label="Remove", css_classes=["plain"], visible=False)
        both = Gtk.Box(spacing=8)
        for part in (secret, keep, gone):
            both.append(part)
        row = self.row(box, "Key", "Looking for one …", both)
        words = row.get_first_child()
        said = words.get_last_child()
        get = Gtk.LinkButton(uri="https://", label="Get a key", css_classes=["link"], halign=Gtk.Align.START, visible=False)
        words.append(get)

        def show(now):
            if isinstance(now, Exception):
                said.set_label(str(now))
                return
            there, where = now["there"], now["where"]
            said.set_css_classes(["good" if there else "quiet"])
            said.set_label(("✓  One is in your keyring" if where == "keyring" else f"✓  From {'your command' if where == 'key_cmd' else where}") if there else "Goes into your keyring, never into the settings file." + ("" if now["page"] else " A local server needs none."))
            gone.set_visible(there and where == "keyring")
            get.set_visible(bool(now["page"]) and not there)
            get.set_uri(now["page"] or "https://")

        reset_id = [0]

        def restore_label():
            reset_id[0] = 0
            keep.set_label("Save")
            keep.remove_css_class("main")
            return GLib.SOURCE_REMOVE

        def again(ok=True, saved=False):
            if reset_id[0]:
                GLib.source_remove(reset_id[0])
                reset_id[0] = 0
            if saved:
                if ok is True:
                    keep.set_label("Saved")
                    keep.add_css_class("main")
                    reset_id[0] = GLib.timeout_add(2000, restore_label)
                else:
                    keep.set_label("Not saved")
                    keep.remove_css_class("main")
                    reset_id[0] = GLib.timeout_add(3000, restore_label)
            else:
                keep.set_label("Save" if ok is True else "Not saved")
                keep.remove_css_class("main")
            background(lambda: settings.about_key(conf()), show)
            then()

        def store(*_):
            text = secret.get_text().strip()
            if text:
                secret.set_text("")
                background(lambda: settings.save_key(conf(), text), lambda ok: again(ok, saved=True))

        keep.connect("clicked", store)
        secret.connect("activate", store)
        gone.connect("clicked", lambda _: background(lambda: settings.drop_key(conf()), again))
        background(lambda: settings.about_key(conf()), show)

    def trial(self, box, asking, attempt):
        test = Gtk.Button(label="Try it", css_classes=["plain"], halign=Gtk.Align.START)
        said = label("", "quiet", wrap=True)
        line = Gtk.Box(spacing=16, margin_top=20)
        line.append(test)
        line.append(said)
        box.append(line)
        test.connect("clicked", lambda _: self.tried(test, said, asking, attempt))

    def tried(self, test, said, asking, attempt):
        test.set_sensitive(False)
        said.set_css_classes(["quiet"])
        said.set_label(asking)

        def show(out):
            bad = isinstance(out, Exception)
            said.set_css_classes(["warn" if bad else "good"])
            said.set_label(str(out) if bad else f"✓  {out}")
            test.set_sensitive(True)

        background(attempt, show)

    def pick(self, name, hint, conf, names=models.available):
        """A field for a model, and the list to pick it from. conf() has the account it belongs to as its planner."""
        entry = self.entry(name, hint, width=250)
        button = Gtk.MenuButton(label="Browse")
        button.get_first_child().add_css_class("plain")
        button.set_popover(self.browse(name, entry, conf, names))
        both = Gtk.Box(spacing=8)
        both.append(entry)
        both.append(button)
        return both

    def browse(self, name, entry, conf, names=models.available):
        found = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        search = Gtk.SearchEntry(placeholder_text="Search")
        note = label("Loading…", "quiet")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, width_request=330)
        box.append(search)
        box.append(note)
        box.append(Gtk.ScrolledWindow(child=found, max_content_height=300, propagate_natural_height=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        pop = Gtk.Popover(child=box, has_arrow=False)
        found.set_filter_func(lambda r: search.get_text().lower() in r.get_child().get_label().lower())
        search.connect("search-changed", lambda _: found.invalidate_filter())
        gen = [0]

        def chosen(_, row):
            entry.set_text(row.get_child().get_label())
            self.save(name, entry.get_text())
            pop.popdown()

        def show(mine, got):
            if mine != gen[0]:
                return
            while row := found.get_first_child():
                found.remove(row)
            if isinstance(got, Exception) or not got:
                note.set_label(str(got) if got else "It lists no models. Type the name instead.")
                note.set_visible(True)
                return
            note.set_visible(False)
            for item in got:
                found.append(Gtk.Label(label=item, xalign=0))

        def load(_):
            gen[0] += 1
            mine = gen[0]
            while row := found.get_first_child():
                found.remove(row)
            note.set_label("Loading…")
            note.set_visible(True)
            background(lambda: names(conf()), lambda got, mine=mine: show(mine, got))

        found.connect("row-activated", chosen)
        pop.connect("map", load)
        return pop

    def voice(self, page):
        page.append(label("Listening", "title"))
        page.append(label("The microphone is on only while the orb is open, and a model on this computer always hears first.", "quiet", wrap=True))
        page.append(label("Who writes down what you say", "group"))
        able = {"here": True, "codex": bool(shutil.which("codex")), "gemini": bool(shutil.which("agy")), "openai": False, "harness": False}
        about = {k: "not installed" for k in ("codex", "gemini") if not able[k]}
        self.speakers = self.tiles(page, SPEAKERS, self.conf["speech"]["use"], self.speaks, able.get, about, about)
        self.speech = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.append(self.speech)
        self.hear(page)
        self.speaker(self.conf["speech"]["use"])
        self.mic_box = Gtk.Box()
        self.build_mics(doctor.microphones())
        self.row(page, "Microphone", "", self.mic_box)
        self.watch_mics()
        page.append(label("Who and when", "group"))
        self.row(page, "Answer to", "Softfall drops everything else before a model sees it, except right after a request", self.choice("voice.attention", [("smart", "Requests"), ("name", "“Softfall …” only"), ("all", "Every word")]))
        self.people = Gtk.Box(spacing=8)
        self.row(page, "Voices it knows", "Once it knows one, it ignores strangers. Voice prints stay on this computer.", self.people)
        self.lesson = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, visible=False, margin_top=14, margin_bottom=14)
        page.append(self.lesson)
        self.show_people()
        page.append(label("Timing", "group"))
        self.row(page, "Stay with you after a request", "Until then everything you say goes straight to the model, as if you had said “Softfall”", self.scale("voice.follow", 0, 300, 10, "s", "Off"))
        self.row(page, "Pause that ends a sentence", "Shorter answers sooner, longer lets you think", self.scale("voice.pause", 0.2, 1.5, 0.05, "s"))
        self.row(page, "Pause while I dictate", "Time to think in a long text. Twice that in mid-sentence, half of it in other requests", self.scale("voice.write_pause", 0, 5, 0.1, "s"))
        fine = self.fold(page)
        self.row(fine, "How alike a voice must sound", "From 0 to 1. Higher keeps more strangers out and may miss you", self.scale("voice.match", 0.1, 0.6, 0.01))
        self.row(fine, "Processor threads", "For speech recognition on this computer", self.scale("voice.threads", 1, 16, 1))

    def build_mics(self, found):
        """Rebuild the microphone dropdown only when connected devices change."""
        if not isinstance(found, list) or found == self.mic_list:
            return
        self.mic_list = list(found)
        while child := self.mic_box.get_first_child():
            self.mic_box.remove(child)
        now = self.value("voice.microphone")
        options = [("", "System default"), *found]
        if now and now not in [v for v, _ in options]:
            options.append((now, "Disconnected microphone"))
        dd = self.choice("voice.microphone", options)
        dd.update_property([Gtk.AccessibleProperty.LABEL], ["Microphone"])
        self.mic_box.append(dd)

    def refresh_mics(self):
        if self._mic_closed or self._mic_checking or not hasattr(self, "mic_box"):
            return
        self._mic_checking = True

        def done(out):
            self._mic_checking = False
            if not self._mic_closed and isinstance(out, list):
                self.build_mics(out)

        background(doctor.microphones, done)

    def watch_mics(self):
        """Watch PipeWire/PulseAudio source plug/unplug events so the microphone menu updates live."""
        if shutil.which("pactl"):
            def monitor():
                pending = [0]

                def trigger():
                    pending[0] = 0
                    self.refresh_mics()
                    return GLib.SOURCE_REMOVE

                def bump():
                    if pending[0]:
                        GLib.source_remove(pending[0])
                    pending[0] = GLib.timeout_add(300, trigger)
                    return GLib.SOURCE_REMOVE

                proc = None
                try:
                    if self._mic_closed:
                        return
                    proc = subprocess.Popen(["pactl", "subscribe"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                    if self._mic_closed:
                        return
                    self._mic_proc = proc
                    for line in proc.stdout:
                        if self._mic_closed:
                            break
                        low = line.lower()
                        if ("source" in low or "card" in low) and any(k in low for k in ("new", "remove", "change")):
                            GLib.idle_add(bump)
                except (OSError, ValueError):
                    pass
                finally:
                    if self._mic_proc is proc:
                        self._mic_proc = None
                    if proc is not None:
                        if proc.poll() is None:
                            with contextlib.suppress(OSError):
                                proc.terminate()
                        try:
                            proc.wait(timeout=1)
                        except Exception:
                            with contextlib.suppress(OSError):
                                proc.kill()
                            with contextlib.suppress(Exception):
                                proc.wait(timeout=1)
                        if proc.stdout:
                            with contextlib.suppress(OSError, ValueError):
                                proc.stdout.close()

            threading.Thread(target=monitor, daemon=True).start()
        else:
            def poll():
                if self._mic_closed:
                    self._mic_timer = 0
                    return GLib.SOURCE_REMOVE
                if self.is_active() and self.stack.get_visible_child_name() == "voice":
                    self.refresh_mics()
                return GLib.SOURCE_CONTINUE

            self._mic_timer = GLib.timeout_add_seconds(3, poll)

    def _stop_mic_watch(self, *_):
        self._mic_closed = True
        if self._mic_timer:
            GLib.source_remove(self._mic_timer)
            self._mic_timer = 0
        proc, self._mic_proc = self._mic_proc, None
        if proc is not None:
            if proc.poll() is None:
                with contextlib.suppress(OSError):
                    proc.terminate()
            try:
                proc.wait(timeout=1)
            except Exception:
                with contextlib.suppress(OSError):
                    proc.kill()
                with contextlib.suppress(Exception):
                    proc.wait(timeout=1)
            if proc.stdout:
                with contextlib.suppress(OSError, ValueError):
                    proc.stdout.close()
        return False

    def speaks(self, key):
        if key != self.conf["speech"]["use"]:
            self.save("speech.use", key)
            if self.value("speech.model"):
                self.save("speech.model", "")  # it was a name of the other one
        self.speaker(key)

    def speaker(self, key):
        box = self.speech
        while child := box.get_first_child():
            box.remove(child)
        box.append(label(settings.HEARD[key], "quiet", wrap=True))
        box.get_first_child().set_margin_top(12)
        self.row(box, "Model on this computer", "It shows your words while you talk", self.choice("voice.model", [(n, n) for n in settings.speech()]))
        if key == "here":
            return
        if key == "harness":
            self.agents(box, "speech.command", lambda: None)
        def good():
            return "A good one of that account" if key != "openai" else speech.model({**self.conf["speech"], "model": ""}) or "Choose one"

        model = self.pick("speech.model", good(), lambda: self.conf, speech.offered)
        if key == "openai":
            field = list(model)[0]
            self.service(box, "speech", {n: url for n, (url, _) in settings.SPEECHES.items()}, field, lambda: field.set_placeholder_text(good()))
        self.row(box, "Its model", "", model)
        self.row(box, "Language", "Such as en or de. Empty means it finds out", self.entry("speech.language", "any", width=120))
        self.row(box, "Wait for it", "After that the words this computer heard count", self.scale("speech.wait", 1, 30, 0.5, "s"))

    def hear(self, page):
        """One sentence through the microphone, and what each model made of it."""
        bar = Gtk.ProgressBar(width_request=190, valign=Gtk.Align.CENTER)
        button = Gtk.Button(label="Test", css_classes=["plain", "main"])
        both = Gtk.Box(spacing=14)
        both.append(bar)
        both.append(button)
        first = "Press Test and say a sentence. Nothing is kept"
        row = self.row(page, "Is it hearing me?", first, both)
        said = row.get_first_child().get_last_child()

        def follow(kind, value):
            if kind == "level":
                GLib.idle_add(bar.set_fraction, value)
            else:
                text = {"ready": "Say something …", "partial": f"“{value}”", "asking": f"“{value}”\nAsking the other one …"}[kind]
                GLib.idle_add(said.set_label, text)

        def done(out):
            bar.set_fraction(0)
            button.set_sensitive(True)
            if isinstance(out, Exception):
                said.set_label(str(out))
            elif self.conf["speech"]["use"] == "here":
                said.set_label(f"“{out['here']}”")
            else:
                there = f"“{out['there']}”, after {out['took']:.1f} s" if out["there"] else out["why"] or "It heard nothing."
                said.set_label(f"This computer: “{out['here']}”\n{SPEAKERS[self.conf['speech']['use']][0]}: {there}")

        def go(_):
            button.set_sensitive(False)
            said.set_label("One moment …")
            background(lambda: speech.trial(settings.load(), follow), done)

        button.connect("clicked", go)

    def show_people(self):
        while child := self.people.get_first_child():
            self.people.remove(child)
        for file in sorted(settings.people.glob("*.npy")):
            chip = Gtk.Button(label=f"{file.stem}  ×", css_classes=["plain"], tooltip_text=f"Forget {file.stem}")
            chip.connect("clicked", lambda _, file=file: (file.unlink(missing_ok=True), self.show_people()))
            self.people.append(chip)
        add = Gtk.Button(label="Add a voice", css_classes=["plain"])
        add.connect("clicked", lambda _: self.teach())
        self.people.append(add)

    def teach(self):
        box = self.lesson
        while child := box.get_first_child():
            box.remove(child)
        name = Gtk.Entry(text=GLib.get_real_name().split()[0].capitalize(), width_request=200)
        begin = Gtk.Button(label="Start", css_classes=["plain", "main"])
        line = Gtk.Box(spacing=8)
        line.append(name)
        line.append(begin)
        bar = Gtk.ProgressBar(visible=False)
        note = label("Press Start and read this aloud, as you normally speak, until the bar is full. Read it again if you run out.", "quiet", wrap=True)
        for part in (line, note, label(READ, "name", wrap=True), bar):
            box.append(part)
        box.set_visible(True)

        def go(_):
            who = "".join(c for c in name.get_text() if c.isalnum() or c in " -").strip()
            if not who:
                return
            begin.set_sensitive(False)
            bar.set_visible(True)
            file = settings.people / f"{who}.npy"

            def listen():
                with subprocess.Popen([VOICE, here / "people.py", settings.speaker, self.conf["voice"]["microphone"], file], stdout=subprocess.PIPE, text=True) as run:
                    for step in run.stdout:
                        GLib.idle_add(bar.set_fraction, json.loads(step)["done"])
                if run.returncode:
                    raise models.Trouble("I could not hear you. Check the microphone.")

            def done(out):
                if isinstance(out, Exception):
                    note.set_label(str(out))
                    begin.set_sensitive(True)
                else:
                    box.set_visible(False)
                    self.show_people()

            background(listen, done)

        begin.connect("clicked", go)

    def you(self, page):
        page.append(label("You", "title"))
        page.append(label("What the model should know with every request.", "quiet", wrap=True))
        page.append(label("Your instructions", "group"))
        page.append(label("How you like things done, names it should know, what it should never touch.", "quiet", wrap=True))
        text = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False, top_margin=12, bottom_margin=12, left_margin=14, right_margin=14)
        text.get_buffer().set_text(self.value("behavior.instructions"))
        text.update_property([Gtk.AccessibleProperty.LABEL], ["Your instructions"])
        hint = Gtk.Label(label="I write in British English. My browser is Firefox. Never touch the folder Taxes.", css_classes=["quiet"], can_target=False,
                         halign=Gtk.Align.START, valign=Gtk.Align.START, margin_top=12, margin_start=14, wrap=True, xalign=0)
        over = Gtk.Overlay(child=text)
        over.add_overlay(hint)
        text.get_buffer().connect("changed", lambda b: hint.set_visible(not b.get_char_count()))
        hint.set_visible(not text.get_buffer().get_char_count())
        focus = Gtk.EventControllerFocus()

        def keep(*_):
            buffer = text.get_buffer()
            new = buffer.get_text(*buffer.get_bounds(), False).strip()
            if new != self.value("behavior.instructions"):
                self.save("behavior.instructions", new)

        focus.connect("leave", keep)
        self.connect("close-request", lambda _: keep())
        text.add_controller(focus)
        page.append(Gtk.ScrolledWindow(child=over, css_classes=["writing"], min_content_height=150, margin_top=12, hscrollbar_policy=Gtk.PolicyType.NEVER))
        page.append(label("What it remembers", "group"))
        page.append(label("Say “remember that …” and it lands here. It stays on this machine and goes to the model with each request.", "quiet", wrap=True))
        self.kept = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.append(self.kept)
        self.show_kept()

    def show_kept(self):
        while child := self.kept.get_first_child():
            self.kept.remove(child)
        lines = settings.memories()
        for line in lines:
            drop = Gtk.Button(label="Forget", css_classes=["plain"])
            drop.connect("clicked", lambda _, line=line: (settings.remember([x for x in settings.memories() if x != line]), self.show_kept()))
            self.row(self.kept, line, "", drop)
        if lines:
            clear = Gtk.Button(label="Forget everything", css_classes=["plain"], halign=Gtk.Align.START, margin_top=16)
            clear.connect("clicked", lambda _: (settings.remember([]), self.show_kept()))
            self.kept.append(clear)
        else:
            self.kept.append(Gtk.Label(label="Nothing yet.", xalign=0, css_classes=["quiet"], margin_top=14))

    def acting(self, page):
        page.append(label("Acting", "title"))
        page.append(label("How soon it starts, and when it waits for you.", "quiet", wrap=True))
        page.append(label("Pace", "group"))
        self.row(page, "How fast it moves", "Deliberate is easier to follow", self.choice("behavior.pace", [("deliberate", "Deliberate"), ("balanced", "Balanced"), ("fast", "Fast")]))
        self.row(page, "Start while I talk", "Steps that are easy to undo begin before you finish", self.switch("behavior.start_early"))
        self.row(page, "See the window", "Sends the model a picture of the window you work in", self.switch("behavior.see"))
        page.append(label("Care", "group"))
        self.row(page, "Ask before it closes or deletes", "Closing, quitting, deleting and buying need your yes", self.switch("behavior.ask"))
        self.row(page, "Safe word", "Only this lets it go on. Two words are heard best", self.entry("behavior.safe_word", "close it, or yes"))
        self.row(page, "Also ask about", "More button words, separated by commas", self.entry(
            "behavior.ask_words", "merge, deploy", lambda t: [w.strip() for w in t.split(",") if w.strip()], ", ".join))
        self.row(page, "Wait for my answer", "No answer means no", self.scale("behavior.ask_for", 3, 30, 1, "s"))
        self.row(page, "Wait before it sends", "Your time to cancel a send or a publish", self.scale("behavior.hold", 0, 10, 0.5, "s", "At once"))
        self.row(page, "Also wait on", "More button words, separated by commas", self.entry(
            "behavior.hold_words", "share, reply", lambda t: [w.strip() for w in t.split(",") if w.strip()], ", ".join))
        page.append(label("Other agents", "group"))
        self.row(page, "Accept their requests", "Lets an agent ask Softfall for something while the orb is open. You see every step", self.switch("behavior.accept_requests"))
        fine = self.fold(page)
        self.row(fine, "Give way to my hands", "How long it stays back after you move the mouse or type", self.scale("behavior.yield_for", 0, 5, 0.1, "s"))
        self.row(fine, "Give up watching after", "For something you asked it to wait for", self.scale("behavior.watch_for", 5, 240, 5, "min"))

    def place(self):
        """Beside the pointer, or one of six places on a small screen."""
        grid = Gtk.Grid(css_classes=["screen"], row_spacing=22, column_homogeneous=True)
        first, now = None, self.value("orb.position")
        for i, name in enumerate(("top-left", "top", "top-right", "bottom-left", "bottom", "bottom-right")):
            spot = Gtk.ToggleButton(css_classes=["spot"], group=first, active=name == now, tooltip_text=name.replace("-", " ").capitalize())
            spot.set_child(Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER))
            spot.update_property([Gtk.AccessibleProperty.LABEL], [name.replace("-", " ").capitalize()])
            first = first or spot
            spot.connect("toggled", lambda s, name=name: s.get_active() and self.save("orb.position", name))
            grid.attach(spot, i % 3, i // 3, 1, 1)
        near = Gtk.ToggleButton(label="Beside the pointer", css_classes=["near"], group=first, active=now == "pointer", margin_bottom=8)
        near.connect("toggled", lambda s: s.get_active() and self.save("orb.position", "pointer"))
        both = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        both.append(near)
        both.append(grid)
        return both

    def checkup(self, page):
        page.append(label("Checkup", "title"))
        page.append(label("What Softfall needs on this machine, and what to do when something is missing.", "quiet", wrap=True))
        self.found = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=14)
        page.append(self.found)
        page.append(label("The settings file", "group"))
        page.append(label(f"Everything here is in {str(settings.path).replace(str(Path.home()), '~')}. You can edit it yourself, and an open orb follows at once. A new file says at every line what it does.", "quiet", wrap=True))
        edit = Gtk.Button(label="Open the file", css_classes=["plain"])
        again = Gtk.Button(label="Start over", css_classes=["plain"])
        line = Gtk.Box(spacing=8, margin_top=14)
        line.append(edit)
        line.append(again)
        page.append(line)
        page.append(label(f"Softfall {settings.VERSION}", "quiet"))
        page.get_last_child().set_margin_top(26)

        def show(_):
            Gtk.FileLauncher.new(Gio.File.new_for_path(str(settings.make()))).launch(self, None, None)

        def reset(b):
            if b.get_label() == "Start over":
                b.set_label("Put every setting back?")
                GLib.timeout_add_seconds(5, lambda: b.set_label("Start over") or GLib.SOURCE_REMOVE)
                return
            settings.reset()
            app = self.get_application()
            self._stop_mic_watch()
            self.destroy()
            Window(app).present()

        edit.connect("clicked", show)
        again.connect("clicked", reset)

    def check(self):
        def show(found):
            box = self.found
            while child := box.get_first_child():
                box.remove(child)
            if isinstance(found, Exception):
                box.append(label(str(found), "warn", wrap=True))
                return
            for one in found:
                row = Gtk.Box(spacing=16, css_classes=["row"])
                row.append(Gtk.Box(css_classes=["dot", one["state"]], valign=Gtk.Align.START, margin_top=6))
                words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True)
                words.append(label(one["name"], "name"))
                words.append(label(one["text"], "quiet", wrap=True))
                if one["fix"]:
                    fix = label(one["fix"], "fix", wrap=True)
                    fix.set_selectable(True)
                    fix.set_halign(Gtk.Align.START)
                    fix.set_margin_top(7)
                    words.append(fix)
                row.append(words)
                box.append(row)

        if not self.found.get_first_child():
            self.found.append(label("Looking …", "quiet"))
        background(doctor.checks, show)

    def lights(self):
        """Its colors as they move on screen, with what each one says."""
        grid = Gtk.Grid(css_classes=["panel"], column_homogeneous=True, row_spacing=14)
        moves = Gtk.Settings.get_default().get_property("gtk-enable-animations")
        states = (
            ("listening", "Listening", {}), ("listening", "Hearing you", {"loud": 1}), ("thinking", "Thinking", {}),
            ("listening", "Acting", {"sharp": 1.0}), ("done", "Done", {}), ("hold", "Waits for you", {}),
            ("listening", "Watching", {"turn": True}), ("paused", "Paused", {}), ("muted", "Muted", {"slash": True}),
        )
        for i, (state, name, more) in enumerate(states):
            def draw(_, cr, w, h, state=state, more=more):
                t = time.monotonic() % 1000 if moves and not more.get("slash") else 0
                loud = 0.35 + 0.3 * math.sin(t * 5) * math.sin(t * 1.3) if "loud" in more else 0
                turn = (-math.pi / 2 if not moves else t * 1.4) if more.get("turn") else None
                drop.paint(
                    cr, w / 2 - 7 * more.get("sharp", 0), h / 2 - 10 * more.get("sharp", 0), 13,
                    drop.colors(state), level=loud, sharp=more.get("sharp", 0.0), t=t, turn=turn, slash=bool(more.get("slash")),
                )

            face = Gtk.DrawingArea(content_width=70, content_height=60)
            face.set_draw_func(draw)
            if not more.get("slash"):
                face.add_tick_callback(lambda w, _: w.queue_draw() or GLib.SOURCE_CONTINUE)
            one = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            one.append(face)
            one.append(Gtk.Label(label=name, css_classes=["state"]))
            grid.attach(one, i % 3, i // 3, 1, 1)
        return grid

    def look(self, page):
        page.append(label("Orb", "title"))
        page.append(label("A drop of light that says with its color what goes on, and turns into a cursor when it acts.", "quiet", wrap=True))
        page.append(self.lights())
        page.append(label("Look", "group"))
        follows = "GNOME" in os.getenv("XDG_CURRENT_DESKTOP", "") or os.getenv("XDG_SESSION_TYPE") == "x11"
        self.row(page, "Place", "It rests beside your pointer, or at a fixed place on your screen" if follows else "This desktop does not tell where the pointer is. Beside the pointer means the top here", self.place())
        self.row(page, "Say what it is doing", "A short line beside the orb, such as “Scrolling down”", self.switch("orb.captions"))
        if "GNOME" not in os.getenv("XDG_CURRENT_DESKTOP", ""):
            command = label("softfall" if here.is_relative_to("/usr/share") else f'/usr/bin/python3 "{here}/overlay.py"', "fix")  # as in cli.command
            command.set_selectable(True)
            self.row(page, "Shortcut", "Give this command a key in your desktop’s own settings. It opens and closes the orb", command)
            return
        if not (here.parent / "shell/schemas/gschemas.compiled").exists():
            self.row(page, "Shortcut", "Ctrl+Alt+Space opens and closes the orb. Run “softfall setup” to change it", Gtk.Box())
            return
        source = Gio.SettingsSchemaSource.new_from_directory(str(here.parent / "shell/schemas"), Gio.SettingsSchemaSource.get_default(), False)
        keys = Gio.Settings.new_full(source.lookup("org.gnome.shell.extensions.softfall", False), None, None)

        def shown():
            _, key, mods = Gtk.accelerator_parse(keys.get_strv("toggle")[0])
            return Gtk.accelerator_get_label(key, mods)

        button = Gtk.ToggleButton(label=shown(), css_classes=["plain"])

        def pressed(_, key, __, mods):
            if not button.get_active():
                return False
            mods &= Gtk.accelerator_get_default_mod_mask()
            if key == Gdk.KEY_Escape:
                button.set_active(False)
            elif mods and Gtk.accelerator_valid(key, mods):
                keys.set_strv("toggle", [Gtk.accelerator_name(key, mods)])
                button.set_active(False)
            return True

        button.connect("toggled", lambda b: b.set_label("Press the new keys" if b.get_active() else shown()))
        listen = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        listen.connect("key-pressed", pressed)
        button.add_controller(listen)
        self.row(page, "Shortcut", "Opens and closes the orb", button)


def main():
    app = Adw.Application(application_id="io.softfall.Settings")
    app.connect("activate", lambda a: (a.get_active_window() or Window(a)).present())
    return app.run()


if __name__ == "__main__":
    sys.exit(main())
