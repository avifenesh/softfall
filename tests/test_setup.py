"""The first run: what is missing is said at once and before any download, and GNOME starts the extension."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "softfall"))
import brain
import cli
import doctor
import settings
import shortcut


@unittest.skipIf(sys.platform == "darwin", "Linux only")
class Setup(unittest.TestCase):
    def test_all_missing_packages_in_one_command_before_any_download(self):
        with (mock.patch.object(doctor, "family", lambda: "debian"), mock.patch.object(doctor, "desktop", lambda: "GNOME"), mock.patch.object(doctor, "has", lambda *a: False),
              mock.patch.object(doctor.shutil, "which", lambda name: None), mock.patch.object(doctor, "VOICE", Path("/none")), mock.patch.object(doctor, "run", lambda *a, **k: (1, "")),
              mock.patch.object(cli, "fetch") as fetch, mock.patch.object(cli, "call") as call):
            with self.assertRaises(cli.Stop) as stop:
                cli.setup(SimpleNamespace())
        for package in ("python3-venv", "gir1.2-gtk-4.0", "pipewire-bin", "libglib2.0-bin"):
            self.assertIn(package, str(stop.exception))
        fetch.assert_not_called()
        call.assert_not_called()

    def test_before_setup_it_says_setup(self):
        with mock.patch.object(doctor, "VOICE", Path("/none")), mock.patch.object(cli.sys, "stderr", SimpleNamespace(isatty=lambda: True)):
            self.assertIn("softfall setup", cli.start(None))

    def test_the_launcher_still_opens_the_orb_before_setup(self):
        with (mock.patch.object(doctor, "VOICE", Path("/none")), mock.patch.object(cli.sys, "stderr", SimpleNamespace(isatty=lambda: False)),
              mock.patch.object(doctor, "desktop", lambda: "Wayland"), mock.patch.object(cli.os, "execv") as execv):
            cli.start(None)
        execv.assert_called_once()

    def test_settings_without_gtk_say_what_to_install(self):
        with mock.patch.object(doctor, "has", lambda *a: False), mock.patch.object(cli.os, "execv") as execv:
            self.assertIn("GTK 4", cli.window(None))
        execv.assert_not_called()

    def gnome(self, on, off, linked):
        """What a setup on GNOME writes, given these settings."""
        wrote = {}

        def run(*cmd, **_):
            if cmd[:2] == ("gsettings", "get"):
                return 0, {"enabled-extensions": on, "disabled-extensions": off}[cmd[3]] + "\n"
            if cmd[:2] == ("gsettings", "set"):
                wrote[cmd[3]] = cmd[4]
            return 0, ""
        with tempfile.TemporaryDirectory() as tmp:
            at = Path(tmp) / "gnome-shell/extensions" / cli.UUID
            if linked:
                at.parent.mkdir(parents=True)
                at.symlink_to(root / "shell")
            with (mock.patch.object(cli, "data", Path(tmp)), mock.patch.object(cli, "call"), mock.patch.object(doctor, "run", run), mock.patch.object(doctor, "desktop", lambda: "GNOME"),
                  mock.patch.object(doctor, "hands", lambda: {"state": doctor.GOOD})):
                cli.link(root)
            self.assertTrue(at.is_symlink())
        return wrote

    def test_gnome_starts_the_extension(self):
        self.assertEqual(self.gnome("@as []", "@as []", False), {"enabled-extensions": f"['{cli.UUID}']"})
        self.assertEqual(self.gnome("['a@b']", "@as []", True), {"enabled-extensions": f"['a@b', '{cli.UUID}']"})  # linked by 0.4.1, never switched on

    def test_an_extension_switched_off_stays_off(self):
        self.assertEqual(self.gnome("['a@b']", f"['{cli.UUID}']", True), {})

    def test_a_package_the_release_lacks_is_left_out(self):
        with (mock.patch.object(doctor, "family", lambda: "debian"), mock.patch.object(doctor, "desktop", lambda: "Wayland"), mock.patch.object(doctor, "has", lambda *a: False),
              mock.patch.object(doctor, "run", lambda *a, **k: (100 if a[0] == "apt-cache" else 0, ""))):
            self.assertNotIn("layer", doctor.missing())
            self.assertIn("gtk", doctor.missing())

    def choice(self, have, server, answers, agents=()):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.toml"
            with (mock.patch.object(settings, "path", path), mock.patch.object(cli, "person", lambda: True), mock.patch.object(doctor, "installed", lambda: {k: k in have for k in doctor.AGENTS}),
                  mock.patch.object(cli.models, "servers", lambda: server), mock.patch.object(cli.models, "ready", lambda conf, name: True), mock.patch.object(cli.models, "agents", lambda: dict(agents)), mock.patch.object(cli, "say"), mock.patch("builtins.input", side_effect=answers) as asked):
                cli.choose()
                return path.exists() and settings.load()["planner"], asked.call_count

    def test_setup_asks_for_the_model_only_when_there_is_a_choice(self):
        ollama = [{"model": "qwen:8b", "name": "Ollama"}]
        self.assertEqual(self.choice(["claude"], [], []), (False, 0))
        self.assertEqual(self.choice([], [], []), (False, 0))
        self.assertEqual(self.choice(["claude", "codex"], ollama, ["9", "x", "3"]), ("local", 3))
        self.assertEqual(self.choice(["codex"], [], [""]), ("codex", 1))  # it is here, and still yours to choose
        self.assertEqual(self.choice(["claude"], [], ["2"], {"Qwen Code": ["qwen", "--acp"]}), ("harness", 1))
        self.assertEqual(self.choice(["codex", "pi"], [], [EOFError]), (False, 1))  # no answer is no choice
        self.assertEqual(self.choice(["codex", "pi"], [], [""]), ("codex", 1))

    def keys(self, desktop, name, before):
        """What a config holds after add(), and after remove()."""
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(shortcut.os.environ, {"XDG_CURRENT_DESKTOP": desktop}), mock.patch.object(shortcut, "config", Path(tmp)), mock.patch.object(doctor, "run", lambda *a, **k: (127, "")):
            file = Path(tmp) / name
            file.parent.mkdir()
            file.write_text(before)
            told = shortcut.add("softfall", "")
            after = file.read_text()
            shortcut.remove()
            return told, after, file.read_text()

    def test_the_shortcut_is_one_line_that_goes_again(self):
        for desktop, name, line in (("Hyprland", "hypr/hyprland.conf", "bind = CTRL ALT, space, exec, softfall"), ("Hyprland", "hypr/hyprland.lua", 'hl.bind("CTRL + ALT + space", hl.dsp.exec_cmd([[softfall]]))'),
                                    ("sway", "sway/config", "bindsym Ctrl+Mod1+space exec softfall"), ("i3", "i3/config", "bindsym Ctrl+Mod1+space exec --no-startup-id softfall")):
            _, after, gone = self.keys(desktop, name, "a = 1\nb = 2\n")
            self.assertIn(line, after)
            self.assertEqual(gone, "a = 1\nb = 2\n")

    def test_a_config_keeps_everything_else(self):
        odd = "# caf\udce9\r\nbindsym Mod4+Return exec foot"
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(shortcut.os.environ, {"XDG_CURRENT_DESKTOP": "sway"}), mock.patch.object(shortcut, "config", Path(tmp)), mock.patch.object(doctor, "run", lambda *a, **k: (0, "")):
            real, file = Path(tmp) / "dotfiles", Path(tmp) / "sway/config"
            file.parent.mkdir()
            file.symlink_to(real)
            real.write_bytes(odd.encode(errors="surrogateescape"))
            shortcut.add("softfall", "")
            self.assertTrue(shortcut.there() and file.is_symlink())
            with mock.patch.object(shortcut.os, "replace", side_effect=OSError(28, "No space left on device")):
                self.assertIn("still has", shortcut.remove()[0])
            self.assertEqual(sorted(x.name for x in Path(tmp).iterdir()), ["dotfiles", "sway"])
            shortcut.os.environ["XDG_CURRENT_DESKTOP"] = "GNOME"
            self.assertEqual(shortcut.remove(), [])
            self.assertEqual(shortcut.read(file), odd + "\r\n")
            real.chmod(0o444)
            shortcut.os.environ["XDG_CURRENT_DESKTOP"] = "sway"
            self.assertIn("read-only", shortcut.add("softfall", ""))
            real.chmod(0o644)
            file.write_text(f"# {shortcut.NOTE}\nbindsym Mod4+Return exec foot\n")  # they took our line out themselves
            shortcut.remove()
            self.assertEqual(file.read_text(), "bindsym Mod4+Return exec foot\n")

    def test_keys_are_found_however_they_are_written(self):
        for text in ("bind = CTRL_ALT, space, exec, x", "bind = CTRLALT, SPACE, exec, x", "$m = CTRL ALT\nbind = $m, space, exec, x", "set $mod Mod1\nbindsym $mod+Ctrl+space exec x", 'hl.bind("CTRL + ALT + space", x)', "bindcode Ctrl+Mod1+65 exec x",
                     "bindsym {\n  Ctrl+Mod1+space exec x\n}", 'hl.bind(\n  "CTRL + ALT + space",\n  x)', "$a = ALT\n$m = CTRL $a\nbind = $m, space, exec, x"):
            self.assertTrue(shortcut.taken(text.splitlines()), text)
        for text in ("bind = CTRL ALT, backspace, exec, x", "bind = SUPER, space, exec, x", "kb_options = ctrl:nocaps,grp:alt_space_toggle", "# bind = CTRL ALT, space, exec, x", "set $mod Mod4\nbindsym $mod+Ctrl+space exec x"):
            self.assertFalse(shortcut.taken(text.splitlines()), text)
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "keys.conf").write_text("bind = CTRL ALT, space, exec, x\n")
            (Path(tmp) / "main").write_text("source = ./k*.conf\n")
            self.assertTrue(shortcut.taken(shortcut.whole(Path(tmp) / "main", set())))

    def test_keys_that_are_taken_stay_as_they_are(self):
        mine = "bindsym Ctrl+Mod1+space exec rofi\n"
        told, after, _ = self.keys("sway", "sway/config", mine)
        self.assertIn("already", told)
        self.assertEqual(after, mine)

    def test_a_new_person_gets_three_hints_and_an_old_one_none(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(settings, "welcome", Path(tmp) / "welcome"), mock.patch.object(brain, "Hands"), mock.patch.object(brain, "Planner"), mock.patch.object(brain.decide, "Decider"):
            told = []
            b = brain.Brain(SimpleNamespace(send=lambda **m: told.append(m.get("text"))))
            b.conf, b.hands.apps = settings.DEFAULTS, {"calculator": "calc.desktop"}
            b.hands.title = lambda app: "Calculator"
            b.hint = lambda wait: b.show_hint()
            b.greet()
            self.assertIn("open Calculator", told[-1])
            count = len(told)
            b.show_hint()
            self.assertEqual(len(told), count)  # nothing was done since
            b.moved = True
            b.show_hint()
            self.assertIn("15 times 4", told[-1])
            b.moved = True
            b.show_hint()
            self.assertEqual((b.tour, settings.welcome.read_text()), (0, "done"))
            count = len(told)
            again = brain.Brain(b.shell)
            again.greet()
            self.assertEqual(len(told), count)

    def test_the_command_for_a_shortcut_is_one_the_desktop_finds(self):
        with mock.patch.object(cli.shutil, "which", lambda name: f"/home/dana/.bun/bin/{name}"):
            self.assertEqual(cli.command(Path("/home/dana/app")), '/usr/bin/python3 "/home/dana/app/softfall/cli.py"')
            with mock.patch.object(cli, "packaged", True):
                self.assertEqual(cli.command(Path("/usr/share/softfall")), "softfall")

    def test_another_agent_that_is_there_is_named(self):
        with mock.patch.object(doctor.shutil, "which", lambda name: "/bin/codex" if name == "codex" else None):
            with mock.patch.object(cli.models, "servers", list), mock.patch.object(cli.models, "signed_in", lambda name: True):
                now = doctor.planner(settings.DEFAULTS)
                self.assertEqual((now["state"], now["fix"].endswith("choose what is here under Model: Codex.")), (doctor.BAD, True), now)
                now = doctor.planner({**settings.DEFAULTS, "planner": "codex"})
                self.assertEqual((now["state"], "Also here" in now["text"]), (doctor.GOOD, False))


class MacDoctor(unittest.TestCase):
    def test_mac_hands_checks_binary_presence_and_doctor_json(self):
        with mock.patch.object(doctor, "mac_helper", lambda: ""):
            res, report = doctor.mac_hands()
            self.assertEqual((res["name"], res["state"], report), ("Desktop", doctor.BAD, None))
            self.assertIn("missing", res["text"])
        with tempfile.TemporaryDirectory() as tmp:
            bin_path = Path(tmp) / "computer-use-mac"
            bin_path.write_text("#!/bin/sh\n")
            bin_path.chmod(0o644)
            with mock.patch.object(doctor, "mac_helper", lambda: str(bin_path)):
                res, report = doctor.mac_hands()
                self.assertEqual((res["state"], report), (doctor.BAD, None))
                self.assertIn("not executable", res["text"])
            bin_path.chmod(0o755)
            with mock.patch.object(doctor, "mac_helper", lambda: str(bin_path)), mock.patch.object(doctor, "run", lambda *a, **k: (1, "boom")):
                res, report = doctor.mac_hands()
                self.assertEqual((res["state"], report), (doctor.BAD, None))
            payload = '{"version":"0.2.0","accessibility":true,"screen_recording":true}'
            with mock.patch.object(doctor, "mac_helper", lambda: str(bin_path)), mock.patch.object(doctor, "run", lambda *a, **k: (0, payload)):
                res, report = doctor.mac_hands()
                self.assertEqual(res["state"], doctor.GOOD)
                self.assertIn("0.2.0", res["text"])
                self.assertEqual(report["accessibility"], True)

    def test_mac_permissions_reports_tcc_states(self):
        cases = (
            ({"accessibility": True, "screen_recording": True, "microphone": "authorized"}, doctor.GOOD, "allowed"),
            ({"accessibility": False, "screen_recording": True, "microphone": "authorized"}, doctor.BAD, "Accessibility"),
            ({"accessibility": True, "screen_recording": True, "microphone": "denied"}, doctor.BAD, "Microphone"),
            ({"accessibility": True, "screen_recording": False, "microphone": "authorized"}, doctor.NOTE, "Screen Recording"),
            ({"accessibility": True, "screen_recording": True, "microphone": "not_determined"}, doctor.NOTE, "Microphone"),
            ({"accessibility": None, "screen_recording": None, "microphone": None}, doctor.NOTE, "Could not read"),
        )
        for status, expected_state, needle in cases:
            with mock.patch.object(doctor, "tcc_status", lambda _report=None, s=status: s):
                got = doctor.mac_permissions()
                self.assertEqual((got["name"], got["state"]), ("Permissions", expected_state), status)
                self.assertIn(needle, got["text"], status)

    def test_mac_microphone_uses_coreaudio_enumeration(self):
        conf = {**settings.DEFAULTS, "voice": {**settings.DEFAULTS["voice"], "microphone": ""}}
        with mock.patch.object(settings, "MAC", True):
            with mock.patch.object(doctor, "mac_microphones", lambda: []):
                got = doctor.microphone(conf)
                self.assertEqual(got["state"], doctor.BAD)
            with mock.patch.object(doctor, "mac_microphones", lambda: [("uid-1", "MacBook Pro Microphone")]):
                got = doctor.microphone(conf)
                self.assertEqual(got["state"], doctor.GOOD)
                self.assertIn("MacBook Pro Microphone", got["text"])
                missing_conf = {**conf, "voice": {**conf["voice"], "microphone": "uid-missing"}}
                self.assertEqual(doctor.microphone(missing_conf)["state"], doctor.BAD)
                chosen_conf = {**conf, "voice": {**conf["voice"], "microphone": "uid-1"}}
                self.assertEqual(doctor.microphone(chosen_conf), doctor.item("Microphone", doctor.GOOD, "MacBook Pro Microphone"))
            with mock.patch.object(doctor, "mac_microphones", lambda: [("uid-1", "Mic A"), ("uid-2", "Mic B")]):
                got = doctor.microphone(conf)
                self.assertEqual(got["state"], doctor.GOOD)
                self.assertIn("2 available", got["text"])

    def test_mac_checks_order_includes_desktop_permissions_and_microphone(self):
        with (mock.patch.object(settings, "MAC", True),
              mock.patch.object(doctor, "file", lambda: (settings.DEFAULTS, doctor.item("Settings", doctor.GOOD, "ok"))),
              mock.patch.object(doctor, "mac_hands", lambda: (doctor.item("Desktop", doctor.GOOD, "ok"), {"accessibility": True, "screen_recording": True})),
              mock.patch.object(doctor, "tcc_status", lambda _r=None: {"accessibility": True, "screen_recording": True, "microphone": "authorized"}),
              mock.patch.object(doctor, "mac_microphones", lambda: [("uid-1", "Built-in Mic")]),
              mock.patch.object(doctor, "ears", lambda _c: doctor.item("Speech", doctor.GOOD, "ok")),
              mock.patch.object(doctor, "listener", lambda _c: []),
              mock.patch.object(doctor, "planner", lambda _c: doctor.item("Model", doctor.GOOD, "ok")),
              mock.patch.object(doctor, "gate", lambda _c: doctor.item("Small model", doctor.GOOD, "ok"))):
            names = [row["name"] for row in doctor.checks()]
        self.assertEqual(names, ["Settings", "Desktop", "Permissions", "Microphone", "Speech", "Model", "Small model"])


if __name__ == "__main__":
    unittest.main()
