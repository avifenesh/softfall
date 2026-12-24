"""The settings window. It edits settings.toml, and an open orb follows at once."""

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
import models
import settings
from planner import attempt

here = Path(__file__).resolve().parent
VOICE = Path.home() / ".local/share/softfall/voice/bin/python"
PLANNERS = {
    "claude": ("Claude", "your Claude Code login"), "codex": ("ChatGPT", "your Codex login"), "opencode": ("OpenCode", "its own login"),
    "pi": ("Pi", "its own login"), "harness": ("Another agent", "any ACP command"), "openai": ("OpenAI API", "or a compatible one"),
    "anthropic": ("Anthropic API", "or a compatible one"), "local": ("This machine", "a local server"),
}
WHERE = {
    "claude": "Requests and window pictures go to Anthropic.", "codex": "Requests and window pictures go to OpenAI.",
    "opencode": "Requests and window pictures go wherever this OpenCode model runs.", "pi": "Requests and window pictures go wherever this Pi model runs.",
    "harness": "Requests and window pictures go wherever this agent sends them.", "openai": "Requests and window pictures go to the address below.",
    "anthropic": "Requests and window pictures go to the address below.", "local": "Nothing leaves this machine, unless you give another address or pick a model that Ollama runs in its cloud.",
}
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
.spot:hover > box { background: @quiet@; } .spot:checked > box { background: @accent@; min-width: 14px; min-height: 14px; }
.more { background: none; border: none; box-shadow: none; padding: 8px 0; margin-top: 18px; color: @quiet@; font-weight: 550; font-size: 13px; } .more:hover { color: @ink@; }
.dot { border-radius: 99px; min-width: 9px; min-height: 9px; } .dot.good { background: @accent@; } .dot.bad { background: @warn@; } .dot.note { background: @quiet@; }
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
        super().__init__(application=app, title="Softfall Settings", default_width=940, default_height=800)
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
            self.stack.add_named(Gtk.ScrolledWindow(child=page, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True), key)
            build(page)
            tab = Gtk.ToggleButton(child=Gtk.Label(label=name, xalign=0), css_classes=["tab"], group=first)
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
        t, c = time.monotonic(), w / 2
        still = not Gtk.Settings.get_default().get_property("gtk-enable-animations")
        dark = Adw.StyleManager.get_default().get_dark()
        r = 13 + (0 if still else math.sin(t * 1.7) * 0.6)
        ice = (0.56, 0.85, 1.0) if dark else (0.10, 0.52, 0.76)
        for radius, alpha in ((r + 9, 0.08), (r + 5, 0.14)):
            cr.set_source_rgba(*ice, alpha)
            cr.arc(c, c, radius, 0, 7)
            cr.fill()
        cr.set_source_rgba(0.07, 0.08, 0.11, 0.92)
        cr.arc(c, c, r + 1.5, 0, 7)
        cr.fill()
        turn = 0.6 if still else t * 1.1
        cr.set_source_rgba(0.56, 0.85, 1.0, 0.95)
        cr.arc(c + math.cos(turn) * r * 0.3, c + math.sin(turn) * r * 0.3, r * 0.52, 0, 7)
        cr.fill()

    def turn(self, key):
        self.stack.set_visible_child_name(key)
        if key == "checkup":
            self.check()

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
        self.connect("close-request", lambda _: out.get_root() and keep() or False)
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
            v = round(out.get_value(), 2)
            self.save(name, int(v) if v.is_integer() else v)
            return GLib.SOURCE_REMOVE

        self.connect("close-request", lambda _: wait and keep() or False)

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

    def planner(self, page):
        page.append(label("Model", "title"))
        page.append(label("Plain commands never need one. Everything longer goes to the model you pick here.", "quiet", wrap=True))
        grid = Gtk.Grid(column_spacing=10, row_spacing=10, column_homogeneous=True, margin_top=20)
        self.details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        first, here_ = None, doctor.installed()
        for i, (key, (name, about)) in enumerate(PLANNERS.items()):
            words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            words.append(label(name, "name"))
            words.append(label(about if here_.get(key, True) else "not installed here", "quiet"))
            tile = Gtk.ToggleButton(child=words, css_classes=["tile"], group=first, active=key == self.conf["planner"])
            first = first or tile
            tile.update_property([Gtk.AccessibleProperty.LABEL], [name])
            tile.connect("toggled", lambda t, key=key: t.get_active() and (self.save("planner", key), self.detail(key)))
            grid.attach(tile, i % 2, i // 2, 1, 1)
        page.append(grid)
        page.append(self.details)
        self.detail(self.conf["planner"])
        page.append(label("The small model in front", "group"))
        page.append(label("It reads your words first and says whether there is anything to do. Only then is the model above asked, which costs far more.", "quiet", wrap=True))
        use = self.choice("decider.use", [("same", "The cheapest there"), ("off", "None, always ask"), ("systemone", "A decision model"), *((k, n) for k, (n, _) in PLANNERS.items())])
        self.row(page, "Which one", "The cheapest model of the same account, unless you choose another", use)
        self.gate = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.append(self.gate)
        use.connect("notify::selected", lambda *_: self.gatekeeper())
        self.gatekeeper()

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
                self.row(box, "Address", "One that answers at /systemone, such as llama-server" if use == "systemone" else "Empty means the one set for that model above", self.entry("decider.url", conf["url"]))
                self.secret(box, lambda: decide.chosen(self.conf)[1])
            hint = conf["model"] or ("The one it serves" if use == "systemone" else "The one it has loaded" if use == "local" else "Its own quick model")
            self.row(box, "Model", "The smaller the better", self.entry("decider.model", hint, width=250) if use == "systemone" else self.pick("decider.model", hint, self.small))
            if settings.EFFORTS[use]:
                self.row(box, "Thinking", "It answers with one word, so little is enough", self.effort("decider.effort", use))
        self.trial(box, "Asking it three questions…", lambda: decide.attempt(self.conf))

    def small(self):
        name, mine = decide.chosen(self.conf)
        return {"planner": name, name: mine}

    def detail(self, key):
        box = self.details
        while child := box.get_first_child():
            box.remove(child)
        box.append(label(PLANNERS[key][0], "group"))
        box.append(label(WHERE[key], "quiet", wrap=True))
        conf = self.conf[key]
        if key == "harness":
            self.row(box, "Command", "What starts the agent in ACP mode", self.entry(f"{key}.command", "qwen --acp", shlex.split, shlex.join))
        if key == "local":
            tiles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=14)
            box.append(tiles)
            self.find(tiles)
        if "url" in conf:
            urls = [*settings.APIS.values()]
            service = Gtk.DropDown.new_from_strings([*settings.APIS, "Another address"])

            def shown():
                now = self.conf[key]
                service.set_selected(urls.index(now["url"]) if now["url"] in urls else len(urls))
                address.set_text(now["url"])
                fields[0].set_text(now["model"])
                if key == "local":
                    self.find(tiles)

            def chosen(d, _):
                if d.get_selected() == len(urls):
                    address.grab_focus()
                else:
                    self.move(key, urls[d.get_selected()])
                    shown()

            def typed(name, url):
                if key == "anthropic":
                    self.save(name, url)
                elif self.move(key, url):
                    service.handler_block(watch)
                    shown()
                    service.handler_unblock(watch)

            address = self.entry(f"{key}.url", "Found by itself" if key == "local" else "https://", write=typed)
            if key == "openai":
                service.set_size_request(210, -1)
                self.row(box, "Service", "Each has its own key and its own models", service)
            service.set_selected(urls.index(conf["url"]) if conf["url"] in urls else len(urls))
            watch = service.connect("notify::selected", chosen)
            self.row(box, "Address", "Empty means the server that runs here" if key == "local" else "", address)
            self.secret(box, lambda: self.conf[key])
        hint = "The one it has loaded" if key == "local" else "Choose one" if "url" in conf else "Its own quick model"
        model = self.pick(f"{key}.model", hint, lambda: {**self.conf, "planner": key})
        fields = list(model)
        self.row(box, "Model", "Small models answer faster", model)
        self.row(box, "Thinking", "More is slower", self.effort(f"{key}.effort", key))
        self.trial(box, "Asking it to open the calculator…", lambda: attempt(self.conf))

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
                tile.connect("toggled", lambda t, url=url: t.get_active() and self.move("local", url) and GLib.idle_add(self.detail, "local") and None)
                grid.attach(tile, i % 2, i // 2, 1, 1)
            if self.servers:
                box.append(grid)
            else:
                box.append(label("No model server runs on this machine. Start Ollama, LM Studio, llama-server, vLLM or SGLang, then look again.", "warn", wrap=True))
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

    def secret(self, box, conf):
        """A key for the address in conf(), which is read when the key is saved."""
        secret = Gtk.PasswordEntry(placeholder_text="Paste it here", width_request=212, show_peek_icon=True)
        keep = Gtk.Button(label="Save", css_classes=["plain"])
        both = Gtk.Box(spacing=8)
        both.append(secret)
        both.append(keep)
        self.row(box, "Key", "Goes into your keyring, never into the settings file. A local server needs none.", both)

        def store(*_):
            text = secret.get_text().strip()
            if text:
                secret.set_text("")
                background(lambda: settings.save_key(conf(), text), lambda ok: keep.set_label("Saved" if ok is True else "Not saved"))

        keep.connect("clicked", store)
        secret.connect("activate", store)

    def trial(self, box, asking, attempt):
        test = Gtk.Button(label="Try it", css_classes=["plain", "main"], halign=Gtk.Align.START)
        said = label("", "quiet", wrap=True)
        line = Gtk.Box(spacing=16, margin_top=20)
        line.append(test)
        line.append(said)
        box.append(line)

        def go(_):
            test.set_sensitive(False)
            said.set_css_classes(["quiet"])
            said.set_label(asking)

            def show(out):
                bad = isinstance(out, Exception)
                said.set_css_classes(["warn" if bad else "good"])
                said.set_label(str(out) if bad else f"✓  {out}")
                test.set_sensitive(True)

            background(attempt, show)

        test.connect("clicked", go)

    def pick(self, name, hint, conf):
        """A field for a model, and the list to pick it from. conf() has the account it belongs to as its planner."""
        entry = self.entry(name, hint, width=250)
        button = Gtk.MenuButton(label="Browse")
        button.get_first_child().add_css_class("plain")
        button.set_popover(self.browse(name, entry, conf))
        both = Gtk.Box(spacing=8)
        both.append(entry)
        both.append(button)
        return both

    def browse(self, name, entry, conf):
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

        def chosen(_, row):
            entry.set_text(row.get_child().get_label())
            self.save(name, entry.get_text())
            pop.popdown()

        def show(names):
            if isinstance(names, Exception) or not names:
                note.set_label(str(names) if names else "It lists no models. Type the name instead.")
                return
            note.set_visible(False)
            for name in names:
                found.append(Gtk.Label(label=name, xalign=0))

        def load(_):
            while row := found.get_first_child():
                found.remove(row)
            note.set_label("Loading…")
            note.set_visible(True)
            background(lambda: models.available(conf()), show)

        found.connect("row-activated", chosen)
        pop.connect("map", load)
        return pop

    def voice(self, page):
        page.append(label("Listening", "title"))
        page.append(label("Speech is always recognized on this machine. The microphone is on only while the orb is open.", "quiet", wrap=True))
        page.append(label("Who and when", "group"))
        self.row(page, "Answer to", "Softfall drops everything else before a model sees it, except right after a request", self.choice("voice.attention", [("smart", "Requests"), ("name", "“Softfall …” only"), ("all", "Every word")]))
        self.people = Gtk.Box(spacing=8)
        self.row(page, "Voices it knows", "Once it knows one, it ignores strangers. Voice prints stay on this machine.", self.people)
        self.lesson = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, visible=False, margin_top=14, margin_bottom=14)
        page.append(self.lesson)
        self.show_people()
        page.append(label("Recognition", "group"))
        self.row(page, "Microphone", "", self.choice("voice.microphone", [("", "System default"), *doctor.microphones()]))
        self.hear(page)
        self.row(page, "Speech model", "", self.choice("voice.model", [(n, n) for n in settings.speech()]))
        page.append(label("Timing", "group"))
        self.row(page, "Stay with you after a request", "Until then everything you say goes straight to the model, as if you had said “Softfall”", self.scale("voice.follow", 0, 300, 10, "s", "Off"))
        self.row(page, "Pause that ends a sentence", "Shorter answers sooner, longer lets you think", self.scale("voice.pause", 0.2, 1.5, 0.05, "s"))
        self.row(page, "Pause while I dictate", "Time to think in a long text. Twice that in mid-sentence, half of it in other requests", self.scale("voice.write_pause", 0, 5, 0.1, "s"))
        fine = self.fold(page)
        self.row(fine, "How alike a voice must sound", "From 0 to 1. Higher keeps more strangers out and may miss you", self.scale("voice.match", 0.1, 0.6, 0.01))
        self.row(fine, "Processor threads", "For speech recognition", self.scale("voice.threads", 1, 16, 1))

    def hear(self, page):
        """A moment of the microphone, to see that it is the right one."""
        bar = Gtk.ProgressBar(width_request=190, valign=Gtk.Align.CENTER)
        button = Gtk.Button(label="Test", css_classes=["plain"])
        both = Gtk.Box(spacing=14)
        both.append(bar)
        both.append(button)
        row = self.row(page, "Is it hearing me?", "Press Test and say something. Nothing is kept", both)
        said = row.get_first_child().get_last_child()

        def listen():
            most = 0
            with subprocess.Popen([VOICE, here / "sound.py", self.conf["voice"]["microphone"]], stdout=subprocess.PIPE, text=True) as run:
                for step in run.stdout:
                    now = json.loads(step)["done"]
                    most = max(most, now)
                    GLib.idle_add(bar.set_fraction, now)
            if run.returncode:
                raise models.Trouble("It gives no sound. Choose another one, or see Checkup.")
            return most

        def done(most):
            bar.set_fraction(0)
            button.set_sensitive(True)
            said.set_label(str(most) if isinstance(most, Exception) else "It hears you." if most > 0.45 else "That was very quiet. Is it the right microphone?")

        def go(_):
            button.set_sensitive(False)
            said.set_label("Say something …")
            background(listen, done)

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
        """A small screen with the six places on it."""
        grid = Gtk.Grid(css_classes=["screen"], row_spacing=22, column_homogeneous=True)
        first, now = None, self.value("orb.position")
        for i, name in enumerate(("top-left", "top", "top-right", "bottom-left", "bottom", "bottom-right")):
            spot = Gtk.ToggleButton(css_classes=["spot"], group=first, active=name == now, tooltip_text=name.replace("-", " ").capitalize())
            spot.set_child(Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER))
            spot.update_property([Gtk.AccessibleProperty.LABEL], [name.replace("-", " ").capitalize()])
            first = first or spot
            spot.connect("toggled", lambda s, name=name: s.get_active() and self.save("orb.position", name))
            grid.attach(spot, i % 3, i // 3, 1, 1)
        return grid

    def checkup(self, page):
        page.append(label("Checkup", "title"))
        page.append(label("What Softfall needs on this machine, and what to do when something is missing.", "quiet", wrap=True))
        self.found = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=14)
        page.append(self.found)
        page.append(label("The settings file", "group"))
        page.append(label(f"Everything here is in {str(settings.path).replace(str(Path.home()), '~')}. You can edit it yourself, and an open orb follows at once.", "quiet", wrap=True))
        edit = Gtk.Button(label="Open the file", css_classes=["plain"])
        again = Gtk.Button(label="Start over", css_classes=["plain"])
        line = Gtk.Box(spacing=8, margin_top=14)
        line.append(edit)
        line.append(again)
        page.append(line)
        page.append(label(f"Softfall {settings.VERSION}", "quiet"))
        page.get_last_child().set_margin_top(26)

        def show(_):
            settings.path.parent.mkdir(parents=True, exist_ok=True)
            settings.path.touch()
            Gtk.FileLauncher.new(Gio.File.new_for_path(str(settings.path))).launch(self, None, None)

        def reset(b):
            if b.get_label() == "Start over":
                b.set_label("Put every setting back?")
                GLib.timeout_add_seconds(5, lambda: b.set_label("Start over") or GLib.SOURCE_REMOVE)
                return
            settings.reset()
            app = self.get_application()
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

    def look(self, page):
        page.append(label("Orb", "title"))
        page.append(label("Where it sits and what it shows.", "quiet"))
        page.append(label("Look", "group"))
        self.row(page, "Place", "Click where it should sit on your screen", self.place())
        self.row(page, "Say what it is doing", "A short line beside the orb, such as “Scrolling down”", self.switch("orb.captions"))
        if "GNOME" not in os.getenv("XDG_CURRENT_DESKTOP", ""):
            command = label(shutil.which("softfall") and "softfall" or str(here / "overlay.py"), "fix")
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
