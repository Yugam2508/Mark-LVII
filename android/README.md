# Jarvis for Android

An Android app that connects to your Jarvis PC over Tailscale, takes typed or spoken requests, speaks and
shows the replies, and registers as the phone's **default digital assistant** so long-press power opens it.
It **updates itself** from GitHub (see *Updates* below). Why it is built this way: `../docs/ANDROID.md`.

## Install
1. On the phone, open the repository's [latest release](https://github.com/Yugam2508/Mark-LVII/releases/latest), download the
   `jarvis-<build>.apk` file and open it. Android asks once to allow installs from your browser.
2. To link it to a PC: Tailscale on, on both. Type the PC's Tailscale address and press **CONNECT**. If it asks for a key, press
   **Remote Control** in Jarvis on the PC.
   To use it without a PC: give it a Gemini key instead (*On its own, without the PC* below).
3. Open **PROTOCOLS** and allow what you want it to do.
4. To open it with the power button: Settings, Apps, Default apps, **Digital assistant app**, Jarvis.

Building it yourself is only needed to change the code (*Build and run* below).

## The MK HUD
Four screens on a rail at the bottom, in angled glass panels over a gridded backdrop:
- **CORE**: Jarvis's face, a sphere of light that ripples with its voice (amber while thinking), wired to four
  live readouts (PC load, PC power, voice, link). Under it, what Jarvis is doing, the last exchange decoding in,
  the voice wave, and a box to type in beside the reactor-style mic. Tap the core to talk without "Hey
  Jarvis", tap it while Jarvis speaks to cut it off, long-press it to send it back to waiting. The long-press
  power overlay is this screen without the rail.
- **COMMS**: the whole conversation and every card the PC showed, newest at the bottom. Long-press to copy.
- **SYSTEMS**: the PC's CPU, memory and power gauges and CPU history, the phone ↔ Tailscale ↔ PC link with
  packets moving while it's up, this phone's state, the home hub slot, and a
  live event log.
- **PROTOCOLS**: every permission as a clearance (green, or amber with AUTHORISE), the voice switches, *System
  update*, and *Forget this PC* (press and hold).

Anything that needs your OK (a text, a call, an install on the PC) is **press and hold** on the amber ring, so it
can't happen by an accidental tap. It's also on the lock screen as a notification with CONFIRM / CANCEL.

## Updates (no cable, no USB debugging)
Every change to `android/` on `main` is built by GitHub Actions (`.github/workflows/android.yml`) and published
as a release tagged `android-<build>`. The app checks for one when it comes to the screen, in the background while
it is linked to your PC (both at most every six hours), and under
**PROTOCOLS → System update** (*Check now*), shows a notification when one is ready, and installs it with
Android's own installer. The first time, Android asks you to allow "Install unknown apps" for Jarvis and to
confirm the update; after Jarvis has updated itself once, Android 12+ lets later updates go straight through.

**One-time setup** (about two minutes, on the PC whose Android Studio last installed Jarvis on your phone):

    cd $env:USERPROFILE\jarvis\android\tools
    powershell -ExecutionPolicy Bypass -File .\setup-updates.ps1

It stores that PC's Android signing key as the repository secret `ANDROID_KEYSTORE_B64` (with the GitHub CLI,
or by putting it on your clipboard with the page to paste it into), and your baked-in PC address as
`JARVIS_PC_ADDRESS` if you have one. Then open the repository's **Actions** tab and enable workflows if GitHub
asks. From then on every build GitHub makes is signed with the same key as the app on your phone, so it
installs over it and keeps your pairing.

If the phone says the update is *signed with a different key* (the app was installed from another PC),
uninstall Jarvis once, download the newest `jarvis-<build>.apk` from the repository's **Releases** on the
phone and open it. You'll pair again once; after that it updates itself.

## The phone is Jarvis's microphone and speaker
One Jarvis, not two. While the app is paired and listening:
- **Your microphone is open all the time** (no button), using the phone's own echo cancellation, so you
  can talk over Jarvis just as on the PC. A quiet "Jarvis is listening" notification (with a Stop button)
  keeps it going when the app is closed or the screen is off.
- **Jarvis's voice plays on the phone**: the same voice and accent as the PC, because it is the PC's
  Jarvis (same brain, memory, personality and tools). The PC mutes its own speakers and microphone while
  the phone is doing this, so only one device answers.
