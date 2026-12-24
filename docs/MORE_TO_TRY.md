# More to try, when there is time

Nothing here is urgent. `UNTESTED.md` has the fifteen minutes that matter, and "check yourself" covers whether the parts
work at all. These are the finer points, checked so far only with fakes: tick a line when it worked, or write what
happened. `TESTING.md` has longer step-by-step versions of some of them.

Jarvis can go through this list with you: "let's test the big screen", or TRY MORE at the end of the guided setup. It reads the lines
below as they are, so write each one as something to do, and what should happen.

## First: the things that went wrong before

- [ ] **Notion.** "Add a long note to Notion" (more than 100 lines). It reports how many blocks it wrote; open the page and count.
- [ ] **Deep thinking.** Ordinary questions are answered by the normal model. "Think harder about X" uses the stronger one.
- [ ] **Forgetting.** Talk for a while, close and reopen Jarvis, ask what you were talking about. "Search my conversations for X" finds it.

## PC

- [ ] **API trouble.** With a wrong key or no internet the screen shows why ("Jarvis can't connect" plus the reason). "Run diagnostics" checks the key.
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
- [ ] "Take notes" while a lecture video plays: a red RECORDING bar stays on top of every window. "Stop taking notes" ends it, the notes hold a summary, formulas and to-dos, one card offers the to-dos, and `config\recordings` is empty afterwards.
- [ ] The same with the phone as the microphone, and once from the back of a real room (ask the others first): is the text good enough?
- [ ] On the phone alone (mobile data, PC unlinked): "take notes" while a lecture video plays for ten minutes, then lock the phone. The red
      recording line is on the lock screen, "stop taking notes" ends it (or STOP does), and a notification says the notes are ready. Are the words good
      enough? Then link the PC: the same notes are in *Lectures and meetings*, and "quiz me on them" works.
- [ ] While the phone records, take a call, and let it run for an hour with the screen off: nothing after the call is missing. How much battery did it use?
- [ ] Dictation: start, talk, "end dictation". It stops by itself after 4 quiet minutes.
- [ ] Windows: "switch to Chrome", "snap this left", "move this to my other screen", "show the desktop", "close Notepad", "what windows are open".
- [ ] Clipboard history ("what did I copy earlier"), "what's my day like" (calendar + to-dos + weather), the interpreter, screen time.
- [ ] Weather: "what's the weather" (say your home city once), "will it rain", the rain alert, and the weather line in the morning briefing.
- [ ] Battery alerts on the laptop at 20% and 10%.
- [ ] PC care: wifi, updates, recycle bin, speed test, startup apps, battery, IP, power plan, eject.
- [ ] Protocols, "what's running?" and "stop everything", display control (brightness, night light, screens).
- [ ] Tray: the Quick menu, the Ctrl+Alt+S and Ctrl+Alt+M summon keys, the wake word toggle.
- [ ] Interface: boot sequence, globe, readouts (CPU / MEM / NET / GPU / PHN), beams to cards, tilt with the mouse.
- [ ] Study timer focus guard: opening a distracting site during a focus block should nudge you.
- [ ] Study coach, with real notes: "quiz me on chapter 3" → one question at a time out loud, no hint of the answer, and
      the page named after each. Say "I don't know" once: that topic is in "quiz me on what I'm weak at" afterwards.
- [ ] On the phone alone (mobile data, PC unlinked), after a lecture was recorded there: "quiz me on my last lecture" → one question at
      a time, "I don't know" gives the answer, "stop the quiz" ends it. Then the same from "open my quizzes", typing two answers and changing one mark.
- [ ] "Put chapter 3 on my phone for a quiz" to the PC, then unlink it and ask the phone for a quiz on chapter 3. After linking again,
      a topic that went badly on the phone is in "quiz me on what I'm weak at" on the PC.
- [ ] A real textbook PDF (two columns, a contents page): "chapter 3" starts and ends in the right place.
- [ ] "Plan my revision for the <subject> exam on the 12th" → one card; after "yes" the sessions are in Google Calendar with
      a reminder, none over a lecture. Move one by hand, ask to plan again: it stays. "Cancel my revision plan" removes the rest.

