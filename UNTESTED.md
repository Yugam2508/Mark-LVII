# Fifteen minutes with the real thing

Everything was built and tested on a computer without your microphone, phone, accounts or AC. These are the steps only you
can do, the most important first, so stop whenever you like. Update the PC ("update yourself") and the phone (PROTOCOLS,
System update) before you start.

- [ ] **1. Check the PC (4 min).** Phone linked, say **"check yourself"**. A short sound plays, then a few yes-or-no questions come
      one at a time. At the end press COPY and paste the report to Claude. It has no names, keys or addresses in it, but look it over.
- [ ] **2. Check the phone (2 min).** PROTOCOLS, **Check yourself**, at the bottom. *Copy the report* and paste that too.
- [ ] **3. Talk (3 min).** Ask "what's the time?": the answer should come quickly. Say "open Spotify and...", wait two seconds, "...play
      some jazz": he must wait for the end. Then talk over a long answer: he stops at once and answers you. Try it on the PC, then
      on the phone's loudspeaker. If he interrupts himself on the phone, that is his own echo: switch *Talk over Jarvis* off and say so.
- [ ] **4. A yes is a yes (1 min).** "Text <a friend> I'm testing", and when he asks, say "No, send it to Mum instead". Nothing may be
      sent. Then say "cancel".
- [ ] **5. Remembering (1 min).** "Remember that my locker code is 1234", close Jarvis, open it, "what's my locker code?". Then "forget my
      locker code".
- [ ] **6. The phone without the PC (2 min).** Quit Jarvis on the PC. On the phone: "will it rain tomorrow?", "remind me in five minutes to
      stretch", "what did I miss?". Open PROTOCOLS, Phone brain, *What Jarvis remembers* and correct one fact. It waits for your PC.
- [ ] **7. A locked phone (1 min).** Lock it. The torch and AC buttons work at once; a text from the Ask box asks for the unlock.
- [ ] **8. Moving a talk (1 min).** Start Jarvis on the PC again. In the middle of a talk say "carry on on my phone", then "carry on on
      my PC". He should know what you were talking about.

Anything odd: tell Claude in your own words, with the time it happened. More ideas for a free afternoon are in `MORE_TO_TRY.md`.
Known gaps are at the end of that file.

**For whoever builds next:** if a check can tell whether something works, add it to the self-check (`core/check_yourself.py`,
`SelfCheck.kt`). Put finer points in `MORE_TO_TRY.md`. A line belongs here only if a person must do it and it matters more than
one that is here already, which it then replaces.

- [ ] **Saving.** "Remember that my locker code is 1234", then "what's my locker code?". It must not say "saved" unless it was.
- [ ] **Screenshot.** "Take a screenshot" saves a file in Pictures\Screenshots and says where. It must not open the snipping overlay.
- [ ] **Notion.** "Add a long note to Notion" (more than 100 lines). It reports how many blocks it wrote; open the page and count.
- [ ] **Deep thinking.** Ordinary questions are answered by the normal model. "Think harder about X" uses the stronger one.
- [ ] **API trouble.** With a wrong key or no internet the screen shows why ("Jarvis can't connect" plus the reason). "Run diagnostics" checks the key.
- [ ] **Forgetting.** Talk for a while, close and reopen Jarvis, ask what you were talking about. "Search my conversations for X" finds it.

## 2. PC

- [ ] **Taking turns by voice** (setup installs `faster-whisper`; the first start downloads its small model). The console prints "First word N ms after you stopped". Ask
      "what's the time?" (quick), then "open Spotify and..." with a two-second pause before "...play some jazz" (he must wait).
      Checked so far with synthetic voices and the real recogniser, never with a microphone or a Gemini key.
- [ ] Talk over a long answer. He goes quiet within about a third of a second and answers all of what you said. With your voiceprint
      enrolled, let the TV talk over him: he pauses for a second, then carries on where he was.
