"""The Mac settings window talks to the settings, the models and the voice files through this: JSON lines in, JSON lines out."""

import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import decide
import doctor
import models
import settings
import speech
from planner import attempt

here = Path(__file__).resolve().parent
lock = threading.Lock()


def send(**msg):
    with lock:
        print(json.dumps(msg), flush=True)


def load():
    try:
        conf, wrong = settings.load(), ""
    except settings.Wrong as err:
        conf, wrong = settings.DEFAULTS, str(err)
    return {"messages": [[name, url] for name, url in settings.MESSAGES.items()], "speeches": [[name, url, model] for name, (url, model) in settings.SPEECHES.items()],
            "agents": [[name, command, bool(shutil.which(command[0]))] for name, command in settings.AGENTS.items()], "found": settings.found_keys(), "where": settings.WHERE, "heard": settings.HEARD, "conf": conf, "wrong": wrong, "voices": settings.speech(), "people": sorted(f.stem for f in settings.people.glob("*.npy")), "kept": settings.memories(),
            "efforts": settings.EFFORTS, "apis": [[name, url] for name, url in settings.APIS.items()], "missing": [k for k, there in doctor.installed().items() if not there], "file": str(settings.path)}


def level(seq):
    """How loud the microphone is, for a few seconds."""
    with subprocess.Popen([sys.executable, here / "sound.py", settings.load()["voice"]["microphone"]], stdout=subprocess.PIPE, text=True) as run:
        for line in run.stdout:
            send(id=seq, done=json.loads(line)["done"])
    if run.returncode:
        raise models.Trouble("I could not hear you. Check the microphone.")
    return True


def reset():
    settings.reset()
    return load()


def learn(seq, name):
    who = "".join(c for c in name if c.isalnum() or c in " -").strip()
    if not who:
        raise models.Trouble("It needs a name.")
    cmd = [sys.executable, here / "people.py", settings.speaker, settings.load()["voice"]["microphone"], settings.people / f"{who}.npy"]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as run:
        for line in run.stdout:
            send(id=seq, done=json.loads(line)["done"])
    if run.returncode:
        raise models.Trouble("I could not hear you. Check the microphone.")
    return load()


def forget(name):
    (settings.people / f"{Path(name).name}.npy").unlink(missing_ok=True)
    return load()


def drop(line):
    """Forget one remembered line, or all of them."""
    settings.remember([x for x in settings.memories() if line is not None and x != line])
    return load()


def asked(name):
    """The settings with this one as the planner. "decider" is the small model in front."""
    conf = settings.load()
    if name != "decider":
        return {**conf, "planner": name}
    name, mine = decide.chosen(conf)
    return {"planner": name, name: mine}


def move(name, url):
    settings.move(name, url)
    return load()


def keyed(name):
    """The table whose key this is about."""
    conf = settings.load()
    return (decide.chosen(conf) or ("", {}))[1] if name == "decider" else conf[name]


def heard(seq):
    return speech.trial(settings.load(), lambda kind, value: send(id=seq, **{"done": value} if kind == "level" else {"now": kind, "text": value}))


def answer(m):
    do, seq = m["do"], m["id"]
    try:
        if do == "save":
            table, _, key = m["name"].rpartition(".")
            if key == "url" and table in ("openai", "anthropic", "local", "speech"):
                settings.move(table, m["value"])
            else:
                settings.save(m["name"], m["value"])
        out = {
            "load": load, "save": load, "reset": reset, "level": lambda: level(seq), "checks": doctor.checks, "try": lambda: (decide.attempt if m.get("name") == "decider" else attempt)(settings.load()), "learn": lambda: learn(seq, m["name"]), "forget": lambda: forget(m["name"]), "drop": lambda: drop(m.get("line")),
            "models": lambda: speech.offered(settings.load()) if m["name"] == "speech" else models.available(asked(m["name"])), "servers": models.servers, "loggedout": doctor.loggedout, "move": lambda: move(m["name"], m["value"]), "key": lambda: settings.save_key(keyed(m["name"]), m["value"]),
            "about_key": lambda: settings.about_key(keyed(m["name"])), "drop_key": lambda: settings.drop_key(keyed(m["name"])), "heard": lambda: heard(seq), "inuse": lambda: doctor.inuse(settings.load()), "asleep": lambda: models.asleep(models.servers()), "file": lambda: str(settings.make()),
        }[do]()
        send(id=seq, ok=out)
    except Exception as err:
        send(id=seq, error=str(err))


for text in sys.stdin:
    m = json.loads(text)
    if m["do"] in ("save", "reset", "move"):  # one after the other, and before whatever is asked next
        answer(m)
    else:
        threading.Thread(target=answer, args=(m,), daemon=True).start()
