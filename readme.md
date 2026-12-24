# JARVIS, Yugam Edition

A personal voice assistant for a Windows PC and an Android phone. It hears you, answers out loud, remembers what matters,
works the computer and the phone, and runs the home. It is a personal fork of **Mark LVII** by **FatihMakes**
([credits and licence](#credits-and-licence)).

![Jarvis on the big screen, with invented example data](docs/images/big-screen.jpg)

| The phone app | The home page |
|---|---|
| <img src="docs/images/phone.jpg" width="260" alt="The phone app's main screen"> | <img src="docs/images/home-page.jpg" width="480" alt="The home page with air conditioner, remotes and routines"> |

## Install

**Windows PC.** Quit Jarvis if it is running, open PowerShell and paste this. The same line installs, updates and repairs:

```powershell
irm https://raw.githubusercontent.com/Yugam2508/Mark-LVII/main/install-windows.ps1 | iex
```

On the first start, paste a free [Gemini key](https://aistudio.google.com/app/apikey), or press **BRING EVERYTHING OVER** if
Jarvis already runs on another PC of yours.

**Android phone.** On the phone, open the [latest release](https://github.com/Yugam2508/Mark-LVII/releases/latest), download
the `jarvis-….apk` file and open it. It updates itself from then on. It works linked to a PC, or alone with its own Gemini key:
[phone guide](android/README.md).

**An always-on hub** (optional): a PC that stays on, or a Raspberry Pi. [Hub guide](docs/HUB.md).

**macOS and Linux.** The voice and most abilities that don't touch Windows itself; this fork is built for Windows first.

```bash
git clone https://github.com/Yugam2508/Mark-LVII.git
cd Mark-LVII
python setup.py
python main.py
```

## First five minutes

1. Say **"Hey Jarvis, what can you do?"**, or press **F1** for everything you can say and **Ctrl+K** to search it.
2. Say **"check yourself"**. Jarvis tests the microphone, speakers, key, phone and accounts, and says what to fix.
3. Connect what you want him to use: Google, Spotify, Notion and the rest are in [ADDONS.md](docs/ADDONS.md).

Say **"wait"** or just talk, and he stops and listens. To update a PC later, say **"update yourself"**.

## What he does

- **Your day:** briefings, calendar, email, to-dos, reminders at a time or a place, when to leave, trips, parcels and bills.
- **Memory:** facts, people, promises and past conversations, the same on every device, encrypted on the way.
- **The PC:** apps, windows, files, settings, screenshots, repairs, and coding work through Claude Code.
- **The phone:** calls, texts, notifications, hands-free on the move, lecture notes, widgets, and all of the basics with the PC off.
- **Study and research:** quizzes from your own notes, problems checked step by step, practice papers, literature reviews,
  reading and writing papers together, markets and data.
- **The home:** the AC and other remotes through the phone's infrared, Home Assistant, Alexa, and routines such as "goodnight".
- **On screen:** a holographic window, and a full-screen display that presents your day.
- **Without internet:** a model on your own PC takes over ([LOCAL_MODELS.md](docs/LOCAL_MODELS.md)).

The full list is in [What to say](docs/WHAT_TO_SAY.md).

**He asks first** before he sends, calls, deletes or shuts anything down, and he never pays for anything.

## Guides

| For | Read |
|---|---|
| Accounts, features and settings, one by one | [ADDONS.md](docs/ADDONS.md) |
| Everything you can say | [WHAT_TO_SAY.md](docs/WHAT_TO_SAY.md) |
| Microphone, wake word, interrupting | [VOICE.md](docs/VOICE.md) |
| The phone app | [android/README.md](android/README.md) |
| AC, remotes, routines, Alexa | [HOME.md](docs/HOME.md) |
| The always-on PC or Raspberry Pi | [HUB.md](docs/HUB.md) |
| Models on your own PC, working offline | [LOCAL_MODELS.md](docs/LOCAL_MODELS.md) |
| Trying it out: the 15 minutes that matter, then the rest | [UNTESTED.md](docs/UNTESTED.md), [MORE_TO_TRY.md](docs/MORE_TO_TRY.md), [TESTING.md](docs/TESTING.md) |
| What changed, and what's still planned | [CHANGELOG.md](CHANGELOG.md), [PLANNED.md](docs/PLANNED.md) |
| Changing the code, making a release | [ARCHITECTURE.md](docs/ARCHITECTURE.md), [AGENTS.md](AGENTS.md), [RELEASING.md](docs/RELEASING.md) |
| The original project's own release notes | [MARK-LVII.md](docs/MARK-LVII.md) |

## How far it has been tested

Every change passes automatic tests on Windows and Linux, and the installers are run for real on fresh machines. Much of it
has **not** been tried with a real microphone, phone, AC or account yet, and the guides say where.
[UNTESTED.md](docs/UNTESTED.md) is the short list to go through.

## Requirements

| Requirement | Details |
| --- | --- |
| **OS** | Windows 10/11, macOS, or Linux |
| **Linux display server** | Everything works on **X11**. On **Wayland** — the default on Ubuntu 22.04+, Fedora and current GNOME/KDE — the system does not permit any program to type, click, capture the screen or raise another window, so those features are unavailable and JARVIS says so at startup instead of pretending. Voice, memory, files, the web and opening applications are unaffected. Log out and pick an Xorg session to get the rest |
| **macOS permissions** | Accessibility (to type and click) and Screen Recording (to see the screen), both under System Settings → Privacy & Security. Until granted, those actions silently do nothing — the OS reports success either way |
| **Python** | 3.11, 3.12 or 3.13 |
| **Microphone** | Required for voice interaction (and for the "Hey Jarvis" wake word) |
| **Speakers** | Required for voice replies |
| **API Key** | Free Gemini API key (entered on first launch → `config/api_keys.json`). Only for the Gemini engine — a fully local setup needs no key and no account |
| **GPU** | **Not required, anywhere.** The avatar and HUD video are rendered in software; local speech recognition and the neural voice both run on the CPU by default |
| **YouTube on the HUD** | `yt-dlp`, installed by `setup.py`. Without it, local files and direct URLs still play and YouTube links open in the browser with an explanation |
| **Wake word** *(optional)* | One-click download from ⚙ → WAKE WORD (`openwakeword`, a few MB, fully local) |
| **A different engine** *(optional)* | Nothing extra. ⚙ → ENGINE & PROVIDERS talks to any local or hosted model over HTTP using a library the app already has |
| **Local speech recognition** | `faster-whisper`, installed by `setup.py`; its small model downloads the first time Jarvis starts. Without it, spoken replies start a little later. **CPU is the default** — a GPU is an option, never a requirement |
| **Local voice** *(optional)* | `piper-tts` for a neural voice in ~50 languages, one click from the panel — or nothing at all, and it uses the voices your OS already has |

## Your data

There is no Jarvis server, no telemetry and no account. While you talk, your voice goes to Google's Gemini, and the text needed
to answer goes to the AI model you chose; with a model on your own PC neither leaves it. Memory, settings and keys stay on your
devices. If you turn on sync with a passphrase, they travel between your devices encrypted. The details are in [PRIVACY.md](PRIVACY.md).

`config/api_keys.json` holds your keys in readable form: treat it like a password file. It and everything Jarvis learns about you
are in `.gitignore`. If a key ever ends up somewhere public, replace it at
[aistudio.google.com](https://aistudio.google.com/app/apikey); deleting the file later doesn't take it out of the history.

## Credits and licence

This is a modified version of **Mark LVII** by **FatihMakes**, licensed under
[Creative Commons BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/) and credited to him in [LICENSE](LICENSE).
Changes in this fork (the phone app, the hub, the add-ons, the interface, computer and phone control, and more) are by **Yugam**
and are released under the same licence: **personal and non-commercial use only**.

`core/face_model.obj` is the [MediaPipe](https://github.com/google-ai-edge/mediapipe) canonical face model, Apache License 2.0.
