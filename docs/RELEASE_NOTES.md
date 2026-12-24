The first full release of JARVIS, Yugam Edition: the PC, the phone and the always-on hub, together at one tested point.

**Please read first:** every change passes automatic tests on Windows and Linux, among them twelve simulated days with two PCs, a hub
and a phone link, and the installers are run on fresh machines.
Much of it has **not yet been tried on a real PC, phone, air conditioner or Google account**. The fifteen minutes that matter
most are in [UNTESTED.md](https://github.com/Yugam2508/Mark-LVII/blob/main/docs/UNTESTED.md), and "check yourself" makes a
report of what doesn't work.

## Install or update

**PC (Windows).** Quit Jarvis, open PowerShell and paste this. It installs, updates and repairs, and keeps your settings, keys and memory:

```powershell
irm https://raw.githubusercontent.com/Yugam2508/Mark-LVII/main/install-windows.ps1 | iex
```

**Phone (Android).** Download the `jarvis-….apk` file below on the phone and open it. If Jarvis is already installed it updates
itself: PROTOCOLS, System update.

**Hub (Raspberry Pi or another small Linux computer).**

```
curl -fsSL https://raw.githubusercontent.com/Yugam2508/Mark-LVII/main/hub-setup.sh | bash
```

These lines install the newest version, which after today can be newer than this release. The files below are this release's own,
and `SHA256SUMS.txt` has their checksums.

**Several PCs** can be updated one at a time. What Jarvis keeps about people stays where the older version finds it until every PC
used in the last 60 days is updated and has synced. Features that use two devices need both of them updated.

## What's in it

- **One Jarvis on every device.** Memory, settings and keys travel encrypted between PCs, hub and phone. A conversation, a file or
  an open page can move from one to the other.
- **The phone works alone** with its own Gemini key: talking, reminders at a time or a place, messages, lecture notes, quizzes,
  looking at things through the camera, and a hands-free mode on the move.
- **Your day:** email into calendar and to-dos, trips from booking emails, parcels, subscriptions, meeting notes, and moving a whole
  afternoon with one yes.
- **Focus time** on the phone and PC together: only the people you name get through, and you hear what you missed.
- **People:** promises, birthdays and what you last talked about, and names said and heard right once you have taught them.
- **Study and research:** quizzes from your notes, problems checked step by step, practice papers with marking, reading and writing
  papers together, a daily research brief.
- **The home:** AC and remotes through the phone, routines, presence, and a hub that runs on a Raspberry Pi.
- **The big screen,** which presents your day, maps, charts and papers.
- **Without internet:** a model on your own PC takes over, and goes back when the connection does.
- **Safer:** questions before anything is sent or deleted, encrypted backups, and a locked phone that keeps personal things to itself.

Everything you can say: [WHAT_TO_SAY.md](https://github.com/Yugam2508/Mark-LVII/blob/main/docs/WHAT_TO_SAY.md).
Every change, Mark by Mark: [CHANGELOG.md](https://github.com/Yugam2508/Mark-LVII/blob/main/CHANGELOG.md).

## Known gaps

- The AC needs its remote codes pasted in once; no brand is built in yet.
- The Raspberry Pi hub was tested on ARM machines and in emulation, not on a real Pi.
- The rest is at the end of [MORE_TO_TRY.md](https://github.com/Yugam2508/Mark-LVII/blob/main/docs/MORE_TO_TRY.md).

Based on **Mark LVII** by **FatihMakes**. Personal and non-commercial use only,
[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/).