- **What Jarvis shows on the PC** (calendar, weather, results, alerts) also appears in the phone's log.
- **"Hey Jarvis"**: with the wake word on (the default), nothing you say reaches Jarvis until the PC hears
  "Hey Jarvis" in it — then a chime and a buzz, and the conversation flows until it's quiet for a while.
  Tap the orb to talk without the phrase, tap it while Jarvis speaks to cut it off, long-press to send it
  back to waiting. The line under the orb always says what it's doing.
- **Only speech is sent** (with a moment either side), so listening all day costs little mobile data.
- **PROTOCOLS** (the fourth tab) is where every switch lives: each permission with one tap to fix it, *Always
  listening*, *Wake phrase*, *Chime*, *Save mobile data*, *Talk over Jarvis*, *System update* and *Forget this
  PC*. If Jarvis seems to hear itself, turn *Talk over Jarvis* off.
- The listening notification has **Mute** and **Stop listening**; tap it to open the app. Add the **Jarvis
  tile** to Quick Settings (pull down twice → edit) to switch listening on and off from anywhere.
- Android only lets a listening service start while the app is open: after a phone restart the link
  comes back by itself, but open the app once to start listening again.

## What it does now
- Pairs with a PC (address + the key from **Remote Control**), and remembers the phone.
- The MK HUD above: the core, the conversation (long-press to copy it), a box to type in, and a press-and-hold
  ring when something you asked for needs your OK (also as a lock-screen notification).
- **Share → Jarvis (to my PC)** from any app: text goes on the PC clipboard, links open on the PC, and photos,
  documents and any other files (up to 500 MB each) land in its uploads folder. They wait on the phone until the PC is there.
- **From the PC**: "send that to my phone" saves the file in Download/Jarvis; a notification opens it.
- **SYSTEMS → Now playing**: what the PC and the phone are playing, with buttons. The phone's own players need notification access.
- **Carry on here / at the PC**: "carry on on my phone" moves the talk here (one tap when the app is closed, because Android
  keeps the microphone closed for apps in the background); **Carry on at PC** moves it back.
- **Pick up where you were**: "open what I had on my PC" brings over the page or document that is open there, "send what I copied to
  my PC" the copied text, "open the photo I just took on my PC" the photo. Only when asked; copied text is never shown or kept. Android
  shows the clipboard only to an app on the screen, so that can take one tap, and reading the browser's address needs Accessibility.
- Replies are Jarvis's own voice, played on the phone (see above), and shown as text.
- Registers as an assistant: Settings → Apps → Default apps → **Digital assistant app** → Jarvis.
  Long-press power (or your assist gesture) then opens it over whatever you're doing and starts listening.

## The phone as a limb (PC → phone)
Once paired, a small notification "Jarvis is linked to your PC" keeps the link alive (it restarts
after a reboot). Then you can say to Jarvis **on the PC**: "call Mum", "text Aarav that I'm running
late", "find my phone", "what's my phone's battery?". The PC asks you to confirm every call and text
(say "confirm"). The first time, the app asks for Contacts, Phone, SMS and Notifications permissions:
allow them, or those actions say they lack permission.

## Practice papers (Papers.kt)
PROTOCOLS → Phone brain → **Practice papers**: photos or a PDF of a past paper, a clock, marking and the old ones, without the PC.
Rules in `PaperRules.kt`, shared with the PC through `core/paper_cases.json`: change both sides together. Pages, answers and marks stay in
the app's private storage; a linked PC is told marks and topics only. The camera app may write one file, through `PaperShot`.

## So the app never asks for the address
Put your PC's Tailscale address in a one-line file and rebuild; the app then connects by itself the
first time it opens (no typing, and no key when the phone is on the same Tailscale account). The file
is git-ignored, so your address stays out of the public repository. In PowerShell (adjust the folder if
yours differs):

    New-Item -ItemType Directory -Force "$env:USERPROFILE\Jarvis\android\app\src\main\assets" | Out-Null
    Set-Content -NoNewline "$env:USERPROFILE\Jarvis\android\app\src\main\assets\default_address.txt" "100.64.0.1:8000"