- [ ] On a Teams call, say something to the others. He stays quiet. "Jarvis, mute the music" still works.
- [ ] Bluetooth: "turn bluetooth on / off", "what's paired".
- [ ] "Install VLC" / "uninstall VLC" (winget, asks first). "Run `dir` in Downloads". A dangerous command must ask first.
- [ ] "Organise my Downloads", then "undo the organise". Nothing recent or half-downloaded may move.
- [ ] "Open example.com". "Shut down in 10 minutes" then "cancel the shutdown". "Clean my temp files".
- [ ] "Record my screen" (Win+Alt+R, reported as unverified on purpose).
- [ ] Spotify: "play my liked songs", "play my playlist X". A Jam is not possible and it should say so.
- [ ] WhatsApp on the PC: "WhatsApp Mum I'm late" (desktop app, else web). It presses Enter only if WhatsApp is in front.
- [ ] Lecture notes / dictation: start, talk, say "stop taking notes". The file must exist on disk. It stops by itself after 4 minutes of silence.
- [ ] Windows: "switch to Chrome", "snap this left", "move this to my other screen", "show the desktop", "close Notepad", "what windows are open".
- [ ] Clipboard history ("what did I copy earlier"), "what's my day like" (calendar + to-dos + weather), the interpreter, screen time.
- [ ] Weather: "what's the weather" (say your home city once), "will it rain", the rain alert, and the weather line in the morning briefing.
- [ ] Battery alerts on the laptop at 20% and 10%.
- [ ] PC care: wifi, updates, recycle bin, speed test, startup apps, battery, IP, power plan, eject.
- [ ] Protocols, "what's running?" and "stop everything", display control (brightness, night light, screens).
- [ ] Backups: "back up Jarvis", then check `OneDrive\JARVIS Backups`. Restore asks first. Check it sits well beside device sync.
- [ ] Tray: the Quick menu, the Ctrl+Alt+S and Ctrl+Alt+M summon keys, the wake word toggle.
- [ ] Interface: boot sequence, globe, readouts (CPU / MEM / NET / GPU / PHN), beams to cards, tilt with the mouse.
- [ ] Study timer focus guard: opening a distracting site during a focus block should nudge you.

## 3. Phone (OnePlus 13), after installing the app

- [ ] ⋮ → Permissions & setup: every line can be fixed with one tap and turns to a tick.
- [ ] Notification access on, Accessibility on, Jarvis set as assistant, battery set to unrestricted.
- [ ] "Hey Jarvis" with the app open, then the whole conversation by voice. Tapping the orb wakes it; long-press sleeps it.
- [ ] Talking over Jarvis stops it (interrupt). With "talk over Jarvis" off it must not hear itself.
- [ ] Taking turns on the phone without the PC, with the loudspeaker and again with earphones: "What's the time?" is answered quickly;
      "Open Spotify and..." waits for the rest; "stop" while he speaks silences him at once with no "okay"; a cough only pauses him.
      If he keeps pausing himself, that is his own echo: turn *Talk over Jarvis* off and say so. Only tried with synthetic voices.
- [ ] The notification's Mute and Stop buttons; the link comes back after the phone sleeps for an hour.
- [ ] PROTOCOLS → Home Screen & tiles: add both widgets and the tiles. Resize the HUD widget from one row to full height:
      nothing is cut off, and the buttons you chose are there. Torch and Quiet work from it.
- [ ] Music on the PC, then on the phone: the tall HUD widget shows it and PAUSE works. With the PC playing, the lock-screen
      controls have Pause PC.
- [ ] The Ask tile opens a box over another app; type a command and the answer shows there.
- [ ] Lock the phone. From the lock screen: the AC tile and Pause PC work at once; Focus 60, CONFIRM and "text mum hello" in
      the Ask box ask for an unlock. The assistant button (long-press power) asks for the unlock, then Jarvis listens.
- [ ] A watch, if you have one: the Ask box there still takes any command while the phone is locked.
- [ ] Notifications without the PC: "What did I miss?" after a missed call, a WhatsApp message and a one-time code (the code is
      only counted), then "Reply to <name> that I'm testing": the question names the right chat, and it arrives after your yes only.
      After reading a chat in WhatsApp, "What did I miss?" no longer mentions it.
