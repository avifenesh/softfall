<div align="center">
<img src="https://raw.githubusercontent.com/avifenesh/softfall/main/softfall.svg" width="96" alt="">

# Softfall

**Tell your computer what to do and watch it happen.**

A small drop of light for Linux and Mac. It rests beside your pointer, listens, then turns into a cursor of its own to click, type and scroll.<br>
Bring the model you already have: Claude, ChatGPT, any agent, any API, or one on your own machine.

[![CI](https://github.com/avifenesh/softfall/actions/workflows/ci.yml/badge.svg)](https://github.com/avifenesh/softfall/actions/workflows/ci.yml)
[![npm](https://img.shields.io/npm/v/softfall)](https://www.npmjs.com/package/softfall)
[![crates.io](https://img.shields.io/crates/v/softfall)](https://crates.io/crates/softfall)
[![MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

<img src="https://raw.githubusercontent.com/avifenesh/softfall/main/docs/mail.webp" width="860" alt="Asked to write to Dana, Softfall fills in the name while the sentence is still being spoken, writes the message, and counts down on the Send button before it clicks">

<sub>It types while the sentence is still being said, and leaves three seconds to stop a send.</sub>
</div>

```sh
npm install -g softfall && softfall setup
```

Then press **Ctrl+Alt+Space** (**Control Shift Space** on a Mac) and talk. [Other ways to install](#install)

## See it work

<table>
<tr>
<td colspan="2" align="center"><img src="https://raw.githubusercontent.com/avifenesh/softfall/main/docs/web.webp" width="860" alt="Softfall searches Wikipedia for Alan Turing, opens the article, scrolls, goes back up and follows a link"><br><sub>“Search for Alan Turing, open the article and scroll down.” Then: “Scroll back to the top, and click on the link that says Bletchley Park.”</sub></td>
</tr>
<tr>
<td width="50%" align="center"><img src="https://raw.githubusercontent.com/avifenesh/softfall/main/docs/guide.webp" width="420" alt="Softfall marks the download button and leaves the click to you"><br><sub>“Show me how to download the report.” It marks the place and leaves the click to you.</sub></td>
<td width="50%" align="center"><img src="https://raw.githubusercontent.com/avifenesh/softfall/main/docs/care.webp" width="420" alt="Asked to close a window, Softfall asks first and waits for the words close it"><br><sub>“Close the window.” It asks first, every time.</sub></td>
</tr>
</table>

Recorded at real speed on the test desktop, with Claude Code as the model and a computer voice speaking.

- **It starts early.** "Put the word banana in the window, and after that save it" is already typing at "after that".
- **It uses what it can already see.** If the window lists the buttons you asked about, Softfall can answer without a picture. For a question about color it asks for a picture up front, if enabled.
- **It checks what changed.** If the text you asked for never reaches the field, Softfall stops before sending. When you open a link and ask it to type, it checks the address bar first. If the app gives no sign it saved, Softfall tells you. Your mouse and keyboard stay yours. Touch them and it waits.
- **Your voice stays home** unless you choose otherwise. The microphone is off while the orb is closed.
- **It knows when it is not meant.** It can learn your voice and ignore everybody else, and it drops most talk that is not a request.
- **It asks first.** Closing, deleting and buying need your yes, or your own safe word.

## Choose your model

Softfall finds what is on your computer: Claude Code, Codex, OpenCode, Pi, other agents, model servers that run, and API keys in your environment. Settings show all of it, with a dot on what is ready.

**You choose which one answers.** It starts with Claude Code and never moves to another by itself. If your choice cannot answer, it says so and names the others that are here. Pick one with a click and press **Try it**.

<p align="center"><img src="https://raw.githubusercontent.com/avifenesh/softfall/main/docs/settings-model.png" width="860" alt="The Model page: the model in use on top, then a tile for each choice, with a dot on the ones found on this computer"></p>

| You have | Choose | What it needs |
|---|---|---|
| Claude Pro, Max or Team | **Claude** | [Claude Code](https://claude.com/claude-code), logged in |
| ChatGPT | **ChatGPT** | [Codex](https://developers.openai.com/codex), logged in |
| [OpenCode](https://opencode.ai) or [Pi](https://pi.dev) | **OpenCode**, **Pi** | Whatever model they are set to, or any they offer |
| Another agent | **Another agent** | One that speaks the [Agent Client Protocol](https://agentclientprotocol.com) |
| A model on your machine | **Local model** | A server that runs. It is found by itself |
| An API key | **OpenAI API** or **Anthropic API** | Pick the service, paste the key |

<details>
<summary><b>Agents it knows by name</b></summary>
<br>

Antigravity, Qwen Code, GitHub Copilot, Gemini CLI, Kimi Code, Goose, Grok Build, Mistral Vibe, Kiro, Cline, Junie, Auggie, Droid, Crush and Hermes. The ones you have are listed first. For any other, give the command that starts it:

```toml
planner = "harness"

[harness]
command = ["my-agent", "acp"]
```

Agents run without their own tools. One that tries to use a tool is stopped. An agent may keep a history of its own; Softfall switches that off for Qwen Code.
</details>

<details>
<summary><b>Local models</b></summary>
<br>

Ollama, LM Studio, llama.cpp, vLLM, SGLang, Jan, GPT4All, KoboldCpp, oMLX, TextGen, Docker Model Runner and Lemonade are found on their usual ports. Softfall takes the model that is loaded, or you pick one. If Ollama, LM Studio, llama.cpp, vLLM, Jan or Lemonade is installed but not running, settings say how to start it. With another address:

```toml
planner = "local"

[local]
url = "http://127.0.0.1:9000/v1"
```

Then speech, planning and the small model in front all stay on your machine. A model that Ollama runs in its cloud is never picked for you. Choose a model that takes pictures if you can: some windows can only be understood by looking.
</details>

<details>
<summary><b>API services and keys</b></summary>
<br>

| | |
|---|---|
| Speak the OpenAI API | OpenAI, OpenRouter, Google Gemini, Groq, Mistral, xAI, DeepSeek, Cerebras, Together, Fireworks, Z.ai, Kimi, Qwen, MiniMax, Hugging Face, NVIDIA, SambaNova, Nebius, Vercel, Ollama Cloud |
| Speak the Anthropic API | Anthropic, Z.ai, DeepSeek, Kimi, MiniMax, OpenRouter, Qwen |
| Anything else | Any address that speaks one of the two |

Paste the key in settings. **Get a key** opens the right page, and **Browse** lists the models the service offers.

A key goes into your keyring (the keychain on a Mac), one per service, never into the settings file, and is sent only over HTTPS or to your own machine. If the variable the service's own guide names is set, such as `OPENROUTER_API_KEY`, it is used when the keyring has none. `key_env` and `key_cmd` name another variable, or a command such as `["pass", "show", "openrouter"]`.

```toml
planner = "openai"

[openai]
url = "https://openrouter.ai/api/v1"
model = "some/model"
```
</details>

<details>
<summary><b>The small model in front</b></summary>
<br>

The small model answers with one word, pass or hold. It judges one thing at a time. While you speak, it checks whether there is a complete step to take. Once you finish, it checks whether you meant to ask the computer. When watching a window, it checks for the change you requested. A clear final request can go ahead while a check of the first few words is still running. If the check fails or times out, the planner is asked.

With `start_early` on, OpenCode can start checking a possible request during the pause at the end of speech. It gets text only. Softfall waits for the final transcript and uses that decision only if the words, speaker and settings still match. Speaking again cancels it. This check cannot confirm an action.

Each check starts without earlier decisions. OpenCode keeps the connection open and starts a fresh session with the chosen model and effort. With OpenCode 2.6 and newer, Softfall removes MCP servers and skills from its own process and omits coding instructions, the date and workspace paths from its requests. Provider settings stay in OpenCode.

With Codex 0.179 and newer, Softfall asks for an isolated thread without inherited instructions, skills or tools. It checks that Codex confirmed isolation before sending a request. With older versions it switches off the skill list, project instructions and MCP servers individually. Your usual coding sessions keep their settings.

By default it is the cheapest model of the same account, such as Claude Haiku. When it holds something that sounded like a request, the orb shows "Not for me" with the words it heard. Begin with "Softfall" and it always counts.

It is not asked when you clearly mean Softfall: when you say its name, for a minute after it did or answered something, and for 15 seconds after you open the orb unless it answers only to its name. `follow` under `[voice]` sets the seconds, 0 turns both off.

`[decider]` can name another: any account or address with its own model and key, `"systemone"` for a decision model behind a `/v1/systemone` address, as Jev and llama-server offer it, or `"off"` to ask the planner every time.

A decision model on your own machine keeps the words there. The best small one with open weights we found is [H2O-Lightning-4B](https://huggingface.co/h2oai/h2o-lightning-4b-gguf), and it is weaker here than Haiku. On made-up lines it was right on 90% of finished sentences, 70% of half ones and 88% of windows; Haiku was right on 89.5% of speech and 99% of windows. On a Mac with an M5 Pro it answers in about 0.1 s on the GPU with 3 GB of memory, and in 1.5 s on the CPU.
</details>

## Choose who hears you

Speech is recognized on your computer, and that is the default. If it misses names or your accent, let a stronger model read your sentence again:

| Choice | Uses |
|---|---|
| **This computer** | Phonon-2 in English, or [any NeMo TDT model](#languages). Your voice never leaves |
| **ChatGPT** | your Codex login, no key. About 2 to 3 seconds a sentence |
| **Google** | your Antigravity login, no key. The slowest |
| **A speech service** | a key for OpenAI, Groq, Mistral, Together, DeepInfra or OpenRouter, or your own server with `/audio/transcriptions` |
| **Another agent** | an agent that takes sound |

The model on your computer always hears first, shows your words while you talk, and decides what is for Softfall. The other one gets a finished sentence only when it is for Softfall, never a plain command such as "scroll down", and never a stranger's voice once it knows yours. If it does not answer within four seconds, the words heard here count. Longer requests then start when your sentence ends, not while you still talk.

Claude is not in this list, because Claude Code's voice input is not open to other programs. You can still use ChatGPT to hear and Claude to act.

<p align="center"><img src="https://raw.githubusercontent.com/avifenesh/softfall/main/docs/settings-listening.png" width="860" alt="The Listening page: who writes down what you say, a microphone test, who may speak"></p>

## What leaves your computer

| | Goes out | Stays |
|---|---|---|
| Plain commands: open, scroll, click, press | nothing | everything, unless a page is opened |
| Small model | the current words and kinds of steps already taken, or the condition and window being watched, including a picture if enabled and available | your voice and voice print |
| Longer requests | your words as text, the contents of the active window, other window titles, and pictures of the active window when needed and enabled, to **the model you chose** | your voice, your voice print, the settings and keys |
| Another speech model, if you choose one | the sound of finished sentences for Softfall. For a minute after a request that is everything you say | plain commands, other talk before and after that, strangers once it knows your voice |
| A local model | nothing | everything |

Mute Softfall before a private call: for a minute after a request, what you say goes straight to the model. Switch the pictures off under Acting. Softfall has no server and collects nothing.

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
| Follow up | "Keep going", "now the other one", "what were we doing?", "undo that". Each request takes along what you asked and what was done, also after a stop, until nothing was said or done for 15 minutes. It is kept in memory only and goes to your model. It never counts as a yes. |

<p align="center"><img src="https://raw.githubusercontent.com/avifenesh/softfall/main/docs/lights.png" width="700" alt="Its lights: blue listens, violet thinks, a cursor acts, green is done, orange waits for you"></p>

The orb is a drop of light. It ripples with your voice, and your words appear next to it: the ones it is sure of are clear, the ones that may still change are faint. While it thinks it turns violet and the edge of the window it reads lights up. Then it becomes a cursor. What comes next shows before it happens: faint words in the field they will fill, and numbers on the places it will click. It can also stay at the top or bottom of the screen.

### When it asks

- **Closing, quitting, deleting and buying need your yes.** Softfall names the action and waits eight seconds by default. To confirm a window close, say “close it”, “yes” or repeat “close this window”. Say “no” to cancel. A lone “yeah” leaves the question open. The recognizer sometimes hears it for “no”.
- **A safe word of your own,** set in settings, replaces both. The orb asks for it without showing it.
- **Sending and publishing wait three seconds,** with the time running out in a ring where it will click. Esc, "no" or a touch of the mouse cancels.
- A browser tab closes without a question, because the browser can bring it back. Softfall does not type into password fields.

### Who it listens to

- **Who is speaking.** Read a few lines aloud under Listening to filter out other voices. If you lower the match threshold, Softfall checks borderline matches again using the loudest 0.8 seconds of speech. Short replies and background noise can still fool the filter. Keep a safe word for sensitive actions. The voice print is one small file in `~/.local/share/softfall/people`. Until you add one, anybody may speak.
- **Is it for Softfall.** Clear requests start at once, unclear ones wait for the end of the sentence. You can also make it answer only to "Softfall ...", or to every word.

On meeting recordings of 12 people with a distant microphone, 2 to 7% of strangers passed as the speaker and 86 to 96% of the speaker's own sentences were recognized, better with longer ones.

## Settings

Right-click the orb and choose Settings, or run `softfall settings`. Everything is in there, and the Checkup page says what is missing on your machine and how to fix it.

The window writes one file, `~/.config/softfall/settings.toml`. A new one explains every line, so you can also just edit it. An open orb follows at once. What it cannot use it refuses, and says why.

```sh
softfall config           # every setting, what it does, and its default
softfall config --edit    # open your file
```

```toml
# Who works out what plain commands do not cover: claude, codex, opencode, pi, harness, openai, anthropic or local.
planner = "codex"

[speech]
#   here: nothing leaves this machine. codex: your ChatGPT login. gemini: your Google login in Antigravity.
use = "codex"

[behavior]
#   Only this lets such a step go on. Two words are heard best. Empty means "yes" or "close it".
safe_word = "green light"
#   More words on buttons that need your yes: ["merge", "deploy"]
ask_words = ["merge", "deploy"]
```

[All settings, explained](docs/settings.toml). What it remembers about you is a text file too, `~/.local/share/softfall/memory.txt`, and goes to your model with each request. Only your own words change it: not a web page, not another agent.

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

`setup` runs as you, not as root. Every download is pinned to one version, and the models and Computer Use Linux are checked against checksums in this repo. On Debian, Fedora, Arch, openSUSE and their relatives it names the packages your system lacks before it downloads anything, in one command. If it finds more than one model, it asks which one to use. Run it again after an update.

<details>
<summary><b>Linux desktops</b></summary>
<br>

| | |
|---|---|
| GNOME 48 to 50 on Wayland | Setup links two extensions: the orb, and window access for Computer Use Linux. Log out and back in once. Ctrl+Alt+Space opens the orb. |
| Hyprland, KDE Plasma, Sway, niri, COSMIC and others with layer-shell | Needs `gtk4-layer-shell`, and whatever [Computer Use Linux needs there](https://github.com/agent-sh/computer-use-linux#readme) to list windows and send input. |
| X11 | Needs `xdotool`, plus `wmctrl` and `xprop` unless you use i3. Looks best with a compositor. |

Tested from start to finish on GNOME, Hyprland and X11 with i3. On KDE the orb, the windows and opening apps are tested, typing is not. On Hyprland right clicks, double clicks and dragging are not tested either. The others are not tested yet. NixOS is not supported yet.

On Hyprland, Sway, i3 and KDE, setup offers to add Ctrl+Alt+Space for you. Elsewhere give the command `softfall` a shortcut in your desktop's settings. The orb cannot take Esc for itself on Wayland there: say "stop" or click the orb. During a question or a countdown any key or mouse move cancels. Password fields are recognized by their role or name, and clicks move your real pointer.
</details>

<details>
<summary><b>Mac</b></summary>
<br>

The published 0.8.0 app needs macOS 15 or later on Apple silicon. A build from this branch runs on macOS 14 or later. Both need [uv](https://docs.astral.sh/uv). `softfall setup` puts Softfall.app, signed and notarized by Apple, into your Applications folder and opens it. It asks for Accessibility, Screen Recording and Microphone. Control Shift Space opens and closes the orb, because Control Option Space already switches the keyboard language there. It is also in the Dock and the menu bar: click to open it, right-click for its settings. API keys go into the keychain.
</details>

<details>
<summary><b>Remove it</b></summary>
<br>

`softfall uninstall` takes away what setup brought. Your settings, voices and memories stay unless you add `--all`, and speech models you added yourself always stay.
</details>

### Languages

Phonon-2 understands English. For another language, put any NeMo TDT model in ONNX, such as [Parakeet TDT v3](https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx) with its 25 European languages, into `~/.local/share/softfall/models/stt/` and choose it under Listening.

In these languages and in Hebrew, Softfall also knows the buttons that close, delete, buy or send, and a "no" or "stop" ends a countdown. Plain commands and the "yes" are English.

## Let your agent use Softfall

`softfall mcp` is an MCP server with one tool: a request in plain words. Add it to any agent, switch on "Accept their requests" in settings, and open the orb. You see every step, and risky ones still wait for you.

```sh
claude mcp add softfall -- softfall mcp
```

## Work on it

[How it is built, and how it is tested](docs/development.md). Seeing and using the desktop is the work of [computer-use-linux](https://github.com/agent-sh/computer-use-linux) and [computer-use-mac](https://github.com/agent-sh/computer-use-mac).

## License

MIT. The packages carry Computer Use Linux and the Mac app carries computer-use-mac, both MIT too. Setup downloads [Phonon-2](https://huggingface.co/Avifenesh/Phonon-2-ONNX) by Fermion Research, derived from NVIDIA's Parakeet (CC BY 4.0), [Silero VAD](https://github.com/snakers4/silero-vad) (MIT), [Smart Turn](https://huggingface.co/pipecat-ai/smart-turn-v3) (BSD 2-Clause) and a 3D-Speaker model from [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) (Apache 2.0).
