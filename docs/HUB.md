# The hub: one Jarvis, everywhere

To set one up, go to **The desktop as the hub** or **The Raspberry Pi as the hub** below. The rest is the design behind it.

Goal: Jarvis is **one mind that is always on**, and every device — laptops, phone, a speaker in
the room — is a way to reach it. Not an operating system per device.

## What exists today (v1.7)
| Piece | State |
|---|---|
| Memory (incl. the two always-on boxes), personality, life profile | shared between PCs through the sync folder |
| Conversation handoff | the last turns follow you between devices (`core/handoff.py`) |
| Phone alerts and commands | ntfy topics, per-PC permissions, Wake-on-LAN |
| Phone dashboard | per-PC, over Tailscale |
| Tray icon, Ctrl+Alt+J, start at login | Windows |
| Local-model engine | `providers/` already speaks OpenAI-style servers (Ollama, LM Studio) |
| `core/cloud.py` | a *Linux server* body (systemd install, Telegram, jobs). **Not** connected to this fork's desktop app and not Windows-ready: a starting point, not a hub |

Since then the PC became a hub (Mark XCI) and the hub runs on a Raspberry Pi too: see below.

So today there are several Jarvises that share notes. The hub makes them one.

## Decisions (made)
* **For now the hub is a PC that is simply left on** (Mark LIX). "Hub mode" (⚙ → CONVERSATION & PRESENCE, or
  say "this PC is my hub") keeps it awake while plugged in, keeps Jarvis in the tray, and the phone reaches it
  over Tailscale; "hub status" says what is linked. Since Mark XCI `hub-setup.ps1` does the Windows side in one
  go (see "The desktop as the hub" below). The small always-on box below stays the plan for when the
  hardware is bought; nothing built now is thrown away by it.
* **The desktop sleeps, shuts down or is locked most of the day**, so it can't be the hub. The hub is a
  small **always-on Linux box** (see "Hardware"). The desktop becomes the *heavy worker*: the hub wakes
  it with Wake-on-LAN (already built) when a job needs the 5070, and lets it sleep again.
* **Voice: try several.** Gemini Live stays the default. The local pipeline already exists in this
  codebase (`providers/engine_pipeline.py`: Whisper in, any OpenAI-compatible model such as Ollama,
  Piper out), so trying a local voice is a settings change, and a fine-tuned voice model can be
  slotted in later. Judge by feel after living with each for a week.
* **Phone: a real Android assistant** built in Android Studio. Design in `ANDROID.md`.

## The desktop as the hub (Mark XCI)
`powershell -ExecutionPolicy Bypass -File hub-setup.ps1`, in the Jarvis folder with Jarvis closed. `-Undo` reverts it.

| Part | Where |
|---|---|
| Never sleeps while plugged in | `powercfg`, plus `core/keepawake.py` while Jarvis runs |
| Starts when you sign in | the AUTO-START entry (HKCU Run) |
| Says when it needs a sign-in | task "JARVIS hub waiting for sign-in": 10 minutes after Windows started with nobody signed in, one alert to your phone |
| After an outage | `core/hub_care.py`: how long it was off and why, what was missed, said once and listed on the home page |
| Restarts if it crashes or freezes | task "JARVIS hub watchdog" → `core/watchdog.py`, every 5 minutes; a Quit is respected |
| Never two copies | `core/single.py`: an OS lock on `config/jarvis.lock` |
| Who is the hub | `core/hub_role.py`: a record in the synced settings, always encrypted |
| Clients | background agents (price watches, digest, prep) pause on the others while the hub answers; "open the hub" |
| The home | AC, remotes and routines are kept here and work from any device; page at `/home` (see HOME.md) |
| What's missing | `core/hub_check.py`, shown by "hub status" and the setup checklist |

