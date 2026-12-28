# HADES – AI-Powered Personal Desktop Assistant

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows%2011-0078D4?logo=windows&logoColor=white)
![AI](https://img.shields.io/badge/AI-100%25%20local-dc2828)
![Tests](https://img.shields.io/badge/tests-46%20passing-brightgreen)
![License](https://img.shields.io/badge/License-MIT-yellow)

A voice-controlled assistant for Windows 11. Say **"Hey HADES"** (or press **Ctrl+Alt+H**), give a command, and it acts on your laptop and replies out loud. Everything runs locally and for free: Whisper for speech, Ollama for the AI brain, and Piper, a natural neural voice, for speech output (the Windows voices are used if Piper isn't installed). Your voice, screen and files never leave your computer.

![HADES architecture](docs/screenshots/architecture.png)

## Highlights

- **Hands-free control:** wake word, push-to-talk hotkey, follow-ups without repeating the wake word, and dictation.
- **Understands real requests:** instant rules for common commands and a local LLM that turns anything else into a multi-step JSON tool plan, e.g. *"open Chrome, look up flights to Goa, then make a text file called trip on my desktop"*.
- **45 tools:** apps, websites, YouTube, email drafts, files, keyboard and mouse, volume, screenshots, memory, and screen description with a vision model.
- **Works inside pages and apps:** *"summarize this page"*, *"fill the email field with …"*, *"click Sign in"*, through Windows UI Automation or an optional Playwright-driven browser.
- **Recovers from mishearing:** *"no, I said Chennai"* or *"it's not X, it's Y"* fixes and reruns the last command. Misheard email domains are repaired.
- **Safe by design:** asks before deleting (to the Recycle Bin), moving, sending or paying, never types passwords, and keeps working without a microphone (type commands instead).
- **Runs in the background:** tray app with status colours, start at login, muted-mic detection, automatic microphone fallback.

## Screenshots

| A real session: answers and multi-step plans | Browser automation by voice (Playwright) |
|---|---|
| ![Session](docs/screenshots/hades-session.png) | ![Browser automation](docs/screenshots/browser-automation.png) |
| **Type a command (Ctrl+Alt+K) and Yes/No confirmations** | **Test suite: 46 tests** |
| ![Command box](docs/screenshots/type-a-command.png)<br>![Confirmation](docs/screenshots/confirm-before-risky.png) | ![Tests](docs/screenshots/tests-passing.png) |

## Tech stack

| Part | Built with |
|---|---|
| Speech recognition | [faster-whisper](https://github.com/SYSTRAN/faster-whisper): base.en for the wake word, small.en for commands |
| AI brain | [Ollama](https://ollama.com) with qwen2.5:3b (planning) and moondream (vision) |
| Voice | [Piper](https://github.com/rhasspy/piper) neural TTS, with Windows SAPI as a fallback |
| Desktop control | Windows UI Automation (`uiautomation`), PyAutoGUI, pywin32 |
| Browser control | Playwright driving the installed Edge/Chrome (optional) |
| App shell | pystray tray icon, Tkinter dialogs, Win32 global hotkeys |
| Memory | SQLite |

## Quick start

```powershell
git clone https://github.com/Vishal0008-vijay/HADES-AI-Assistant.git
cd HADES-AI-Assistant
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python run_hades.py --get-voice      # natural voice, ~60 MB (optional)

# AI brain (optional but recommended): install Ollama from https://ollama.com, then
ollama pull qwen2.5:3b
ollama pull moondream          # or llava / qwen2.5vl for better screen understanding

.\.venv\Scripts\python run_hades.py            # voice mode
.\.venv\Scripts\python run_hades.py --text     # type commands instead (good for testing)
```

The first voice run downloads the Whisper model (~150 MB).

**Optional, full browser control:** `pip install -r requirements-browser.txt` and set `web.engine = "playwright"`. HADES then opens websites in its own Edge window, which it can click, fill and read much more reliably (see *Browser* below). No browser download is needed because it drives the Edge you already have.

### Always-on (no terminal needed)

```powershell
.\.venv\Scripts\python run_hades.py --install-startup
```

After this, HADES starts hidden every time you log in. An **H** icon appears in the system tray (click `^` next to the clock). Just say **"Hey HADES"**. If you quit, search **HADES** in the Start menu to start it again. To quit by voice, say *"shut down HADES"*. *"Goodbye"* only ends the current conversation.

| Tray icon | Meaning |
|---|---|
| Red **H** | Listening for "Hey HADES" |
| Grey **H** | Paused: the wake word is off, but push-to-talk and typing still work |
| Amber **H** | No microphone, or it's sending silence (muted with the mic key, or volume 0). HADES keeps running and retries quietly, picks up a headset when you plug one in, and you can still type commands |

Tray menu: **Type a command…** (also clicking the icon), **Push to talk**, **Pause/Resume listening**, **Retry microphone**, **Open log**, **Quit HADES**.

| Hotkey (change under `[hotkeys]`) | What it does |
|---|---|
| **Ctrl+Alt+H** | Push-to-talk: HADES chimes and listens right away, no wake word. It also ends dictation. |
| **Ctrl+Alt+K** | Opens a box to type a command. Use ↑ for earlier commands. Risky actions then ask with Yes/No buttons. |

| Option | What it does |
|---|---|
| `--text` | Type commands in the console instead of speaking |
| `--mute` | Print replies without speaking them |
| `--no-llm` | Built-in commands only |
| `--mic-test` | Show microphone levels, so you can tune `audio.min_rms` |
| `--devices` | List microphones and speakers, with the numbers for `audio.device` |
| `--voices` | List the voices HADES can speak with (Windows and Piper) |
| `--get-voice [name]` | Download a Piper voice, e.g. `en_GB-alan-medium` ([samples](https://rhasspy.github.io/piper-samples/)) |
| `--say "text"` | Speak a sentence with the configured voice, to try it out |
| `--install-startup` | Start HADES silently in the background at login (`--remove-startup` undoes it) |
| `-v` | Show the log in the console (it is always written to `data\hades.log`) |

## How it works

```
mic ─► wake word ─► Whisper ─► understand ─► confirm if risky ─► tools ─► spoken reply
                                  │
                                  ├─ rules.py   instant: "open VS Code", "take a screenshot"...
                                  └─ brain.py   local LLM (Ollama) for everything else, multi-step plans
```

* **Wake word.** `whisper` (the default) transcribes short bursts of speech and looks for "Hey HADES". That means you can say *"Hey HADES, open VS Code"* in one breath. `openwakeword` is lighter on CPU, but it needs a custom-trained `hey_hades.onnx` (see below). Push-to-talk (Ctrl+Alt+H) skips the wake word altogether.
* **Microphone.** If the chosen microphone won't open at 16 kHz, HADES tries its own sample rate and channel count and resamples, then tries the other microphones (WASAPI, MME, DirectSound, WDM-KS). It skips "Stereo Mix", which records the speakers.
* **Understanding.** Common commands are matched instantly by rules. Anything else goes to the LLM, which returns a JSON plan of tool calls. Questions and chat are answered directly.
* **Two speech models.** A fast model (`stt.wake_model`, base.en) listens for "Hey HADES" in every burst of sound. An accurate one (`stt.model`, small.en) transcribes the command itself, including a command said in the same breath as the wake word. Whisper is primed with your contacts' names and `stt.vocabulary`, so names and places come out right. Misheard email domains ("genium.com") are repaired to gmail.com and similar.
* **Follow-ups.** For 10 seconds after replying, HADES keeps listening without the wake word. For example: *"find my project folder"* → *"open the second one"*.
* **Corrections.** *"No, I said …"* or *"it's not X, it's Y"* redoes the last command with the fix. Anything it had typed is erased first.
* **Thinking.** If the AI brain takes more than 1.5 s, HADES says "One moment" so you know it heard you (`assistant.thinking_cue`).
* **Pages and forms.** *"Summarize this page"* reads the page, email or document in front and the local LLM answers from it. *"Fill the email field with …"* finds the box by its label or placeholder. Both work in your normal Chrome/Edge/Brave (through Windows UI Automation) and in most apps.
* **Safety.** Deleting (to the Recycle Bin), moving, renaming, organizing folders, shutdown/restart, clearing a text field, and clicking buttons like Send, Delete or Pay always ask **yes/no** first. HADES never types into password fields: let your browser fill in saved passwords. Moving the mouse into a screen corner aborts mouse/keyboard automation (PyAutoGUI failsafe).
* **Memory.** HADES stores facts only when you say *"remember that…"*. Command history is off unless you set `memory.log_history = true`. Everything lives in `data\hades.db`.

## Things to say

| Area | Examples |
|---|---|
| Apps | open VS Code · close Chrome · switch to Spotify |
| Web | open YouTube and play Believer · search Google for AI notes · search YouTube for lofi · go to github.com |
| Websites | open flipkart · open flipkart and search for headphones · search amazon for a laptop stand · go to github.com |
| Email | open my email · compose a mail to Rahul about the meeting saying I'll be late · write a mail to Rahul asking for leave tomorrow (the AI writes it) · send it (asks first) |
| Email drafts | subject rejecting offer · type the subject, meeting notes · the message is I'll be late · write a polite message declining the offer (the AI writes it, above your signature) |
| Corrections | no, I said Chennai · it's not chenai, it's Chennai · I meant open Spotify (fixes or repeats the last command) |
| Weather | how's the weather in Chennai · will it rain tomorrow |
| Accounts | switch accounts in email · switch to the second account (Gmail) |
| Contacts | save Rahul's email as rahul dot sharma at gmail dot com · list my contacts |
| Click by name | click compose · click sign in · press the send button · select all · copy · paste · new tab · go back |
| Desktop | take a screenshot · type hello world · press ctrl s · scroll down · volume up · mute · lock my computer |
| Typing | type what I'm saying … stop typing (dictation; also *new line*, *erase that*) · type caps H small i 4 · type rahul at gmail dot com · erase everything (asks first) · type and search city mall in current tab |
| Screen | what's on my screen? · explain what is displayed on my screen |
| Pages | summarize this page · what is this article about · what's the price on this page · read it out loud · read this email |
| Forms | type cheap flights in the search box · fill the email field with rahul at gmail dot com · fill in first name with David and click next |
| Files | create a Python file on my desktop · find my project folder · open the first one · what's in downloads · organize my downloads |
| Memory | remember that my favourite song is Believer · play my favourite song · what's my favourite song · forget my favourite song |
| Info | what time is it · what's the date · battery |
| Multi-step (LLM) | open Chrome and look up the weather, then make a markdown file called ideas on my desktop |
| HADES | never mind · goodbye (ends the conversation) · shut down HADES (quits) |

## Project layout

```
run_hades.py          entry point and options
config.toml           your settings
hades/
  assistant.py        main loop: wake → listen → plan → confirm → act → reply; typed commands; push-to-talk
  audio.py            microphone (with device/sample-rate fallback) and voice-activity detection
  wake.py             wake-word engines
  stt.py              Whisper speech-to-text (faster-whisper)
  tts.py              speech: Piper neural voice, Windows SAPI fallback
  hotkeys.py          system-wide hotkeys (Win32 RegisterHotKey)
  typebox.py          the "type a command" and Yes/No windows
  tray.py             background mode and tray icon
  browser.py          optional Playwright-controlled browser
  rules.py            instant command patterns
  brain.py            Ollama LLM planner, page answers and vision
  memory.py           SQLite memory
  tools/              apps, web, email_tools, desktop, files, pages, uia, screen, memory_tools
data/                 hades.db, hades.log, voices\ (Piper), browser\ (Playwright profile)
tests/                python -m unittest discover -s tests
```

**Adding a tool:** write a function in `hades/tools/` and decorate it with `@tool(name, description, params, risky=...)`. The LLM sees it automatically.

## Browser

By default HADES uses your normal browser. It clicks, fills and reads pages through Windows UI Automation, so your own sign-ins and extensions are all there.

With `web.engine = "playwright"`, websites open in a separate Edge window that HADES drives directly (`web.playwright_channel = "chrome"` uses Chrome instead). It has its own profile in `data\browser`: sign in to a site there once and it stays signed in. In that window HADES can click and fill elements that are scrolled out of view, and it reads the page's real text. Your normal browser still works as before when it's in front. If the HADES browser fails to start, websites open in your normal browser.

## Tuning

* **No microphone / amber tray icon:** run `--devices` and `--mic-test`. If every device fails (as in the log), the problem is in Windows. Check for a mic-mute key, close apps that may hold the mic (DaVinci Resolve, Discord, Teams), check Nahimic, try *Settings → System → Sound → Microphone → Test your microphone*, and update or reinstall the Realtek audio driver. Until then, type commands with Ctrl+Alt+K.
* **Hotkey doesn't work:** another app owns it (the log says so). Pick another under `[hotkeys]`, e.g. `talk = "ctrl+alt+space"`.
* **Voice:** `tts.engine = "sapi"` switches back to the Windows voices. `tts.rate` speeds up either one.
* **Wakes up when it shouldn't:** set `wake.require_prefix = true`, or raise `audio.min_rms`.
* **Doesn't hear you:** run `--mic-test` and set `audio.min_rms` just above your background level.
* **"Hey HADES" is heard as something else:** look for `heard:` lines in `data\hades.log` and add the phrase to `wake.sound_alikes` (this replaces the default list in `hades/config.py`).
* **"Microphone is sending silence":** the mic is open but muted. Press the mic-mute key (F4 on many Lenovo laptops, it has a light), or raise the input volume in *Settings → System → Sound → Input*. HADES notices sound coming back by itself.
* **Mishears names or places:** add them to `stt.vocabulary`, or save people as contacts (their names are added automatically). Still wrong? Try `stt.model = "medium.en"` (more accurate, about twice as slow), or `beam_size = 3`.
* **Feels slow:** `stt.model = "base.en"` and `beam_size = 1` make commands quicker but less accurate.
* **Custom wake model:** train "hey hades" with openWakeWord's training notebook. Then `pip install -r requirements-wakeword.txt` and set `wake.engine = "openwakeword"` and `wake.openwakeword_model`.

## Roadmap

1. ✅ Wake word, speech recognition, spoken replies, app/web/desktop control
2. ✅ LLM planning, multi-step tasks, files, memory, screen description
3. ✅ Browser automation: read/summarize pages, fill forms, click by name; optional Playwright engine with a persistent profile
4. ✅ Windows UI Automation to click buttons and fill fields in apps by name
5. ✅ Tray icon, push-to-talk and type hotkeys, typed commands with Yes/No dialogs, Piper neural voice, microphone fallback

Ideas for later: a custom-trained "hey hades" openWakeWord model, interrupting HADES while it speaks, and a GPU build of Whisper (`stt.device = "cuda"`).