- [ ] After two days: "how much battery do you use on my phone?" gives a figure with and without listening.
- [ ] Text size Large in every tab, with the phone's own font size turned up too.
- [ ] The phone's font size at its largest: every tab can be read to the end, and CORE scrolls. Put it back afterwards.
- [ ] TalkBack on: swipe through CORE and PROTOCOLS. Each stop says what it is, and a switch says on or off. A waiting message is
      read out, and double-tap and hold on the ring confirms it.
- [ ] Settings → Accessibility → Remove animations: the hologram stands still and nothing blinks.
- [ ] CORE with the keyboard open: the last answer stays visible above it.
- [ ] Battery: a night with "Hey Jarvis" on, and one with the PC off. Settings → Battery → Jarvis, compared with before.
      "Hey Jarvis" from across a quiet room and with music on still wakes it.
- [ ] After an hour with the screen off, unlock: the link comes back within a few seconds.
- [ ] Share → Jarvis from another app.
- [ ] Confirmation cards: answer one on the phone (only when away from the desk or the phone is the mic).
- [ ] Calls and texts by name, "where's my phone", "find my phone", contacts.
- [ ] Open an app / site; settings toggles (bluetooth, wifi, hotspot, data, NFC); volume; flashlight; timer; alarm; do not disturb; ringer.
- [ ] Read WhatsApp messages out, reply (asks first), dismiss. Incoming calls announced; answer / decline.
- [ ] "What did Mum text me?" and "did anyone call?".
- [ ] Accessibility control: "read my screen", "scroll down", "tap Send", "type hello", "go back", "go home", screenshot, lock. Risky taps (pay, delete, send) must ask first.
- [ ] Remember and find places ("this is my gym", "navigate to my gym").
- [ ] Reminders at a place, with the PC off: "remind me to buy milk when I leave work" asks for the location the first time; say "this is
      work" there, and it comes within a few minutes of leaving, with the screen off. "When I get home, tell me to call Mum" said at
      home stays quiet until the next time you come home. Battery after a day with two of them set.
- [ ] The same said to the PC with the phone linked: it lands on the phone once, and Jarvis says so. With the phone off, it says it isn't set.
- [ ] "Move my saved places to my phone" on a PC that has some: one yes, then "where did I park?" still works and the PC's
      `memory/places.json` is empty on both PCs after a sync.
- [ ] Send to phone: a link or text from the PC lands on the phone.
- [ ] Mark CXV, files: share a photo and a large video to Jarvis; "send my last download to my phone"; send one with the phone offline and see it arrive later.
- [ ] Mark CXV, now playing: SYSTEMS shows the PC's and the phone's music (needs notification access), and the buttons work on both.
- [ ] Mark CXV, moving: "carry on on my phone" with the app open and closed (closed needs one tap), then "carry on on my PC", with and without a microphone on the PC.
- [ ] The PC status line, "VIA PHONE" on the PC's display when the phone is the mic, and the phone-battery-low report.

## 5. Mark CVI: a new PC finds your other copies

- [ ] On a PC that doesn't know you yet, Get started opens with "Bring over what Jarvis knows". Its button asks for the sync passphrase.
- [ ] The checklist's Device sync line names what it can see: a OneDrive `JARVIS Sync` folder, or backups in `OneDrive\JARVIS Backups`, with the step to use them.
- [ ] After "restore Jarvis from the backup" (or turning Device sync on) and a restart, Jarvis knows you again.

## 6. Jarvis speaking up at the right moment

- [ ] During a long chat with Jarvis, let a new important email arrive. It must not cut in; it tells you about 20 seconds after you stop.
- [ ] Join a call, let two things arrive, hang up. You get one summary, not two announcements.
- [ ] After 23:00 nothing is spoken by itself, only cards. The next morning brings one summary.
- [ ] Start a full-screen video or slideshow: news comes as a card. Jarvis's own window full screen doesn't silence it.
- [ ] With both PCs on, sit at the laptop: the desktop's news is told on the laptop, and the phone stays silent.
- [ ] "Why did you tell me that?", "stop telling me about X", "what did I miss?".