Then **Run ▶** in Android Studio again. (Use your PC's name from the Tailscale app, e.g.
`my-pc.example.ts.net:8000`, if you'd rather not depend on the number.)

## Staying connected
The PC remembers paired phones across restarts, and the app reconnects by itself with backoff. It
keeps the link while the PC is on, awake and running Jarvis (Jarvis keeps a mains-powered PC awake
while a phone is connected). If the app says "The PC no longer knows this phone", press Remote
Control on the PC and enter the new key: the address is kept.

## On its own, without the PC (Mark C)
With a Gemini key on the phone, Jarvis answers here whenever the PC can't be reached, and hands back to the PC when it is
on. On the connect screen or in **PROTOCOLS → Phone brain**:
1. Press **Get a key** (Google AI Studio, free tier available), copy the key, paste it and press **Save**. Or, if your PC already
   syncs with an encrypted `secrets.enc`, enter the sync passphrase instead and the phone fetches the key and memory by itself.
2. Talk with the microphone button, or type. *Always answer on this phone* keeps it in this mode even while the PC is on.

What to know:
- **The key** is encrypted with a key held by Android's Keystore, sent only to Google in a request header, and never shared with
  the PC, the repository or a build. **Remove key** deletes it. CI refuses a build that contains something shaped like one.
- **Rules first**: clear commands that are typed, or sent from a widget or trigger, run at once without Gemini (`CommandRules.kt`: timers, alarms,
  volume, media, torch, Do Not Disturb, AC, open an app, sums, conversions, time). They pass the same cases as the PC's rules.
- **Spoken commands** (Android 13+, *Quick spoken commands* in PROTOCOLS): the first sentence after "Hey Jarvis" is also heard by Android's
  on-device speech recognition. A clear command that shows for itself runs by rule and Gemini never gets the sentence; you hear two short
  notes. Everything else goes to Gemini with nothing lost (`FirstWords.kt`, `QuickEar.kt`). Without that recogniser, all speech goes to Gemini.
- **Turns**: a finished sentence is passed on quickly, an unfinished one ("open Spotify and...") gets more time, a reply
  waits while you are speaking, and speaking over Jarvis silences it. No second speech recogniser runs for this, and
  with *Save mobile data* on nothing is sent between sentences (`TurnTaking.kt`).
- **When Gemini can't be reached** Jarvis says why in the phone's built-in voice, because its own comes from Gemini. Spoken commands still run
  then (timers, reminders, "what's my battery", "call mum") and are answered in that voice.
- **"Hey Jarvis"** is recognised on the phone (openWakeWord, about 4 MB downloaded once from its GitHub release; the model is licensed CC BY-NC-SA).
  Nothing is sent until it hears the phrase.
- **Memory**: facts and the conversation go to the PC the next time the two are linked, and the PC's memory comes back; while linked, changes on the PC follow within a minute.
  "What Jarvis remembers" (PROTOCOLS > Phone brain, or "show me what you remember about …") lists it all: search it, see where a
  fact came from and what it was before, correct it or forget it (MemoryPage.kt). It works with every PC off. The change waits for the
  next PC that links up, and that PC's sync takes it to the others; the phone itself only reads the sync copy.
- **Asks first**: calls, texts, WhatsApp and replies always wait for your yes. After Jarvis has read a message, notification, web page
  or screen, other actions wait too until you speak or type again.
- **Your day** (Mark CVII): "what's on tomorrow?", "put lunch with Sam on Friday at 1", "will it rain?", "show me my day". The calendar is
  the one already on the phone (allow *Calendar* in PROTOCOLS); the weather is from Open-Meteo, for a position rounded to about a kilometre.
- **Reminders** for any date, once or repeating. They are notifications (allow *Notifications*). Reminders set on the PC show here too.
- **Reminders at a place**: "remind me to buy milk when I leave work", "when I get home, tell me to call Mum", "every time I leave
  the house…", or just "when I leave" for where you are now. Say "this is home" or "this is work" once when you are there; a reminder
  asked for earlier waits for that. The first one asks for the location, *all the time*. Android's own geofencing does the watching,
  which can be half an hour late, so Jarvis also looks when the phone changes Wi-Fi, lights up or starts moving, at most every
  four minutes and not while it lies still (`PlaceWatch.kt`). Expect a few minutes. Places stay on this phone: not in Jarvis's memory, on the PC or in
  the sync. The rules are in `Places.kt`. Said to a linked PC, the reminder is set here too, once, and the PC keeps no copy
  (`PlaceActions.kt`, `plugins/_phone_places.py`). Places that older versions kept in the synced memory are offered to you once,
  to move onto the phone only; "move my saved places to my phone" on the PC does the same.
- **Shopping lists** are the PC's own: what you add or tick off on the phone reaches the PC at the next link, and the other way round.
- **Photos**: "what does my last screenshot say?" sends that one picture to Gemini.
- **Looking together**: "look at this", or LOOK on the CORE tab, opens the camera. Point it and talk. Pictures go to Gemini
  only while you speak or ask, none are kept unless you press KEEP, and the camera is off as soon as the page is gone.
- **"Where were we?"** with the PC off reads its last conversation (half an hour at most) from the encrypted sync copy; needs the sync passphrase.
- **Home routines** go on without a PC: at their times this phone does the AC, remote, do not disturb, ringer, alarm and volume steps, and
  lists what needs the PC in a notification. "Goodnight" works by voice too. It never repeats what a PC did, or puts the AC on late.
  The switch and the list are in PROTOCOLS → *Home routines* (`Routines.kt`, `RoutineBook.kt`).
- **Lecture and meeting notes**: "take notes of this lecture", then STOP or "stop taking notes". Meanwhile the microphone is the recording's alone
  (`Lecture.active`), and the link's notification is a red recording sign with STOP. The sound is written to this app's private storage first and
  becomes words with Android's on-device recognition, piece by piece. A phone without it says so and sends the sound to Gemini after the end; if it breaks
  off half-way, nothing is sent before you say so. The sound is then deleted (say "keep the sound" for a copy in Download/Jarvis), the notes are made with
  your key, and a linked PC files them in *Lectures and meetings* (`POST /api/lecture`). A recording Android cuts short is finished later (`Lecture.kt`).
- **Focus time**: "focus for 50 minutes", the *Focus 60* button or tile. Only calls, alarms, your own Jarvis reminders and the people you name
  ("let Sarah through", "always let Mum through when I focus") make a sound; a notification and the widget show how long is left. At the end it says what
  you missed and offers a break; "stop focus" or its Stop button ends it at once. The quiet is a Do Not Disturb rule of Jarvis's own ("Jarvis focus time"
  in Android's settings), so your ringer, your own Do Not Disturb and your bedtime are never changed. A linked PC joins in, whichever side it was
  started or stopped on. Needs notification access (`Focus.kt`, `plugins/focus_guard.py`).
- **Quizzes**: "quiz me on my last lecture", or on a chapter the PC carried over ("put chapter 3 on my phone for a quiz", said to the PC), by voice or
  in *Quizzes from your notes* (`QuizActivity.kt`). The questions are made with your key and checked against the text; questions and answers are never
  stored, and the text goes over the direct link, not through the sync. Topics and revision dates are the PC's, and marks made here wait until a PC has
  counted them (`Study.kt`, `StudyRules.kt`, `plugins/_study_phone.py`). The rules both sides follow are tested with `core/study_cases.json`.
- **Not from here**: PC files and apps, and email. Jarvis offers to leave those for the PC.

## More it can do (asked on the PC or through the phone)
Read and reply to WhatsApp/Telegram/Messages notifications, read your texts and call log, announce a ringing
call ("answer it" / "decline it"), open apps and links, Bluetooth/Wi-Fi pages, volume, flashlight, timers and
alarms, media keys, navigation, where the phone is, Do Not Disturb, and — with the optional accessibility
switch — press WhatsApp's Send, take a screenshot, lock the phone. Each needs the matching clearance in
PROTOCOLS to show GRANTED.

## Outside the app (Mark LXIX)
- **Adding them**: PROTOCOLS → *Home Screen & tiles* places the widgets and the tiles for you (Android asks once for each).
- **HUD widget**: voice and link state, what's next (reminders, and the calendar once it is allowed), the last answer (tap it
  for the digest), what is playing here or on the PC with play and pause,
  missions, the PC's Mark and battery, and four buttons. Make it taller for more lines and a second row of
  buttons. Choose the eight buttons in the same panel.
