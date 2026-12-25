# Working on Softfall

## How it is built

- Seeing and using the desktop is the work of [computer-use-linux](https://github.com/agent-sh/computer-use-linux) and [computer-use-mac](https://github.com/agent-sh/computer-use-mac), which share tool names and results. They list the controls, press them, and say which field typed text belongs in. Softfall is a layer on top: voice, orb, planning, memory of the last steps, and the holds before anything risky.
- `softfall/` is the brain and everything around it, in Python. `shell/` is the GNOME extension, `overlay.py` the same for other Linux desktops and `mac/` the Mac app: the orb and the cursor. On GNOME the extension also sends the keys, clicks and scrolling and takes the pictures, which lets it tell your own hands from Softfall's. The Mac app carries computer-use-mac inside it, so it works under the app's permissions. Both run the same brain on private pipes, so other programs cannot ask them for input.
- `brain.py` listens and acts on separate threads. `intent.py` decides what is safe to start on half a sentence. `planner.py` handles the rest, also while you talk: steps that are easy to undo run at once, the others wait until the sentence ends the way the model heard it. `decide.py` is the small model in front of it. `models.py` reaches the models. `hands.py` paces the steps and shows them, and `linux.py`, `gnome.py` or `mac.py` passes them on through `computer.py`.
- `ears.py` recognizes speech, `turn.py` hears a pause from an ending, `people.py` knows voices `gate.py` tells requests from other talk, and `speech.py` lets another speech model read a finished sentence again.
- `settings.py` holds the settings. Their window is `window.py` on Linux and `mac/Sources/Settings.swift`, through `bridge.py`, on a Mac. `doctor.py` is the checkup.
- `cli.py` is the command, with the pinned downloads. `launch/` holds the small programs that npm and cargo install to start it, and `package/` builds the packages.

## Checks

```sh
python3 -m unittest discover tests                    # parser, every setting, APIs, what may run early
package/build.sh && package/try.sh                    # the packages, installed in six distributions
export SOFTFALL_WAV=~/.cache/softfall/next.wav SOFTFALL_LOG=~/.cache/softfall/log.jsonl
tests/desk.sh /usr/bin/python3 tests/behave.py       # holds, Esc, takeover, stop, passwords
tests/desk.sh /usr/bin/python3 tests/long.py         # dictation: typed while spoken, pauses, places, sent once
DESKTOP=X11 tests/desk.sh /usr/bin/python3 tests/any.py         # the orb on X11, Hyprland or KDE
tests/desk.sh /usr/bin/python3 tests/sight.py        # a window only a picture can describe
tests/desk.sh /usr/bin/python3 tests/aim.py          # words go to the page, "the same" means the last step
SIZE=1280x800 tests/desk.sh /usr/bin/python3 tests/browser.py   # real Chrome on real pages, filmed
tests/desk.sh /usr/bin/python3 tests/more.py         # right click, drag, marks, watching, memory, mute; DESKTOP=X11 or Hyprland too
tests/desk.sh /usr/bin/python3 tests/drop.py         # every look of the drop, with pictures; DESKTOP=X11, KDE or Hyprland too
tests/desk.sh /usr/bin/python3 tests/look.py         # pictures of the settings
SIZE=1200x750 tests/desk.sh /usr/bin/python3 tests/scenes.py    # the recordings in the README
tests/speech.sh && tests/desk.sh /usr/bin/python3 tests/bench.py claude 3
SOFTFALL_SETTINGS=~/.cache/softfall/hearing.toml tests/desk.sh /usr/bin/python3 tests/hearing.py   # whose voice, meant for it or not
```

`desk.sh` runs a private headless GNOME, so tests never touch your desktop. On a Mac, `tests/mac_brain.py` runs the brain against a stand-in desktop, `tests/mac_film.py` takes over the real screen for two minutes and films it, and `Softfall --pictures FOLDER` draws every window without showing it.

To build the Mac app yourself, run `mac/install.sh` in a terminal on the Mac. It needs Xcode's command line tools and `uv`. Without an Apple certificate in your keychain, macOS asks for the permissions again after each build. The script fetches [computer-use-mac](https://github.com/agent-sh/computer-use-mac) at a fixed commit, unless its source is next to this folder or named in `COMPUTER_USE_MAC`.

## The settings file

`docs/settings.toml` is what a new settings file looks like. It comes from `DEFAULTS` and `NOTES` in `softfall/settings.py`. After a change there:

```sh
python3 softfall/cli.py config > docs/settings.toml
```

A test fails when the two differ.