## 7. The home page and one home on every device

- [ ] Laptop and hub both updated and synced. "Open the home dashboard" on each shows the same AC; the laptop's says "Through the hub".
- [ ] Home page → Add AC codes with your model's file. Try a few in the room, untick what the AC ignores, save.
- [ ] "AC to 24" said to the laptop makes the AC beep through the phone, and the page shows 24° on both.
- [ ] Phone app: SYSTEMS → Home hub → Open shows the page signed in. An AC press there updates the widget.
- [ ] With the hub off, "AC off" said to the laptop still works while the phone is linked to the laptop.

## 8. Offline and local models

A real local model (qwen3.5:2b in Ollama, on Linux without a graphics card) was tried; these need the PC.

- [ ] "Get ready to work offline", then confirm: Ollama installs, a model downloads (the desktop should get qwen3.5:9b, 6.6 GB), and Jarvis says it is ready.
- [ ] "Practise being offline", then "open notepad", "add milk to my shopping list", "what's 12 plus 30": each answered within a few seconds on the desktop.
- [ ] Turn the Wi-Fi off in the middle of a talk and on again: one sentence when it switches, and back to the usual voice at a pause.
- [ ] When the Gemini voice runs out of quota (nothing to do but notice): Jarvis says it is using a backup, keeps answering, and returns by itself.
- [ ] "Search my <Uni> folder too", then ask something that stands in one of its PDFs: the answer names the file and page. "Open that" shows the PDF at that page (in Edge).
- [ ] Ask the same thing in other words after "get ready to work offline", and once with the Wi-Fi off.
- [ ] Put a scanned PDF and a photo of your own handwriting in the knowledge folder, wait a few minutes, and ask about each. Jarvis should name the page and say the text was recognised. How well does it read your handwriting?
- [ ] While it reads scans (Task Manager: a second python with low priority), games and the voice should not stutter.
- [ ] In a OneDrive folder, files with the cloud icon still have it after "search that folder too": nothing was downloaded.

## 9. Installing, updating and first run

- [ ] Laptop: quit Jarvis and run the one line from ADDONS.md section 1. It ends with "JARVIS is ready" and the newest Mark number, and the last sync line starts with "in sync".
- [ ] New PC: "BRING EVERYTHING OVER" with the laptop's passphrase. Jarvis starts without asking for a key and knows you.
- [ ] F1, type "phone": everything it can do with the phone. Ask "what can you do with my papers?".
- [ ] Ctrl+K → Setup checklist: the buttons do what they say.

## 4. Known gaps, so nobody is surprised

- A Spotify Jam can't be started from outside Spotify. Liked songs and playlists work.
- Screen recording and a few Windows settings are "unverified": Jarvis presses the key and says so rather than claiming success.
- The Android app is checked for compile errors but has never been installed from here.
- Marks LXII to CV were built in other sessions and are not listed here.
- Economic releases were tried live against FRED for dates and results. Release dates for 2027 are built in from the official schedules (read 22 Dec 2026) and change by themselves only once FRED lists that year. Fed meeting dates are built in up to January 2028.
- The research brief was tried with live market prices and made-up papers. arXiv itself and the model's choice of papers were not reachable from here.
- New papers citing saved ones: tested with made-up answers. Semantic Scholar could not be reached from here, so its date filter and how often it refuses callers without a key are not known first-hand.
- Option prices and Greeks agree with published textbook values, and live spot, rate and dividend inputs were fetched. They were never compared with a broker's own quotes, and Gemini filling in the option's details from speech was not tried. There is no free source of option quotes, so an implied volatility needs the option's price from you.
- Backtests were checked against a separate day-by-day calculation and on made-up prices with a known answer, and run on live Yahoo and FRED history. Gemini filling in the rule from speech was not tried.
- Saving, summarising and finishing a paper by voice was tested with made-up papers, a scripted model and the Markdown reading list. Google Tasks, real PDF downloads and Gemini picking the right tool for "I've read it" were not tried.
- Mark CVI (new PC finds your other copies) is only tested with fake folders; see section 5.

