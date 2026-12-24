"""What npm, cargo and the packages carry is what the folder holds, under one version."""

import json
import re
import sys
import tomllib
import unittest
from pathlib import Path
from unittest import mock

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "softfall"))
import cli
import doctor
import settings


class Release(unittest.TestCase):
    def test_one_version(self):
        self.assertEqual(json.loads((root / "package.json").read_text())["version"], settings.VERSION)
        self.assertEqual(tomllib.loads((root / "Cargo.toml").read_text())["package"]["version"], settings.VERSION)

    def test_cargo_carries_every_file(self):
        carried = set(re.findall(r'^    \("([^"]+)", include_str!\("\.\./([^"]+)"\)\)', (root / "launch/main.rs").read_text(), re.MULTILINE))
        here = [*root.glob("softfall/*.py"), root / "softfall/gate.json", root / "softfall.svg", *root.glob("shell/*.*"), *root.glob("shell/schemas/*.xml")]
        self.assertEqual(carried, {(str(f.relative_to(root)),) * 2 for f in here})

    def test_npm_carries_every_file(self):
        carried = {f for pattern in json.loads((root / "package.json").read_text())["files"] for f in root.glob(pattern)}
        self.assertLessEqual({*root.glob("softfall/*.py"), root / "softfall/gate.json", root / "softfall.svg", *root.glob("shell/*.*"), *root.glob("shell/schemas/*.xml")}, carried)

    def test_pip_carries_every_file(self):
        targets = tomllib.loads((root / "pyproject.toml").read_text())["tool"]["hatch"]["build"]["targets"]
        here = {*root.glob("softfall/*.py"), root / "softfall/gate.json", *root.glob("shell/*.*"), *root.glob("shell/schemas/*.xml")}
        for name in ("sdist", "wheel"):
            self.assertLessEqual(here, {f for pattern in targets[name]["include"] for f in root.glob(pattern[1:])}, name)

    def test_a_wrong_download_is_thrown_away(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            source, at = Path(tmp) / "source", Path(tmp) / "new/file"
            source.write_text("not what was expected")
            with mock.patch("builtins.print"), self.assertRaisesRegex(cli.Stop, "thrown away"):
                cli.fetch(source.as_uri(), at, "0" * 64)
            self.assertEqual(list(at.parent.iterdir()), [])

    def test_uninstall_leaves_what_is_not_ours(self):
        import os
        import subprocess
        import tempfile
        for extra in ([], ["--all"]):
            with tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)
                env = {**{k: v for k, v in os.environ.items() if not k.startswith("XDG_")}, "DBUS_SESSION_BUS_ADDRESS": "unix:path=/none", "HOME": tmp, "PATH": "/usr/bin:/bin", "SOFTFALL_SETTINGS": str(home / "settings.toml")}
                ours = [".local/share/softfall/" + x for x in ("voice/bin/python", "app/softfall/cli.py", "models/stt/phonon-2/config.json", "models/vad/silero_vad.onnx", "speaker.onnx")]
                person = [".local/share/softfall/memory.txt", ".local/share/softfall/people/Dana.npy", "settings.toml"]
                other = ["letter.txt", ".local/share/softfall/models/stt/mine/config.json", ".local/share/gnome-shell/extensions/other/x"]
                for f in ours + person + other:
                    (home / f).parent.mkdir(parents=True, exist_ok=True)
                    (home / f).write_text("")
                got = subprocess.run([sys.executable, root / "softfall/cli.py", "uninstall", *extra], env=env, check=False, capture_output=True, text=True)
                self.assertEqual((got.returncode, got.stderr), (0, ""))
                self.assertEqual([f for f in ours if (home / f).exists()], [])
                self.assertEqual([f for f in other if not (home / f).exists()], [])
                self.assertEqual([f for f in person if (home / f).exists()], [] if extra else person)

    def test_every_download_is_pinned(self):
        for name, _, sha, url in cli.MODELS + cli.SMALL:
            self.assertRegex(sha, r"^[0-9a-f]{64}$", name)
            self.assertNotRegex(url, r"/(main|master|latest)/", name)
        self.assertEqual(len(cli.HELPERS), 8)

    def test_every_distribution_has_the_same_things(self):
        named = [set(names) - {"venv"} for _, names in doctor.PACKAGES.values()]
        self.assertTrue(all(n == named[0] for n in named))


if __name__ == "__main__":
    unittest.main()
