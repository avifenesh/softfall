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

    def choice(self, have, server, answers):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.toml"
            with (mock.patch.object(settings, "path", path), mock.patch.object(cli, "person", lambda: True), mock.patch.object(doctor, "installed", lambda: {k: k in have for k in doctor.AGENTS}),
                  mock.patch.object(cli.models, "servers", lambda: server), mock.patch.object(cli, "say"), mock.patch("builtins.input", side_effect=answers) as asked):
                cli.choose()
                return path.exists() and settings.load()["planner"], asked.call_count

    def test_setup_asks_for_the_model_only_when_there_is_a_choice(self):
        ollama = [{"model": "qwen:8b", "name": "Ollama"}]
        self.assertEqual(self.choice(["claude"], [], []), (False, 0))
        self.assertEqual(self.choice([], [], []), (False, 0))
        self.assertEqual(self.choice(["claude", "codex"], ollama, ["9", "x", "3"]), ("local", 3))
        self.assertEqual(self.choice(["codex"], [], [""]), ("codex", 1))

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
            b.show_hint()
            self.assertIn("15 times 4", told[-1])
            b.show_hint()
            self.assertEqual((b.tour, settings.welcome.read_text()), (0, "done"))
            count = len(told)
            again = brain.Brain(b.shell)
            again.greet()
            self.assertEqual(len(told), count)

    def test_another_agent_that_is_there_is_named(self):
        with mock.patch.object(doctor.shutil, "which", lambda name: "/bin/codex" if name == "codex" else None):
            self.assertIn("Codex", doctor.account("Model", "claude", {"command": [], "model": ""})["fix"])


if __name__ == "__main__":
    unittest.main()