## Memory: facts that change

Checked with a temporary memory and scripted conversations only, never with a real Gemini key or two real PCs.

- [ ] Say "I've moved to <another city>", then "where do I live?" and "where did I live before?". Both should be right.
- [ ] Mention somebody you told Jarvis about long ago ("I need a present for <name>"), then ask for an idea. The answer after
      that should use what it knows about them.
- [ ] "What do you remember about me?" starts with who you are, not with a random fact.
- [ ] "Forget <a topic>" names what will go before it does. Something with a similar word (car / career) must not be on the list.
- [ ] Change one fact on the laptop, and the same fact later on the PC. After both have synced, the later one is on both.
- [ ] With a voice print set up, a guest says where they live. It must not show up under "what have you learned about me".

## The hub looks after itself

- [ ] On the hub: run `hub-setup.ps1` again, then set "Restore on AC Power Loss" to On in the BIOS.
- [ ] Restart the hub and don't sign in. After 10 minutes the phone gets "The hub needs you to sign in".
- [ ] Set a routine for 5 minutes from now, close Jarvis with Task Manager and end the restart task for 25 minutes. Afterwards the
  routine is not run, and the home page offers it.
- [ ] Set "AC off in 10 minutes", unplug the hub for 30, plug it in and sign in. The AC goes off once the phone links.

## The MEMORY panel

- [ ] "Show me what you remember about <name>" opens the panel on the PC with that search. So does ⚙ → MEMORY without one.
- [ ] Correct a fact on the laptop. With sync on, the other PC shows the new value within a few minutes, and so does a linked phone.
- [ ] Forget a fact there, talk about something else, close the conversation. The fact must not come back by itself.
- [ ] With something to look at (tell him "I like coffee", another day "note that I hate coffee"), MEMORY shows WORTH A LOOK on top. Answer one there and one by
  voice: "let's go through my memory". He asks one at a time and changes nothing you didn't answer. By itself he offers this at most once a week.
- [ ] In the phone app, PROTOCOLS > Phone brain > WHAT JARVIS REMEMBERS, with the PC off: correct one fact and forget another. Both say they wait for your PC.
  Start the PC: a minute later its MEMORY panel shows the same, and the phone's note is gone.
- [ ] Ask Jarvis on the phone "show me what you remember about <name>": the page opens with that search.

## World clock and home time while travelling

Checked with the shared rule cases, the phone's rules on a plain JVM and the PC's tests. Never on the real phone, and
never across a real change of time zone.

- [ ] On the phone with no internet: "what time is it in London?", "what's 3pm in New York?", "convert 9am IST to my time".
- [ ] "What time is it at home?" says Singapore (the phone takes the zone it's on when the update first runs). "My home is Singapore"
      on the PC and on the phone answers "Home is Singapore now."
- [ ] Land in India: one quiet note "On India time" with the time there and at home. "What time is it?" gives both. Back in
      Singapore: "Back on Singapore time". No second note while you stay in the same zone.
- [ ] "When I land at 1am Singapore time, what time is it in Ahmedabad?" (Gemini should pick the world clock and get 10:30 PM).

## Coding work through Claude Code

Checked with real git, the real Claude Code program and a scripted stand-in for the model. Never with a real plan sign-in, on
Windows by hand, or with Julia.

- [ ] "Diagnose Claude Code" says it is installed, signed in and answers.
- [ ] "Ask Claude Code to fix the failing test in my QuantJulia folder". The card shows the task, the folder and `julia ... Pkg.test()`.
      After your yes: a new branch, then what changed, whether the tests pass, and the diff on screen.
- [ ] "Undo that": the files and your branch are as they were. Do it once more and say "keep it": one commit on the jarvis/ branch, nothing pushed.
- [ ] With something of your own uncommitted in the folder, "undo that" leaves it alone.
