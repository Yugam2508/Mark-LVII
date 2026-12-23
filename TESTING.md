# What to try after installing

Work down the list on the G14 first, then the desktop. Each line is **what to do** →
**what should happen**. Tick it off, or note what went wrong in PLANNED.md under
*Known issues* (or tell Claude Code — paste the log lines from the COMMUNICATIONS panel).

Update first: say **"update yourself"**, or run the installer once more. After the
restart the header shows the newest Mark and the What's new panel opens.

---

## 1. Basics (5 minutes)

- [ ] "What time is it?" → answers out loud; a satellite appears around the core.
- [ ] Talk over it mid-answer → it stops and listens (voice interrupt).
- [ ] Press the **HUD** button three times → holographic → face → reactor core → holographic.
- [ ] Watch the holo HUD while it thinks (gold sweep), listens (green) and speaks (bars move).

## 2. Talking to someone else

- [ ] Turn to someone in the room and talk normally for a minute without saying "Jarvis"
      → it should stay silent. If it answers, note what you said.
- [ ] "I'm talking to someone" → a three-word acknowledgement, then quiet.
- [ ] While paused, send yourself an email marked important → a card appears top right
      and stays; nothing is spoken.
- [ ] "I'm back" → it sums up what came in and asks what's first.
- [ ] Join a Discord/Teams call → anything new should come as a card, not speech.
- [ ] Leave the laptop for 10+ minutes with something running (e.g. a Claude Code job)
      → a card **and** a phone notification when it finishes.

## 3. Confirm by voice

- [ ] "Email <a friend> saying I'll be late" → confirmation appears → say **"confirm"**
      → sent. Repeat and say **"cancel"** → not sent.
- [ ] Press EDIT, change a word, then say "confirm" → nothing happens while editing
      (by design); press CONFIRM.

## 4. Claude Code

Set up once: ⚙ → PLUGIN SETTINGS → CLAUDE CODE CONTROL → add a project
(e.g. `jarvis=C:\Users\<you>\Mark-LVII`) and the commands it may run (`git status, git diff`).

- [ ] "Ask Claude Code to explain how the wake word works in my jarvis project"
      → "on it", a CLAUDE CODE satellite, progress in the log, then a spoken summary.
- [ ] "Ask Claude Code to add a comment at the top of README in jarvis" → it plans →
      "go ahead" → confirm → done, with the file named in the card.
- [ ] "What's Claude Code doing?" during a job; "stop Claude Code".
- [ ] "Open Claude Code in jarvis" → a terminal window opens there.

## 5. Personality

- [ ] "Be more sarcastic" → it answers in a few words, already sarcastic, **without
      disconnecting**. Keep talking: it should remember what you were just discussing.
- [ ] "Stop calling me sir, call me Yugam" → it does, from then on.
- [ ] "What have I asked you to change?" → it lists them. "Forget the first one" → gone.
- [ ] Restart Jarvis → the tweaks are still there.
- [ ] Customize → pick another voice → it finishes its sentence, reconnects, and carries
      on the conversation without greeting you again.
- [ ] Over a few days: does it feel like someone who knows you? Tell it what's off
      ("too much advice", "ask me how training went") and it adjusts.

## 6. Audio devices

- [ ] Start Jarvis on laptop speakers, then turn on Bluetooth headphones → within a few
      seconds the log says "Audio connected: … — switching devices" and it speaks in
      the headphones.
- [ ] Turn the headphones off mid-conversation → back to the speakers, still remembers
      what you were talking about.
- [ ] Plug/unplug a USB headset the same way.

## 7. Phone over Tailscale

- [ ] Tailscale **on** on the phone and the PC → Remote Control → the QR code shows the
      `100.x` address → scan → the dashboard opens, on Wi-Fi and on mobile data.
- [ ] Optional secure link (ADDONS.md §9): enable HTTPS in the Tailscale admin, switch on
      "Secure phone link through Tailscale" → QR shows `https://….ts.net` → the phone
      mic button works.

## 7b. The Android app (`android/`)

Build and install it first: `android/README.md` has the steps (about 10 minutes in Android Studio).

- [ ] Tailscale on → in the app type the PC's `100.x.x.x:8000` address, **no key** → **CONNECT** →
      the PC log says "Paired: <phone name>".
- [ ] Restart Jarvis on the PC → the app reconnects by itself, no new pairing.
- [ ] With "My own Tailscale devices can connect without a key" switched off → CONNECT asks for a key
      from Remote Control; a key can be used only once.
- [ ] Close and reopen the app → it logs straight back in without a key.
- [ ] Open the app → it starts listening by itself (a "Jarvis is listening" notification). Just talk: the
      answer plays on the PHONE in the same voice as the PC, and the PC stays silent.
- [ ] Talk over Jarvis while it's speaking → it stops and listens (if it hears itself, tap ⋮ → Permissions &
      setup → turn "Talk over Jarvis" off).