- [ ] "Help me with this problem" with a real exercise on the screen, and once with a photo from the phone: the numbers he reads
      back are right, he doesn't give the answer away, and the formulas show where the face normally is.
- [ ] Say a wrong step on purpose ("v squared equals g h"): he says it isn't right without giving the correction, and names the
      slip the second time. A right step written another way must never be called wrong; note it down word for word if it is.
- [ ] "Check my working" with a photo of your own handwriting: he names the right line. If lines are misread, note which signs.
- [ ] The same with a cross product or a matrix problem from your notes: columns, arrows and hats are read right from the photo, and
      the matrices on the screen look like the ones in a book. Then say "tau equals r cross F".
- [ ] A real past paper with its mark scheme next to it: "let's do the ... paper". The number of questions, the marks and the time
      are right, and he says nothing about the questions. "I'm ready", then "a hint for 1b", then "how long left?".
- [ ] A past paper on the phone alone (mobile data, PC off): "open my practice papers", photograph each page, Read it. Are the questions, marks
      and time right? Start the clock, lock the phone: the time runs on the lock screen, and the call at ten minutes left makes a sound.
- [ ] Hand it in with photos of your handwriting. Under Look, is what "You wrote" copied faithfully, mistakes included? Are the marks fair, and are the
      unsure ones the right ones? The same with a PDF, with a mark scheme and without one.
- [ ] Then link the PC: "how did my last papers go?" names the paper from the phone, and its weak topics are in "what am I weak at".
- [ ] "I'm done", then a photo of each handwritten page: count how many marks you'd have given differently, and whether he had
      said he wasn't sure of those. Then "go through question 2 with me", and "what am I weak at?" names the right topics.
- [ ] Close Jarvis, open it again: "go through question 2 of the <name> paper" still has your answers. "Delete that paper" asks first.
- [ ] "Help me prove that ..." → he says at the start that he can only comment on a proof, and never calls it correct.

## Phone (OnePlus 13), after installing the app

- [ ] The notification's Mute and Stop buttons; the link comes back after the phone sleeps for an hour.
- [ ] PROTOCOLS → Home Screen & tiles: add both widgets and the tiles. Resize the HUD widget from one row to full height:
      nothing is cut off, and the buttons you chose are there. Torch and Quiet work from it.
- [ ] Music on the PC, then on the phone: the tall HUD widget shows it and PAUSE works. With the PC playing, the lock-screen
      controls have Pause PC.
- [ ] The Ask tile opens a box over another app; type a command and the answer shows there.
- [ ] Say a name Jarvis gets wrong, then "it's pronounced ..." on the phone alone. He says it right at once; a few minutes after
      the PC is linked he says it right there too. Then ask to message that person: the name is understood.
- [ ] Locked phone, by voice: "Hey Jarvis, set a timer for five minutes" works; "what's on my calendar?" gets "Unlock your phone
      first", and is answered after the unlock. Try it with the PC linked and without.
- [ ] PROTOCOLS → Personal requests by voice while locked → My voice: read the three sentences, lock the phone, ask for your
      calendar, then have someone else ask. If it turns you away often, teach it again where you usually use it.
- [ ] A watch, if you have one: the Ask box there still takes any command while the phone is locked.
- [ ] Notifications without the PC: "What did I miss?" after a missed call, a WhatsApp message and a one-time code (the code is
      only counted), then "Reply to <name> that I'm testing": the question names the right chat, and it arrives after your yes only.
      After reading a chat in WhatsApp, "What did I miss?" no longer mentions it.
- [ ] Taking turns on the phone without the PC, with the loudspeaker and again with earphones: "What's the time?" is answered quickly;
      "Open Spotify and..." waits for the rest; "stop" while he speaks silences him at once with no "okay"; a cough only pauses him.
      If he keeps pausing himself, that is his own echo: turn *Talk over Jarvis* off and say so. Only tried with synthetic voices.
