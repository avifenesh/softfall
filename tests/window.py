"""Change every control in the settings window and see that the file follows, and what a refusal looks like. Run inside desk.sh."""

import os
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
os.environ["SOFTFALL_SETTINGS"] = str(Path(tempfile.mkdtemp(dir=os.environ["XDG_CACHE_HOME"])) / "settings.toml")
sys.path.insert(0, str(root / "softfall"))
import settings
import window
from gi.repository import Adw, GLib, Gtk

bad = 0


def check(what, ok, more=""):
    global bad
    bad += not ok
    print("ok  " if ok else "FAIL", what, more)


def settle(ms=60):
    loop = GLib.MainLoop()
    GLib.timeout_add(ms, loop.quit)
    loop.run()


def every(widget, kind):
    if isinstance(widget, kind):
        yield widget
    child = widget.get_first_child()
    while child:
        yield from every(child, kind)
        child = child.get_next_sibling()


def go(app):
    changed = set()
    keep, settings.save = settings.save, lambda name, value: (keep(name, value), changed.add(name))
    win = window.Window(app)
    win.present()
    settle(500)
    for planner in settings.PLANNERS:
        for use in ("same", "off", "systemone", planner):
            settings.save("planner", planner)
            settings.save("decider.use", use)
            win.conf = settings.load()
            win.detail(planner)
            win.gatekeeper()
            settle(20)
    win.move("openai", settings.APIS["OpenRouter"])
    check("another service comes without the old model", (win.conf["openai"]["url"], win.conf["openai"]["model"]) == (settings.APIS["OpenRouter"], ""))
    win.conf["planner"] = "openai"
    win.detail("openai")
    typed = next(e for e in every(win.details, Gtk.Entry) if e.get_text().startswith("http"))
    typed.set_text("https://models.example/v1")
    typed.emit("activate")
    service = next(d for d in every(win.details, Gtk.DropDown))
    check("a typed address shows as another service", service.get_selected() == len(settings.APIS) and settings.load()["openai"]["url"] == "https://models.example/v1")
    service.set_selected(3)
    check("and a chosen service fills the address", typed.get_text() == settings.APIS["Groq"] == settings.load()["openai"]["url"])
    win.detail("local")
    pages = [win.stack.get_child_by_name(n) for n in ("planner", "voice", "acting", "you", "orb")]
    for page in pages:
        for one in list(every(page, Gtk.Switch)):
            one.set_active(not one.get_active())
        for one in list(every(page, Gtk.Scale)):
            one.set_value(one.get_adjustment().get_upper())
        settle(500)
        for one in list(every(page, Gtk.DropDown)):
            for i in range(one.get_model().get_n_items()):
                one.set_selected(i)
                settle(5)
        for one in list(every(page, Gtk.ToggleButton)):
            if "spot" in one.get_css_classes() or "tile" in one.get_css_classes():
                one.set_active(True)
                settle(5)
    check("every way to a model has its tile", set(win.choices) == {"auto", *settings.PLANNERS}, set(win.choices))
    for name, tile in win.choices.items():
        tile.set_active(True)
        settle(5)
        for one in list(every(win.details, Gtk.DropDown)):
            one.set_selected(one.get_model().get_n_items() - 1)
        for one in [e for e in every(win.details, Gtk.Entry)]:
            one.set_text("http://127.0.0.1:9/v1" if one.get_text().startswith("http") or one.get_placeholder_text() == "Found by itself" else "qwen --acp")
            one.emit("activate")
        check(f"{name} is chosen", settings.load()["planner"] == name)
    check("every speech model has its tile", set(win.speakers) == set(settings.SPEAKERS), set(win.speakers))
    for name, tile in win.speakers.items():
        tile.set_active(True)
        settle(5)
        for one in list(every(win.speech, Gtk.Scale)):
            one.set_value(one.get_adjustment().get_upper())
        check(f"{name} writes down what is said", settings.load()["speech"]["use"] == name)
        settle(350)
    win.speakers["openai"].set_active(True)
    service = next(d for d in every(win.speech, Gtk.DropDown) if d.get_model().get_n_items() == len(settings.SPEECHES) + 1)
    service.set_selected(1)
    check("a speech service brings its address", settings.load()["speech"]["url"] == settings.SPEECHES["Groq"][0])
    settle(400)
    values = settings.load()
    for name, (_, high) in settings.RANGES.items():
        table, key = name.split(".")
        check(f"{name} moves with its slider", name in changed and values[table][key] <= high, values[table][key])
    for name in ("behavior.see", "behavior.start_early", "behavior.ask", "behavior.accept_requests", "orb.captions"):
        table, key = name.split(".")
        check(f"{name} is switched", values[table][key] != settings.DEFAULTS[table][key])
    for name in ("orb.position", "behavior.pace", "voice.attention", "decider.use", "harness.command", "local.url", "openai.model", "claude.effort", "pi.effort"):
        check(f"{name} is saved", name in changed)

    acting = pages[2]
    safe = next(e for e in every(acting, Gtk.Entry) if e.get_placeholder_text() == "close it, or yes")
    safe.set_text("yeah")
    safe.emit("activate")
    check("a bad safe word is refused, with the reason", win.warn.get_visible() and "safe word" in win.warn.get_label() and not settings.load()["behavior"]["safe_word"], win.warn.get_label())
    safe.set_text("blue whale")
    safe.emit("activate")
    check("a good one is kept, and the reason goes", not win.warn.get_visible() and settings.load()["behavior"]["safe_word"] == "blue whale")
    view = next(every(pages[3], Gtk.TextView))
    view.get_buffer().set_text("My browser is Firefox.")
    win.close()
    settle(200)
    check("instructions are kept when the window closes", settings.load()["behavior"]["instructions"] == "My browser is Firefox.")

    settings.path.write_text('[orb]\nposition = "left"\n')
    win = window.Window(app)
    win.present()
    settle(300)
    check("a mistake in the file is named", win.warn.get_visible() and "orb.position" in win.warn.get_label(), win.warn.get_label())
    win.turn("checkup")
    settle(9000)
    names = [w.get_label() for w in every(win.found, Gtk.Label)]
    check("the checkup lists everything", {"Settings", "Orb", "Desktop", "Microphone", "Speech", "Model", "Small model"} <= set(names), names[:6])
    again = next(b for b in every(win.stack.get_child_by_name("checkup"), Gtk.Button) if b.get_label() == "Start over")
    again.emit("clicked")
    check("starting over asks first", settings.path.exists() and again.get_label() != "Start over")
    again.emit("clicked")
    settle(300)
    check("then everything is back", not settings.path.exists() and settings.load() == settings.DEFAULTS)
    app.quit()


app = Adw.Application(application_id="io.softfall.SettingsTest")
app.connect("activate", go)
app.run()
sys.exit(bool(bad))
