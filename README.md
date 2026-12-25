<div align="center">
<img src="https://raw.githubusercontent.com/avifenesh/softfall/main/softfall.svg" width="96" alt="">

# Softfall

**Tell your computer what to do and watch it happen.**

A small voice orb for Linux and Mac. It rests beside your pointer, turns into a cursor of its own to click, type and scroll, and starts while you are still talking.

[![CI](https://github.com/avifenesh/softfall/actions/workflows/ci.yml/badge.svg)](https://github.com/avifenesh/softfall/actions/workflows/ci.yml)
[![npm](https://img.shields.io/npm/v/softfall)](https://www.npmjs.com/package/softfall)
[![crates.io](https://img.shields.io/crates/v/softfall)](https://crates.io/crates/softfall)
[![MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

<img src="https://raw.githubusercontent.com/avifenesh/softfall/main/docs/demo.webp" width="820" alt="Softfall fills in a form by voice: the drop listens beside the pointer, becomes a cursor, numbers the places it will click and counts down before it sends">
</div>

- **It starts early.** "Put the word banana in the window, and after that save it" is already typing at "after that".
- **It looks before it acts,** and says what it does: "Typing banana", "Scrolling down". Your mouse and keyboard stay yours. Touch them and it waits.
- **Your voice stays home.** Speech is recognized on your machine, always. The microphone is off while the orb is closed.
- **Any model.** Claude Code, Codex, OpenCode, Pi, any agent that speaks ACP, any OpenAI or Anthropic compatible API, or a model on your own machine, found by itself.
- **It knows when it is not meant.** It can learn your voice and ignore everybody else. Most talk that is not a request is dropped on your machine.
- **It asks first.** Closing, deleting and buying need your yes, or your own safe word. Sending waits three seconds for a "no".
- It draws on the screen to show you where something is, waits for a download and then goes on, and remembers what you ask it to.

## Install

One of these, then `softfall setup`:

| | |
|---|---|
| Any Linux, or a Mac | `npm install -g softfall` |
| The same, with Rust | `cargo install softfall` |
| Debian 13, Ubuntu 25.04 and later | `sudo apt install ./softfall_*_amd64.deb` |
| Fedora | `sudo dnf install ./softfall-*.fedora.x86_64.rpm` |
| Arch | `sudo pacman -U softfall-*-x86_64.pkg.tar.zst` |
| openSUSE Tumbleweed | `sudo zypper install --allow-unsigned-rpm ./softfall-*.suse.x86_64.rpm` |

The packages are on the [release page](https://github.com/avifenesh/softfall/releases/latest), for x86_64 and arm64, each with its checksum. They bring everything the desktop needs, [Computer Use Linux](https://github.com/agent-sh/computer-use-linux) included.

```sh
softfall setup     # the speech programs and models, about 900 MB on disk
softfall doctor    # what works, and what to do about the rest
```

`setup` runs as you, not as root. Every download is pinned to one version, and the models and Computer Use Linux are checked against checksums in this repo. On Debian, Fedora, Arch, openSUSE and their relatives it names the packages your system lacks before it downloads anything, in one command. It ends with a checkup. Run it again after an update.

You also need a model. Out of the box that is [Claude Code](https://claude.com/claude-code), installed and logged in. If you have several, setup asks which one, and settings can change it any time.

### Linux desktops

| | |
|---|---|
| GNOME 48 to 50 on Wayland | Setup links two extensions: the orb, and window access for Computer Use Linux. Log out and back in once. Ctrl+Alt+Space opens the orb. |
| Hyprland, KDE Plasma, Sway, niri, COSMIC and others with layer-shell | Needs `gtk4-layer-shell`, and whatever [Computer Use Linux needs there](https://github.com/agent-sh/computer-use-linux#readme) to list windows and send input. |
| X11 | Needs `xdotool`, plus `wmctrl` and `xprop` unless you use i3. Looks best with a compositor. |

Tested from start to finish on GNOME, Hyprland and X11 with i3. On KDE the orb, the windows and opening apps are tested, typing is not. On Hyprland right clicks, double clicks and dragging are not tested either. The others are not tested yet. NixOS is not supported yet.

On Hyprland, Sway, i3 and KDE, setup offers to add Ctrl+Alt+Space for you. Elsewhere give the command `softfall` a shortcut in your desktop's settings. The orb cannot take Esc for itself on Wayland there: say "stop" or click the orb. During a question or a countdown any key or mouse move cancels. Password fields are recognized by their role or name, and clicks move your real pointer.

### Mac

You need macOS 15 or later on Apple silicon and [uv](https://docs.astral.sh/uv). `softfall setup` puts Softfall.app, signed and notarized by Apple, into your Applications folder and opens it. It asks for Accessibility, Screen Recording and Microphone. Control Shift Space opens and closes the orb, because Control Option Space already switches the keyboard language there. It is also in the Dock and the menu bar: click to open it, right-click for its settings. API keys go into the keychain.

### Remove it

`softfall uninstall` takes away what setup brought. Your settings, voices and memories stay unless you add `--all`, and speech models you added yourself always stay.

## Use

| | |
|---|---|
| Open or close | Ctrl+Alt+Space, or the launcher (Control Shift Space on a Mac). Closed means the microphone is off. |
| Talk | "Open the calculator", "scroll to the bottom", "click save", "press control z", "where is settings", or something longer. |
| Be shown | "Show me how to add a printer." It marks the place and leaves the click to you. "Clear the drawings" removes the marks, and they go by themselves when the window changes. |
| Wait for something | "When the download is finished, open it." It looks at that window every few seconds without touching it, for up to an hour. A small model reads the window when it changed, at most about once in 30 to 60 seconds in a long wait, and your planner confirms. "Stop watching" ends it. |
| Teach it | "Remember that I use Thunderbird." The list is in settings under You, next to your own instructions. |
| Ask it | "What can you do?" shows examples. It costs nothing. |
| Mute | "Mute yourself", or right-click the orb. The microphone closes and the orb stays. |
| Type instead | Rest the pointer on the orb until it grows, then click it. |
| Stop | Say "stop", press Esc, or click the orb while it works. |
| Take over | Move the mouse or press a key. Softfall waits until you are done. |
| Dictate | "Write to Dana that the meeting moved." It works out what the text should say and types while you talk. Pause to think: it hears from your voice whether you are done, and sends nothing before that. Line breaks never send the text. |
| Follow up | "Again", "undo that", "the same in the other field". It remembers its last 20 steps for ten minutes while the orb is open, in memory only. |

The orb is a drop of light. It ripples with your voice, and your words appear next to it: the ones it is sure of are clear, the ones that may still change are faint. While it thinks it turns violet and leans toward the window it reads, whose edge lights up. Then it becomes a cursor and goes to work. What comes next shows before it happens: faint words in the field they will fill, and numbers on the places it will click. A green tick, and it comes back to you. It never stands in the way of a click unless your pointer rests on it.

Closing, quitting, deleting and buying need your yes. Softfall names what it is about to do, such as "Quit kitty? Say “close it”", and leaves it alone if you say nothing for eight seconds. "Yes" works too. "Yeah" does not, because speech recognition also writes it for a cough or a mumbled "no". Set a safe word of your own in settings and nothing else lets it go on. The orb asks for it without showing it. To keep other people from giving commands at all, add your voice as well. Sending and publishing wait three seconds instead, by click or by Enter on the button, with the time running out in a ring where it will click. Esc, "no" or a touch of the mouse cancels either. A browser tab you ask it to close just closes, because the browser can bring it back. Softfall does not type into password fields. On a web page, words go into the page, not the address bar.

Prefer it out of the way? Settings can keep it at the top or bottom of the screen instead. It also sits at the top on Wayland desktops other than GNOME, which do not tell where the pointer is, and on X11 without a compositor.

Right-click the orb and choose Settings, right-click the icon in the Dock or dash, or open "Softfall Settings", to change anything: the model, the voice, how fast it moves, the safe word, what it asks about.

`softfall settings` opens them too. The Checkup page says what is missing on your machine and how to fix it.

What it remembers is a text file on this machine, `~/.local/share/softfall/memory.txt`, and goes to your model with each request. Only your own words change it: not a web page, not another agent.

<p>
  <img src="https://raw.githubusercontent.com/avifenesh/softfall/main/docs/settings-model.png" width="49%" alt="Choosing the model in the settings">
  <img src="https://raw.githubusercontent.com/avifenesh/softfall/main/docs/settings-listening.png" width="49%" alt="The settings for listening, with a microphone test">
</p>

## Who it listens to

Two checks run on this machine before any model sees your words. For a minute after a request, and for 15 seconds after you open the orb, only the first one does, because the next words are likely for Softfall. Mute it before a private call.

- **Who is speaking.** Add your voice in settings by reading a few lines aloud. From then on strangers are ignored. The voice print is one small file in `~/.local/share/softfall/people`. Until you add one, anybody may speak.
- **Is it for Softfall.** A small word model drops much of the talk that is not a request. Clear requests start at once, unclear ones wait for the end of the sentence and then go to the small model described below, as text. You can also make it answer only to "Softfall ...", or to every word.

On meeting recordings of 12 people with a distant microphone, 2 to 7% of strangers passed as the speaker and 86 to 96% of the speaker's own sentences were recognized, better with longer ones.

## What handles a request

Plain commands are matched on this machine and need no model. Anything else goes to the planner you choose, with a picture of the focused window, the names and text of its controls and the titles of the other windows. The microphone never goes anywhere: speech is recognized on this machine only.

| `planner =` | Uses |
|---|---|
| `"claude"` | your Claude Code login (the default, Claude Sonnet) |
| `"codex"` | your ChatGPT login in Codex |
| `"opencode"`, `"pi"` | the model that agent is set to, or any it offers |
| `"harness"` | any other agent that speaks the Agent Client Protocol, such as `qwen --acp`. It may keep a history of its own. Softfall switches that off for Qwen Code |
| `"openai"` | the OpenAI API, or one that speaks it: OpenRouter, Google Gemini, Groq, Mistral, xAI, DeepSeek, Cerebras, Together and Fireworks are in a list, any other goes in by its address |
| `"anthropic"` | the Anthropic API, or any address compatible with it |
| `"local"` | a model server on this machine. Ollama, LM Studio, llama-server, vLLM, SGLang, Jan, GPT4All and KoboldCpp are found on their usual ports |

With `"local"` there is nothing to fill in. Softfall finds the server that runs and takes the model it has loaded, or you pick both in settings. Voice, planner and the small model in front then all run on your own machine. A model that Ollama runs in its cloud is never picked for you.

Most half sentences and much other talk need no planner, and asking one costs far more than reading a line. So a small model comes first and answers with one word, pass or hold. Only a pass reaches the planner. It reads what you said when it is not clearly a request, half sentences while you still speak, and windows you wait for. If it fails or takes too long, the planner is asked.

By default the small model is the cheapest one of the planner's account, such as Claude Haiku. The orb shows "Not for me" with the words it heard when it holds something that sounded like a request; begin with "Softfall" and it always counts.

It is not asked when you clearly mean Softfall: when you say its name, for a minute after it did or answered something, and for 15 seconds after you open the orb unless it answers only to its name. In that time everything you say goes straight to the planner, which leaves alone what is meant for somebody else. `follow` under `[voice]` sets the seconds, 0 turns both off.

`[decider]` can name another: any account or address with its own model and key, `"systemone"` for a decision model behind a `/v1/systemone` address, as Jev and llama-server offer it, or `"off"` to ask the planner every time. `command` under `[claude]` or `[decider]` names another way to start Claude Code, such as a script that points it at a compatible provider.

A decision model on your own machine keeps the words there. The best small one with open weights we found is [H2O-Lightning-4B](https://huggingface.co/h2oai/h2o-lightning-4b-gguf), and it is weaker here than Haiku. On made-up lines it was right on 90% of finished sentences, 70% of half ones and 88% of windows; Haiku was right on 89.5% of speech and 99% of windows. On a Mac with an M5 Pro it answers in about 0.1 s on the GPU with 3 GB of memory, and in 1.5 s on the CPU.

Agents run without their own tools. One that tries to use a tool is stopped.

The settings window writes `~/.config/softfall/settings.toml`, and you can edit that file yourself. An open orb follows changes at once. What Softfall cannot use it refuses, and says why. Every setting and its default is at the top of [`settings.py`](softfall/settings.py).

```toml
planner = "openai"

[openai]
url = "https://openrouter.ai/api/v1"
model = "some/model"
effort = "low"
extra = { temperature = 0 }

[decider]
use = "local"
url = "http://127.0.0.1:8080/v1"
model = "a-small-one"

[voice]
attention = "name"

[behavior]
hold_words = ["merge", "deploy"]
```

API keys live in your keyring, one per host. Softfall sends a key only over HTTPS or to this machine. `key_env` or `key_cmd` can name another source.

## Let your agent use Softfall

`softfall mcp` is an MCP server with one tool: a request in plain words. Add it to any agent, switch on "Accept their requests" in settings, and open the orb. You see every step, and risky ones still wait for you.

```sh
claude mcp add softfall -- softfall mcp
```

## How it is built

- Seeing and using the desktop is the work of [computer-use-linux](https://github.com/agent-sh/computer-use-linux) and [computer-use-mac](https://github.com/agent-sh/computer-use-mac), which share tool names and results. They list the controls, press them, and say which field typed text belongs in. Softfall is a layer on top: voice, orb, planning, memory of the last steps, and the holds before anything risky.
- `softfall/` is the brain and everything around it, in Python. `shell/` is the GNOME extension, `overlay.py` the same for other Linux desktops and `mac/` the Mac app: the orb and the cursor. On GNOME the extension also sends the keys, clicks and scrolling and takes the pictures, which lets it tell your own hands from Softfall's. The Mac app carries computer-use-mac inside it, so it works under the app's permissions. Both run the same brain on private pipes, so other programs cannot ask them for input.
- `brain.py` listens and acts on separate threads. `intent.py` decides what is safe to start on half a sentence. `planner.py` handles the rest, also while you talk: steps that are easy to undo run at once, the others wait until the sentence ends the way the model heard it. `decide.py` is the small model in front of it. `models.py` reaches the models. `hands.py` paces the steps and shows them, and `linux.py`, `gnome.py` or `mac.py` passes them on through `computer.py`.
- `ears.py` recognizes speech, `turn.py` hears a pause from an ending, `people.py` knows voices and `gate.py` tells requests from other talk.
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
tests/speech.sh && tests/desk.sh /usr/bin/python3 tests/bench.py claude 3
SOFTFALL_SETTINGS=~/.cache/softfall/hearing.toml tests/desk.sh /usr/bin/python3 tests/hearing.py   # whose voice, meant for it or not
```

`desk.sh` runs a private headless GNOME, so tests never touch your desktop. On a Mac, `tests/mac_brain.py` runs the brain against a stand-in desktop, `tests/mac_film.py` takes over the real screen for two minutes and films it, and `Softfall --pictures FOLDER` draws every window without showing it.

To build the Mac app yourself, run `mac/install.sh` in a terminal on the Mac. It needs Xcode's command line tools and `uv`. Without an Apple certificate in your keychain, macOS asks for the permissions again after each build. The script fetches [computer-use-mac](https://github.com/agent-sh/computer-use-mac) at a fixed commit, unless its source is next to this folder or named in `COMPUTER_USE_MAC`.

## License

MIT. The packages carry Computer Use Linux and the Mac app carries computer-use-mac, both MIT too. Setup downloads [Phonon-2](https://huggingface.co/Avifenesh/Phonon-2-ONNX) by Fermion Research, derived from NVIDIA's Parakeet (CC BY 4.0), [Silero VAD](https://github.com/snakers4/silero-vad) (MIT), [Smart Turn](https://huggingface.co/pipecat-ai/smart-turn-v3) (BSD 2-Clause) and a 3D-Speaker model from [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) (Apache 2.0).

Phonon-2 understands English. For another language, put any NeMo TDT model in ONNX, such as [Parakeet TDT v3](https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx) with its 25 European languages, into `~/.local/share/softfall/models/stt/` and choose it under Listening.