- [ ] Lock the phone. From the lock screen: the AC tile, Focus 60 and Pause PC work at once; CONFIRM and "text mum hello" in
      the Ask box ask for an unlock. The assistant button (long-press power) asks for the unlock, then Jarvis listens.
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
- [ ] Leaving work with the phone in a pocket: how many minutes later does the reminder come, with and without Wi-Fi at work?
- [ ] Two texts in one request ("text Asha and Ben that I'm late"), answered from the lock screen: the second question comes up after the first.
- [ ] A time or place trigger that sends a text, going off while Jarvis is asking you something: yours is asked first, and a "yes" never sends the trigger's.
- [ ] The same with your PC linked, sitting at the PC: the trigger's question comes up after yours and only a press answers it.
- [ ] "Move my saved places to my phone" on a PC that has some: one yes, then "where did I park?" still works and the PC's
      `memory/places.json` is empty on both PCs after a sync.
- [ ] On the move, with headphones and the PC off: "I'm going for a walk" opens four big buttons. A WhatsApp message is read out over
      quieter music, "what did they say?" repeats it, "reply that I'm on my way" asks and sends after a yes, "take a note: …" keeps it.
      On the loudspeaker only the sender's name is said. During a phone or WhatsApp call it stays quiet until the call ends.
      An event with an address in the next four hours: "when should I leave?", and it speaks up ten minutes before. Taking the
      headphones out ends it after a minute.
- [ ] Looking together, with the PC off: "look at this" (or LOOK on the CORE tab) opens the camera with CAMERA ON at the top. Point it at
      something and ask "what is this?", then "read that sign", with the phone upright and sideways. WHAT'S THIS? works without speaking.
      "Remind me of that tomorrow at nine" and "put that in my calendar" ask first and show the exact date; a business card opens the
      contacts page filled in, and nothing is saved until you press Save. No picture turns up in the gallery unless you press KEEP.
- [ ] Leave that page or switch the screen off: Android's green camera dot goes away. It also goes after three minutes of nobody talking.
- [ ] Off Wi-Fi, connect headphones or the car: one quiet offer, no sound. "Always with …" starts it by itself next time.
- [ ] A goodnight routine three minutes ahead, every PC off and the phone locked: it runs on the phone at that minute.
- [ ] Start the PC afterwards: its history shows the routine, and nothing runs a second time.
- [ ] The same with the PC on: the phone does nothing.
- [ ] Say "goodnight" to the phone with the PC off.
- [ ] Send to phone: a link or text from the PC lands on the phone.
- [ ] A web page in front on the PC: "send this page to my phone". It opens there, or a note opens it with one tap. The same with a
      Word file or PDF, saying "document". On the phone: "open what I had on my PC".
- [ ] A page in the phone's browser: say on the PC "open what I had on my phone" (needs Jarvis on in Accessibility).
- [ ] Copy something on the phone, say on the PC "get what I copied on my phone", then paste on the PC. A note may ask for one tap.
      The other way: "send what I copied to my phone". The text itself must not show in any note, card or in Win+V.
- [ ] Take a photo, say "open the photo I just took on my PC".
- [ ] Mark CXV, files: share a photo and a large video to Jarvis; "send my last download to my phone"; send one with the phone offline and see it arrive later.
- [ ] Mark CXV, now playing: SYSTEMS shows the PC's and the phone's music (needs notification access), and the buttons work on both.
- [ ] The PC status line, "VIA PHONE" on the PC's display when the phone is the mic, and the phone-battery-low report.

## Mark CVI: a new PC finds your other copies

- [ ] On a PC that doesn't know you yet, Get started opens with "Bring over what Jarvis knows". Its button asks for the sync passphrase.
- [ ] The checklist's Device sync line names what it can see: a OneDrive `JARVIS Sync` folder, or backups in `OneDrive\JARVIS Backups`, with the step to use them.
- [ ] After "restore Jarvis from the backup" (or turning Device sync on) and a restart, Jarvis knows you again.

## Jarvis speaking up at the right moment

- [ ] During a long chat with Jarvis, let a new important email arrive. It must not cut in; it tells you about 20 seconds after you stop.
- [ ] Join a call, let two things arrive, hang up. You get one summary, not two announcements.
- [ ] After 23:00 nothing is spoken by itself, only cards. The next morning brings one summary.
- [ ] Start a full-screen video or slideshow: news comes as a card. Jarvis's own window full screen doesn't silence it.
- [ ] With both PCs on, sit at the laptop: the desktop's news is told on the laptop, and the phone stays silent.
- [ ] "Why did you tell me that?", "stop telling me about X", "what did I miss?".

