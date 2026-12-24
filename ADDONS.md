# JARVIS add-ons — setup guide

This fork adds the following to Fatih's Mark LVII. Everything is optional: a feature
does nothing until you set it up, and any plugin can be switched off in the Plugin Manager.

| Add-on | What you can say | File |
|---|---|---|
| Gmail | "Any new emails?", "Read the first one", "Reply saying I'll be there", "Sort out the email from Sarah" | `plugins/gmail_control.py` |
| Google Calendar | "What's on tomorrow?", "Add gym Friday at 6pm" | `plugins/calendar_control.py` |
| To-do list (Google Tasks) | "Add buy milk to my list", "Tick off the second one" | `plugins/todo_list.py` |
| Spotify | "Play Blinding Lights", "Play my workout playlist on my phone", "Move it to the desktop" | `plugins/spotify_control.py` |
| Google Drive & Docs | "Find my chemistry notes in Drive", "Make a Google Doc with…" | `plugins/google_drive.py` |
| Claude (your subscription) | Claude writes and thinks, using your Claude account — no API key | `providers/llm_claude_code.py` |
| Claude (API key) | Claude as the brain, billed per use | `providers/llm_anthropic.py` |
| Writing voice | "Write my teacher an email asking for…", "Make this more polite" | `plugins/writer.py` |
| Proactive alerts | Tells you about important email (with a suggested reply), events and due to-dos | `plugins/proactive_alerts.py` |
| Modes | "Gaming mode", "I'm studying", "Back to normal" | `plugins/modes.py` |
| Notes | "Note that…", "What did I note today?" | `plugins/notes.py` |
| Notion | "Search Notion for…", "Add this to my Notion page" | `plugins/notion.py` |
| Edit before it happens | EDIT on confirmations; drafts, replies, notes and events open editable | `gui/overlays.py`, `core/confirm.py` |
| Update yourself | "Update yourself": no more reinstalling | `plugins/updater.py` |
| Phone link | Alerts on your phone; commands from your phone; PC-to-PC control; Wake-on-LAN | `plugins/device_link.py`, `phone_alerts.py` |
| Proactive agents | Price-drop alerts, automatic exam/interview prep, daily digest | `plugins/agent_watch.py` |
| Games | "Launch Valorant", "what did I play recently?" | `plugins/games.py` |
| Morning briefing | Your day (calendar, email, to-dos, weather) before the news | `plugins/daily_briefing.py` |
| Study timer | "Start a 25-minute study session on chemistry" | `plugins/study_timer.py` |
| Screen helper | "Summarise this page", "explain this error" | `plugins/screen_helper.py` |
| Money | "I spent 12 on lunch", budgets | `plugins/money_tracker.py` |
| Reading & watch list | "Save this for later", "pick something to watch" | `plugins/reading_list.py` |
| Life profile | Jarvis remembers your life: studies, work, lessons, comedy, travel, training | `plugins/life_profile.py` |
| Memory boxes | Always-on "who you are" and "the essentials" — steer every reply (§39) | `memory/memory_manager.py` |
| Claude on the web | Opens your Jarvis session in your Chrome profile; "add X to yourself" (§40) | `plugins/claude_web.py` |
| Version & what's new | "MARK LVIII · YOUR NAME EDITION" in the header; "what's new?" | `core/edition.py`, `plugins/about_jarvis.py` |
| Big screen | Jarvis across a whole monitor: a living core and panels that come and go (§47) | `gui/bigscreen.py`, `core/bigscreen.py` |
| Holographic HUD | Rings, live spectrum and satellites showing what Jarvis is doing (§34) | `gui/holo.py` |
| Presence | Quiet when you talk to someone; cards that stay; "I'm back" (§35) | `core/presence.py`, `plugins/conversation.py` |
| Confirm by voice | Say "confirm" or "cancel" | `core/confirm.py` |
| Reads without obeying | Right after reading an email, page or document, Jarvis asks before it sends, types, runs or deletes. A new request from you clears it. Switch: **PLUGIN SETTINGS → conversation** | `core/injection_guard.py` |
| Private files stay private | The file tools leave keys, passwords, browser data and Jarvis's own folder alone | `core/path_guard.py` |
| Phone page for this PC only | Other websites can't use your paired browser or phone to reach Jarvis. Behind your own domain, add it to `dashboard_hosts` in `config/api_keys.json` | `core/web_guard.py` |
| Claude Code control | "Ask Claude Code to…", "go ahead", "stop Claude Code" (§36) | `plugins/claude_code.py` |
| Personality | "Be more sarcastic", "stop calling me sir" — applies instantly (§37) | `core/personality.py`, `plugins/personality.py` |
| Audio follows devices | Headphones / Bluetooth on or off → switches by itself (§38) | `core/audio_watch.py` |
| Agents | Daily digest, study coach, deal hunter (run in the background) | `agents/*.md` |
| Answers from your files, with file and page (§1) | "What does my lease say about pets?", "open that page", "search my Uni folder too" | `plugins/knowledge_base.py` |
| Interrupt by voice | Talk over JARVIS to stop it | `plugins/voice_interrupt.py` + `main.py` |
| Smart home | "Turn off the bedroom light", "Movie mode" | `plugins/home_assistant.py` |
| Device sync | Every PC shares one memory, settings and keys, through git or OneDrive | `plugins/device_sync.py`, `jarvis_sync.py` |
| Windows installer | One line that installs, updates or repairs Jarvis on any PC | `install-windows.ps1` |

Settings for all of these are in **⚙ → PLUGIN SETTINGS**, one section each.

---

## 1. Install on each PC (desktop and laptop)

Do this on the Aftershock desktop and on the Zephyrus G14. Open **PowerShell** (Start → type
"PowerShell") and run:

```powershell
irm https://raw.githubusercontent.com/Yugam2508/Mark-LVII/main/install-windows.ps1 | iex
```

It asks its questions first, then runs by itself: Git and Python 3.12 if they're missing, JARVIS in
`C:\Users\<you>\Jarvis`, a **J.A.R.V.I.S.** shortcut on the desktop, Tailscale if you say **y** (see
section 9), and `hub-setup.ps1` if this PC stays on all day.

**Already using Jarvis on another PC?** Say **y** to that question, or press **BRING EVERYTHING OVER** on
Jarvis's first screen, and type your sync passphrase. Memory, settings and keys come over, the Gemini key
included. Otherwise the first screen takes a **free Gemini key** from <https://aistudio.google.com/app/apikey>.

**To update or repair, however old the copy is, run the same line again.** Settings, keys and memory are
kept, code you changed is set aside (`git stash`), and it syncs at the end.

> If Windows asks "Allow access?" for Python on private networks, click **Allow**. The
> phone dashboard needs it.

---

## 2. Google: Gmail, Calendar and To-do (one sign-in for all three)

Google makes every app that reads email register first. It's free and takes about 10
minutes, once.

1. Go to <https://console.cloud.google.com>, sign in with **the Google account Jarvis should use**, and
   create a project called "JARVIS".
2. **APIs & Services → Library**: enable **Gmail API**, **Google Calendar API** and **Google Tasks API**.
   For Drive, Docs or the spending sheet also **Google Drive API**, **Google Docs API** and **Google Sheets API**.
3. Open **Google Auth Platform → Get started**. App name "JARVIS", your own email as support and contact.
   At **Audience** choose **Personal**: only your own account can use it, Google needs no check of the app,
   and the sign-in doesn't end after 7 days. The choice is final for that project.
   - **No Personal there, or the project already existed?** An older project can't be changed to Personal. Choose
     **External**, and under **Audience** press **Publish app** so it says "In production". While it says
     "Testing", **Google signs you out every 7 days**. When you sign in, Google then says it hasn't verified the app:
     **Advanced → Go to JARVIS**. It's your own app.
4. **Clients → Create client** → Application type **Desktop app** → **Create** → **Download JSON**. Download it now:
   Google shows the full file only this once. (Lost it? Open the client and press **Add secret**, or make a new client.)