- **Small widget**: tap to talk, plus TYPE, or STOP while it is listening.
- **Quick Settings tiles**: pencil in the pull-down panel → drag in *Jarvis*, *Ask Jarvis* (type to it over any
  app), *Focus 60*, *AC* and *Desk mic*.
- **Lock screen**: the Jarvis notification has an **Ask** box (type a command without opening the app), Talk and
  Focus 60, or Mute and Stop while listening. Answers to anything started outside the app come back as a notification.
- **While the phone is locked** only harmless things run from a button, tile, widget or the Ask box: timers and reminders,
  music, sound, torch, lights, the AC, sums and the time. Everything else, and the assistant button, asks for an unlock
  first. Loosen it with PROTOCOLS → *Display & lock screen* → *Ask for an unlock*. Whether replies can be read on the lock
  screen follows Android's own setting for sensitive notifications. A paired watch and your voice ("Hey Jarvis") are not
  held back. The rules are in `Locked.kt`.
- **"Hey Jarvis" on a locked phone** follows the same line: anyone may set a timer or ask a general question; the rest needs
  the unlock, after which Jarvis does what was asked. A talk that begins on a locked phone is given no memory and no
  earlier conversation. PROTOCOLS → *Personal requests by voice while locked* can loosen it to **My voice** or **Anyone**.
  My voice compares two or three seconds of speech with a profile made from three sentences. In a test with 66 recorded people about 1 in
  1000 others passed and the owner was turned away 1 time in 5 to 1 in 10, so it is a convenience and not a lock: a recording
  or a copy of your voice passes. The profile (512 numbers, encrypted) never leaves the phone, and the 28 MB model is
  fetched when you first teach it. Linked to a PC, the phone tells it that it is locked and the PC refuses (`core/guest_guard.py`);
  there "My voice" uses the PC's own voice profile. What a locked phone hears goes to a separate conversation on the PC that
  knows nothing personal; the unlock, or something typed, brings yours back where it was. `VoiceLock.kt`, `VoicePrint.kt`.