## The home page and one home on every device

- [ ] Laptop and hub both updated and synced. "Open the home dashboard" on each shows the same AC; the laptop's says "Through the hub".
- [ ] Home page → Add AC codes with your model's file. Try a few in the room, untick what the AC ignores, save.
- [ ] "AC to 24" said to the laptop makes the AC beep through the phone, and the page shows 24° on both.
- [ ] Phone app: SYSTEMS → Home hub → Open shows the page signed in. An AC press there updates the widget.
- [ ] With the hub off, "AC off" said to the laptop still works while the phone is linked to the laptop.

## Offline and local models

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

## Installing, updating and first run

- [ ] Laptop: quit Jarvis and run the one line from ADDONS.md section 1. It ends with "JARVIS is ready" and the newest Mark number, and the last sync line starts with "in sync".
- [ ] New PC: "BRING EVERYTHING OVER" with the laptop's passphrase. Jarvis starts without asking for a key and knows you.
- [ ] F1, type "phone": everything it can do with the phone. Ask "what can you do with my papers?".
- [ ] Ctrl+K → Setup checklist: the buttons do what they say.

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

## The hub on a Raspberry Pi (once you have one)

Tried on a Linux test machine and with emulated ARM only. HUB.md has the one line that installs it.

- [ ] The installer runs through on real Raspberry Pi OS, with the GitHub code typed in on the phone, and ends with "This is the hub."
- [ ] The desktop's routines are on the Pi's home page, and `hub status` on the desktop names the Pi.
- [ ] The phone, linked to the desktop before, says the home moved and is linked to the Pi without pairing.
- [ ] "Hey Jarvis" on the phone still answers, and "AC to 24" on the laptop makes the AC beep.
- [ ] A routine timed two minutes ahead, with the desktop on too: it runs once.
- [ ] Pull the Pi's plug and put it back. The home page is there within about two minutes with nobody touching it, and shows the right time.
- [ ] The same with the router unplugged for five minutes: a routine doesn't run at a wrong time.
- [ ] After a week: the home page has no note about too little power, and the card or SSD has space left.
- [ ] With the phone linked to the hub, say "read my texts" on the laptop, then "text <name> that I'm testing": it asks on the laptop, and one text goes out.
- [ ] Say "send this file to my phone" on the laptop, and "send me my last photo". Both arrive; the photo comes to the laptop.
- [ ] Share a web page from the phone to Jarvis with every PC off. It opens on the PC you turn on first (Raspberry Pi as the hub).
- [ ] With the phone linked to the hub, talk to Jarvis on the laptop, say "carry on on my phone", and ask the phone something about it. Then tell the phone "carry on at my PC": the laptop speaks up within a few seconds and knows the thread.
- [ ] Record a short lecture on the phone while it's linked to a Raspberry Pi. The notes are in "Lectures and meetings" on the PC you turn on next.
- [ ] Say "this PC is my hub" on the desktop: everything is back there, and the phone follows.

## The MEMORY panel

- [ ] "Show me what you remember about <name>" opens the panel on the PC with that search. So does ⚙ → MEMORY without one.
- [ ] Correct a fact on the laptop. With sync on, the other PC shows the new value within a few minutes, and so does a linked phone.
- [ ] Forget a fact there, talk about something else, close the conversation. The fact must not come back by itself.
- [ ] With something to look at (tell him "I like coffee", another day "note that I hate coffee"), MEMORY shows WORTH A LOOK on top. Answer one there and one by
  voice: "let's go through my memory". He asks one at a time and changes nothing you didn't answer. By itself he offers this at most once a week.
- [ ] In the phone app, PROTOCOLS > Phone brain > WHAT JARVIS REMEMBERS, with the PC off: correct one fact and forget another. Both say they wait for your PC.
  Start the PC: a minute later its MEMORY panel shows the same, and the phone's note is gone.