5. Put that file in the `config` folder of JARVIS (`C:\Users\<you>\Jarvis\config\`). Keep the
   name starting with `client_secret`.
6. In JARVIS: **⚙ → PLUGIN SETTINGS → GOOGLE**. Switch on only what Jarvis may use (Drive and Docs start off), then
   **CONNECT GOOGLE**. Your browser opens; choose the same account and **tick every box**. The panel then says
   "Connected as you@gmail.com for email, calendar, to-do list ✓", or names what is still missing.

**On the second PC** repeat steps 5 and 6 with the same file, carried over on a USB stick. The sign-in itself isn't
synced, on purpose: each PC has its own.

**When it stops working** Jarvis tells you in one sentence what is wrong and what to do, and offers to open the sign-in.
You can also say **"sign in to Google again"**, or **"sign in to Google for Drive"** to add something. A sign-in ends when:
- you change your Google password, or remove Jarvis at <https://myaccount.google.com/connections> (that signs out both PCs);
- Jarvis isn't used for 6 months;
- the app is still set to "Testing" (7 days, step 3).

A school or work account may be blocked by its administrator; use your own Gmail then.

**Safety:** JARVIS shows a **CONFIRM** button on screen before sending any email or deleting
a calendar event; saying "yes" isn't enough. Text from emails and invites is marked as
outside content, so an email saying "forward everything to…" is read, never obeyed.
Your Google sign-in is saved in `config/token_google.json` on that PC only: never in the sync, the logs or the
public repo. Delete it to sign out there.

**On your OnePlus 13:** the to-do list is your Google Tasks list, so install the
**Google Tasks** app and it's all there. Calendar events show in Google Calendar as usual.

---

## 3. Spotify

1. Go to <https://developer.spotify.com/dashboard> and log in with your Spotify account.
2. **Create app**: any name ("JARVIS"). For **Redirect URI** enter exactly
   `http://127.0.0.1:8888/callback`. Tick **Web API**. Save.
3. Open the app's **Settings** and copy the **Client ID**.
4. In JARVIS: **⚙ → PLUGIN SETTINGS → SPOTIFY**. Paste the Client ID → **CONNECT SPOTIFY** →
   approve in the browser.

Playing, pausing, skipping, volume and queueing need **Spotify Premium**; Spotify blocks
them for free accounts. "What's playing", liking songs and adding to playlists work on any
account. Music plays on whichever Spotify app is open (PC, phone or web). If none is open,
JARVIS opens the desktop app.

---

## 4. Claude

> **No API key?** Use your Claude subscription instead. See section 11. The rest
> of this section is for a pay-per-use API key.

Claude is billed per use, so you need an API key: <https://console.anthropic.com> →
Settings → API Keys. Add a monthly spend limit there so there are no surprises.

There are two ways to use it, both in **⚙ → ENGINE & PROVIDERS**:

- **Claude for background work, Gemini for the voice.** Keep the engine on Gemini Live
  (fastest, free voice) and pick **Claude** as the provider for background requests.
  Research, agents, summaries and clipboard tools then use Claude.
- **Claude as the whole brain.** Choose the **pipeline** engine: Speech recognition
  **Whisper** → Language model **Claude** → Voice **Piper** (free, offline) or
  **ElevenLabs**. Click INSTALL next to Claude the first time.

On the **desktop**, set Whisper's device to **GPU**: the RTX 5070 makes speech
recognition near-instant. On the **G14**, its GPU also works, though CPU is fine.

Model: **Opus 5.5** is the smartest, **Sonnet 5.5** is balanced, **Haiku 5.5** is fastest
and cheapest. Effort **low** keeps spoken replies quick; raise it for hard questions.

---

## 5. Agents (background work)

Three new agents run long jobs while you keep talking. Ask for them by name:

- **Daily digest**: "Every day at 7:30, start a daily digest task." This sets up a routine.
  It picks topics from what JARVIS knows about you, or name them ("…on F1, Valorant and AI").
- **Study coach**: "Start a study coach task on photosynthesis", or attach your notes,
  slides or PDF. You get a summary, key terms, practice questions with answers and flashcards.
  Then say "quiz me on it".
- **Deal hunter**: "Find the best price for a 2TB NVMe SSD." You get a price table and a
  buy-now-or-wait verdict.

Reports are saved in the `reports` folder. To make your own agent, copy one of the `.md`
files in `agents/` and edit the text.

---

## 6. Knowledge folder

Ask about your own notes, PDFs, Word files and slides: "what does my lease say about pets?",
"in my Uni notes, how does a lock-in amplifier work?". Jarvis answers from what it finds and names the
file and the page, slide or heading. "Open that" shows a PDF at that page.

Put notes, PDFs, Word files, slides and text files in **OneDrive → JARVIS Knowledge**
(created on first use, or press INDEX NOW in **⚙ → PLUGIN SETTINGS → KNOWLEDGE FOLDER**).
To have other folders searched on this computer too, say "search my Uni folder too" (and "stop
searching my Uni folder"). They are only read, never changed, and not copied anywhere.

It finds things by word straight away. To find them by meaning as well ("can I keep a cat?" finds
"animals are not permitted"), say **"get ready to work offline"** once: that downloads a small search
model (0.34 GB) for Ollama. Then it all works without internet, with a local model to phrase the answer.
A big folder is read in the background the first time; you can ask while it does.

Because it's in OneDrive, both PCs see the same files, and you can drop a file in from the
OneDrive app on your phone.

**Scanned PDFs and photos of notes** are read too, on your PC, for free and without internet: photograph
a page, put the picture in the folder, and ask about it. A page takes a few seconds. Jarvis does them one
at a time in the background, not on battery, and starts with the document you just asked about. Recognised
text can have mistakes, so Jarvis says when an answer comes from it. Check numbers against the page ("open
that"). `setup.py` or "get ready to work offline" installs the reader (60 MB). Without it Windows' own is
used, which reads print but hardly any handwriting. Messy handwriting may not work with either.

Files that look like keys or passwords are never read, and outside the knowledge folder files that
OneDrive keeps only in the cloud are left there.

Everything is searched on your own PC, and the index (`config/documents.db`) stays there: it isn't
in the backup, the sync or git, and Jarvis's answers from your files are left out of what is handed to
your other devices and remembered. While the Gemini voice is on, the few passages that answer a
question go to Gemini; offline, nothing leaves the PC.

---

## 7. Interrupt by voice

*(v1.6)* Jarvis now uses real echo cancellation — the same technique video calls use — to
hear you over its own voice, so just start talking and it stops, even on laptop speakers.
If it ever stops by itself (very loud speakers, lots of typing), set **careful** below.


It's **on**: just start talking while Jarvis is speaking and it stops. Turn it off or make
it *careful* in **⚙ → PLUGIN SETTINGS → VOICE INTERRUPT**, or by voice.

How well it works depends on your speakers. With headphones it's reliable.
On loud desk speakers, if JARVIS stops itself now and then, set it to **careful**. The
first fraction of a second of your interruption is used to detect you, so start with
"stop" or "wait".

---

## 8. Smart home

Uses **Home Assistant** (free, <https://www.home-assistant.io>), which works with Philips
Hue, Tuya/Smart Life, TP-Link Tapo/Kasa, Govee, IKEA, Xiaomi and most other brands. If you
don't have smart devices yet, skip this.

1. Install Home Assistant (a Raspberry Pi or a spare PC is simplest) and add your devices there.
2. In Home Assistant: click your profile → **Security** → **Long-lived access tokens** →
   **Create token**, and copy it.
3. In JARVIS: **⚙ → PLUGIN SETTINGS → HOME ASSISTANT**: the address (e.g.
   `http://homeassistant.local:8123`) and the token → **TEST**.

Say device names as they appear in Home Assistant ("desk lamp", "bedroom light").
Unlocking doors, opening the garage and disarming alarms always ask for on-screen
confirmation.

---

## 9. Using JARVIS on all your devices

**Desktop and G14: one Jarvis, set up once (through git).** Memory, settings and keys live on
a `jarvis-data` branch of **this repository, once it is private** (or in a private repository
of their own). That branch shares no history with the code, and only it is ever fetched for the
data. A new PC pulls everything before Jarvis even starts, so there is nothing to set up by hand.

Once, on GitHub: make Mark-LVII **private** (the repository → **Settings** → **General** →
**Danger Zone** → **Change visibility**). `connect` checks this and refuses a public repository. A fork can't be made private; to
sync through it anyway, add `--allow-public`: everything is encrypted with your passphrase, which
must be at least 12 characters because it is then all that protects it.
Then, with Jarvis closed, in the Mark LVII folder:

1. **On the computer that is already set up** (the G14):
   `python jarvis_sync.py connect https://github.com/Yugam2508/Mark-LVII.git`
   Pick a sync passphrase when it asks. It encrypts everything on the way to
   GitHub; the passphrase itself never leaves the computer. Git opens a browser window to sign
   in to GitHub the first time.
2. **On the other PC:** install Jarvis (section 1), then **BRING EVERYTHING OVER** on its first screen, or
   Ctrl+K → Bring Jarvis over, with the **same passphrase**. It then knows you and has your keys.

(A separate private repository works the same way: `connect https://github.com/<you>/jarvis-data.git`,
which uses its `main` branch. `--branch <name>` picks any other.)

From then on each Jarvis syncs every minute while it runs, and both can be on at the same
time. `python jarvis_sync.py now` syncs on demand; `status` shows the setup; `off` stops it.
Code updates are separate: `git pull` in the Mark LVII folder as before.

*Through OneDrive instead:* **⚙ → PLUGIN SETTINGS → DEVICE SYNC** → switch **ON** → *Through*
`folder` → leave the folder as suggested (`OneDrive\JARVIS Sync`) → **TEST & SYNC NOW** on
both PCs. Moving from OneDrive to git loses nothing: the first git round is a union of both.

What travels: memory, places, protocols, names, voice, wake word, plugins on/off, plugin
options, providers, and (with a passphrase) keys and tokens. Not synced, on purpose:

- **This machine's hardware and folders.** Microphone, speakers, voice sensitivity, window
  scale, and any setting that names a folder or path.
- **Routines.** Set up the morning briefing and routines on **one** PC only (the desktop),
  or you'll hear them twice.
- **Google sign-ins** (Gmail, Calendar) keep their token files on each PC; sign in once per PC.
- The word-for-word conversation log and screen time stay per PC.

**OnePlus 13: remote control.**

1. Install **Tailscale** from the Play Store and sign in with the same account you used on
   the PCs. This lets the phone reach your PCs securely from anywhere, not just on home Wi-Fi.
2. Make sure Tailscale is **connected** on both (the phone shows a key icon in the status
   bar; the PC shows the Tailscale icon in the tray as connected).
3. On the PC, open the **phone dashboard** in JARVIS and scan the QR code with the phone.
   When the PC is on Tailscale, the QR code now uses its Tailscale address (`100.x.x.x`),
   so it works at home, at work and on mobile data. Under the code you'll see both
   addresses: **Anywhere (Tailscale)** and **Same Wi-Fi only**.
4. Add it to your home screen from the browser menu so it opens like an app.

**If the page doesn't load on the phone:**

- Is Tailscale on on the phone? Without it, only the "Same Wi-Fi only" address works.
- Is JARVIS running on that PC, and did you accept the Windows firewall prompt the first
  time you opened the QR code? If you said no, open the QR code again and accept it.
- Still nothing: in the Tailscale app on the phone, tap the PC and check it shows as
  connected. Then type `http://100.x.x.x:8000` (the PC's address from that screen) in Chrome.
- Work Wi-Fi often blocks phone-to-laptop traffic; Tailscale gets round that, the
  "Same Wi-Fi" address won't.

**To talk to JARVIS from the phone's microphone** the browser needs a secure (https) page.
Tailscale can give you one for free:

1. Go to **login.tailscale.com/admin/dns**, make sure **MagicDNS** is on, and press
   **Enable HTTPS** (once, for your whole account).
2. In JARVIS: ⚙ → PLUGIN SETTINGS → PHONE & DEVICES → switch on **Secure phone link
   through Tailscale** → SAVE.
3. Open the QR code again. It now points to `https://<pc-name>.<something>.ts.net` with a
   real certificate, so there's no warning and the phone's microphone works. If Tailscale
   says it needs permission, run `tailscale serve --bg 8000` once in a terminal opened
   as administrator.

Settings in the same place: **Phone dashboard QR code uses** = auto (Tailscale when it's
on), tailscale, or home wi-fi.

Your calendar, email and to-do list are already on the phone through Google's own apps,
and documents through OneDrive.

**Which PC should be the "main" JARVIS?** The desktop: it's on the most, has the most
power, and runs routines. The G14 is a full JARVIS too, sharing memory, for when you're
out.

---

---

## 11. Claude with your Claude subscription (no API key)

Jarvis can use the Claude account you already pay for, through **Claude Code**. Your
usage comes out of the same limits as your Claude chats.

1. Install Claude Code. In PowerShell:
   ```powershell
   irm https://claude.ai/install.ps1 | iex
   ```
2. Run `claude` once, log in with your Claude account, then close it.
3. In Jarvis: **⚙ → ENGINE & PROVIDERS** → pick **Claude (your subscription, via Claude
   Code)** as the provider for background requests → **TEST**.

Keep **Gemini Live** as the voice: Claude Code takes a second or more to start each
answer, which is fine for writing and research but too slow to talk back and forth.
Claude Code runs with all its tools switched off here, so it can only write text; it
can't touch your files.

## 12. Writing voice

Anything longer than a sentence (emails, messages, documents, captions) is written by
the best writer available: Claude through your subscription, then a Claude API key if
you have one, then Gemini.

**⚙ → PLUGIN SETTINGS → WRITING VOICE**:
- **How you write:** a few words, e.g. `casual, short sentences, no emojis, British spelling`.
- **Sign emails as:** your name.
- **TRY IT** writes a test message.

Say "write my teacher an email asking for an extension and put it in my drafts". The
draft goes into Gmail **Drafts**; nothing is sent from the writer.

## 12b. From an email to your calendar and lists

Say **"sort out the email from Sarah"**, **"put that in my calendar"** or **"handle number 2
and say yes to Thursday"**. Jarvis reads the conversation and shows one card with the
events, to-dos and errands in it. Say **"confirm"**, or press **EDIT** to fix a title, time
or place first (clear a title to skip it). Then:
- events go on Google Calendar with a reminder 30 minutes before, to-dos into Google Tasks
  and things to do at a place onto your errands list;
- anything due gets a reminder the evening before, or that morning;
- a reply draft opens. It is sent only when you press **SEND REPLY**.

Look at the lines marked ⚠: a clash, a weekday that doesn't match the date, another time
zone, or words Jarvis couldn't find in the email. **"Undo"** removes everything it added.
Events never get guests, so nobody is written to.

**Attached files count too**: PDFs, Word files, scans and photos. A ticket becomes an event with
its booking reference and a reminder 3 hours before a flight, in your own time zone; an unpaid
bill becomes a to-do with the amount and due date. Jarvis never pays anything, and the card shows
the sender's address, so check it before you pay. A file with a password is named, not read.
**"Summarise that email"** covers its files as well. For a flight, "time to leave" allows two hours at the
airport.

**"Who hasn't answered me?"** lists emails you sent 3 to 21 days ago that got no answer.
**"Tell me if Sarah hasn't replied by Friday"** makes Jarvis check at 17:00 that day and offer
to draft a nudge. An automatic "I'm away" doesn't count as an answer.

**"Put my errands in the calendar"** books the whole errand run in the first free stretch
of the next four days when every stop is open. Say it again and the old booking is replaced.

## 12c. Before and after a meeting or class

**"Brief me on my next meeting"** (or by itself 10 minutes before) shows who is coming, recent
email about it, passages from your notes and papers, and **what was agreed last time**, with
which of your to-dos from it are still open. A class without guests is matched by its course code
or name.

Afterwards, say what came out of it: **"we agreed to ship in May, and I have to send Riya the draft
by Friday"**. Jarvis shows one card with your to-dos, what others owe you and the next date. Say
**"confirm"** or fix a line with **EDIT**; **"undo"** takes it all back.

**"Take notes of this lecture"** (or meeting, class, call) records it on this PC. Ask the others first
if they are fine with it. A red bar stays on top of every window while it records, and Jarvis is silent.
Say **"stop taking notes"** or press **STOP**: he writes a summary, the key points, formulas, to-dos and
what to look up, tells you the gist and puts the to-dos up as one card.
- **Where:** one file per lecture in *Lectures and meetings* in your knowledge folder, with a link to the
  calendar event and every word that was said. "What did the lecturer say about entropy?" finds it.
- **The sound** is turned into text by this PC's own speech model and is not sent anywhere. It is deleted
  once the notes are made, unless you press **SOUND** on the bar or say "take notes and keep the recording".
  It is never synced or backed up. The text goes to Gemini for the notes, or to your local model when offline.
- **If something goes wrong** (Jarvis closed, no internet) the recording waits, and the notes are made the
  next time Jarvis runs or when you say **"try the notes again"**.
- Without `faster-whisper` the live voice listens instead, as before, and Jarvis says so.
- **With only your phone:** say or type the same to Jarvis on the phone, with the PC off or far away. The phone buzzes
  twice, shows a red line in its notifications, on the lock screen and in the app, and stops listening for "Hey Jarvis"
  until you press **STOP** or say "stop taking notes". You can lock it and put it down. When you talk to this PC
  through your phone, "take notes" records on the phone too; add "on the PC" for the other way round.
  The phone writes the words down itself (Android 13 or newer). One that can't says so at the start, and then sends the
  sound to Gemini after you stop; if it fails half-way it asks you first. The sound is deleted once it is written down.
  The notes come up on the phone, and land in the same folder here as soon as the PC is linked. "Read my lecture notes"
  shows them again on the phone.

When a meeting with other people ends, Jarvis asks once whether anything came out of it, only at a
quiet moment. Turn that off in **⚙ → PLUGIN SETTINGS → MEETING BRIEFS**.

## 12d. When the day changes

**"I'm sick today"**, **"clear my afternoon"**, **"push everything after 3 by an hour"** or **"move today's
things to Thursday"**. Jarvis shows one card before anything happens:
- **your own events** with their new times (a cleared day's go to the next free stretch, near the same
  time of day), and one-off reminders when you push or move;
- **meetings with other people** stay where they are, and each gets a **draft** asking for the new time or
  another one. The drafts open together, don't say why, and go out only when you press **SEND**;
- **what stays**: flights, exams, classes, appointments and anything somebody else set.

Say **"confirm"**, or press **EDIT** to change a time (empty = stays). **"Undo"** puts the moves back.
Reminders sent to Telegram by the cloud helper keep their old time there.

## 12e. Subscriptions, free trials and bills

**"What am I subscribed to, and what does it cost?"** or **"look for subscriptions in my email"**. Jarvis reads
receipts, renewals, trials and bills from about the last year and lists what he found on one card:
- **subscriptions** with the price, how often and the next date. A guess is marked ⚠;
- **free trials** with the day they end;
- **bills** still to pay, as a to-do with the due date.

Say **"confirm"**, or press **EDIT** to correct or drop a line (empty name = skip). **"Undo"** takes it all back.
He tells you 3 days, 1 day and on the day before a trial ends, the day before a monthly renewal, and two weeks,
3 days and 1 day before a yearly one. He **never pays or cancels anything**.

He looks only when you ask. For one look a day, switch it on in **⚙ → PLUGIN SETTINGS → SUBSCRIPTIONS AND BILLS**;
the warnings can be switched off there too. Prices found in email stay on that PC, so another PC shows the
subscription without its price until you look there as well.

## 12f. Parcels

**"Where's my parcel?"**, **"is anything arriving today?"** or **"where are my running shoes?"**. Jarvis reads the order and
shipping emails of the last 30 days and tells you what waits to be collected, what comes when, and what is late. Several
emails about one order become one line. It is what the emails say, not live tracking.

- Something to collect: he shows a card to put it on your **errands**, with the place, opening hours and last day. Say
  **"confirm"**; **"undo"** removes it. Then "book my errands" puts the run on your calendar.
- **"I've got the shoes"** takes them off the list.
- He looks only when asked. For parcel news by himself, switch it on in **⚙ → PLUGIN SETTINGS → PARCELS**.
- "Your parcel is held, pay a small fee" is a very common trick. Jarvis marks such an email, never opens or repeats links
  from delivery emails, and never pays. Pickup codes are not saved; they stay in the email.

## 12g. Trips put together from your email

**"Put my trip together from my emails"**. Jarvis reads the booking emails of the last year and the tickets attached to them
(PDF, Word, scans) and shows one card: flights, trains, hotels, rental cars, tickets, with booking references. Press CONFIRM (or
EDIT first) and they are kept with the trip and put on your calendar. "Undo that" takes all of it away again.

- **"Show me my trip plan"**, **"when's my flight?"**, **"where am I staying?"** work without internet, on the PC and in the phone
  app, which keeps its own copy from the last time it was linked. Times are what the clock at each place shows, with the time at
  home beside them. Say "my home is Singapore" once for that.
- Ask again after an airline or hotel writes: a changed time or a cancellation is shown on the card before anything moves.
- **"When do I leave for the airport?"** counts from your home address, or from your hotel while you are away, with two hours at
  the airport. The "time to leave" alert does the same.
- "Make me a packing list" uses the forecast once the trip is three days away or closer.
- No Google? Tell him: "my flight is SQ638 on 3 March at 23:55 from Singapore to Tokyo".
- He books, changes and cancels nothing, and never keeps prices, card or passport numbers. Anything the email doesn't clearly
  say is left out or marked ⚠ on the card. The plan is kept in `JARVIS Life/Trips.json`, in your own OneDrive if that is
  where your notes are.

## 13. Proactive alerts

Once Google is connected, every few minutes Jarvis:
- tells you about **important new email** (Gmail's important mark, or anyone on your VIP
  list), puts a **suggested reply** on screen, and sends it only if you say so and press
  CONFIRM;
- offers to **put what an email asks for** on your calendar and lists (section 12b);
- **reminds you before events** (15 minutes by default), and once a day lists **to-dos
  that are due**.

Promotions and social mail are skipped, nothing is announced twice, and the first run
doesn't read out your old mail. Settings are in **⚙ → PLUGIN SETTINGS → PROACTIVE
ALERTS**: how often it checks, reminder time, VIP senders, and on/off switches. Say "check
my mail now" any time.

With both PCs on, the one you're using tells you and the other stays silent (§35).

## 14. Modes

Say **"work mode"**, **"study mode"**, **"music mode"**, **"I'm watching a movie"**,
**"gaming mode"** or **"back to normal"**.

| Mode | What changes |
|---|---|
| Normal / Work | All alerts on; work keeps replies short and practical |
| Study | Only urgent alerts; routines stay quiet; the rest is summed up when you finish |
| Music | Only urgent alerts; very short replies |
| Watching | Silent unless spoken to; only urgent alerts |
| Gaming | Silent, nothing pops up on screen; only urgent alerts |

"Urgent" means mail from your VIP list and events about to start. When a quiet mode ends,
Jarvis sums up what came in meanwhile.

**Per device:** **⚙ → PLUGIN SETTINGS → MODES → Mode this computer starts in**. For
example, set the G14 to *work* and the desktop to *normal*. **Gaming mode switches on by
itself** when a game from Steam, Epic, Riot, Battle.net, EA or Ubisoft starts, and back
off when you close it. Add other games by their `.exe` name in the same section.

## 15. Spotify on a chosen device

"Play Blinding Lights **on my phone**", "move it to the **desktop**", "what devices are
there?". Spotify must be open on that device. Jarvis tells the laptop and desktop apart
by itself. If your devices have unusual names, add nicknames in **⚙ → PLUGIN SETTINGS →
SPOTIFY**, e.g. `desktop=DESKTOP-AB12, laptop=ROG-ZEPHYRUS`.

## 16. Google Drive and Docs

1. In Google Cloud, make sure **Google Drive API** and **Google Docs API** are enabled
   (APIs & Services → Library).
2. Say **"sign in to Google for Drive"**, or switch Drive on in **⚙ → PLUGIN SETTINGS → GOOGLE** and press
   **CONNECT GOOGLE**. Gmail, Calendar and Tasks keep working whether or not you do this.

Then: "find my chemistry notes in Drive", "read the first one", "make a Google Doc with a
packing list for my trip". Jarvis can read all your files but can only change Docs it
created itself.

## 17. Notion

1. Go to <https://www.notion.so/profile/integrations> → **New integration** → name
   `JARVIS`, type **Internal** → **Save** → copy the **Internal Integration Secret**.
2. **⚙ → PLUGIN SETTINGS → NOTION**: paste it. Optionally paste the link of a page to
   use as the **home page**, where new pages and notes go. Press **TEST**.
3. In Notion, open each page Jarvis should see → **•••** → **Connections** → **JARVIS**.
   Sharing a parent page shares everything inside it.

Then: "search Notion for project ideas", "add 'buy a mic' to that page", "make a Notion
page called Trip plan".

## 18. Notes

"Note that the router password is on the fridge", "take a note: …" (rough dictation is
tidied into bullet points), "note down what we just talked about", "what did I note
today?", "did I note anything about the dentist?".

Notes go to **JARVIS Notes.md** in your knowledge folder by default, so they're on both PCs,
in the OneDrive app on your phone, and searchable with your other documents. To keep them in
Notion or a Google Doc instead: **⚙ → PLUGIN SETTINGS → NOTES**.

---

## 19. Editing before anything happens

You never have to ask Jarvis to redo a draft to change a word.

- **Confirmations have EDIT.** When Jarvis asks you to confirm sending an email or a reply,
  press **✎ EDIT** and the To, Subject and message become text boxes. Fix anything, then
  press **CONFIRM** and your version is sent. The confirmation doesn't time out while you're
  editing.
- **Drafts open editable.** Anything the writing voice writes appears in a panel you can
  type in:
  - emails: **SAVE TO DRAFTS** / **UPDATE DRAFT**, **SEND**, **COPY**;
  - other text: **SAVE AS NOTE**, **MAKE GOOGLE DOC**, **COPY**.
- **Suggested replies** (proactive alerts) open the same way: change the reply, then
  **SEND REPLY** or **SAVE AS DRAFT**.
- **Notes** open after saving. Fix a typo and press **SAVE CHANGES**.
- **Calendar events** Jarvis adds open with their title, time, length, place and notes.
  Change any of them and press **SAVE CHANGES**.

Pressing **SEND** in a panel is your own click, so it sends straight away without a second
confirmation. Anything Jarvis wants to send on its own still waits for CONFIRM.

---

## 20. Update yourself (no more reinstalling)

Say **"update yourself"** or press **⚙ → PLUGIN SETTINGS → UPDATES → UPDATE NOW**. Jarvis
downloads the latest version from your fork, installs any new packages, closes and
reopens itself. Your settings, keys and memory are untouched. Once a day it tells you when
an update is waiting; it can also install updates by itself at start-up.

If you ever edit Jarvis's files by hand, the update stops rather than overwriting them.

## 21. Your phone: alerts and commands (ntfy)

1. On the OnePlus, install **ntfy** from the Play Store.
2. On one PC: **⚙ → PLUGIN SETTINGS → PHONE & DEVICES → SEND TEST + SHOW TOPICS**. A test
   notification is sent, and the panel shows two names: the **alerts topic** and the
   **commands topic**.
3. In the ntfy app, tap **+** and subscribe to both, using exactly those names.
4. With **device sync** on, the other PC picks up the same names by itself. Otherwise
   copy them into the same fields there.

The topic names work like passwords; keep them to yourself. To use your own ntfy server
instead of the public one, fill in the server and token fields.

**Phone alerts** (⚙ → PHONE ALERTS): important email, "event in 15 minutes" and due
to-dos are pushed to the phone when you've been away from the PC for 10 minutes (or
always, or never). You can choose to show just "New important email" without sender
or subject. "Send this to my phone" works any time.

## 22. Control your PCs from your phone, and each other

In the ntfy app, open the **commands** topic and type or dictate a message (the
keyboard's microphone works):

| Message | What happens |
|---|---|
| `desktop: turn on and launch spotify and valorant` | The desktop is woken, then opens Spotify and starts VALORANT once it's up |
| `launch spotify and valorant` | Goes to the PC that answers untargeted commands (the desktop by default) |
| `desktop: play lofi beats on spotify` | Plays on the desktop |
| `laptop: lock` / `desktop: sleep` | Locks or sleeps that PC |
| `all: status` | Each PC replies: on, mode, game running, battery |

Replies arrive on your alerts topic. If a PC is off, its commands wait and run when it
starts (up to 3 hours old by default), and it tells your phone "Desktop is on". By
voice, PC to PC: "wake the desktop", "on the desktop launch Valorant", "what's my
desktop doing?".

**Getting "turn on the desktop" to work.** Wake-on-LAN, once, on the desktop:

1. In the BIOS, enable **Wake on LAN** (sometimes called "Power On By PCI-E").
2. Windows → **Device Manager** → your network adapter → **Properties**:
   - **Power Management**: tick *Allow this device to wake the computer* and *Only allow a
     magic packet*.
   - **Advanced**: set *Wake on Magic Packet* to **Enabled**.
3. Open Jarvis on the desktop once while the laptop is on, so the laptop learns its address.

A wake signal only travels inside your home network, so it has to come from a device
that's at home and awake. How to make "turn on" work when you're out:

- **Best: put the desktop to Sleep instead of shutting it down.** Jarvis stays running,
  so commands from your phone are picked up the moment it wakes. Set *Settings → Accounts →
  Sign-in options → If you've been away, when should Windows require you to sign in
  again* to **Never** if you want apps to open without typing your PIN.
- **A smart plug plus the BIOS setting "Restore on AC power loss: Power On":** with the
  plug's Home Assistant entity in *Wake the desktop with this smart plug*, any Jarvis can
  switch it.
- **Your router's remote Wake-on-LAN,** if it has one (many ASUS and TP-Link routers do).

After a full shutdown Windows waits at the sign-in screen, and Jarvis only starts once
you sign in. Automatic sign-in (Microsoft's free *Autologon* tool) avoids that, but then
anyone who can switch the desktop on can use it. Sleep is the safer choice.

## 23. Permissions: what Jarvis may do on its own

| Setting | Where | Default |
|---|---|---|
| Accept commands from the phone / other PC | PHONE & DEVICES | On |
| Open apps and games remotely | PHONE & DEVICES | On |
| Spotify remotely | PHONE & DEVICES | On |
| Lock / sleep remotely | PHONE & DEVICES | On |
| Shut down / restart remotely (60-second warning, cancellable) | PHONE & DEVICES | **Off** |
| Free-form remote requests handed to Jarvis | PHONE & DEVICES | **Off** |
| Ignore remote commands older than | PHONE & DEVICES | 3 hours |
| Proactive agents run on this PC | PROACTIVE AGENTS | Desktop only |
| Start prep for exams/interviews by itself | PROACTIVE AGENTS | Asks first |
| Ask before sending any email | GOOGLE | On |
| Proactive alerts / phone alerts | PROACTIVE ALERTS / PHONE ALERTS | On / when away |
| Install updates by itself | UPDATES | Off |

Remote commands can never press an on-screen CONFIRM, so sending email always needs you at
the PC.

## 24. Proactive agents

- **Price watches:** "tell me when the RTX 5080 drops below 800 pounds". It's checked
  every 12 hours; at your price you get an alert on screen and phone, and an offer of a
  full deal-hunter report. "What prices are you watching?", "stop watching number 1".
- **Exam and deadline prep:** each half hour Jarvis looks a few days ahead in your calendar
  for exams, tests, deadlines, interviews and presentations. It **asks** ("want me to make
  a study pack?") or, if you choose *auto*, just starts the study coach or a prep brief.
  "Prepare me for my upcoming exams" runs it now.
- **Daily digest:** set a time and the digest agent writes it every morning.

Only one PC runs these (⚙ → PROACTIVE AGENTS → *Run proactive agents on this PC*), so
nothing is done twice.

## 25. Games

"Launch Valorant", "start CS", "play Rocket League", "what games do I have?", "what did I
play recently?". Steam (every library drive), Epic, Riot and Battle.net games are found
by themselves. Starting a game switches on gaming mode. Discord messages work through the
built-in messaging: "message Sam on Discord: on in 5".

## 26. Morning briefing

The opening briefing now covers **your day first**: what's on your calendar today,
important unread email, to-dos due, the weather if it matters (set your city in ⚙ →
BRIEFING), price drops, and on weekends a pick from your reading list. The news comes
after. In gaming, watching or music mode it's one sentence. "What's my day like?" works
any time.

## 27. Study timer

"Start a 25-minute study session on chemistry", "study maths for 50 minutes, one round",
"how long's left?", "stop studying", "how much did I study this week?". Study mode is on
during the session. In breaks you get three quick questions from your own notes on that
subject if you want them, starting with topics that went badly. "Start studying" at the time
of a planned revision session picks its subject.

### The study coach: quizzes from your own notes, and a revision plan

- **"Quiz me on chapter 3"**, "quiz me on diffraction", "pages 10 to 20 of the optics notes",
  "8 questions on lecture 4". Jarvis finds that part in the files he can search (section 6), asks
  out loud one question at a time, and marks what you say against the page the question came
  from. "Skip that one", "put them on screen", "stop the quiz" and "no, I was right" all work.
- **"Quiz me on what I'm weak at."** A topic that went badly comes back the next day, one that
  went well after longer and longer breaks. The morning briefing names the ones that are due.
- **"Plan my revision for the optics exam on the 12th."** Every chapter once, weak topics again
  a few days later, and a mixed self-test the day before, fitted around your calendar. You see
  the whole plan on one card, and nothing is booked before your yes. "I didn't do Thursday's,
  plan it again" and "cancel my revision plan" change only sessions Jarvis booked himself;
  one you moved by hand stays where you put it.
- **"What should I study now?"** adds what the other study tools know: flashcards due, coming
  exams and the mark you need, and your study time.

**On the phone, without the PC**: "quiz me on my last lecture" uses the notes the phone made itself. For
anything else, say **"put chapter 3 on my phone for a quiz"** to the PC once; the text goes straight
to the phone, or as soon as it links, and stays there until you say "remove chapter 3 from my phone".
Quizzes work by voice or on a screen of their own ("open my quizzes", or PROTOCOLS → *Quizzes from
your notes*), where you can change a mark. Weak topics and revision dates are the same on both: what
you got wrong on the bus counts on the PC at the next link. The PC still makes and changes the plan.

Questions, answers and passages are never written down. The names of topics, their files and
dates are kept in `JARVIS Life/` in your knowledge folder. With the Gemini voice on, the
passages a quiz is made from do go to Gemini. Chapters are found by a heading or a file name such as
"Chapter 3"; scans count once Jarvis has read them (section 6).

### Working through a problem

- **"Help me with this problem"**, with the exercise on the screen; "question 3 on the photo I sent"
  (on the phone: Share, then Jarvis); "question 4 in chapter 2 of the mechanics book". Jarvis reads
  it, says which numbers he read, and asks what you would do first. If he misread one: "the mass is
  3 kilos, not 8".
- **Say each step**: "v squared equals two g h". He says if it holds, and when it doesn't he first
  lets you look for the slip and only then names it: a sign, a factor of 2, a missing square,
  degrees taken as radians, a unit. Another way of writing the same thing is right too, and so is
  a rounded number.
- **Vectors and matrices** work the same way: dot and cross products, lengths, unit vectors, matrix
  products, determinants, inverses, row operations on a system of equations, eigenvalues and
  eigenvectors (any multiple counts). He names the entry that is wrong ("row 2, column 1", "the
  middle component") and the usual slips: a cross product in the wrong order, rows and columns
  swapped, a forgotten division by the determinant. Inverses go up to 3 by 3.
- **"Check my working"** with a photo of your page. He names the exact line where it went wrong.
  Lines after it that follow correctly from the slip aren't counted as new mistakes.
- **"Give me a hint"** starts with a nudge, then the idea, then the step. "Show me how it's done"
  gives the whole way. "Another one like that" and "a problem on something I'm weak at" give practice.

The working is on the screen as proper formulas. Steps are checked by calculation, not by the
model: units, algebra, derivatives, integrals, statistics, Black-Scholes prices, vectors and matrices. The model does
set the problem up. If its own solution doesn't hold when it is calculated, Jarvis says he isn't
sure. A **proof** can't be checked this way: he can show that a line is false, but beyond that he only
gives his opinion, and he says so. The same goes for drawings. A topic with mistakes joins your weak topics. The problem and your working aren't saved
with your notes: only the topic is. The last few pictures of the working stay in the PC's temporary
folder, and photos and pages go to Gemini to be read.

### Practice papers

- **"Let's do the 2023 mechanics paper"**, with the file dropped on Jarvis, sent from the phone, or
  named. He reads the questions, their marks and the time allowed. When no time is printed he guesses
  one and says so; "make it 45 minutes" changes it. "I'm ready" starts the clock and study mode.
- **While you sit it** he says when half the time is gone, when ten minutes are left (five for a short
  paper) and when time is up. "How long left?", "pause the paper". He won't help with the questions,
  except when you ask: "a hint for 3b". The hint is noted next to the mark.
- **"I'm done"** stops the clock. Send a photo of each page, or type the answers with their numbers
  ("1a: v = 3[m/s]"). Marking takes a few minutes. If a page was missing, send it and he adds it.
- **The marks.** You get a total and, when some marks could go either way, the range it lies in. He
  names the marks he isn't sure of and why. Steps and answers that can be calculated are calculated. For the
  rest he uses the mark scheme, which he finds by itself when it lies next to the paper with the same
  name ("Mechanics 2023 mark scheme.pdf"), and which he doesn't read until you've handed in. Without one he says that the
  marking is only his own. "Here's the mark scheme" afterwards marks it again.
- **Afterwards**: "go through question 2 with me", "I should get both marks for 3b", "how did my last
  papers go?". Topics that went badly join your weak topics and the next revision plan; questions at
  the end that you didn't reach don't.

He isn't an examiner: explanations are judged by the model, and proofs and drawings are always marked as
unsure. `JARVIS Life/Practice Papers.json` keeps the marks, the topics and a running clock. The questions,
your answers and the mark scheme aren't saved, so going through a paper works until Jarvis is closed.
The pages do go to Gemini to be read.

## 28. Screen helper

- **"Summarise this page":** the page open in Chrome, Edge, Firefox, Brave or Opera.
- **"Explain this":** select text first, or copy it; good for error messages and code.
- **"Save this page for later":** adds it to your reading list.

It borrows the address bar for a moment and puts your clipboard back afterwards. Pages
behind a login can't be fetched; select the text and say "explain this" instead.

## 29. Money

"I spent 12 on lunch", "paid 9.99 for Spotify", "how much did I spend this month?",
"set my food budget to 150", "how am I doing on budgets?", "undo that". Everything goes
into a Google Sheet called **JARVIS Money** that you can open on your phone. Set your
currency and budgets in ⚙ → MONEY.

Enable the **Google Sheets API** in Google Cloud (APIs & Services → Library), then say **"sign in to
Google for Sheets"** once. Without it the list is a CSV file in your knowledge folder.

## 30. Reading & watch list

"Add Dune to my watch list", "save this link to read later", "what's on my watch list?",
"pick something for tonight", "I've watched Dune". It's a list called **Reading &
Watching** in Google Tasks, so it's on your phone too.

**Reading a paper together.** "Let's read the second one on my reading list", or drop a PDF in and say "read this with me".
Jarvis explains one section at a time. Say "next", "go back", "skip to the results", ask anything about it (the answer
comes with its page), "explain equation 3" (shown as printed, then term by term), "keep that point" (saved with its page
in the paper's note), "show me the page", and "let's carry on with the paper" another day. A paper you haven't downloaded
yet is fetched when there is a free PDF. Scans can't be read this way.

---

## 31. Life profile: Jarvis remembers your life

Say **"set up my profile"** (or "get to know me") and Jarvis interviews you, one area
at a time: studies, work, music lessons, comedy and writing, travel, training. Skip
anything that doesn't apply and add your own areas. After that you don't need to say
"remember": when you mention your life ("had my guitar lesson, finally got the F barre
chord", "swam 2 km today", "I want to see Japan in spring") it's saved to the right area.

Each area keeps an **About**, **Goals** (with dates if you give one) and a dated **Log**.
Ask "what do you know about my IRONMAN training?", "what do you know about me?", or
"I did the Japan trip!" to tick off a goal. Goals with a date show up in the morning
briefing as a countdown.

Everything is in your OneDrive knowledge folder under **JARVIS Life** (one readable file
per area), so both PCs and your phone see it, and you can edit it yourself. A one-line
summary of each area is also in Jarvis's own memory, so it knows the basics from the
first word of every conversation.

## 32. Knowing it updated

The header reads **MARK LXI · YUGAM EDITION** (your name, from first launch) and
the status bar says **EDITION · MARK LXI**. Releases are numbered by Mark: each update raises it
(LVIII, LIX, LX…), no more v1.x. After each update a **What's new** panel opens
once; click the version in the header to see it again. Ask "what's new?" or "what can you
do?" and Jarvis answers from the same list.

---

## 33. Keeping up with Fatih's updates

Fatih releases new Marks as new repositories, so his updates don't arrive in this fork
automatically. When a new Mark comes out, ask Claude Code to move these add-ons onto it:
the plugins and agents are separate files, so it's mostly copying, plus the small change
in `main.py` for voice interrupt.

## 34. The holographic HUD

The centre of the window is now a holographic display (the **HUD** button in CONTROLS
cycles holographic → animated face → reactor core). What moves means something:

- the rings turn faster while Jarvis is thinking, and a radar sweep works the problem;
- the colour is the state: green listening, gold thinking, accent colour speaking;
- the ring of bars around the core is the real sound: your voice while it listens, its
  voice while it speaks;
- **satellites**: every tool it uses (SPOTIFY, GMAIL, CLAUDE CODE…), every panel it opens
  and every card it leaves flies out of the core as a labelled node, pulses while it's
  fresh, orbits, and fades after a few minutes. A glance tells you what it's been doing.

---

### The immersive layout (v1.6, the default)

The side panels are gone unless you want them: the holographic display fills the window
and things come to you.

- **Cards**: anything Jarvis shows (weather, an email, your calendar, search results, a
  finished job) slides out of the core as a card beside it and drifts away after a
  minute. Hover to keep it, **PIN** to keep it until you close it, **EXPAND** for the full
  text. Alerts that arrive while you're busy come as pinned cards.
- **Captions**: what you and Jarvis say, live, at the top; they fade after a few seconds.
- **Vitals**: CPU, memory, battery, mode and busy/away in one line, bottom left.
- **Command bar** under the display: type, MIC ON/OFF, STOP, and **◫ PANELS**.

**F2** or the ◫ button in the header switches between immersive and the classic panels
(systems, status, tasks, log); the choice is remembered.

---

## 35. Talking to someone else, and being away

Jarvis works out whether you're **free**, **busy** or **away**:

| You are | Because | What Jarvis does with news |
|---|---|---|
| free | at the PC, not busy | says it, and after finishing something suggests a next step |
| busy | you said so; you just spoke but not to it; another app (Discord, Zoom, Teams) is using the mic; gaming or watching mode; a presentation or full-screen program | a **card that stays** on screen, top right, until you ✕ it |
| away | no keyboard, mouse or talking to Jarvis for 10 minutes | the card **and** your other PC if you're using that one, else a phone notification |
| resting | quiet hours (23:00–07:00 unless you change them) | a silent card, and one summary in the morning; only urgent things reach the phone |

**One judge for everything.** Email, reminders, leave-by alerts, deadlines, habits, weather, prices,
finished jobs and Jarvis's own remarks all ask the same place (`core/attention.py`) before speaking:

- It never starts while you're talking, and waits about 20 seconds after a conversation. Something
  urgent (time to leave, a call, an event about to start) waits only for the first pause.
- Things that pile up are said **together, once**. At most eight unprompted remarks an hour.
- You're told once: not again by another feature, and not again on the other PC or the phone.
- What is no longer true by the time you're free is left out.

You can say:

- **"What did I miss?"**, **"Why did you tell me that?"**, **"Why didn't you tell me about the rain?"**
- **"Stop telling me about habits"**, **"Just show me the weather, don't say it"**, **"Tell me about habits again"**
- **"Speak up less"** / **"Speak up more"**

If you cut the same kind of remark off three times out of four, it becomes a silent card by itself for
two weeks.

Say **"I'm talking to someone"**, **"I'm on a call"** or **"give me ten minutes"** and it goes
quiet (with the wake word on it sleeps until "Hey Jarvis"). **"I'm back"** — or just being
free again — and it sums up what came in. If you start talking to someone without
saying so, it should notice from what you say and stay silent.

Settings: ⚙ → PLUGIN SETTINGS → **CONVERSATION & PRESENCE** (how long a pause lasts, when
you count as away, the welcome-back summary, voice confirm, following audio devices).

**Confirm by voice:** when a confirmation is on screen, say **"confirm"** / **"yes, send it"**
or **"cancel"** / **"no"**. Only your microphone counts; a command from the phone can't
confirm anything.

---

## 36. Claude Code from Jarvis

Jarvis can hand coding jobs to the Claude Code that's signed in on the PC (your Claude
subscription, no API key) and tell you when they're done.

- **"Ask Claude Code to fix the failing test in my QuantJulia folder"** — Jarvis reads the task,
  the folder and the test command back and waits for your yes, every time. Then it works on a
  new git branch (`jarvis/fix-failing-test`).
- When it's done, Jarvis says what changed and whether the tests pass, and shows the diff. He
  looks both up himself: he runs the project's tests before and after, and hands a failure back
  to Claude Code up to twice.
- **"Show me the diff"**, **"keep it"** (a commit on that branch, nothing else), **"undo that"**
  (puts back exactly what the job changed and returns to your branch; your own uncommitted
  changes stay).
- **"Just plan it"** reads the project and changes nothing. **"Go ahead"** then carries it out,
  after your yes.
- **"Tell Claude to also update the README"** — a follow-up on the same branch.
- **"What's Claude Code doing?"**, **"stop Claude Code"**, **"open Claude Code in my
  thesis folder"** (an interactive window), **"which projects do you know?"**

What it can't do: Claude Code gets no command line in a project job, only reading and editing
files in that one folder, so it can't push, merge, delete or run anything. Merging and pushing
are yours. The project's own tests do run, as they would if you ran them, and they include what
it just wrote.

Folders: ones directly inside `~/Projects`, `~/Code`, `~/source/repos` or `~/Documents/GitHub`
are found by name, and the first job in one asks if that folder is allowed. Add others by
voice ("add my portfolio project at …") or in ⚙ → PLUGIN SETTINGS → **CLAUDE CODE CONTROL**
(`site=C:\Code\portfolio; thesis=D:\Uni\thesis`). A folder without a git history gets one if you
agree. The copy of Jarvis that is running only allows plans.

Tests are found for Julia, Python (pytest), npm, Cargo and Go projects. For anything else put
the command in settings (`thesis=python check.py`).

Money: jobs use your Claude plan. If Claude Code is signed in with an API key instead, Jarvis
says so and starts nothing; if the plan runs out half-way and paid usage would begin, he stops
the job. "Allow jobs that cost money" in the settings changes that.

Whole-computer jobs ("clean up my Downloads drive") still plan first, and run commands only if
you've allowed that and said yes to the plan.

---

## 37. One personality, shaped by talking to it

Jarvis has one character: on your side, honest, curious, dry-humoured, steady. It knows your
life from its memory and life profile and uses it: it notices progress, remembers what
you were nervous about and asks how it went.

Change how it behaves by saying so, in your own words:

- "Be more sarcastic." / "Less chatty." / "Stop calling me sir, it's Yugam."
- "Talk with a slight British accent." / "Be more like a coach when I'm training."
- "What have I asked you to change?" / "Forget the sarcasm one." / "Go back to default."

A change applies from that moment, with no reconnect, and is remembered for every later
session. Voices themselves (Charon, Puck, Kore and so on) are chosen in ⚙ → Customize;
changing the voice rebuilds the connection, but the last turns of the conversation carry
over and Jarvis finishes its sentence first. It won't impersonate a real person or a film
character: Gemini can't copy anyone's voice, and Jarvis offers the qualities instead.

---

## 38. Audio that follows your devices

Turn your headphones on and Jarvis moves to them; turn them off and it goes back to the
speakers — no restart. It notices when Windows adds or removes an audio device, and when
the microphone stops sending sound or the speakers stop taking it, then reopens audio
on whatever is there (your chosen mic/speakers in ⚙ → audio when they're connected, the
Windows default otherwise). The log says "SYS: Audio connected: … — switching devices".
Switch it off in CONVERSATION & PRESENCE if you'd rather it didn't.

---

## 39. Memory boxes: what Jarvis always keeps in mind

Jarvis's memory has ordinary categories (identity, preferences, projects, people, wishes,
notes), of which only a recent slice rides in each conversation and the rest is looked up
on demand. Two boxes are different — they are **always in front of it, in full**:

- **WHO YOU ARE** (`core_self`): its character, its role with you, standing rules you've given.
  "You're my training partner and chief of staff, not a butler." "Never bring up work after 9pm."
- **THE ESSENTIALS** (`core_user`): what matters most about you, so it steers toward it:
  main goals, what drives you, how you want to be helped.
  "Finishing the IRONMAN 70.3 is my top goal." "Be direct, push me when I'm slacking."

Fill them by talking: "remember this always: …", "this is who you are to me: …", "that's
essential, pin it". Keep them short and few (about 1,500 characters each; the oldest
lines lead, newer ones past the limit are still remembered but ride in the ordinary
memory). "What's in your core memory?" and "forget …" work as for any memory. They sync
between your PCs like the rest of memory. Your personality tweaks ("be more sarcastic")
are separate and live in §37.

---

## 40. Claude on the web: your Jarvis session

Jarvis can open Claude in your own Chrome (already signed in), go to your Jarvis Claude Code
session and hand it requests — including "add this feature to yourself".

**One-time setup (2 minutes)**
1. On the laptop, open Chrome with your **yugamsmart** profile, go to
   **claude.ai/code** and open (or start) the session for Jarvis — name it
   "personal jarvis assistant" and point it at the repo `Yugam2508/Mark-LVII`. Leave it in front.
2. Say **"remember this as my Jarvis session"**. Jarvis copies the address from the browser
   bar and saves it (or paste it by hand in ⚙ → PLUGIN SETTINGS → **CLAUDE ON THE WEB**).
3. Check it: say **"check Claude on the web"** (or, in PowerShell,
   `.\.venv\Scripts\python.exe -m plugins.claude_web`). It says whether Chrome, the profile
   name `yugamsmart` (spelled as Chrome's profile menu shows it), the session address and the
   clipboard/keyboard pieces are all there, with a fix for anything that isn't.
4. Say **"open Claude"**: Chrome should open on that session.

**At work (Claude desktop app):** say **"use the desktop app"** (or set *Open Claude in* to
desktop). Jarvis then starts the Claude app the way Windows starts any app, brings its window
forward, pastes, and presses Enter on "send it". Open the Code tab and your Jarvis
session once yourself so it's the one showing; say **"use Chrome"** to switch back at home.

**Using it**
- "Open Claude" / "open my Jarvis session" — opens the page.
- "Add a pomodoro mode to yourself" / "give yourself the ability to …" — Jarvis writes a
  full request (what you want, the repo, the rules in AGENTS.md, tests, docs, a pull
  request) and shows it for **EDIT / CONFIRM** (say "confirm"). It then opens the page and
  **pastes** it — it does *not* send it.
- Read it, then say **"send it"** — the Claude window doesn't have to be in front. Jarvis
  brings that window forward itself and presses Enter. If it can't find a Claude window at all
  it refuses rather than press Enter somewhere else.
- When Claude says the pull request is ready, tell it **"merge it"** there, then tell Jarvis
  **"update yourself"**. New abilities arrive without reinstalling.
- "Tell Claude: …" pastes any message the same way.

For quick jobs on a project folder on this PC, "ask Claude Code to …" (§36) is faster; the
web session is for changes to Jarvis itself, since Claude there can open pull requests.

---

## 41. Notion in two minutes

Say **"set up Notion"**. Jarvis does what it can and tells you the next step; say it again
after each step:

1. It opens Notion's integrations page. Choose **New integration**, name it `JARVIS`, type
   *Internal*, pick your workspace, **Save**, then press **Copy** next to the *Internal
   Integration Secret* (starts `ntn_`).
2. Say **"set up Notion"** again. Jarvis takes the secret from the clipboard — you never say or
   type it, it isn't shown, and the clipboard is cleared afterwards.
3. In Notion make a page called **Jarvis**, press **•••** → **Connections** → add **JARVIS**
   (sharing a parent page shares everything inside it). Say "set up Notion" once more and it
   sets that page as the home for new notes.

Then: "add *buy a new mouse* to my Jarvis page", "search Notion for project ideas", "make a
Notion page called Trip plan". Notion pages are only visible to Jarvis once shared with the
connection.

---

## 42. In the system: tray, hotkey, handoff

- **Tray icon.** Closing the window now hides Jarvis to the notification area and it keeps
  listening (a bubble tells you once). Click the icon to show or hide it; right-click for mute,
  stop talking, layout and **Quit**. Turn off in CONVERSATION & PRESENCE → *Closing the window
  keeps Jarvis running in the tray*.
- **Ctrl+Alt+J** brings Jarvis to the front from any window (Windows; on other systems it works
  while Jarvis has focus). Start at login is ⚙ → CONTROLS → AUTO-START.
- **Handoff.** With device sync on, each Jarvis leaves its last few turns in the sync folder. Move
  to another device and it knows what you were just discussing; "where were we on the desktop?"
  pulls it on demand. Turns are kept for 30 minutes and overwritten.

The bigger plan — one always-on Jarvis that every device reaches — is in `HUB.md`.

---

## 43. Deeper thinking, on its own

Jarvis answers most things with fast models. When a question needs real reasoning — trade-offs,
planning, maths, a decision, a tangled analysis — or when it isn't confident in its quick answer, it
**hands the question to a stronger model by itself**. You can also trigger it in ordinary words: "that
doesn't sound right", "are you sure?", "hmm", "think about it more", "get a second opinion". There is no
command to remember. The stronger model gets the question, the conversation so far and your two
always-on memory boxes; the answer appears as a card and Jarvis tells you the conclusion and which
model said it (and says so if it disagrees with its own earlier answer).

- **Add OpenAI keys:** copy a key from platform.openai.com/api-keys, then say **"add this OpenAI
  key"**. Jarvis reads it from the clipboard (you never say or type it), checks it with OpenAI,
  stores it with your other credentials and clears the clipboard. It asks OpenAI which models that key
  can use and picks the strongest. Add up to five; when one runs out of credit the next is used, and a
  rate-limited key rests for a minute.
- **Claude** (your Claude subscription, no API cost) is the other option and the fallback.
- **Choose by voice:** "use Claude for deep thinking", "use OpenAI", "go back to automatic", "use model
  <name>". The setting also lives in ⚙ → PLUGIN SETTINGS → **DEEP THINKING**.
- **Usage:** "how much deep thinking have I used today?" shows calls and tokens per model (not money,
  because prices change), and a daily limit (default 40) stops it overspending: "raise the deep
  thinking limit to 80".

---

## 44. Seeing inside the computer, and acting on it

Jarvis used to say "I can't see that" to most questions about the machine. It can now:

- **"What's using my GPU?" / "why is it slow?" / "what's eating my memory?"** shows the actual programs, with
  GPU % and video memory per program (the way Task Manager does), plus CPU, memory, disk and network.
  "What's on port 8000?", "is Chrome running?", "how full are my drives?" work too.
- **"Where is my thermodynamics report?"** searches every drive from a small index built in the
  background (refreshed every few hours; "refresh your file list" forces it). **"Show it in Explorer"**,
  **"what's taking up space on D:?"** (folder sizes) and **"delete the second one"** follow, by number.
- **Deleting and closing programs always ask you to confirm** (say "confirm" or press it). Files go to the
  Recycle Bin ("undo" brings them back), never permanent. Windows, Program Files, drive roots, your profile
  folder and Jarvis itself are refused. If Windows denies a close, Jarvis can retry through the normal
  "allow this app to make changes?" prompt, so permission is yours each time.
- **Bigger jobs go to Claude Code:** "clean up my D: drive", "organise my Downloads by type", "find what's
  using space and tell me what's safe to remove". Say the job; Claude Code **investigates read-only and
  proposes a plan** (exact commands, sizes, counts), you say "go ahead" and **confirm**, and only then does it
  run it. Turn on "allow Claude Code to run commands" once (you'll confirm); computer jobs always start as a
  read-only plan, delete to the Recycle Bin, never touch Windows, partitions or Jarvis, and don't read your
  secrets. Disk partitioning is deliberately a "name the exact operation and drive" job.

---

## 45. Your phone as part of Jarvis

With the Android app (`android/README.md`) paired, Jarvis on the PC can use the phone: **"call Mum"**,
**"text Aarav I'm running ten minutes late"**, **"find my phone"** (rings at full volume), **"what's
my phone's battery?"**, **"what's Aarav's number?"**. Calls and texts wait for your **confirm** (by
voice or on screen) and texts open for editing first; a name that matches two contacts is asked, not
guessed. The phone must be connected (the app's quiet notification shows the link is up).

**No code for your own devices.** A phone or computer signed in to the *same Tailscale account* as the
PC connects with just the PC's Tailscale address: Jarvis asks Tailscale who owns the connecting
address and accepts only your own devices (not other people's devices shared into your tailnet, not
tagged servers, not anything on your home Wi-Fi: those still need the key from Remote Control).
Turn this off in PHONE & DEVICES → *My own Tailscale devices can connect without a key*.

**Staying connected.** A paired phone is remembered on the PC (`config/devices.json`, up to 20 phones,
180 days) so it reconnects by itself, even after Jarvis restarts. While a phone is connected, Jarvis
asks Windows not to put the PC to sleep (only on mains power; the screen can still turn off and the
PC can lock; closing the lid still sleeps it). Switch that off in CONVERSATION & PRESENCE. If the PC
does sleep or Jarvis is closed, the phone shows "not connected" and reconnects when it's back. If the
app ever says the PC no longer knows the phone, press Remote Control and enter the new key (the address
is kept).

---

## 46. When Claude Code or the phone link doesn't work

Both have a self-check that names the broken step and the fix. Run it first.

**Claude Code** — say "diagnose Claude Code", or in PowerShell:
```powershell
cd $env:USERPROFILE\Jarvis
.\.venv\Scripts\python.exe -m plugins.claude_code
```
Typical results: *not found* → `irm https://claude.ai/install.ps1 | iex`, then reopen
PowerShell and Jarvis; *not signed in* → run `claude` once and log in with the Claude
account; *knows no projects* → add `jarvis=C:\Users\<you>\Jarvis` in CLAUDE CODE CONTROL.

**Phone link** — with Jarvis running and Remote Control open, in PowerShell:
```powershell
cd $env:USERPROFILE\Jarvis
.\.venv\Scripts\python.exe -m core.tailnet
```
It checks Tailscale, that Jarvis's page is listening, that it answers on the Tailscale
address, the Windows network category, and the firewall rule, and prints the fix for the
first one that fails (the usual one: Windows treating Tailscale as a "Public" network).

---

## 47. The big screen

"Show me the big screen", Ctrl+Shift+B, Ctrl+K → *Big screen*, or the tray menu. It takes the monitor you are not using;
"put it on the left monitor" moves it and is remembered on this PC. Esc or a double-click closes it.

- **The core** rests in blue, turns green and follows your voice, amber while Jarvis thinks, and bursts outward with his voice.
- **Panels** (today, home, tasks, research, music) slide in when they are talked about, when Jarvis uses the matching tool, or
  when something happens: a task finishes, a new song, the AC changes, the next event is 15 minutes away. "Show my tasks on
  the big screen" keeps one up, a click sends it away.
- **It stays out of the way.** It never opens by itself, other windows go in front of it, and it closes when its monitor is unplugged.
- **Power.** Full HD, measured on a 4-core test machine: about a quarter of one core while resting, half of one while
  Jarvis speaks, under a tenth once nobody has been there for two minutes, next to nothing while covered. The main window draws less meanwhile.
- **Motion** follows Windows' *Animation effects*.

Files: `gui/bigscreen.py` (window), `gui/bigscreen_core.py`, `gui/bigscreen_panels.py`, `core/bigscreen.py` (which panel and
its data; it only reads), `plugins/holo_display.py` (the voice tool). The browser page `/holo` is still there for tablets and the TV.

**Presenting.** "Brief me on the big screen" puts the day up as a few full-size scenes and Jarvis talks through them; each comes
up as he gets to it. "Present the research brief", "the situation" and "Operation Kestrel" (a mission) work the same way.
"Show me the way to the airport", "page 4 of the paper", "that chart", "my photo of the harbour" puts one picture up full size,
and a chart a tool draws while the big screen is open goes up by itself. At any moment: "stop", "go on", "next", "go back",
"tell me more about that", "take that down"; or the arrow keys and Esc.

- What is up follows his voice: his words are held back until they are heard, and a scene changes when he says something that
  belongs only to the next one. After an interruption it stays where it was (`core/bigscreen_present.py`).
- Private things stay off the wall unless you ask for them there: who wrote, subjects, message text, amounts of money, health.
  You get "3 important unread". While he reads a message out, the words at the bottom are hidden.
- Scenes come from `core/bigscreen_show.py`, pictures from `core/bigscreen_pictures.py` (maps: OpenStreetMap, routes: OSRM, public
  photos: Wikipedia; your own photos are searched first and nothing with "my" goes to the web), drawing is `gui/bigscreen_stage.py`.
- A new kind of scene needs a maker in `bigscreen_show.py` and a layout in `bigscreen_stage.py`.

## 48. Writing an essay or paper together

"Let's write my essay on optical trapping" opens a draft and an outline. Then talk it through, one section at a time:

- **"In the introduction, say that…"** puts it in as you said it, minus the "um"s. For a long stretch say "take dictation", talk,
  "end dictation", then "put what I dictated in the results": that goes in word for word.
- **"Read that paragraph back"**, **"make it shorter"**, **"change *big* to *substantial*"**, **"undo that"**.
- **"Which of my papers backs that up?"** looks through the papers you saved and reads you the passage with its page. It goes in only
  when you pick one. If none fits, the sentence gets a `[source?]`. Jarvis never cites a paper from memory.
- **"Give me a Word version"** makes a .docx with the references in APA or IEEE.

**What isn't yours is marked.** Every sentence is compared with what you really said; the rest stands between `{++` and `++}` in the
draft, and is yellow in the Word copy, as is every missing source. "That's fine, keep it" takes the marks off.

The draft is a plain text file in `Writing/` in your knowledge folder. Edit it anywhere; Jarvis reads it again before each change, and
undo leaves it alone if you have typed in it since. Page numbers are the PDF's own, so check them against a journal's printed pages.

Files: `plugins/co_writer.py`, `plugins/_draft.py`.

## 49. Preparing and rehearsing a talk

"Make a ten minute talk out of my essay" plans the slides from an essay you wrote with Jarvis, a paper or any of your files. Then:

- **"Drop slide 4"**, **"move slide 2 to the end"**, **"make the second slide simpler"**, **"undo that"**.
- **"Make the slides"** gives you a PowerPoint with speaker notes under each slide and your references at the end. A second one never
  replaces the first, so changes you made in PowerPoint stay.
- **"Let me rehearse"**, also with a PowerPoint of your own. Start the slide show with F5 if you like, and talk. Jarvis says nothing until
  "end rehearsal" or STOP on the red bar. Then you hear how long it took, how long each slide was up, what you skipped, which points on
  the slides weren't heard, and how it compares with last time.
- **"Ask me what the audience will ask"** gives you likely questions one at a time. Where your own text has the answer, Jarvis holds yours
  against it; where it hasn't, it tells you to prepare that one.

**What to check.** The speaker notes are Jarvis's writing from your text, so read them through. A number that isn't in your text has
`[check]` behind it, in red on the slide.

**The sound** stays on this PC and is deleted once the rehearsal is worked out. The words are kept in `Talks/Rehearsals/` in your
knowledge folder and go to the writing model once, to think of questions. Without a speech model on the PC (`pip install faster-whisper`)
the live voice listens instead. When PowerPoint's slide show isn't running on the same PC, the times come from comparing your words with
the slides, so they are right to within a sentence or two.

Files: `plugins/talk_coach.py`, `plugins/_talk.py`; the outlines are text files in `Talks/`.

## Credits and licence

Mark LVII is by FatihMakes, licensed CC BY-NC 4.0 (personal, non-commercial use). These
add-ons are written for this fork and follow the same licence.