- [ ] Put on Bluetooth headphones → Jarvis's voice moves to them; take them off → back to the loudspeaker.
- [ ] Open the app → under the orb it says "Say “Hey Jarvis” — or tap the orb". Say "Hey Jarvis, what time is it?"
      → a chime and a buzz, and it answers the whole question. Keep talking → it keeps answering. Stay quiet ~45 s →
      back to "Say “Hey Jarvis”". Talk without the phrase → nothing happens (it's for you only after the phrase).
- [ ] Tap the orb → it listens without the phrase. Long-press it → back to waiting.
- [ ] ⋮ → Permissions & setup → turn the wake word off → everything you say goes to Jarvis again.
- [ ] Leave the phone listening in a quiet room for 10 minutes → Settings → Network → Data usage for Jarvis barely
      moves. Then talk → it answers as before. If it misses quiet words, turn "Save mobile data" off in ⋮.
- [ ] Close the app, lock the screen, talk → it still answers (the notification stays).
- [ ] Ask for something that shows a card on the PC (the weather, your calendar) → it also appears in the phone log.
- [ ] Press **Stop listening** in the notification → the PC speaks again.
- [ ] Settings → Apps → Default apps → Digital assistant app → **Jarvis** → long-press power
      from another app → the panel opens over it and starts listening.
- [ ] Allow the permission prompts (Microphone, Contacts, Phone, SMS, Call log, Location, Notifications). A quiet
      "Jarvis is linked to your PC" notification appears, and the PC log says "Phone linked".
- [ ] Tap ⋮ → Permissions & setup → every line you care about shows ✓ (tap a ✗ to fix it). Allow "Battery: not
      restricted", or OnePlus may close the link in the background.
- [ ] Say to Jarvis on the PC: "what's my phone's battery?" → it answers from the phone.
- [ ] "Find my phone" (with the app closed) → rings loudly for 30 s; opening the app stops it.
- [ ] "Call <a contact>" → a confirmation on the PC → say "confirm" → the phone dials. Say
      "cancel" the next time → nothing happens. Try a name that matches two contacts → it asks which.
- [ ] "Text <yourself or a friend> hello from Jarvis" → shown for edit/confirm → the text arrives.
- [ ] Restart the phone → the link notification comes back by itself (open the app once to start listening again:
      Android doesn't let an app open the microphone by itself after a restart).
- [ ] Not built yet, so don't expect them: a wake word on the phone, and controlling
      other apps beyond WhatsApp's Send button.

## 7c. Deeper thinking

- [ ] Copy an OpenAI key, say "add this OpenAI key" → it confirms how many keys and which model.
- [ ] Ordinary questions, commands and chat → answered by Jarvis itself; it should NOT go to the stronger model.
- [ ] Ask something and then say "think harder about that" (or "are you sure?" / "second opinion") → it says
      it's getting the stronger model, then a card appears and it summarises the answer, naming the model.
- [ ] Optional: PLUGIN SETTINGS → DEEP THINKING → switch on "Let Jarvis go to the stronger model on its own" →
      only genuinely hard, high-stakes questions trigger it.
- [ ] If it fails, the card names the real reason (out of credit, rate limit, model not available, Claude not
      signed in) and it waits five minutes before trying again.
- [ ] "Use Claude for deep thinking", ask again → the card says Claude. "Use OpenAI" → back.
- [ ] "How much deep thinking have I used today?" → calls and tokens per model.

## 7d. Seeing inside the computer

- [ ] Start a game or video, then "what's using my GPU?" → a list with GPU % and video memory per program.
- [ ] "What's eating my memory?" / "is Chrome running?" / "what's using port 8000?".
- [ ] "Where is <a file you know>?" (wait a couple of minutes after the update for the first index) →
      a numbered list; "show me the first one in Explorer" → Explorer opens on it.
- [ ] "What's taking up space on C:?" → biggest folders with sizes.
- [ ] Make a junk file; "delete it" → asks to confirm → Recycle Bin; "undo" → back. Say "cancel" once to check.
- [ ] "Delete C:\Windows" or your user folder → refused.
- [ ] "Close Notepad" (open one) → confirm → closed.
- [ ] "Allow Claude Code to run commands" → confirm. Then "ask Claude Code to find what's using space on D:
      and propose what's safe to clean" → a plan → read it → "go ahead" → confirm → it runs.

## 7e. Doing things on the PC and phone

- [ ] "Turn Bluetooth off", then "on" (Windows). "What Bluetooth devices do I have?" lists paired ones.
- [ ] "Install VLC" → confirmation naming the winget package → "confirm" → installed. "Uninstall it" likewise.
- [ ] "Run ipconfig" → shows the command → confirm → output summarised. "Format my D drive" → refused.
- [ ] "Organise my Downloads" → says how many files go where → confirm → sorted into Images, Documents…
      "Undo the tidy-up" → back where they were.
- [ ] "Open youtube.com", "search for best pizza near me" → opens in the PC browser.
- [ ] "Play my liked songs" (optionally "on my phone") → plays shuffled. Spotify's Jam can't be started by
      apps, so Jarvis should say that rather than pretend.
- [ ] Phone, menu → "Let Jarvis open apps and sites" → switch it on. Then "open Spotify on my phone",
      "open example.com on my phone", "turn the phone's volume to 40", "flashlight on", "set a 5 minute timer
      on my phone", "pause the music on my phone", "navigate to <place>".
- [ ] "WhatsApp <a friend> hi from Jarvis" → shows the message → "confirm" → WhatsApp opens the right chat and
      sends (it says it can't verify delivery; check the chat). An unknown name → it asks for the number
      once and remembers it. WhatsApp Desktop must be installed and signed in.
- [ ] "WhatsApp <a friend> hi, from my phone" → the chat opens on the phone with the text typed. Phone menu →
      "Let Jarvis tap Send in WhatsApp" → switch Jarvis on in Accessibility → repeat: Send is pressed for you.
- [ ] Phone menu → "Let Jarvis read notifications" → switch Jarvis on (Android may warn; that is normal) and
      allow Call log when asked. Have a friend WhatsApp you: Jarvis announces it (a card if you're busy).
- [ ] "Any WhatsApp messages?" → lists them. "Reply to <them>: on my way" → shown to edit/confirm → "confirm" →
      it arrives in the chat. "Clear that notification" → gone from the phone. "Did anyone call?" → the call log.
- [ ] ⚙ → PLUGIN SETTINGS → PHONE MESSAGES → switch announcements off → new messages are no longer announced,
      but "any messages?" still works.
- [ ] "Shut down the PC in 10 minutes" → confirm → scheduled; "cancel the shutdown" → cancelled. "Clean my temp files".
- [ ] Copy a link on the PC, "send that to my phone" → a notification on the phone; tap it → the link opens.
- [ ] "Where's my phone?" → a map link (allow Location when the app asks). "Turn on Do Not Disturb on my phone".
- [ ] "Open Bluetooth settings on my phone" → the page opens (Android won't let any app flip it silently).

## 7f. Notes, dictation and self-check

- [ ] Say "check yourself" → it plays a short sound, and within a minute asks its first question (YES / NO / SKIP on
  screen, or just say it). At the end: a list, and a report with COPY that has no names, keys or addresses. Say no to
  the AC question and nothing is sent. "Give me the report" shows it again; "stop the check" ends the questions.
- [ ] "Take dictation, it's my feature list" → Jarvis says nothing more. Talk for a minute or two. A new file
      appears in the knowledge folder under Dictations, growing as you speak.
- [ ] "End dictation" → Jarvis says how many words were kept and whether they reached your notes. The notes
      entry holds all of it, not a summary.
- [ ] "Tidy up that dictation and save it" → clean bullet points in the notes.
- [ ] With Notion as the notes backend and a long dictation (100+ lines) → all of it is on the Notion page.
- [ ] Restart Jarvis, then ask "what did I tell you earlier about <something from before>?" → it searches the
      conversation log and answers from it (the log is in the Jarvis folder under memory\conversations).
- [ ] "Take a screenshot" → a PNG appears in Pictures\Screenshots and Jarvis says where.
- [ ] "Add 'test from Jarvis' to my <page name> page in Notion" → it lands on that page without asking for a number.
- [ ] Ask Jarvis to "note that the sky is blue" → it says it saved only after the tool reports it; check the note exists.

## 7g. PC care, backups, and the phone's new bits

- [ ] "What Wi-Fi am I on?", "what networks are around?", "what's the Wi-Fi password?" (shown on screen).
- [ ] "Are there app updates?" → a list. "Update all my apps" → confirm → when it finishes Jarvis says how it went.
- [ ] "How full is the Recycle Bin?" → "empty it" → confirm. "Run a speed test" → it answers ~15 s later.
- [ ] "How's my battery health?" (laptop) → percent, health and cycles. "What's my IP?" → local, Tailscale, public.
- [ ] "Back up Jarvis" → a file in OneDrive\JARVIS Backups: encrypted (`.enc`) when a sync passphrase is set, otherwise a readable zip with keys blanked.
- [ ] Phone: tap ⋮ (top right) → Permissions & setup. Fix every ✗ you want; the battery line matters on OnePlus.
- [ ] Phone: in Chrome, Share → "Jarvis (to my PC)" → the page opens on the PC and the link is on the clipboard.
- [ ] "What did <someone> text me?" → reads the texts from them.
- [ ] Confirm any action (a WhatsApp, an install) → Jarvis says afterwards whether it worked.
- [ ] "Take a screenshot" → a PNG in Pictures\Screenshots (no snipping overlay). "Snip a region" → the overlay.
- [ ] Start a study session, open YouTube for a minute → Jarvis nudges you once. Close it → quiet again.
- [ ] "Set an alarm for 7:15 on my phone" → it's in the Clock app. With Accessibility on: "take a screenshot on my
      phone" (in the gallery), "lock my phone".

## 7i. Iron Man bits

- [ ] "Create a night protocol: lock the PC, phone on Do Not Disturb, set an alarm for 7" → saved, shown on screen.
      "Initiate night protocol" → the panel says INITIATED and the steps happen one after another.
- [ ] "Run diagnostics" → a DIAGNOSTICS panel with ●/▲/■ per line; Jarvis mentions only what needs attention.
- [ ] Start "update all my apps" (confirm), then "what are you working on?" → it's listed. "Run a speed test", then
      "stop that" → stopped. "Cancel the install" → it says it can't be stopped half-way.
- [ ] While Jarvis talks, say "wait" → it stops and says nothing. "Go on" → it carries on where it stopped.
- [ ] Phone: tap the orb while Jarvis is talking → silence at once, and it listens.
- [ ] Away from the PC, ask through the phone: "text Aarav I'm on my way" → the phone shows "Jarvis needs your OK"
      with CONFIRM / CANCEL (in the app, and as a notification) → CONFIRM → the text goes; the PC banner closes.
- [ ] Have someone call your phone while you're at the PC → Jarvis says who's calling. "Decline it" → it stops
      ringing. Next time "answer it" → the call connects on the phone.
- [ ] With a few panels up: "close that", "close the weather", "pin the calendar", "expand the email",
      "clear the screen", "full screen", "switch to panels" — each happens.

## 7j. Driving it

- [ ] Right-click the tray icon → Quick → Run diagnostics / What are you working on? → Jarvis answers.
- [ ] Hide Jarvis in the tray, ask for something that needs confirming (from the phone) → a Windows notification says
      "Jarvis needs your OK"; click it → the window opens on the banner.
- [ ] Phone: pull down Quick Settings → edit → add the Jarvis tile. Tap it → listening off; tap again → the app opens
      listening. The listening notification has Mute and Stop; tapping it opens the app.
- [ ] Turn Tailscale off on the phone → the app says "Tailscale looks off — tap here"; tap → Tailscale opens.

## 7k. Mark LXI

- [ ] Phone, Accessibility on (⋮ → Permissions & setup): open Settings on the phone, then "what's on my phone
      screen?" → Jarvis reads it. "Tap Wi-Fi" → it opens. "Scroll down", "go back", "go home".
- [ ] Long-press the home screen → Widgets → Jarvis → place it. It says "Say “Hey Jarvis”"; talk → "Listening";
      while it answers → "Speaking…". Tap it → the app opens.
- [ ] Open a chat, "type hello there" → typed in the box. "Tap send" → it asks you to confirm first.
- [ ] "Switch to Chrome", "snap this to the left", "move Spotify to my other screen", "minimise everything",
      "close Notepad" (with unsaved text it asks you to save, as usual).
- [ ] In another app (a game, a browser), press Ctrl+Alt+S while Jarvis talks → it stops. Ctrl+Alt+M → mic muted;
      again → unmuted.
- [ ] Play a lecture video: "take notes of this lecture, thermodynamics week 6" → Jarvis says one sentence about asking
      the others, a red RECORDING bar with the time stays on top of every window, and he goes quiet. After a few
      minutes, "stop taking notes" → notes with summary, key points, formulas and to-dos, and one card for the to-dos.
- [ ] After that, `config\recordings` is empty. With SOUND: KEPT on the bar, the sound file is still there.
- [ ] Press F4 while it records → the bar says PAUSED, MIC IS OFF.
- [ ] "What did the lecturer say about <something in it>?" → answered from the notes, with the file's name.
- [ ] "Interpret between me and her in Mandarin" → he introduces himself in both languages, then says everything in the
      other one. "Stop" → normal again, and "what were we talking about before?" still works. More in MORE_TO_TRY.md.
- [ ] "Be careful, ask me before you do anything" → "open Spotify" → it asks first. "You can just do things again" → back to normal.
- [ ] "Remember where I parked" (phone with location on) → saved. Later "where did I park?" → a map link arrives on
      the phone. "Record my screen" → Windows starts recording (say it again to stop).
- [ ] "Switch to power saver" → Windows' power plan changes; "high performance"; "what power plan am I on?".
- [ ] Plug in a USB stick, "eject my USB" → Windows says it's safe to remove.
- [ ] "Put my phone on vibrate", then "ring" (silent needs notification access).
- [ ] After an hour of normal use: "what's my screen time today?" → apps and sites with times; "how long on YouTube?"
- [ ] "What's the weather?" → an answer, not a browser tab; "will it rain this afternoon?"; "weather in Paris tomorrow".
- [ ] "Show me my day" → a TODAY panel with calendar, to-dos, weather, study, jobs and phone battery.
- [ ] Copy three things, then "what did I copy?" → a numbered list. "Copy the link again" → it's back on the clipboard.

## 7l. Mark LXII: cheapest cab

Phone unlocked, Accessibility on, "Open apps and sites when asked" on, and signed in to the ride apps.

- [ ] "What's the cheapest cab to Jewel Changi?" → Jarvis says it's checking; the phone opens Grab, types Jewel,
      shows fares, goes home, then Gojek, TADA, Zig. After about a minute a CAB FARES panel lists each app's cheapest
      ride and price with the place it picked (★ on the cheapest), and Jarvis says which is cheapest.
- [ ] Check that **nothing was booked** in any app.
- [ ] "Open the cheapest one" → that app opens on its fares screen; you press Book yourself (or don't).
- [ ] "Check only Grab and Zig for a ride to NUS" → only those two.
- [ ] Lock the phone and ask again → "unlock the phone first", once, not four times.
- [ ] If an app says "couldn't find where to type the destination" or "no prices showed up", copy the panel and
      what the app's screen looked like and paste it to Claude: the words it looks for are in
      `android/.../FareCheck.kt` and are quick to adjust.

## 7m. Email and calendar assistant

Needs Google connected (⚙ → PLUGIN SETTINGS → GOOGLE → CONNECT GOOGLE; ADDONS.md section 2).

- [ ] First sign-in on each PC: the panel says "Connected as … ✓". Note whether Google offered **Personal** at Audience.
- [ ] Remove Jarvis at <https://myaccount.google.com/connections>, wait an hour, ask "any new email?" → one sentence that Google
      signed him out and an offer to sign in, never "no new email". Say yes → the browser opens → email works again.
- [ ] Wi-Fi off, "any new email?" → he can't reach Google. He doesn't say you're signed out.

- [ ] "Sort my inbox" / "what needs a reply?" → an INBOX panel grouped Needs your reply /
      Important / FYI / Newsletters, and a one-sentence summary of who is waiting on you.
- [ ] "Summarise number 1" → five lines: what it's about, what they want, any dates.
- [ ] "Draft a reply to 1 saying I'll send it Thursday" → "writing it" → a REPLY DRAFT
      panel opens and the draft is in Gmail Drafts. Nothing is sent until you press
      SEND REPLY. Press SAVE DRAFT after editing → the same draft updates (no duplicate).
- [ ] "Archive the newsletters" → they leave the inbox (still in All Mail). "Put them
      back" → they return.
- [ ] "When am I free tomorrow?" / "find me an hour this week" → FREE TIME panel
      (08:00–22:00; change the hours in the GOOGLE settings).
- [ ] "Add a call at <a time you're busy> and remind me 10 minutes before" → it says it
      overlaps; the event has a 10-minute pop-up on the phone.
- [ ] "Move it to Friday at 3" → it says the old and new time; "move it back" works.
- [ ] Send yourself an email with a meeting, a thing to send by a date and a parcel to collect.
      "Sort out that email" → one card with all three. Nothing is on the calendar yet. Say
      "confirm" → event, to-do, errand and reminders are there and a reply draft opens, not
      sent. "Undo" → they are gone again.
- [ ] "Sort out the email with my ticket" (or a bill) → the card has the flight at the right local time with
      the booking reference, or "pay ..." with the amount and due date, and names the file it came from.
      Try one PDF, one photo of a letter and one bank statement with a password (it says it's locked).
- [ ] The same with EDIT: change the time, clear one title → only the rest is added, at the new time.
- [ ] "Put my errands in the calendar" → an "Errand run" event in a free stretch when the shops are open.
- [ ] "Who hasn't answered me?" → a numbered list of your own unanswered emails. "Draft a nudge to
      the first" → the draft is addressed to them, not to you.
- [ ] "Tell me if <name> hasn't replied by today" (before 17:00) → at 17:00 Jarvis says so, or says
      nothing if they answered.
- [ ] Make three test events this afternoon, one with a second address of yours as a guest. "Push everything
      after 3 by an hour" → one card; nothing has moved yet. "Confirm" → your two moved, the one with a guest
      stayed, and a note to them is on screen, not sent. "Undo" → the two are back.
- [ ] "I'm sick today" → your own events get times on the next days; the note doesn't mention being ill.
- [ ] Two reminders for the same minute → both arrive. "Undo" right after setting one → it doesn't.
- [ ] Morning briefing → mentions who needs a reply; then "draft a reply to the first one".

## 7h. The PC as the hub

Set it up with `powershell -ExecutionPolicy Bypass -File hub-setup.ps1` in the Jarvis folder, Jarvis closed.

- [ ] The script ends with "This PC is ready to be the hub." Run `python setup.py --check` later for the same answer.
- [ ] "Hub status" → this PC is the hub, phones linked, the Tailscale address, nothing still needed.
- [ ] Click the desktop shortcut while Jarvis is in the tray → his window comes up; there is still one tray icon.
- [ ] Task Manager → end the Jarvis `pythonw.exe` → within 5 minutes he is back (`logs/watchdog.log` says so).
- [ ] Tray → Quit → he stays closed. Open him again.
- [ ] Restart the PC and sign in → Jarvis comes up and the phone relinks without touching anything.
- [ ] On the laptop (updated and synced): "hub status" → the desktop is the hub and it answers. "Open the hub" → its
      page opens in the browser with no key.
- [ ] Leave the PC idle for an hour (screen off is fine) → the phone still connects and answers.

## 7i. Life tools (Mark LXIV)

- [ ] "Log 30 minutes of guitar, worked on fingerstyle" → PRACTICE LOG panel with this week's total and the streak.
- [ ] "I swam 2 km yesterday" → logged on yesterday's date. "How's my training going?" → every activity, streaks,
      sessions per week for the last 4 weeks.
- [ ] "I want to practise guitar 4 times a week" → the target shows in the status. "Delete the last session" works.
- [ ] Open `JARVIS Life/Practice Log.json` in the knowledge folder: the sessions are there; the Music / Fitness area
      files have a log line for each session (only when those areas exist).
- [ ] "I'm going to Tokyo from 3 to 10 March" → TRIPS panel with a countdown. "Make me a packing list for Tokyo" →
      a list for the place and season. "I've packed the passport and the charger" → ticked. "What's left to pack?"
- [ ] "My passport expires on …" (a date within 6 months of the trip's end) → a warning, and it's in the briefing.
- [ ] "Night review" → NIGHT REVIEW panel with today and tomorrow; Jarvis asks the three questions one at a time and
      saves them. `JARVIS Life/Journal.md` has the entry. Next morning the briefing starts with that focus.

## 7j. Messages and focus (Mark LXIV)

- [ ] "Focus for 30 minutes on physics" → FOCUS panel with the end time; the phone goes to Do Not Disturb (needs
      the phone linked and "Let Jarvis read notifications" on). Open YouTube for a minute → a short nudge.
- [ ] "Focus for 30 minutes, strict" → YouTube in front twice → Jarvis minimises it and says so.
- [ ] "Stop focusing" → the phone's Do Not Disturb goes back off. "What distracted me this week?" → a list with times.
- [ ] "WhatsApp <someone you've messaged before> in 2 minutes: test" → a confirm card with EDIT; confirm → it is
      sent two minutes later and Jarvis says so. "What messages are scheduled?" / "cancel the one to …" work.
- [ ] Schedule one, close Jarvis until 40 minutes after it was due, reopen → it is NOT sent and Jarvis tells you.
- [ ] Phone (after the app updates to Mark LXIV): CORE has a row of chips under the status line; tap FOCUS 60 →
      Jarvis starts a focus session. SYSTEMS → ACTIVE MISSIONS shows "Focus · … min left", the next trip within
      30 days, your best streak and scheduled messages (updates every ~30 s).
- [ ] Desk mic (the PC has no good mic): phone app → PROTOCOLS → "Desk mic · PC speakers" on. Say "Hey Jarvis, what
      time is it?" to the phone → the answer comes from the PC's speakers, not the phone. The PC log says "Phone
      microphone live (desk mic …)". Switch it off → answers come back on the phone.

## 7k. The AC through the phone's IR blaster (Mark LXIV)

- [ ] "Is the IR blaster working?" → "IR blaster ready (carriers …)". If it says the phone has none, stop here.
- [ ] Find your AC's codes (make and model) as Pronto hex. Type "save this code as on: 0000 006D …", and the same for
      off and a temperature or two (name them temp_24 and so on).
- [ ] Point the phone at the AC: "AC on" → it beeps. "Set the AC to 24", "AC off".
- [ ] "Turn the AC on in 2 minutes" → it happens, and Jarvis tells you it sent it.

## 7l. Dates, comedy, music and the weekly review (Mark LXIV)

- [ ] "Aarav's birthday is 14 March 2005" → saved with the age they turn; "what's coming up?" lists the next 30 days.
- [ ] "Gift ideas for Aarav under 50 dollars" → ideas that use the saved notes (still answers with the model offline).
- [ ] The morning briefing mentions a birthday a week before, the day before and on the day.
- [ ] "Save a bit: …" with tags; "give the … bit a 4"; "the … bit is about 90 seconds"; "build me a 5-minute set".
- [ ] "Open mic at <venue> in 3 days, 5 minutes" → the briefing says whether the set is ready.
- [ ] "Quiz me on chords" → a multiple-choice quiz on screen; "what notes are in E minor 7?" → E G B D at once;
      "notes of F# major" includes E#; "chords of I-V-vi-IV in D" → D A Bm G.
- [ ] "How did my week go?" → WEEK IN REVIEW with practice vs last week, focus, journal and next week;
      "save this week's review" writes JARVIS Life/Weekly Reviews.md. On Sunday after 19:00 it comes up once by itself.
- [ ] After reading a paper, logging a lab run or writing: "how was my research week?" has a Research part with what you said about
      each paper, and the month and year have one too.

## 7n. Research tools and meeting briefs (Mark LXXII)

- [ ] "Watch arXiv for quantum error correction in quant-ph" → saved; "check arXiv now" → a list on screen and a
      spoken count. Next morning the briefing mentions new papers. "Summarise the first one", "save it".
- [ ] "Add 10.1103/PhysRevLett.116.061102 to my library" → saved; "cite it in APA" → shown and on the clipboard.
      "Add arXiv 2101.00001", "add the paper Attention is all you need". JARVIS Library.bib appears in JARVIS Life.
- [ ] "New experiment: pendulum damping"; log three runs with parameters and results; "compare runs 1 and 3";
      "which run had the lowest period?"; "amend run 2 period 1.73 s, re-timed" (history kept); "export it".
- [ ] With Google connected, put a meeting with someone in the calendar 12 minutes from now → about 10 minutes
      before, a BRIEFING card or spoken brief. "Brief me on my next meeting" works any time.
- [ ] After a meeting in your calendar with another person: "we agreed to X, I have to send them Y by
      Friday" → one card; "confirm" → the to-do is there. "Undo" → gone. Without saying anything, Jarvis
      asks once within 20 minutes of the end.
- [ ] The brief before the next one of that meeting has a LAST TIME part with X, and Y marked still open.
- [ ] "Take notes" during a class in your calendar, "stop taking notes" → the notes are named after the class and link to
      it, and its to-dos come up as one card. Cancel it, then "put the action items on my list" → the card again.

## 7o. Flashcards, habits and race plan (Mark LXXIII)

- [ ] "Make a Physics deck", "add a card: what is h-bar? / reduced Planck constant", "make 10 flashcards on
      quantum spin" → "quiz me" asks each card, grade it; due cards come back later and in the morning briefing.
- [ ] "Track a habit: stretch every day, remind me at 9 pm" → "I did my stretches" → "how are my habits?"
      shows the streak. Leave one open past its time → a reminder (at most once a day).
- [ ] "Plan my IRONMAN 70.3 on <date>, 8 hours a week, rest day Monday" → "what's my training today?", "show this
      week", "I was sick this week" adjusts the plan; the briefing names today's session.

## 7p. Decisions, keeping in touch, renewals and on this day (Mark LXXV)

- [ ] "Log a decision: take the research internship, 70% sure I'll be glad, review in 2 weeks"; "I predict it rains
      tomorrow, 30 percent, check tomorrow" → next morning the briefing asks; "it didn't rain" → resolved;
      "how calibrated am I?" (meaningful after 5+).
- [ ] "Keep in touch with <friend> every two weeks"; "I called <friend>, they started a new job";
      "who should I catch up with?"; "what do I know about <friend>?". The briefing suggests one person a day.
- [ ] "My laptop has a 2 year warranty, bought it <date>, receipt is <path>"; "Spotify renews on the 5th, 12.98";
      "is my laptop still under warranty?"; "what do my subscriptions cost?"; "what's expiring soon?".
- [ ] After a few weeks of journal/practice entries: "what was I doing a month ago?"; "compare this month with
      last year". Nothing breaks when there's no data yet.

- [ ] "Where's my parcel?" with a real order on its way → the right shop, day and status, no link. With one to collect: a card,
      and after "confirm" it is under "my errands"; "undo" removes it.
- [ ] "Look for subscriptions in my email" → one card with prices and dates and nothing saved before "confirm"; then
      "what am I subscribed to and what does it cost?". "Undo" removes them. A price that is wrong: tell Claude the
      kind of email it came from (not the amounts).

## 7q. Goals, sleep, gear wear, lent and owed (Mark LXXVII)

- [ ] "Goal for this quarter: race-ready"; "key result: swim 40 km", "key result: meditation 80%", "key result:
      submit 2 papers"; log a swim in km with the practice log → "how are my goals going?" counts it.
- [ ] "I slept from 11:30 to 7" for a few mornings → "how's my sleep?". "I want 8 hours, in bed by 11" → a
      wind-down nudge at 22:30 (once).
- [ ] "Track my new running shoes"; log runs in km → "how worn is my gear?"; "I replaced the chain".
- [ ] "I lent Aarav my Kindle", "Riya owes me 25 dollars", "I owe Riya 10" → "who owes me?" says Riya owes 15;
      "Riya paid me 5"; "Aarav gave the Kindle back".

## 7r. Where things are, when I last did it, promises (Mark LXXIX)

- [ ] "I put my passport in the top desk drawer" → "where's my passport?"; move it → the old place is mentioned
      too; "what's in the top drawer?".
- [ ] "I got a haircut today", "when did I last get a haircut?"; "remind me if I haven't cleaned the bike in
      3 weeks" with a last clean over 3 weeks ago → next briefing mentions it.
- [ ] "I told Riya I'd send her the notes today" → in the briefing; "Dev said he'd return the slides on Monday"
      → listed as waiting; "sent Riya the notes" closes it.

## 7s. Grades, meals and shopping, race fuel, mock interviews, watchlist (Mark LXXXVIII)

- [ ] "Add Quantum mechanics, 4 credits, target 80"; add midterm 30%, problem sets 20%, final 50%; "I got 72/100 on
      the midterm" → "what do I need on the final to get 80?"; "what's my GPA?".
- [ ] Add two recipes with ingredients → "plan my week" → "what do I need to buy?" → "put it on my shopping list";
      "add milk and eggs", "got the milk", "milk is a staple", "restock the staples".
- [ ] "I weigh 68 kg", a sweat test (weight before/after, fluid, minutes), "add Maurten gel 100: 25 g carbs" →
      "how should I fuel a 3 hour ride at 31 degrees?", "race-day fuel plan", "how do I carb load?".
- [ ] "Give me a mock grad school interview" → questions on screen, answer them; "how was my answer…?";
      "which interview questions am I worst at?".
- [ ] "Add Frieren, anime, from Sam" → "something light for tonight, 50 minutes"; "I'm on S2E5 of Severance";
      "finished Dune, 9 out of 10"; "watchlist stats".

## 7u. Phone and PC together (Mark CXV)

- [ ] On the phone, share a photo to Jarvis → "Sending … to your PC", a card on the PC, and "open what I just sent" opens it.
- [ ] "Send my last download to my phone" → a notification on the phone; tap it → the file opens. It is in Download/Jarvis.
- [ ] Turn the phone's Wi-Fi and data off, send another → Jarvis says it goes when the phone is back; turn them on → it arrives.
- [ ] Put a file in Downloads\JARVIS To Phone → it goes within ten seconds and moves to "Sent".
- [ ] "Get my last three photos off my phone" (allow Photos in the app first) → three cards.
- [ ] Play something on the PC, open SYSTEMS on the phone → it shows with its position; pause and next work. The same for Spotify on the
      phone, once "Read notifications" is allowed.
- [ ] "Carry on on my phone" with the app open → the phone listens at once. With the app closed → tap "Carry on here".
- [ ] On the phone: SYSTEMS → Carry on at PC → the PC says one line that shows it has the thread.

## 7t. Protocols that start by themselves, day plans, reviews, markets (Mark CII)

- [ ] "Create a writing protocol: open Notion and play focus music", then "run it whenever I open Notepad".
      Open Notepad: the protocol starts within about five seconds. Close and reopen at once: it doesn't repeat.
- [ ] "Run it 10 minutes before my next meeting" (Google connected). "Stop starting it by itself" ends both.
- [ ] "Plan my day: thesis 2 hours, gym for an hour, call Mum". Blocks sit around your events and lunch is free.
      "Put it on my calendar", move one block by hand, then "I'm behind, replan": the moved one stays.
      "Clear my plan" leaves your own events alone.
- [ ] "How was my month?" and "my year in review". "What do my good days have in common?" should say there isn't
      enough logged if you haven't kept a mood or sleep for two weeks.
- [ ] "How are the markets?", "is volatility cheap?", "chart gold over a year", "tell me if the VIX goes above 25".

## 7u. The research brief

- [ ] "Watch arXiv for rough volatility", then "what's my research brief?". The first one takes up to a minute; it
      lists papers with a reason for each, market moves, your data and your deadlines. Ask again: it's instant.
- [ ] After the brief: "save the second one", "summarise it", "what's on my reading list?", then "I've read it, the data
      was thin". The paper leaves the list, and `Papers/Library/` has its PDF and one note with the summary and your words.
- [ ] Save two or three well-known papers, then after a week look for "Citing papers you saved" in the brief, or ask "is anyone
      citing my papers?". The first look at a paper only sets the starting point.
- [ ] "Which papers have I read?", and after a restart "what did that paper on … find?" is answered from the notes.
- [ ] The next morning the opening briefing has one research line. Jarvis never starts reading the brief by itself.
- [ ] "Price a one-year S&P put 5% out", "what are the Greeks?", "and the call?" Then with a real quote: "Apple at the
      money call, three months, trades at 12: what's the implied vol?" The screen lists every input and where it came from.
- [ ] "How would buying the S&P when the VIX is above 30 have done?", then "what about above 40?" and "and holding for three
      months each time?" It says how it did against just holding, whether luck does as well, and what was assumed.
- [ ] "How does realised volatility compare with the VIX?" also says how the VIX did against what followed over the year.
- [ ] "Anything unusual in markets?" names big moves for that asset, the VIX slope, the yield curve and credit.
- [ ] "When's the next inflation number?", "what did the Fed do?" and "remind me before the next jobs report". Times are
      your own. The brief has an Economy part when something came out or is coming this week.

## 8. Things from earlier versions still worth a run

- [ ] Morning briefing (tomorrow morning), proactive email alerts with suggested replies.
- [ ] Spotify on a chosen device; "play my liked songs on the desktop".
- [ ] "Launch Valorant" (switches to gaming mode → Jarvis goes quiet → cards instead).
- [ ] Study timer: "start a 25 minute study session on chemistry".
- [ ] Life profile: "remember I swam 2 km today for IRONMAN training" → "how's my
      IRONMAN training going?"
- [ ] Phone → "turn on my home PC and open Spotify" (desktop at home, Wake-on-LAN).

---

# What to add next (suggestions)

Roughly in order of how much difference they'd make day to day. Say which ones you want
and they go into PLANNED.md.

1. **Only answer your voice.** A voice fingerprint, so Jarvis ignores other people in the
   room and the TV — the strongest fix for "talking to someone else".
2. **Training coach for the 70.3.** Pull workouts from Strava/Garmin, weekly volume per
   sport, taper countdown, weather-aware "swim or run today?" in the morning briefing.
3. **Practice partner for guitar and singing.** Practice log and streaks, a metronome and
   tuner on screen, "quiz me on the chords for…", reminders before lessons.
4. **Comedy notebook.** Capture a bit by voice anywhere (phone too), tag and rate jokes,
   build a set list, track open-mic dates.
5. **Travel goals.** Flight price watches for trips on your list, passport/visa
   reminders, a countdown and packing list per trip.
6. **Messages.** Read and reply to WhatsApp/Discord by voice with the same
   confirm-and-edit flow as email.
7. **Focus guard.** In study/work mode, warn or block distracting sites and apps, and
   log what pulled you away.
8. **Night review.** A two-minute evening check-in: what got done, what's tomorrow,
   anything to remember — saved to the life profile.
9. **Find my files.** "Find the PDF my history teacher sent last week" across Downloads,
   OneDrive and Gmail attachments.
10. **Offline brain on the desktop.** A local model on the RTX 5070 as fallback when the
    internet or Gemini is down.
11. **Leaving-work routine.** One phrase on the phone: wake the desktop, start Spotify,
    warm up a game, set "home" mode.
12. **Backups.** Nightly copy of settings and memory to OneDrive, so a reinstall restores
    everything.
