"""What npm, cargo and the packages carry is what the folder holds, under one version."""

import hashlib
import importlib.util
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import tomllib
import unittest
from pathlib import Path
from unittest import mock

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "softfall"))
import cli
import doctor
import settings

LINUX_ONLY_MODULES = {"cli.py", "drop.py", "gnome.py", "linux.py", "overlay.py", "shortcut.py", "window.py"}


class Release(unittest.TestCase):
    def test_one_version(self):
        self.assertEqual(json.loads((root / "package.json").read_text())["version"], settings.VERSION)
        self.assertEqual(tomllib.loads((root / "Cargo.toml").read_text())["package"]["version"], settings.VERSION)
        pyproject = tomllib.loads((root / "pyproject.toml").read_text())
        self.assertEqual(pyproject["tool"]["hatch"]["version"]["path"], "softfall/settings.py")
        cask = (root / "Casks/softfall.rb").read_text()
        match = re.search(r'^\s*version\s+"([^"]+)"', cask, re.MULTILINE)
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), settings.VERSION)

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

    def test_mac_build_copies_every_mac_module(self):
        build_sh = (root / "mac/build.sh").read_text()
        match = re.search(r'\(cd \.\./softfall && cp ([^"]+) "\.\./mac/\$app/Contents/Resources/brain/"\)', build_sh)
        self.assertIsNotNone(match, "brain copy line not found in mac/build.sh")
        copied = set(match.group(1).split())
        expected = {f.name for f in root.glob("softfall/*.py") if f.name not in LINUX_ONLY_MODULES} | {"gate.json"}
        self.assertEqual(copied, expected)

    def test_mac_target_and_release_hygiene(self):
        info = plistlib.loads((root / "mac/Info.plist").read_bytes())
        self.assertEqual(info["LSMinimumSystemVersion"], "14.0")
        build_sh = (root / "mac/build.sh").read_text()
        self.assertIn("-target arm64-apple-macos14.0", build_sh)
        self.assertIn("Sources/Speech.swift", build_sh)
        self.assertIn("git rev-list --count", build_sh)
        self.assertIn("CFBundleVersion", build_sh)
        env = {**os.environ, "RELEASE": "1", "COMPUTER_USE_MAC": str(root / "nonexistent")}
        for script in ("mac/build.sh", "package/mac.sh"):
            got = subprocess.run(["bash", str(root / script)], env=env, check=False, capture_output=True, text=True)
            self.assertNotEqual(got.returncode, 0, script)
            self.assertIn("COMPUTER_USE_MAC", got.stderr, script)

    def test_mac_dmg_packaging_and_cask_template(self):
        mac_sh = (root / "package/mac.sh").read_text()
        self.assertIn("export RELEASE=1", mac_sh)
        self.assertIn("Softfall-mac-arm64.dmg", mac_sh)
        self.assertIn("Softfall-mac-arm64.dmg.sha256", mac_sh)
        self.assertIn("Softfall-mac-arm64.zip", mac_sh)
        self.assertIn("Softfall-mac-arm64.zip.sha256", mac_sh)
        self.assertIn("hdiutil create", mac_sh)
        self.assertIn("codesign --force --timestamp --sign", mac_sh)
        cask = (root / "Casks/softfall.rb").read_text()
        self.assertIn('cask "softfall" do', cask)
        self.assertIn("Softfall-mac-#{arch}.zip", cask)
        self.assertRegex(cask, r'sha256 "[a-f0-9]{64}"')
        self.assertIn('depends_on macos: ">= :sequoia"', cask)
        self.assertIn("depends_on arch: :arm64", cask)
        self.assertIn('app "Softfall.app"', cask)
        self.assertIn('depends_on formula: "uv"', cask)
        self.assertIn('softfall setup --no-app', cask)

    def test_linux_packaging_polish(self):
        after_sh = (root / "package/after.sh").read_text()
        self.assertIn("gtk-update-icon-cache", after_sh)
        self.assertIn("update-desktop-database", after_sh)
        try_sh = (root / "package/try.sh").read_text()
        self.assertIn("arm64", try_sh)
        self.assertIn("aarch64", try_sh)
        self.assertIn("--platform", try_sh)
        self.assertNotIn("/tmp/", try_sh)
        got = subprocess.run(["bash", str(root / "package/try.sh"), "--arch", "riscv64"], check=False, capture_output=True, text=True)
        self.assertNotEqual(got.returncode, 0)
        self.assertIn("Unsupported architecture", got.stderr)

    def test_workflows_cover_ci_and_publish(self):
        ci_yml = (root / ".github/workflows/ci.yml").read_text()
        self.assertIn("unittest discover tests", ci_yml)
        self.assertIn("tests/test_release.py", ci_yml)
        self.assertIn("Softfall --rehearse", ci_yml)
        self.assertIn("RELEASE=1 mac/build.sh", ci_yml)
        publish_yml = (root / ".github/workflows/publish.yml").read_text()
        self.assertIn('GITHUB_REF" != "refs/tags/v$version"', publish_yml)
        self.assertIn('git rev-parse "refs/tags/v$version^{commit}"', publish_yml)
        for expected in ("pypi:", "crates:", "npm:", "mac:", "Softfall-mac-arm64.dmg", "Softfall-mac-arm64.zip", "sha256", "cargo publish", "npm publish", "gh-action-pypi-publish"):
            self.assertIn(expected, publish_yml)

    def test_resume_partial_mac_upload(self):
        publish = (root / ".github/workflows/publish.yml").read_text()
        step = publish.split("- name: Attach macOS artifacts", 1)[1].split("- name:", 1)[0]
        script = textwrap.dedent(step.split("run: |", 1)[1])
        # Reject duplicate uploads and serve the already-published bytes on download.
        fake = """
        gh() {
            case "$2" in
              view) ls -1 "$REMOTE" ;;
              download) cp "$REMOTE/$7" "$9" ;;
              upload)
                shift 5
                for file in "$@"; do
                    dest="$REMOTE/$(basename "$file")"
                    [ ! -e "$dest" ] || { echo "duplicate $dest" >&2; return 1; }
                    cp "$file" "$dest"
                done ;;
              *) return 2 ;;
            esac
        }
        """
        with tempfile.TemporaryDirectory() as tmp:
            remote = Path(tmp, "remote")
            remote.mkdir()
            dist = Path(tmp, "dist")
            dist.mkdir()
            zip_name, dmg_name = ("Softfall-mac-arm64." + ext for ext in ("zip", "dmg"))
            (remote / zip_name).write_bytes(b"already published")
            for name in (zip_name, dmg_name):
                (dist / name).write_bytes(b"new build")
                digest = hashlib.sha256(b"new build").hexdigest()
                (dist / (name + ".sha256")).write_text(f"{digest}  {name}\n")
            env = dict(os.environ, REMOTE=str(remote), GITHUB_REPOSITORY="test/repo", TAG="v1", RUNNER_TEMP=tmp)
            for _ in range(2):
                got = subprocess.run(["bash", "-eu", "-c", fake + script], cwd=tmp, env=env, capture_output=True, text=True)
                self.assertEqual(got.returncode, 0, got.stderr)
            self.assertEqual((remote / zip_name).read_bytes(), b"already published")
            self.assertEqual((remote / dmg_name).read_bytes(), b"new build")
            for name in (zip_name, dmg_name):
                digest = hashlib.sha256((remote / name).read_bytes()).hexdigest()
                self.assertEqual((remote / (name + ".sha256")).read_text(), f"{digest}  {name}\n")

            # A checksum without its matching binary must not be paired with a different build.
            (remote / zip_name).unlink()
            got = subprocess.run(["bash", "-eu", "-c", fake + script], cwd=tmp, env=env, capture_output=True, text=True)
            self.assertNotEqual(got.returncode, 0)
            self.assertIn("Published checksum differs", got.stderr)
            self.assertFalse((remote / zip_name).exists())

    def test_direct_voice_venv_launchers(self):
        spec = importlib.util.spec_from_file_location("softfall_pip_launch", root / "launch/pip.py")
        pip_launch = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pip_launch)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.assertEqual(pip_launch.start_command(mac=False, home=home), ["/usr/bin/python3"])
            self.assertEqual(pip_launch.start_command(mac=True, home=home)[0], "uv")
            voice = home / ".local/share/softfall/voice/bin/python"
            voice.parent.mkdir(parents=True)
            voice.write_text("#!/bin/sh\necho DIRECT_VOICE_OK \"$@\"\n")
            voice.chmod(0o644)
            self.assertEqual(pip_launch.start_command(mac=True, home=home)[0], "uv")
            voice.chmod(0o755)
            self.assertEqual(pip_launch.start_command(mac=True, home=home), [str(voice)])
            if sys.platform == "darwin" and shutil.which("node"):
                env = {"HOME": tmp, "PATH": "/usr/bin:/bin"}
                got = subprocess.run([shutil.which("node"), str(root / "launch/softfall.js"), "--version"], env=env, check=False, capture_output=True, text=True)
                self.assertEqual(got.returncode, 0, got.stderr)
                self.assertIn("DIRECT_VOICE_OK", got.stdout)

    def test_a_wrong_download_is_thrown_away(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, at = Path(tmp) / "source", Path(tmp) / "new/file"
            source.write_text("not what was expected")
            with mock.patch("builtins.print"), self.assertRaisesRegex(cli.Stop, "thrown away"):
                cli.fetch(source.as_uri(), at, "0" * 64)
            self.assertEqual(list(at.parent.iterdir()), [])

    def test_uninstall_leaves_what_is_not_ours(self):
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