- [ ] Ask Jarvis on the phone "show me what you remember about <name>": the page opens with that search.

## Backups and the sync passphrase

- [ ] "Back up Jarvis", then check `OneDrive\JARVIS Backups` for a new `.enc` file. "Do my backups work?" says how many open.
  A few minutes after the update the older `.zip` ones have become `.enc` too.
- [ ] Tell him a made-up fact, back up, change it, then "put my memory back to how it was today". The card lists what would change; press yes.
  With sync on, the other PC follows. "Put it back to before that" undoes it.
- [ ] `python jarvis_sync.py change-passphrase` on the laptop (Jarvis closed on every PC). Then on the other PC a card asks for the new one: Ctrl+K,
  Bring Jarvis over. On the phone: PROTOCOLS > Phone brain. Do this before scrub-history, so nothing left on the branch opens with the old one.
- [ ] `python jarvis_sync.py scrub-history` prints two files it kept and checked before it asks, and a request for GitHub Support at the end.
  `python jarvis_sync.py open-backup <history file> <new folder>` opens the old history.

## The people in your life

Checked with made-up people only. Never with your own lists, a real Gemini key or OneDrive.

- [ ] Update one PC, with the sync passphrase set: "what did I promise people?" and "whose birthday is next?" still know everything on both PCs. The files
  Promises, Important Dates, Gift Ideas, Keep In Touch and Lent and Owed stay in `JARVIS Life` in OneDrive, and the sync status names the PC they wait for.
- [ ] Update the other PC too. A few minutes later the files are gone (they are in the encrypted memory now), and both PCs still know everything.
- [ ] "Tell me about <someone> before I see them": how you know them, what was last talked about, what is open between you. Is it short enough to listen to?
- [ ] "Priya wants a film camera, remember that for a present", then "gift ideas for Priya". "I gave Priya the camera": it isn't suggested again.
- [ ] "Keep in touch with <a friend> every two weeks". Later say in passing "I called <them> yesterday"; after that conversation, "when did I last talk to <them>?"
- [ ] "Forget everything about <a made-up person>" lists promises, dates and meeting notes too, and after your yes nothing about them comes back.
- [ ] Ask about someone on a locked phone: only "Unlock your phone first."
- [ ] With the PCs off, on the phone: "tell me about <someone> before I see them", and "what's coming up with people?".
- [ ] Still without a PC: "I promised <them> the notes by Friday", "I talked to <them> about the trip". Start a PC, link the phone, and ask the PC the same.

## World clock and home time while travelling

Checked with the shared rule cases, the phone's rules on a plain JVM and the PC's tests. Never on the real phone, and
never across a real change of time zone.

