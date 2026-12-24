"""The first run: what is missing is said at once and before any download, and GNOME starts the extension."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "softfall"))
import cli
import doctor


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

    def test_another_agent_that_is_there_is_named(self):
        with mock.patch.object(doctor.shutil, "which", lambda name: "/bin/codex" if name == "codex" else None):
            self.assertIn("Codex", doctor.account("Model", "claude", {"command": [], "model": ""})["fix"])


if __name__ == "__main__":
    unittest.main()