- **Text size**: Compact, Standard or Large, in the same panel.
- **Battery**: animations stop when the screen is off or the app is hidden, the PC sends its status only to a phone somebody
  is looking at, a missing PC is looked for less often (and at once when the screen or the network comes back), and the wake
  phrase model runs only when there is sound. The rules are in `Power.kt`. Ask "how much battery do you use on my phone?"
  (or see SYSTEMS → *This phone*): it measures the drop with the screen off, with and without Jarvis listening.
- **Smartwatch**: those answers are ordinary notifications, so a paired watch mirrors them; on Wear OS the Ask box
  takes your voice. PROTOCOLS → *Replies to lock screen & watch* sends every answer there while the app is closed.
- **"What did I miss?"** (typed or spoken, without the PC): missed calls first, then people, then the rest, in a few
  sentences. With the PC linked, the PC reads the same list, without the private ones, and sums it up. What you have read or cleared isn't repeated. "What did I miss on WhatsApp?" keeps to one app.
- **"Reply to Sarah that I'm on my way"**: goes through the notification's own Reply button after your yes. The question names
  the person or the group and the app. If two people match, Jarvis asks which one. Needs Notification access.
- **One-time codes and bank messages** are never read out, remembered or sent to the PC. Jarvis only says that there were
  some. It goes by wording, so a message that merely looks like one may be left out too. The rules are in `Missed.kt`.
- **Notification digest**: SYSTEMS → *Signal intercepts*, a notification with *Brief me* / *Clear*, and the PC can
  ask for it ("what's on my phone?"). Needs Notification access.
- **Noticing what you ask for regularly** (`Noticed.kt`, `NoticedBook.kt`): what you ask the phone itself for at the same time again and
  again. It offers once, in a silent notification, to do it by itself; a yes makes an automation. The notes stay in the app's storage.
  Only a hash and a time of day saying "offered" or "turned down" reach your PC and, encrypted, the sync, so no device offers it twice.
  "What have you noticed about me?", "forget the one about…", "stop noticing"; the switch is in PROTOCOLS → *Voice protocols*.
