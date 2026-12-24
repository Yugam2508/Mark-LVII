# Fifteen minutes with the real thing

Everything was built and tested on a computer without your microphone, phone, accounts or AC. These are the steps only you
can do, the most important first, so stop whenever you like. Update the PC ("update yourself") and the phone (PROTOCOLS,
System update) before you start.

**Easiest: say "walk me through the setup" on the PC** (or Ctrl+K, *Walk me through*). Jarvis takes you through the setup and the
steps below one at a time, remembers where you stopped, and gives you one report at the end to paste to Claude.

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

**For whoever builds next:** the guided version of these steps is `STEPS` in `core/first_day.py`, so change both. if a check can tell whether something works, add it to the self-check (`core/check_yourself.py`,
`SelfCheck.kt`). Put finer points in `MORE_TO_TRY.md`. A line belongs here only if a person must do it and it matters more than
one that is here already, which it then replaces.