What it cannot do: after a power cut or a Windows update restart, Jarvis runs only once somebody is signed in.
Windows can do that itself after updates (Settings → Accounts → Sign-in options → "Use my sign-in info to
automatically finish setting up after an update"). Tailscale is up before sign-in either way.

After a power cut the PC itself only comes back if its BIOS is told to ("Restore on AC Power Loss" or "AC Back" = On).

What it does about things that fell due while it was off: up to 15 minutes late they still run. Later than that,
routines and AC plans are skipped and listed on the home page with a button to run them. "AC off" is the exception: it
is still sent up to 12 hours late, unless the AC was switched since. A phone that isn't linked yet is tried every minute.
The laptop says so when the hub hasn't answered for a quarter of an hour. Hubs set up before 23 December 2026 need
`hub-setup.ps1` once more for the sign-in alert.

Settings that stay on each PC: hub mode, its name, remote-command permissions, the default mode, audio devices
(`PER_MACHINE` in `plugins/device_sync.py`). Everything else follows you.

## The Raspberry Pi as the hub
One line on the Pi, as your normal user (Raspberry Pi OS Lite, 64-bit, Debian 12 or newer; any small Debian or Ubuntu
computer works the same):

```
curl -fsSL https://raw.githubusercontent.com/Yugam2508/Mark-LVII/main/hub-setup.sh | bash
```

It asks for a GitHub sign-in (a code you type in any browser), your sync passphrase, whether to install Tailscale and
whether to take the home over. After that nothing on it needs a screen, a keyboard or a sign-in. `--undo` takes it off.

**What it does there:** the home page, routines (timed, by presence, by name), AC plans and timers, remotes, Home
Assistant, reminders set on your PCs (passed on to the phone), device sync, and looking after itself.

**What it doesn't do** (the home page says so too): talk, touch a PC, read email or calendars, watch prices. Your PCs
and the phone keep doing those. A timed routine leaves out steps such as "lock the PC". The AC still goes out through
the phone. Your PCs use the phone through the Pi: its messages, calls (asked for on the PC you're at, as always), photos and
files both ways. Something shared from the phone goes to the PC in use, or waits a week for one; lecture notes recorded on the
phone wait up to three months. "Carry on on my phone" and "carry on at my PC" work through the Pi too.
The phone answers by itself then, so it needs its Gemini key (PROTOCOLS, Phone brain).

**Moving the home.** On the Pi: `.venv/bin/python -m core.box take-over`. To move it back, say "this PC is my hub" on
the PC. The old hub stops first, packs its routines, timers, plans, reminders and linked phones, and only then answers
(`core/home/move.py`). If the answer gets lost, ask again: it gives the same parcel. Linked phones hear the new address
and follow without pairing. If the old hub is off, `take-over --anyway` starts without it; when it comes back it sees
that another computer was made the hub after it, stops, and hands over what it still had. For the few minutes until that
news has come through device sync, a routine timed just then could run its PC steps on both.

| Part | Where |
|---|---|
| The program | `core/box.py`: `run`, `join`, `take-over`, `pair`, `check`, `status` |
| Its packages | `requirements-hub.txt` (no Qt, no audio, no Windows) |
| Starts at boot, restarts when it stops or hangs for 3 minutes | systemd service `jarvis-hub` |
| Updates | at 04:00 by itself; if the new version doesn't load, it goes back to the old one (`box.auto_update`) |
| The clock | a Pi has no clock battery, so after a power cut nothing timed starts until the internet has set it (3 minutes at most) |
| What's missing | `core/hub_check.py`: start at boot, clock, power supply, disk, Tailscale, GitHub |

The GitHub sign-in on the Pi can write to your repositories. To take that away: github.com, Settings, Applications,
GitHub CLI, Revoke. Without it the Pi still reads what your PCs sync, but they don't hear about changes made on it.

**Tried here:** the installer and service on Ubuntu 24.04 with systemd (kill, freeze, power cut, broken update), the program
and the move on ARM through emulation (Debian, Python 3.13) and on Python 3.11. **Only a real Pi can show** the list in
MORE_TO_TRY.md, "The hub on a Raspberry Pi".

## The architecture
```
 phone (assistant app) ─┐                    ┌─ memory, personality, schedules, notices
 laptops ───────────────┼─ Tailscale ─► HUB ─┼─ proactive checks, price watches, digests
 room node (mic+speaker)┘  (always-on box)   ├─ event bus → whichever device you are at
                              │              └─ Home Assistant (lights, AC, plugs)
                              └─ Wake-on-LAN ─► DESKTOP (5070): local model, big jobs, Claude Code
```
* **Voice stays on each client** (a real-time audio stream relayed through the hub adds delay). A client
  asks the hub for its context at connect (memory boxes, personality, recent conversation, pending
  notices) and reports turns and events back. This replaces the sync folder with something faster.
* **Background work runs on the hub once**, not "on the desktop only". Results go to the event bus and
  reach you the presence-aware way (spoken, a card, or a phone push).
* **Auth:** Tailscale (only your devices) plus a pairing code per device.

## Hardware
| Role | Pick | About |
|---|---|---|
| Hub (always on) | Raspberry Pi 5 8 GB + SSD, or an N100 mini PC | £90-160, 5-10 W. Same code runs on either. Prefer the mini PC if you may run a small local model on the hub itself |
| Room node | ESP32-S3-BOX-3, or Pi Zero 2 W + a mic-array HAT and a speaker | £40-70 per room. Runs the wake word on the device |
| Local model | the desktop's 5070 (12 GB: 7-14B models, quantised) | woken on demand by the hub |

## About the Echo
An Echo cannot be used as a raw always-on microphone and speaker for your own software: Amazon
doesn't expose the audio. What an Echo *can* do, and it's worth having:
* **"Alexa, ask Jarvis to ..."** — a custom Alexa skill forwards what you said to the hub and Alexa
  speaks the reply. Needs a public HTTPS address for the skill (Tailscale Funnel or a small
  tunnel). Good for "turn the PC on", "what's on today", "send a message".
* **Alexa routines** that trigger Jarvis jobs, and Jarvis controlling Echo-connected devices.

For a *real* always-on microphone use the room node above: your own wake word ("Hey Jarvis"), your own
voice, nothing sent to Amazon. The node speaks the Wyoming protocol (the Home Assistant standard), so
it also works with Home Assistant if you use it.

## Phases (each ships on its own and is useful alone)
1. **Hub service** on the always-on box: state API (memory, personality, handoff), event bus,
   pairing, run-at-boot. Clients keep working from a local copy when the hub is unreachable and re-sync.
   *Test: stop the hub mid-conversation; the laptop carries on and re-syncs.*
2. **Move background work to the hub**: schedules, proactive agents, price watches; hub wakes the
   desktop for heavy jobs (Claude Code, local model).
3. **Local model**: Ollama on the desktop as the first responder for text and agents; cloud for the
   hard questions. Try local voice here (Whisper + Piper, then fine-tuned models).
4. **The Android assistant** (`ANDROID.md`): default digital assistant, own wake word, calls and
   texts, control of other apps, AC through the IR blaster, handoff with the hub.
5. **Room nodes and the Alexa skill.**

Phase 4 can start in parallel with phase 1: the app talks to the hub's API, and until the hub
exists it can talk to a laptop's dashboard.