- **Automation triggers**: PROTOCOLS → *Automation triggers*. At a time ("weekdays 07:30" → "Show me my day") or on
  arriving at / leaving a place ("arrive home" → "Turn the AC on"; the place is where the phone is when you arm it).
  Or tell Jarvis on the PC: "when I get home, turn on the AC". Place triggers want *Location all the time*; exact
  times want *Alarms on the minute* (both in PROTOCOLS). They use Android's own location service, no Google Play.
- **App shortcuts**: long-press the Jarvis icon for Talk, Focus 60, My day and the digest.

## Easier to read and use
Follows the phone's own accessibility settings, with nothing to switch on in the app (`Access.kt`):
- **Large system text**: rows fold onto more lines instead of cutting words, and CORE scrolls once it no longer fits. A waiting
  authorisation is always scrolled into view. The tab names and the words inside gauges grow as far as their space allows.
- **TalkBack**: every control has a name, a settings row is one switch, panel titles are headings to jump between, and gauges and
  the link drawing say what they show. Text appears at once instead of decoding. An authorisation is announced straight away;
  Jarvis's answers only while its own voice is off, so the two never talk over each other.
- **Remove animations**: nothing turns, sweeps or drifts. The gauges and the voice level still change.
- **Touch**: every control is at least 48 dp, and a slipping thumb on a press-and-hold no longer scrolls the page.

New rows: use `hrow()`, which folds by itself. New drawn views: set a `contentDescription`, or `Access.mute()` if it only
decorates, and advance their clock with `drift(dt)`.

## Check yourself

PROTOCOLS, **Check yourself** (or say "check yourself" when the phone is on its own). It tries the link, the Gemini key,
the memory copy, microphone and speaker (a beep it listens for), permissions, calendar, contacts, widgets, the infrared
sender and updates, then asks a few questions only you can answer. Nothing is sent to the AC without a yes. *Copy the
report* gives a text without names, keys or addresses. "Check yourself" on the PC includes the phone's list
(`SelfCheck.kt`, `SelfCheckActivity.kt`, `core/check_yourself.py`).

## What it does *not* do yet (so you aren't surprised)
- Built-in codes for specific AC brands (for now you paste your AC's codes once: plugins/aircon.py), and controlling other apps beyond the above.
- Without a Gemini key on the phone, the PC has to be on and running Jarvis (hub mode keeps it that way).

## Build and run (about 10 minutes)
1. Update Jarvis on the PC (**v1.8** adds the pairing endpoint this app uses).
2. Open Android Studio → **Open** → choose this `android` folder (it includes the Gradle wrapper, which
   downloads Gradle 8.9 on first sync). Let Gradle sync; accept any SDK
   download prompts (Android 15 / API 35). If it offers to update the Android Gradle Plugin, accept.
3. On the OnePlus: Settings → About → tap **Build number** 7 times → Developer options → **USB
   debugging** (or **Wireless debugging**). Connect it and pick it in Android Studio's device list.
4. Press **Run ▶**. The app opens on the connect screen.
5. Tailscale **on** on the phone. In the app type the PC's Tailscale address (`100.x.x.x:8000`) and press
   **CONNECT**. No key is needed when the phone is on the same Tailscale account as the PC. If the PC
   asks for one (another account, or that setting is off), press **Remote Control** in Jarvis and type
   the 8-character key shown there, or paste the whole QR link into the address box.
6. Say or type "what time is it". Check the log fills in and the phone speaks.
7. Make it the assistant: Settings → Apps → Default apps → **Digital assistant app** → **Jarvis** (the
   app's menu key also opens a shortcut to this). Allow the microphone when asked. Then long-press power.

## If something doesn't work
Paste me what you see. Useful: the red lines in Android Studio's **Build** and **Logcat** (filter
`app.jarvis`) tabs, and what the PC log says after pressing CONNECT. Likely first-run snags: a Gradle/AGP
version nudge (accept the update), Jarvis not listed as an assistant (the phone needs
`BIND_VOICE_INTERACTION` services to be installed and the app opened once), and the microphone permission.

## Checked without a phone
GitHub Actions builds the APK and runs the unit tests (`ProtocolTest`, `FareParseTest`, `SpeechGateTest`,
`UpdaterTest`, `SoloTest`, `GeminiTalkTest`, `CommandRulesTest`, `FirstWordsTest`, `SyncVaultTest`) on every change. The screens and the assistant registration have **not** been run on a phone:
that needs your phone.