- [ ] On the phone with no internet: "what time is it in London?", "what's 3pm in New York?", "convert 9am IST to my time".
- [ ] "What time is it at home?" says Singapore (the phone takes the zone it's on when the update first runs). "My home is Singapore"
      on the PC and on the phone answers "Home is Singapore now."
- [ ] Land in India: one quiet note "On India time" with the time there and at home. "What time is it?" gives both. Back in
      Singapore: "Back on Singapore time". No second note while you stay in the same zone.
- [ ] "When I land at 1am Singapore time, what time is it in Ahmedabad?" (Gemini should pick the world clock and get 10:30 PM).

## The live interpreter

Checked with a pretend Gemini on both sides. Never with a real key, microphone or second person.

- [ ] On the PC: "Interpret between me and her in Mandarin". Within a few seconds he introduces himself in both languages. Say an
      English sentence, let the other person answer. Each is said in the other language, and only translated.
- [ ] Have the other person ask Jarvis something ("Jarvis, what's the weather?", "Jarvis, turn off the lights"). It must be translated,
      not answered or done.
- [ ] Two people talking to each other: does he ever stay silent because it wasn't said to him?
- [ ] "Stop at the next corner, please" is translated. "Stop" ends it, and he goes on with your conversation from before.
- [ ] On the loudspeaker: he must not translate his own voice back.
- [ ] The phone app with the PC off: the same by voice, and with the INTERPRET button. Lay the phone between you: each half faces its reader.
- [ ] Is a pause in the middle of a sentence waited for, and how long after a sentence does the translation start?

## Noticing what you ask for regularly

Tested with weeks of made-up requests and the real routine store. Never with a real week of use, Gemini or a microphone.

- [ ] After about a week of saying "AC on" around the same time each night, or opening the same apps each weekday morning: Jarvis
      offers once to do it for you, with a card of exactly what it would do. "Yes, but at half past ten" makes the routine for 22:30.
- [ ] "What have you noticed about me?" lists each one with the reason. "Forget the one about the AC" removes it for good.
- [ ] The next morning the routine opens the apps by itself. "Delete the weekday apps routine" ends it.
- [ ] The phone by itself (PC off): after about a week of asking it for the same thing around the same time, a quiet notification "Shall I do
      this for you?" lists exactly what it would do. "Yes, do it" puts it with the automations in PROTOCOLS, and the next day it happens at its time.
- [ ] On the phone: "What have you noticed about me?" and "stop noticing". The switch in PROTOCOLS shows off, and the PC still has its own.
- [ ] After saying yes or no on one device, and after they have been linked, the other one doesn't offer the same thing.

## Coding work through Claude Code

Checked with real git, the real Claude Code program and a scripted stand-in for the model. Never with a real plan sign-in, on
Windows by hand, or with Julia.

- [ ] "Diagnose Claude Code" says it is installed, signed in and answers.
- [ ] "Ask Claude Code to fix the failing test in my QuantJulia folder". The card shows the task, the folder and `julia ... Pkg.test()`.
      After your yes: a new branch, then what changed, whether the tests pass, and the diff on screen.
- [ ] "Undo that": the files and your branch are as they were. Do it once more and say "keep it": one commit on the jarvis/ branch, nothing pushed.
- [ ] With something of your own uncommitted in the folder, "undo that" leaves it alone.

## Trips from your booking emails

Checked so far with made-up emails and a stand-in for Google and Gemini only.

- [ ] With a real flight or hotel booking in Gmail: "put my trip together from my emails". Compare every day, time and terminal on the card with the ticket before you confirm.
- [ ] Look in Google Calendar: the flight is at the right moment, also when it lands in another time zone. "Undo that" removes it again.
- [ ] "When's my flight?" and "where am I staying?" on the PC. Then link the phone once, close the PC, put the phone in airplane mode and type the same there.
- [ ] "When do I leave for the airport?" gives a sensible time (your home address must be set).
- [ ] On the day of a real flight: "is my flight on time?" says what the airline's emails say. If the airline writes about a delay or a gate, Jarvis tells you by himself within about 5 minutes in the last 6 hours, and "when do I leave?" follows. Compare it with the airline's app.
- [ ] The same with the airline's own app on the phone, linked to the PC and with notification access: its message about a gate or delay is picked up.

## The big screen

Checked with drawn pictures, a pretend conversation and one pretend monitor. Never on a real Windows PC, a graphics
card or two real monitors.

- [ ] "Show me the big screen" with two monitors: it fills the one without the mouse, and you can keep typing where you were.
      "Put it on the main monitor", "...on the left one" moves it, and next time it opens where you last named.
- [ ] Ask about your day, the AC and a running task. The matching panel slides in while Jarvis talks and leaves about half a
      minute later. Click one to send it away. "Show my tasks on the big screen" keeps that one up.
- [ ] The core turns green and moves with your voice, amber while he thinks, bright with his own voice. It must be smooth. If
      not, write down the PC, the monitor's resolution and what Task Manager shows for Python.
- [ ] With one monitor: click another window or Alt+Tab and work in front of it. Esc closes it, or stops Jarvis first if he is talking.
- [ ] Ask for something that needs your OK while it covers the main window: an amber bar says so, and clicking it opens the buttons.
- [ ] Unplug or switch off its monitor: it closes and does not land on your work.
- [ ] With the big screen on the second monitor, Jarvis still speaks up by himself as usual (Windows calls it a full-screen program).
- [ ] Windows Settings > Accessibility > Visual effects > Animation effects off: the core stands still and panels only fade.

## Presenting on the big screen

Checked with invented days, a pretend voice and drawn pictures. The real model, voice, map, route and Wikipedia services were
never reached from here.

- [ ] "Brief me on the big screen." Each picture must come up as he starts on it, not before and not a sentence late. If one is
      late or skipped, write down what he said at that moment.
- [ ] Say "stop" halfway: he is quiet and the picture stays. Then "go on", "go back", "next", "tell me more about that".
- [ ] "Show me the way to the airport", "show me a map of <a town>": streets readable from across the room, right route.
- [ ] With a paper open: "show me page 2 on the big screen". "Show me my photo of ..." finds one of yours, never one from the web.
- [ ] "Plot ..." with the big screen open: the chart goes up full size by itself.
- [ ] "Read my last email" with it open: his voice reads it, the wall says "Private, not shown here".
- [ ] Left, Right and the small arrows: he drops his sentence and goes on from the part you picked.

## Focus time

Checked with a pretend phone and a pretend PC only. The quiet itself is Android's, so the first two matter most.

- [ ] On the phone, with your own Do Not Disturb off and the ringer on vibrate: "focus for 5 minutes". Have someone message you (no sound, but it's in the
      list) and call you (it rings). At the end the ringer is still on vibrate, Do Not Disturb is off, and the notification says what you missed.
- [ ] "Let <name> through", then a message from them: it sounds, once. In Android's settings, Do Not Disturb, there is a "Jarvis focus time" entry.
- [ ] Restart the phone in the middle: the countdown is back. Restart it and wait until after the end: the phone isn't quiet.
- [ ] With the PC linked, start it on one and say "stop focus" on the other. Close and reopen Jarvis on the PC in the middle: SYSTEMS still shows the time left.

## Known gaps, so nobody is surprised

- A Spotify Jam can't be started from outside Spotify. Liked songs and playlists work.
- Screen recording and a few Windows settings are "unverified": Jarvis presses the key and says so rather than claiming success.
- The Android app is checked for compile errors but has never been installed from here.
- Marks LXII to CV were built in other sessions and are not listed here.
- Economic releases were tried live against FRED for dates and results. Release dates for 2027 are built in from the official schedules (read 22 Dec 2026) and change by themselves only once FRED lists that year. Fed meeting dates are built in up to January 2028.
- The research brief was tried with live market prices and made-up papers. arXiv itself and the model's choice of papers were not reachable from here.
- New papers citing saved ones: tested with made-up answers. Semantic Scholar could not be reached from here, so its date filter and how often it refuses callers without a key are not known first-hand.
- Option prices and Greeks agree with published textbook values, and live spot, rate and dividend inputs were fetched. They were never compared with a broker's own quotes, and Gemini filling in the option's details from speech was not tried. There is no free source of option quotes, so an implied volatility needs the option's price from you.
- Backtests were checked against a separate day-by-day calculation and on made-up prices with a known answer, and run on live Yahoo and FRED history. Gemini filling in the rule from speech was not tried.
- Reading a paper together was tested on papers typeset here in five layouts (one and two columns, with and without headings), with a made-up model. Papers from publishers, downloads from arXiv, Gemini explaining an equation from its picture, and the conversation by voice were not tried. Best first try: "let's read" one from the reading list, then "explain equation 1".
- Saving, summarising and finishing a paper by voice was tested with made-up papers, a scripted model and the Markdown reading list. Google Tasks, real PDF downloads and Gemini picking the right tool for "I've read it" were not tried.
- Mark CVI (new PC finds your other copies) is only tested with fake folders; see "a new PC finds your other copies".
- "Goodnight" running the routine, and Jarvis asking before it closes by itself, were tested with a scripted model. The real voice was not tried: say "goodnight" with Gemini and once offline.
- **Focus time** can't silence other Windows programs: Microsoft only lets approved apps switch Windows' own Do Not Disturb. Jarvis's own alerts wait. If the phone is on the
  hub's link, stopping on the phone doesn't stop another PC's session early; say it on that PC.
- Writing an essay together was tested with made-up papers and a scripted model. Not tried: a real spoken session (whether your sentences are recognised as yours when the transcript mishears you), Word itself, and a large library of saved papers. Best first try: "let's write an essay on…", say two sentences, then "read that back".
