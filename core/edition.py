"""
core/edition.py — which release of this fork is running, and what changed.

RELEASES ARE NUMBERED BY MARK. Fatih's project counts its generations in Roman
numerals (Mark LVII); this fork now does too, instead of v1.x: every update
bumps the Mark — LVIII, LIX, LX… — and says so in the header ("MARK LVIII ·
YUGAM EDITION"), the status bar, the WHAT'S NEW panel that opens once after each
update (and when the header label is clicked), and to the assistant itself
through plugins/about_jarvis.py, so "what's new?" has a real answer.

To release: put a few bullets in changes/<name>.md and leave this file alone. When
the pull request is merged, core/changes.py raises MARK_NUMBER, sets DATE and adds
the entry at the top of CHANGELOG (see changes/README.md). (Entries before Mark
LVIII keep their old "1.x" numbers.)
"""
from __future__ import annotations


def roman(n: int) -> str:
    """61 -> 'LXI'."""
    out = ""
    for value, sym in ((1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"),
                       (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while n >= value:
            out += sym
            n -= value
    return out


MARK_NUMBER = 203                     # <- raised by core/changes.py after each merge
MARK = roman(MARK_NUMBER)             # "LXXXVIII"
VERSION = MARK                        # what "have I seen this release?" compares
DATE = "2026-12-24"

CHANGELOG = [
    {"version": "CCIII", "date": "2026-12-24", "items": [
        "On the day of a flight or train, Jarvis follows delays, gate changes and cancellations from the airline's emails and its app's notifications, tells you, and works out again when to leave",
        "Ask \"is my flight on time?\" or \"which gate?\" from about a day before",
        "A message that may not really be from the airline is told as unconfirmed and never moves your leave-by time. Switch it off under TRAVEL ADVISOR",
    ]},
    {"version": "CCII", "date": "2026-12-24", "items": [
        "Say \"walk me through the setup\" on the PC, or pick it under Ctrl+K: Jarvis takes you through setting up and testing this PC and your phone, one step at a time. What he can see is done already is left out, and he goes on by himself when your phone links or a key is in",
        "You can skip a step, close Jarvis and carry on another day. Steps that need a restart continue once he is open again",
        "At the end there is one report to paste to Claude: what failed, what you said about it, and which tool went wrong at that moment, without names, keys or addresses",
        "After an update, \"try the failed ones again\" repeats only those. \"Let's test the big screen\" goes through more things to try, by topic",
        "A photo shared from the phone through the hub no longer gets lost when Windows holds a file for a moment",
    ]},
    {"version": "CCI", "date": "2026-12-24", "items": [
        "The guides now live in one place: the front page on GitHub says how to install Jarvis on a PC, a phone or a hub and links the rest, with a full list of what you can say",
        "Each release now has its own page with the phone app, the installers and what changed",
    ]},
    {"version": "CC", "date": "2026-12-24", "items": [
        "Reminders, briefings and typed questions no longer get lost when the connection to Gemini drops or is renewed (about every ten minutes): Jarvis asks again on the next connection, and says a reminder word for word if there is no model",
        "Two PCs: one that stayed on now hears what you said on the other, so \"where were we?\" works on either, also when one of them just made a remark by itself",
        "Check-ins back off when nobody answers, instead of talking to an empty room all day",
        "A one-off reminder that fell due while the PC was off is said when it is back, with the time it was due",
        "\"Wake me up tomorrow at 7\", said during the day, means 7 in the morning again (it was set for 7 in the evening), on the PC and the phone",
        "A used-up Gemini quota is called that, not a billing problem",
        "Whole simulated days (two PCs, hub, phone, outages, restarts) now run as a test on every change",
        "When the voice quota runs out and the backup model fails too, a reminder is still said in its own words, and a question is asked again once the voice is back.",
        "A reminder that came up while you were away from the PC is mentioned once more when you're back",
        "When Google's voice service is overloaded, reminders and simple commands go on with the backup instead of waiting until it recovers, and the \"can't connect\" warning no longer comes back every two minutes",
        "With the backup voice, a reminder no longer goes missing when it comes up just as Jarvis says it is using the backup",
        "An answer or reminder in the same words as an earlier one is shown again; it could be missing on screen",
    ]},
    {"version": "CXCIX", "date": "2026-12-24", "items": [
        "\"Tell me about Priya before I see her\" works on the phone without a PC: how you know her, what was last talked about, promises both ways, birthday, gift ideas",
        "Tell the phone about a promise, a birthday, a gift idea or a catch-up, and your PCs know it the next time the phone links up with one",
        "\"What's my day\" on the phone names birthdays coming up this week and promises that are due",
        "\"Forget everything about ...\" on the phone asks first, then removes it there and on your PCs",
        "Your PCs don't have to be updated at the same time: promises, birthdays and gift ideas stay in OneDrive until every PC is ready, and only then move into the encrypted memory",
        "Closing the memory list on the PC while it was still being checked could, rarely, crash Jarvis: fixed",
    ]},
    {"version": "CXCVIII", "date": "2026-12-24", "items": [
        "Say \"it's pronounced shiv-awn\" or \"no, I said Siobhan\" once: Jarvis then says and recognises that name, place or word properly on every PC and the phone, with his own voice and the backup voices",
        "The backup voices sound alike on every device: British, and a man or a woman like the voice you chose",
        "Fixed: numbers and symbols in many English sentences were read out raw by the backup voices",
    ]},
    {"version": "CXCVII", "date": "2026-12-24", "items": [
        "A locked phone linked to the PC now gets a conversation of its own there, which knows nothing about you. After the unlock Jarvis goes on with yours and does what was asked",
    ]},
    {"version": "CXCVI", "date": "2026-12-24", "items": [
        "Lecture notes recorded on the phone reach your PC when the phone is linked to a Raspberry Pi hub, even if the PC is turned on weeks later.",
        "\"Carry on on my phone\" and \"carry on at my PC\" work while the phone is linked to the hub. The other side knows what was just said.",
    ]},
    {"version": "CXCV", "date": "2026-12-24", "items": [
        "Focus time now covers your phone and PC together: say \"focus for 50 minutes\" on either, and only calls, alarms, your Jarvis reminders and the people you name make a sound on the phone, while Jarvis's own alerts on the PC wait",
        "It works on the phone without the PC too, from the Focus 60 button, tile or your voice, with the time left in a notification and on the widget",
        "\"Let Sarah through\" lets someone's messages sound this time; \"always let Mum through when I focus\" does it every time",
        "\"Stop focus\" ends it at once on both. Your ringer, your own Do Not Disturb and your bedtime are never changed, and a restart of the phone or the PC doesn't lose the session or leave the phone quiet",
        "At the end Jarvis says briefly what you missed and offers a break, then another round",
        "Study blocks on the PC make the phone quiet as well, and it is itself again in the breaks",
    ]},
    {"version": "CXCIV", "date": "2026-12-24", "items": [
        "Phone app: look at things together. Say \"look at this\" or press LOOK, point the camera and talk: \"what is this?\", \"read that sign\", \"how do I fix this?\". It works without the PC.",
        "What the camera sees can become a reminder, note, calendar event or shopping item. Jarvis shows you exactly what he would write and waits for your yes. For a contact, he opens your contacts page filled in, and you press Save.",
        "The camera runs only while its page is open, says CAMERA ON, and goes off by itself after three quiet minutes. Pictures go to Gemini only while you talk or ask, and none are kept unless you press KEEP.",
    ]},
    {"version": "CXCIII", "date": "2026-12-24", "items": [
        "A study block and a practice paper at the same time no longer leave Jarvis stuck in study mode, holding back your alerts; and alerts keep waiting if Jarvis restarts in the middle of a paper",
    ]},
    {"version": "CXCII", "date": "2026-12-24", "items": [
        "\"Quiz me on my last lecture\" works on the phone alone, by voice or on a quiz screen of its own (\"open my quizzes\")",
        "Say \"put chapter 3 on my phone for a quiz\" to the PC and the phone can ask about it anywhere; the text goes straight to the phone, never through the sync",
        "Weak topics and revision dates are the same on the PC and the phone: what you get wrong on the phone comes back on the PC too",
    ]},
    {"version": "CXCI", "date": "2026-12-24", "items": [
        "A locked phone linked to the PC now gets a conversation of its own there, which knows nothing about you. After the unlock Jarvis goes on with yours and does what was asked",
    ]},
    {"version": "CXC", "date": "2026-12-24", "items": [
        "\"Send this page to my phone\", or on the phone \"open what I had on my PC\": the web page or document you have open opens on the other device",
        "\"Send what I copied to my phone\" and \"get what I copied on my phone\" put it on the other clipboard. The text is never shown, saved or read by the AI, and it stays out of the clipboard history",
        "\"Open the photo I just took on my PC\" brings the newest photo over and opens it",
        "Text that a password manager copies no longer shows up in Jarvis's clipboard panel or its list of what you copied",
    ]},
    {"version": "CLXXXIX", "date": "2026-12-24", "items": [
        "Typing \"stop taking notes\" while the PC is still writing down a lecture no longer loses the last part of it.",
        "Reminders wait while Jarvis is taking notes, taking dictation or interpreting, instead of being said when nobody would hear them.",
        "Moving the home to a new hub leaves routines that open your own apps or use your screen on the PC they belong to.",
        "A command from a guest or a phone automation is no longer counted as one of your habits.",
    ]},
    {"version": "CLXXXVIII", "date": "2026-12-24", "items": [
        "Write an essay, report or paper together: \"let's write my essay on…\". You talk it through section by section, Jarvis keeps the outline and draft in a file, reads parts back and changes them as you say (\"make that paragraph shorter\", \"undo that\")",
        "Your own wording stays, and any sentence Jarvis added is marked until you accept it",
        "\"Which of my papers backs that up?\" suggests only papers you saved, with the passage and page. A sentence without a source is marked. \"Give me a Word version\" adds the reference list",
    ]},
    {"version": "CLXXXVII", "date": "2026-12-24", "items": [
        "Practice papers: drop a past paper on Jarvis and say \"let's do this paper\". He runs the clock, gives a hint only when you ask, and marks it when you hand in photos or typed answers",
        "He uses the mark scheme when there is one and otherwise says that the marking is his own, and he names the marks he isn't sure of",
        "Topics that went badly in a paper join your weak topics and the next revision plan",
    ]},
    {"version": "CLXXXVI", "date": "2026-12-24", "items": [
        "\"Put my trip together from my emails\": Jarvis reads your booking emails and the tickets attached to them and makes one plan of flights, trains, hotels and tickets, after a yes on one card. They go on your calendar too, and \"undo that\" takes it all away.",
        "\"When's my flight?\", \"where am I staying?\" and \"show me my trip plan\" work without internet, on the PC and on the phone. Times are what the clock at each place shows, with the time at home beside them.",
        "A changed flight time or a cancelled hotel in a later email is shown before anything moves.",
        "\"Time to leave\" counts from your hotel while you are travelling, in the time there, and no longer gives advice for events in another country.",
    ]},
    {"version": "CLXXXV", "date": "2026-12-24", "items": [
        "\"Brief me on the big screen\": Jarvis talks you through your day, the research brief, a mission or the situation, with one full-size picture for each part that comes up as he gets to it",
        "\"Show me ...\" puts a map with the route, a chart, a page of a paper or a photo up full size",
        "\"Stop\", \"go on\", \"go back\" and \"tell me more about that\" work at any moment, and so do the arrow keys",
        "Names, subjects, message text and amounts of money stay off the big screen unless you ask for them there",
        "The words on the big screen now appear as Jarvis says them, not before",
    ]},
    {"version": "CLXXXIV", "date": "2026-12-24", "items": [
        "Working through a problem now covers vectors and matrices: Jarvis checks cross products, matrix products, determinants, inverses, row operations and eigenvectors step by step, and names the entry and the slip",
        "Vectors and matrices are drawn like in a textbook, with arrows, columns and brackets",
        "With a proof, Jarvis says that he can only comment on it: he can show that a line is false, never that the proof is right",
        "Fixed: in a system of equations, a right answer of 0 could be called wrong",
    ]},
    {"version": "CLXXXIII", "date": "2026-12-24", "items": [
        "Ask \"tell me about Priya before I see her\": how you know each other, what you last talked about, what either of you promised or owes, her birthday and your gift ideas, in one answer",
        "Jarvis keeps gift ideas for people, with or without a birthday, and won't suggest what you already gave",
        "\"I called Aarav yesterday\", said in passing, counts for someone you wanted to stay in touch with",
        "Promises, birthdays, gift ideas, loans and who to keep in touch with move from readable OneDrive files into the encrypted memory once your sync has a passphrase. \"Forget everything about ...\" now covers them and your meeting notes too",
    ]},
    {"version": "CLXXXII", "date": "2026-12-24", "items": [
        "While your phone is linked to the hub (the desktop or a Raspberry Pi), your other PCs can use it too: read its messages, call and text with it, see its photos, and send files both ways. Calls and texts still ask first, on the PC you're at.",
        "With a Raspberry Pi as the hub, what you share from the phone goes to the PC you're using, or waits up to a week until one is on.",
    ]},
    {"version": "CLXXXI", "date": "2026-12-24", "items": [
        "A trigger on your phone (\"when I leave work, text Mum\") no longer pushes away a question your PC is asking you, and your spoken yes never counts for the trigger's question: that one waits its turn and needs a press",
        "A trigger waits until Jarvis has finished answering you, and what it does no longer counts as one of your own habits",
        "Pressing yes on the phone counts only for the message you were shown, also when two have the same title",
    ]},
    {"version": "CLXXX", "date": "2026-12-24", "items": [
        "**On the move.** Say \"driving mode\", \"I'm going for a run\" or \"on the move\" and the phone goes hands-free: messages from people are read out over quieter music, answers get shorter, and four very large buttons fill the screen.",
        "\"What did they say?\" repeats the last message, \"reply that I'm on my way\" answers it after your yes, and \"when should I leave?\" works out the trip to your next event. It also tells you ten minutes before you have to go.",
        "It offers itself with one quiet notification when headphones or your car connect away from Wi-Fi. You can choose \"always\" or \"not with this\" for each one. It ends when they disconnect, or after four hours.",
        "It keeps quiet during calls, while you or Jarvis are talking, and in Do Not Disturb. Without headphones it only says who wrote, not what.",
        "Your voice stops a read-out at once when you wear headphones. It goes on reading with the phone locked in your pocket. Starting it, hearing a message again and replying by voice follow your setting for a locked phone, so choose \"My voice\" in PROTOCOLS to do all of it hands-free.",
        "**Quick notes on the phone.** \"Take a note: …\" keeps your exact words, and they reach the notes on your PC by themselves.",
    ]},
    {"version": "CLXXIX", "date": "2026-12-24", "items": [
        "\"Clear my afternoon\" and \"I'm on a call, give me some minutes\" work right away, also with the small offline model. Clearing still shows you what would move and asks first",
    ]},
    {"version": "CLXXVIII", "date": "2026-12-24", "items": [
        "The phone app notices by itself what you ask it for at the same time again and again, and offers once to do it for you. The offer lists exactly what it would do; nothing happens without your yes",
        "Ask the phone \"what have you noticed about me?\", or say \"stop noticing\". Its notes stay on the phone, and yours on the PC stay on the PC",
        "Something you were offered or turned down on one device isn't offered again on another. Only that much is shared, encrypted",
    ]},
    {"version": "CLXXVII", "date": "2026-12-24", "items": [
        "\"Take notes of this lecture\" works on the phone alone, without the PC: it records with the screen off, then writes a summary, key points, formulas and to-dos",
        "A red line in the notifications, on the lock screen and in the app shows that the phone is recording, with a STOP button",
        "The phone turns the sound into words itself and deletes it; it says so beforehand, or asks you, when Gemini would have to do it",
        "Notes made on the phone land in \"Lectures and meetings\" on the PC, where search and the study coach find them",
    ]},
    {"version": "CLXXVI", "date": "2026-12-24", "items": [
        "\"Goodnight\" always runs your goodnight routine, on the PC and on the phone, also when Jarvis answers with the small offline model. It used to be possible for Jarvis to take it as \"close yourself\"",
        "Jarvis closes by itself only when you say so (\"shut yourself down\", \"goodbye\"). If it only thinks you are finished, it asks first",
        "Switching a PC off after a game download, or your other PC from this one, also waits for your yes unless you asked for it yourself",
    ]},
    {"version": "CLXXV", "date": "2026-12-24", "items": [
        "The big screen: say \"show me the big screen\" (or Ctrl+Shift+B) and Jarvis fills a monitor with a living core that listens, thinks and speaks with you. With two monitors it takes the one you're not using, or the one you name",
        "Panels for today, home, running tasks, research and music slide in beside it when Jarvis talks about them or something happens, and leave again. \"Show my tasks on the big screen\" keeps one up; click a panel to send it away",
        "It only opens when you ask, never sits on top of your other windows, slows down when nobody is there, and stands still when Windows' animation effects are off",
        "The situation report tells you when to leave again, and a deadline that has passed no longer counts as a red alert",
    ]},
    {"version": "CLXXIV", "date": "2026-12-24", "items": [
        "Phone: an automation that goes off while Jarvis asks you \"send this?\" can no longer take that question's place, so your \"yes\" is never used for a different message. Its own question waits, and needs a press",
        "Phone: when you ask for two messages at once, the second question now stays on the screen and the lock screen instead of disappearing",
        "Phone: the PC's question and the phone's own can both wait, one after the other, and a question asked while the app was closed is there when you open it",
        "Phone: \"turn on do not disturb\" no longer cancels a question that is waiting",
        "Phone: reminders at a place come within minutes of leaving or arriving; Android alone could take half an hour",
    ]},
    {"version": "CLXXIII", "date": "2026-12-24", "items": [
        "\"Volume to 30\" and \"brightness to max\" also work when a small local model puts the number in the wrong place or picks the neighbouring tool",
    ]},
    {"version": "CLXXII", "date": "2026-12-23", "items": [
        "Say \"let's read the second one\" and Jarvis goes through a paper from your reading list with you, section by section; \"next\", \"go back\" and \"skip to the results\" work, and it carries on where you stopped, even another day",
        "Ask about the paper as you go: the answer comes with its page, and Jarvis says so when the paper doesn't tell",
        "\"Explain equation 3\" shows the equation exactly as printed and goes through it term by term",
        "\"Keep that\" saves a point with its page in the paper's note, where your literature reviews find it too",
    ]},
    {"version": "CLXXI", "date": "2026-12-23", "items": [
        "The hub can run on a Raspberry Pi without a screen: home page, routines, AC plans, presence, reminders and sync. One line installs it, it starts at boot, restarts itself and updates itself at night",
        "The home moves from one hub to another in one step (\"this PC is my hub\", or `take-over` on the Pi). The old hub stops first, so nothing runs twice, and linked phones follow without pairing again",
        "The home page says plainly what a hub without a screen can't do. While the phone is linked to one, the phone answers by itself",
        "Reminders set on any of your PCs also reach the phone through the hub, so they ring when that PC is off",
    ]},
    {"version": "CLXX", "date": "2026-12-23", "items": [
        "\"Help me with this problem\": from the screen, a photo from your phone or a page of your files, Jarvis works through a physics, maths or options problem with you, with hints before answers",
        "Every step you say is checked by calculation, and \"check my working\" on a photo of your page names the exact line where a mistake crept in",
        "The working is drawn as proper formulas, and topics with mistakes join your weak topics",
    ]},
    {"version": "CLXIX", "date": "2026-12-23", "items": [
        "\"Check yourself\" on the phone also says who may ask for personal things while it is locked, and has you try it",
    ]},
    {"version": "CLXVIII", "date": "2026-12-23", "items": [
        "\"Interpret between me and her in Mandarin\": Jarvis says everything in the other language, out loud and on screen, both ways, until you say \"stop\". It works on the PC, and in the phone app without the PC",
        "While interpreting, what the other person says can only be translated. That conversation has no tools, no memory and nothing about you, and nothing said in it is kept",
        "On the phone, an Interpret button and a screen in two halves, so the person opposite can read their side",
        "The phone gets its microphone back after a call when it is working without the PC",
    ]},
    {"version": "CLXVII", "date": "2026-12-23", "items": [
        "Jarvis takes about a third less memory when it starts, because a screen-control library now loads only when something needs it",
        "What is read before every answer is a little shorter, and a check now stops it growing without anyone noticing",
    ]},
    {"version": "CLXVI", "date": "2026-12-23", "items": [
        "On a locked phone \"Hey Jarvis\" still sets timers, plays music and answers general questions for anyone, but messages, calendar, calls, sending and the PC now wait for an unlock. Unlock, and Jarvis carries on with what you asked",
        "PROTOCOLS > Display & lock screen > \"Personal requests by voice while locked\": choose \"Unlock first\" (the start), \"My voice\" (Jarvis learns yours; the profile stays on the phone) or \"Anyone\". Your voice keeps out people nearby, not a recording of you",
    ]},
    {"version": "CLXV", "date": "2026-12-23", "items": [
        "Jarvis notices what you ask for regularly, like the same apps every weekday morning or the AC every night, and offers once to do it for you. It shows exactly what it would do, and after a yes it makes an ordinary routine; \"yes, but at half past ten\" and \"yes, without Slack\" work too",
        "\"What have you noticed about me?\" lists the patterns with the reason for each. \"Forget the one about the AC\", \"forget all of that\" and \"stop noticing\" do what they say",
        "It learns only from what you ask Jarvis, never from watching the PC, and what it notes stays on that PC, out of the sync and the backups",
        "Routines that open apps or lock the screen stay on the PC they were made on, also when another computer is the hub",
    ]},
    {"version": "CLXIV", "date": "2026-12-23", "items": [
        "\"Take notes of this lecture\" (or meeting) now records on your PC and turns the sound into text there, so the room is no longer sent to Google. A red RECORDING bar with a STOP button stays on top of everything meanwhile",
        "The notes have a summary, key points, formulas, to-dos and things to look up. The to-dos come up as one card, and nothing is added before your yes",
        "Each lecture gets its own file with a link to the class in your calendar and every word that was said. Ask \"what did the lecturer say about entropy?\" later",
        "The sound is deleted once the notes are made, unless you keep it, and is never synced or backed up. If Jarvis is closed half-way, the notes are made the next time it runs",
    ]},
    {"version": "CLXIII", "date": "2026-12-23", "items": [
        "\"Goodnight\" that ends by switching this PC off is no longer reported as missed the next morning, and a timed routine can't run a second time when Jarvis restarts right after it.",
        "A subscription you cancelled is no longer offered for tracking when your inbox has a lot of payment emails.",
        "\"Check yourself\" says what is really wrong with Google: no internet, a sign-in that ran out, or a switched-off service. A calendar or email you chose to leave out no longer counts as broken.",
        "The note \"the hub doesn't answer\" goes away when the hub is back, also if the laptop restarted in between.",
    ]},
    {"version": "CLXII", "date": "2026-12-23", "items": [
        "\"Ask Claude Code to fix the failing test in my QuantJulia folder\" now works start to finish: I read the task back and wait for your yes, it works on a new git branch in a folder you've allowed, and I run the project's tests before and after.",
        "When it's done I say what changed and whether the tests pass, and put the diff on screen. \"Keep it\" commits it on that branch; \"undo that\" puts back exactly what it changed and leaves your own unsaved work alone.",
        "In a project, Claude Code can only read and edit files in that one folder. It can't push, merge, delete or run commands. The \"ask me to confirm\" switch is gone, because every change now needs your yes.",
        "I say so and don't start if Claude Code isn't installed, isn't signed in, or would charge an API key. If your plan runs out half-way and paid usage would begin, I stop it.",
        "Fixed: a Claude Code job that hung without printing anything was never stopped by its time limit, and one whose answer mentioned \"/login\" or \"usage limit\" was reported as failed.",
    ]},
    {"version": "CLXI", "date": "2026-12-23", "items": [
        "\"Quiz me on chapter 3\": questions out loud from your own notes, marked against the page they came from",
        "Topics that went badly in a quiz come back a few days later, and the morning briefing names them",
        "\"Plan my revision for the exam on the 12th\" fits sessions around your calendar and books them after one yes",
        "\"What should I study now?\" puts your weak topics, flashcards, exams and study time together",
        "Flashcards no longer count \"minus 5\" as right for \"5\", or \"not diffraction\" as right for \"diffraction\"",
    ]},
    {"version": "CLX", "date": "2026-12-23", "items": [
        "UNTESTED.md is now eight steps, about fifteen minutes in all, with the most important first",
        "\"Check yourself\" on the phone also looks at what Jarvis remembers there, whether notifications really arrive, and \"Hey Jarvis\" on a locked phone",
    ]},
    {"version": "CLIX", "date": "2026-12-23", "items": [
        "Say \"check yourself\" on the PC, or press Check yourself in the phone app's PROTOCOLS: Jarvis tries his microphone, speakers, key, sync, phone link, permissions, accounts and AC remote by himself, on the PC and the linked phone",
        "Where he needs you he asks one short question at a time, with buttons or by voice. Nothing goes to the AC without your yes",
        "At the end you get a plain list of what works and what doesn't, and a report without names, keys or addresses to copy",
    ]},
    {"version": "CLVIII", "date": "2026-12-23", "items": [
        "Backups no longer copy this PC's Google sign-in, or the prices and parcels Jarvis read from your email, to OneDrive",
    ]},
    {"version": "CLVII", "date": "2026-12-23", "items": [
        "The one-line update tries the new version before it finishes. If the packages can't be installed or it doesn't start, your old version comes back by itself, with your own changes where they were",
        "A file of yours with the same name as a new Jarvis file no longer stops the update. Yours is kept in config/set-aside",
        "Before an update, your settings and memory are copied to config/before-update, and the copy is removed after a week",
        "A command one computer passes to the hub is asked again when Windows drops the connection, and still done only once",
    ]},
    {"version": "CLVI", "date": "2026-12-23", "items": [
        "**Two messages from one request, on the PC too.** Ask for messages to Asha and Ben and both are asked about, one after the other. Before, the second question replaced the first without a word. The same goes for calls, deletions and anything else that needs your yes.",
    ]},
    {"version": "CLV", "date": "2026-12-23", "items": [
        "\"Remind me to buy milk when I leave work\" works when you say it to your PC too: it is set once, on your phone, and Jarvis tells you it is",
        "Places you save from the PC (\"this is home\", \"remember where I parked\") now stay on your phone. Jarvis offers once to move the ones saved earlier out of the synced memory; or say \"move my saved places to my phone\"",
    ]},
    {"version": "CLIV", "date": "2026-12-23", "items": [
        "Jarvis reads scanned PDFs and photos of notes in your folders, on the PC itself, free and without internet. It does this slowly in the background, and not on battery",
        "When an answer comes from a scan or photo, Jarvis says the text was recognised, because it can have mistakes",
        "\"Get ready to work offline\" installs the reader for scans (60 MB). Until then Windows' own reader is used, for printed text only",
    ]},
    {"version": "CLIII", "date": "2026-12-23", "items": [
        "\"Where's my parcel?\": Jarvis reads your shipping emails and says what waits to be collected, what comes when and what is late",
        "A parcel to collect can go on your errands after one yes, with the place, opening hours and last day",
        "Emails that ask money for a held parcel are marked as a likely trick. Jarvis never opens links from delivery emails and never pays",
    ]},
    {"version": "CLII", "date": "2026-12-23", "items": [
        "With no PC on, your phone now runs timed home routines, AC plans and AC timers by itself: it does the AC, remotes, do not disturb, ringer, alarm and volume steps, and shows what still needs the PC",
        "Nothing runs twice when the PC comes back, and the AC is never switched on late. The PC lists what the phone did",
        "\"Goodnight\" and your other home routines work by voice on the phone without the PC. The switch is in PROTOCOLS, Home routines",
    ]},
    {"version": "CLI", "date": "2026-12-23", "items": [
        "\"Put my memory back to how it was on Monday\": Jarvis shows what would come back, change or go, and waits for your yes. \"Bring back what I lost\" keeps everything newer. Either can be undone",
        "Daily backups are encrypted with your sync passphrase and opened again to prove they work. Old ones thin out: two weeks of all, then weekly, then monthly for about half a year. \"Do my backups work?\" checks them",
        "Fixed: the readable backups in OneDrive held your sync passphrase and phone topics. The older ones are encrypted by themselves after this update",
        "Fixed: a restored backup was undone by the next sync",
        "When another device drops or replaces many facts at once, a backup is made first and a card tells you. No backup, no change",
        "A damaged file in the synced copy is mended from your computers instead of stopping sync for good",
        "scrub-history first keeps the old history and Jarvis as he is now on your PC, encrypted and checked, and stops if that fails. Afterwards it says what GitHub still keeps, and gives you the text to ask GitHub to clear it",
        "New PC without a sync copy: python jarvis_sync.py restore --everything",
        "New: python jarvis_sync.py change-passphrase gives every device a new sync passphrase safely. The other PCs keep everything and ask for the new one. Worth doing once: OneDrive's recycle bin can keep the old readable backups for about 30 days",
    ]},
    {"version": "CL", "date": "2026-12-23", "items": [
        "When Google signs you out, blocks something or can't be reached, Jarvis says so in one sentence instead of going quiet or finding \"no email\", and offers to sign in again",
        "\"Sign in to Google again\" opens the browser. \"Sign in to Google for Drive\" adds a permission",
        "Google is asked only for what you switched on. Drive, Docs and Sheets start switched off",
        "A box left unticked while signing in no longer makes the whole sign-in fail, and an API that is switched off in Google Cloud is named right away",
        "The setup guide covers Google's new Personal type, which avoids being signed out every 7 days",
    ]},
    {"version": "CXLIX", "date": "2026-12-23", "items": [
        "**Two messages from one request.** Ask the phone to text Asha and Ben and it now asks about each in turn. Before, the second question pushed the first away, so only the last one could be sent.",
        "A second \"yes\" in the same breath only counts for the question you had seen, not for the next one.",
        "Typed questions on the phone are still answered after its clock has been moved back.",
    ]},
    {"version": "CXLVIII", "date": "2026-12-23", "items": [
        "\"Look for subscriptions in my email\": Jarvis lists subscriptions, free trials and unpaid bills from your receipts on one card, and keeps them only after your yes. He never pays or cancels anything",
        "\"What am I subscribed to and what does it cost?\" gives the total a month and a year",
        "A warning before a free trial ends or a subscription renews. One look a day for new ones is off until you switch it on in PLUGIN SETTINGS",
    ]},
    {"version": "CXLVII", "date": "2026-12-23", "items": [
        "Ask about your own notes, PDFs, Word files and slides, and Jarvis names the file and the page, slide or heading it found the answer in. \"Open that\" shows the PDF at that page",
        "\"Search my Uni folder too\" adds a folder, \"stop searching it\" takes it out. Folders with thousands of files are fine",
        "\"Get ready to work offline\" now also downloads a small model that finds things by meaning, so \"can I keep a cat?\" finds \"animals are not permitted\", also without internet",
        "What Jarvis reads out of your files stays on that PC: it is left out of the sync, the backup, and what it remembers about a conversation",
    ]},
    {"version": "CXLVI", "date": "2026-12-23", "items": [
        "On the phone without the PC: \"remind me to buy milk when I leave work\" and \"when I get home, tell me to call Mum\"",
        "Say \"this is home\" or \"this is work\" once when you're there; places are saved on the phone only, and Location is asked for when you first need it",
        "A reminder for getting home no longer goes off at once when you're already home, and \"my reminders\" lists the ones tied to a place",
    ]},
    {"version": "CXLV", "date": "2026-12-23", "items": [
        "\"How did my week go?\" has a Research part: papers read and what you said about them, lab runs, words written, and new papers citing yours. The month and year have it too",
        "Deadlines within two weeks are listed under next week",
    ]},
    {"version": "CXLIV", "date": "2026-12-23", "items": [
        "On the phone without internet, you can now say \"Hey Jarvis, yes\" to a waiting call. Before, only the button worked",
    ]},
    {"version": "CXLIII", "date": "2026-12-23", "items": [
        "Once a week, at a quiet moment, Jarvis offers to go through the few facts that contradict each other, look out of date or are saved twice. Nothing changes without your answer",
        "Say \"let's go through my memory\" at any time, or answer them under WORTH A LOOK at the top of the MEMORY panel",
        "Switch it off under PLUGIN SETTINGS, LONG-TERM MEMORY",
    ]},
    {"version": "CXLII", "date": "2026-12-23", "items": [
        "Ask \"how would buying the S&P when the VIX is above 30 have done?\" for a quick backtest: levels, one-day moves or moving averages, for a set time or while it lasts",
        "It includes costs, acts a day after the signal, compares with just holding and with luck, and says when there are too few cases to mean anything",
        "\"What about above 40?\" or \"and for gold?\" changes only that part of the last one. For research, never a recommendation",
    ]},
    {"version": "CXLI", "date": "2026-12-23", "items": [
        "One line in PowerShell now installs, updates or repairs Jarvis, however old the copy is. It asks everything at the start, keeps your settings, sets code you changed aside instead of stopping, and syncs at the end",
        "A new PC needs only your sync passphrase: press BRING EVERYTHING OVER on the first screen and memory, settings and keys arrive, the Gemini key included",
        "F1 now lists every ability, over 200 things to say in 20 topics, and searches them. Ask \"what can you do with my papers?\" for one topic",
        "The setup checklist has buttons that fix things, shows the version, and says when readable old copies of your memory are still on GitHub",
        "A wrong sync passphrase is asked for again. It used to be saved, and Jarvis then said it was connected",
        "A mistyped Gemini key is caught on the first screen, with the reason",
        "python setup.py and jarvis_sync.py always use Jarvis's own Python, so packages no longer land in the wrong one",
        "Faster spoken replies work without a separate step: setup now installs faster-whisper, and carries on with a note if that fails",
    ]},
    {"version": "CXL", "date": "2026-12-23", "items": [
        "\"I'm sick today\", \"clear my afternoon\" or \"push everything after 3 by an hour\": one card shows every change to your calendar before you say yes, and \"undo\" puts it all back",
        "Meetings with other people stay, and Jarvis drafts a note asking them for another time. It doesn't say why, and goes out only when you press SEND",
        "One-off reminders move along when you push or move part of a day",
    ]},
    {"version": "CXXXIX", "date": "2026-12-23", "items": [
        "\"What Jarvis remembers\" is in the phone app too, under PROTOCOLS, Phone brain, or say \"show me what you remember about Ayse\". It works with every PC off",
        "Search it, see how and when Jarvis learnt a fact and what it was before, and correct it or forget it. Your PCs follow when one next links up with the phone",
        "What you forget on the phone is not learnt again by itself, the same as on the PC",
    ]},
    {"version": "CXXXVIII", "date": "2026-12-23", "items": [
        "After a power cut, restart or crash the hub says once how long it was off and why, and the home page lists what needs a look, with a button for each",
        "Routines and AC timers that fell due while Jarvis was off are no longer silently lost: up to 15 minutes late they run, later they are skipped and offered. The AC is never switched on late, but a missed \"AC off\" is still sent",
        "AC timers and plans keep trying when the phone isn't linked yet, instead of giving up after one attempt",
        "The phone gets an alert when the hub restarted and nobody has signed in to Windows (run hub-setup.ps1 once more), or when Jarvis keeps stopping. The laptop says when the hub has gone quiet",
        "No opening briefing to an empty room when the hub starts by itself",
    ]},
    {"version": "CXXXVII", "date": "2026-12-23", "items": [
        "A morning briefing, a meeting brief, missed alerts, recorded notes and a mission's findings can quote other people. After one of these, Jarvis asks before it sends, deletes or runs anything you didn't ask for",
    ]},
    {"version": "CXXXVI", "date": "2026-12-23", "items": [
        "Ask your phone \"What did I miss?\", also when the PC is off: missed calls first, then people, then the rest, in a few sentences",
        "\"Reply to Sarah that I'm on my way\" answers her message from the phone after your yes, and the question shows exactly which chat it goes to",
        "One-time codes and bank messages are no longer read out or sent from the phone to the PC; Jarvis only says there were some",
    ]},
    {"version": "CXXXV", "date": "2026-12-23", "items": [
        "The research brief tells you when a new paper cites one you saved or read. Ask \"is anyone citing my papers?\" for the last month's",
    ]},
    {"version": "CXXXIV", "date": "2026-12-23", "items": [
        "Ask \"what time is it in London?\", \"what's 3pm here in New York?\", \"convert 9am IST to my time\" or \"how far ahead is Tokyo?\". It's answered at once, on the PC and on the phone, even with no internet",
        "Say \"my home is Singapore\" once. While you're travelling, \"what time is it?\" gives the time where you are and at home, and \"what time is it at home?\" works too",
        "When the phone moves to another time zone, one quiet note shows the time there and at home, and another when you're back on home time. The phone takes the time zone it's on when this version first runs as home until you say otherwise",
        "\"When it's 1am in Singapore, what time is it in Ahmedabad?\" and other conversions between two places, with a date, go to a new world clock that knows about summer time",
    ]},
    {"version": "CXXXIII", "date": "2026-12-23", "items": [
        "When Jarvis tells you about a new email while you're looking at a list, \"archive the second one\" still means the list you're looking at",
        "\"Archive it\" straight after an email alert archives that one email",
        "Nothing in an email or web page can switch off the home watch, your voice print, the network or USB watch, or roll Jarvis back, without your yes",
        "Someone else speaking to Jarvis (once your voice print is set up) can only use general things: questions, weather, sums and music. Newer abilities such as the file finder, sleep log and home watch had been left open to them",
        "Notes about your life say so when they came from something Jarvis read and not from you",
    ]},
    {"version": "CXXXII", "date": "2026-12-23", "items": [
        "The brief before a meeting or class says what was agreed last time and which of your to-dos from it are still open; classes now find their emails by course code",
        "Tell Jarvis what came out of a meeting, or say \"put the action items on my list\" after he took notes: your to-dos, what others owe you and the next date come up on one card and are added after one yes",
        "When a meeting with other people ends he asks once, at a quiet moment, whether anything came out of it. Off switch: PLUGIN SETTINGS, MEETING BRIEFS",
    ]},
    {"version": "CXXXI", "date": "2026-12-23", "items": [
        "On the phone without internet, spoken commands run at once, and Jarvis says why when one fails",
        "When Gemini goes away in the middle of something, the phone says what was already done, so you don't ask for it twice",
        "A waiting message or call nobody answers within 90 seconds is taken off the phone's screen, and Jarvis says it wasn't done",
        "When Gemini refuses the phone's key and your PC has a newer one in the encrypted sync, the phone fetches it",
    ]},
    {"version": "CXXX", "date": "2026-12-23", "items": [
        "Ask \"price a one-year S&P put 5% out\", \"what's the implied vol of this option?\" or \"what are the Greeks?\". Jarvis lists every input it used and where it came from; \"and the call?\" keeps the rest",
        "\"How does realised volatility compare with the VIX?\" now also says what the VIX promised against what then happened over the past year",
    ]},
    {"version": "CXXIX", "date": "2026-12-23", "items": [
        "\"Sort out this email\" also reads what is attached: a ticket becomes a calendar event in your own time zone with its booking reference, and an unpaid bill a to-do with the amount and due date. PDFs, Word files, scans and photos work; as before, nothing is added until you say yes, and Jarvis never pays anything",
        "\"Summarise that email\" covers its attached files",
        "\"Time to leave\" allows two hours at the airport before a flight",
    ]},
    {"version": "CXXVIII", "date": "2026-12-23", "items": [
        "The phone on its own now takes turns like the PC: a finished sentence is passed on about 0.7 s after you stop (it was 1.4 s), and \"open Spotify and...\" gets 2.4 s",
        "Speak over Jarvis on the phone and he falls silent at once. A cough lets him go on from the same place, and a plain \"stop\" or \"wait\" gets no \"okay\" back",
        "On the phone a reply that is ready while you are still talking waits for you",
    ]},
    {"version": "CXXVII", "date": "2026-12-23", "items": [
        "A locked phone asks for an unlock before Jarvis does anything personal from its buttons, tiles, widget or Ask box. Timers, music, sound, torch, lights and the AC still work at once. Loosen it under PROTOCOLS, \"Ask for an unlock\"",
        "\"How much battery do you use on my phone?\": Jarvis measures how fast it drops with the screen off, with and without him listening",
    ]},
    {"version": "CXXVI", "date": "2026-12-23", "items": [
        "The phone app stays readable at the phone's largest text size: rows fold instead of cutting words, and the main screen scrolls when it has to",
        "With a screen reader on, every button and switch in the phone app says what it is, and a waiting confirmation is read out at once",
        "With animations removed in the phone's accessibility settings, nothing in the app turns or drifts",
        "Buttons and switches in the phone app are easier to hit with a thumb, and a switch that is off is easier to see",
    ]},
    {"version": "CXXV", "date": "2026-12-23", "items": [
        "After the research brief, a paper search or your reading list: \"save the second one\", \"summarise it\", \"I've read it\". Every paper tool now means the same paper",
        "Summaries are kept as a note beside the PDF, with a place for your own remarks (\"note on that paper: ...\"), and later questions about your papers use them",
        "Papers you've saved or read no longer come back in the brief, and \"which papers have I read?\" has an answer",
    ]},
    {"version": "CXXIV", "date": "2026-12-23", "items": [
        "\"Get ready to work offline\" now does everything after one yes: installs Ollama, picks the AI model that suits this PC, downloads it and tries it out",
        "When the Gemini voice runs out of quota Jarvis carries on with a backup, Google's text models or the one on this PC, and goes back to its usual voice by itself at a pause",
        "A model on this PC can now use every ability: the right ones are picked from your words, and slightly wrong calls are put right",
        "Local models answer sooner: short instructions of their own, no silent thinking, and less to read on a PC without a graphics card",
    ]},
    {"version": "CXXIII", "date": "2026-12-23", "items": [
        "Updates reach you sooner: changes made at the same time no longer wait for each other over the Mark number, and their checks run faster",
        "When the phone sends the AC two commands in quick succession, the hub hears them in the right order, so it no longer thinks the AC is off when it is on",
    ]},
    {"version": "CXXII", "date": "2026-12-23", "items": [
        "The MEMORY panel has a search box, and \"show me what you remember about Ayse\" opens it already filled in",
        "Open a fact to see what you said and when, how Jarvis learnt it, and what it was before",
        "Correct a fact there, and say if it changed or was wrong: a wrong one is not kept or learnt again",
        "Forget a fact or one of its older values there, with or without the conversation lines about it. Your other devices follow",
    ]},
    {"version": "CXXI", "date": "2026-12-23", "items": [
        "\"Who hasn't answered me?\" lists the emails you sent that are still waiting for a reply, the ones with a question first",
        "\"Tell me if Sarah hasn't replied by Friday\": Jarvis checks at 17:00 that day, speaks up only if there is no answer, and "
        "offers to draft a nudge. An automatic \"I'm away\" doesn't count as an answer",
        "A reply drafted after your own last email goes to the person you wrote to, not back to you",
    ]},
    {"version": "CXX", "date": "2026-12-22", "items": [
        "What you ask Jarvis to forget stays forgotten when a phone that was out of reach comes back with something said before that, "
        "and an old \"forget that\" from the phone no longer removes what you have told him since",
        "If your devices each filed the same fact under their own spelling, the next change makes it one fact again",
        "\"Sort out this email\": a meeting that moves keeps its length, an invite for several days covers all of them, and times in "
        "Outlook invites from Europe, America and Australia are converted to yours",
        "A reply panel that can't open no longer makes Jarvis lose track of what he has already told you",
        "A spoken yes to a waiting message or action counts once you have finished speaking, so \"send it... to Mum instead\" no longer "
        "sends it. \"No\", \"stop\" and \"wait\" still act at once",
    ]},
    {"version": "CXIX", "date": "2026-12-22", "items": [
        "\"No, send it to Mum instead\" no longer counts as a yes to a waiting message, on this PC or the phone: it cancels. \"Wait\" cancels too",
        "\"Yes but change the time\" and \"do it tomorrow\" are not a yes either: the question stays open",
    ]},
    {"version": "CXVIII", "date": "2026-12-22", "items": [
        "The phone app uses less battery: nothing animates while nobody is looking, the PC stops messaging a phone that is asleep, "
        "and the wake phrase rests while the room is silent",
        "Home Screen widgets show what's next and your own choice of eight buttons, with more lines the taller you make them",
        "The widget shows what is playing on the phone or the PC, with play and pause, and the lock screen can pause the PC",
        "New \"Ask Jarvis\" tile: type a command over any app",
        "Add the widgets and tiles from inside the app, under PROTOCOLS",
        "Bigger, clearer text and buttons on the phone, with three text sizes and an optional private lock screen",
    ]},
    {"version": "CXVII", "date": "2026-12-22", "items": [
        "A linked phone hears within a minute what changed on this PC (memory, shopping lists, reminders), so it knows it when the PC goes off",
        "Reminders set on the PC also show on the phone, so they reach you when you are out or that PC is off",
        "\"I'll confirm with her first\" or \"why would you do it\" no longer counts as a yes to a waiting message or call, on the PC or the phone",
        "On the phone, \"call mum\" and \"text Asha saying I'm late\" are put up for your yes at once, without Gemini. Without internet, "
        "spoken commands still work and are answered in the phone's own voice",
        "A conversation on the phone survives Android closing the app, and still reaches the PC afterwards",
    ]},
    {"version": "CXVI", "date": "2026-12-22", "items": [
        "Faster spoken replies: with faster-whisper installed this PC notices that your sentence is finished and says so to Gemini about 0.7 "
        "seconds after you stop, instead of leaving it to a fixed 1.4 second pause",
        "A sentence that is plainly unfinished (\"open Spotify and...\") now gets about 2.4 seconds. If you go on talking just as the reply is "
        "ready, it is held back",
        "Talking over Jarvis with your voiceprint enrolled silences him at once. If it wasn't you, he carries on where he was; if it was, nothing "
        "you said meanwhile is lost",
        "Words clearly meant for someone else get no spoken answer and run no tools. Strict mode now works for the live voice too",
        "\"Stop\" and \"wait\" are also recognised on this PC by default when faster-whisper is installed",
        "Letting go of push-to-talk or muting ends your turn at once. If a voice model takes your calls but ignores what you say, the next one is used",
        "The start of a reply is no longer lost after an interruption, and the voice check shows how long the first word takes",
    ]},
    {"version": "CXV", "date": "2026-12-22", "items": [
        "Files between the phone and the PC, both ways: \"send that PDF to my phone\" saves it in the phone's Download/Jarvis folder, "
        "and Share, then Jarvis, on the phone sends photos, documents and anything else to the PC. A file waits when the other one is away",
        "Files put in Downloads / JARVIS To Phone go to the phone by themselves, and \"get my last three photos off my phone\" "
        "fetches the originals",
        "The phone's SYSTEMS page shows what is playing on the PC and on the phone, with previous, pause and next for each. "
        "\"Pause\" said to Jarvis reaches the phone's music when nothing plays on the PC",
        "Move a conversation: \"carry on on my phone\" and \"carry on on my PC\", or the button on SYSTEMS. A PC without a "
        "microphone keeps using the phone's",
        "What you told Jarvis on the phone while the PC was away joins the conversation on the PC",
        "Linking again no longer repeats old lines in the phone's conversation",
    ]},
    {"version": "CXIV", "date": "2026-12-22", "items": [
        "Security: an alert one PC passes to the other can no longer be taken for a command from your phone, whatever the email "
        "or event in it says",
    ]},
    {"version": "CXIII", "date": "2026-12-22", "items": [
        "The research brief has an Economy part: Fed decisions, US inflation, jobs and GDP, with what came out and what is coming, in your own time",
        "Ask \"when's the next CPI?\" or \"what did the Fed do?\", or say \"remind me before the next jobs report\": Jarvis knows the dates",
    ]},
    {"version": "CXII", "date": "2026-12-22", "items": [
        "A home page: AC, TV and fan remotes, routines, lights, what needs attention, and how Jarvis itself is doing. Say \"open the "
        "home dashboard\", press Home on the phone page, or SYSTEMS, Home hub, Open in the phone app",
        "The AC, IR remotes and routines are one set wherever you ask: the hub keeps them and the laptop uses the hub's, or carries on "
        "by itself when the hub is off",
        "AC codes can be loaded whole: a SmartIR or Flipper file, a GitHub link or a pasted list, with a Try button for each code",
        "When the phone switches the AC by itself, the PC hears of it, so \"is the AC on\" and the energy figures stay right",
    ]},
    {"version": "CXI", "date": "2026-12-22", "items": [
        "When something about you changes, Jarvis updates the fact it had instead of keeping two that disagree, and remembers what it "
        "was: \"where did I live before?\" has an answer",
        "If two of your computers, or the phone, changed the same fact, the newer change counts everywhere. An old one arriving late "
        "used to win",
        "Mention somebody by name and Jarvis is reminded of what you told him about them, even long ago. Plans with a date coming up "
        "are kept in mind first, and a trip whose date has passed is no longer talked about as a plan",
        "Looking something up in memory understands ordinary questions better, no longer mixes up words such as car and career, says "
        "how old a fact is, and is about ten times faster on a big memory without holding up the voice",
        "\"Forget X\" removes exactly that, also from earlier values and the backup copy, and no longer stops Jarvis from learning "
        "unrelated things that share a common word",
        "Tidying duplicates no longer mistakes two people with the same city or birthday for one fact",
        "Long conversations are read to the end for things worth remembering, dates are saved in full, and what a guest says is not "
        "saved as being about you",
    ]},
    {"version": "CX", "date": "2026-12-22", "items": [
        "\"Sort out the email from Sarah\": Jarvis lists the meeting, to-dos and errands in it on one card. Say \"confirm\" once "
        "(or press EDIT first) and they go on your calendar and lists with reminders, and a reply draft opens. Nothing is sent. "
        "\"Undo\" takes it all back",
        "The card warns about clashes, a weekday that doesn't match its date, other time zones and words he couldn't find in the "
        "email. Attached calendar invites are read exactly, and what is already on your lists isn't added twice",
        "\"Put my errands in the calendar\" books the whole run in the first free stretch when every stop is open",
        "Two reminders for the same minute both arrive (the second used to replace the first), and \"undo\" cancels a reminder",
        "Dates in new mail count from the day it was sent, and a suggested reply saved as a draft stays in its conversation",
        "Confirmation cards show all of what you're agreeing to (long ones were cut off) and scroll when the window is small",
    ]},
    {"version": "CIX", "date": "2026-12-22", "items": [
        "A daily research brief: the few new papers closest to your work and why, unusual market moves, your own data and your deadlines. "
        "Ask \"what's my research brief?\". It is prepared quietly each morning and the opening briefing gives one line of it",
        "\"Anything unusual in markets?\" judges each move against that asset's own habits, and reads the VIX slope, yield curve and credit spreads",
        "The arXiv watch finds papers again: it was missing nearly every new one, because arXiv shows papers a day or more after "
        "they are submitted. It also tries again later if arXiv couldn't be reached in the morning",
        "The data lab notices when a file you analysed has changed",
    ]},
    {"version": "CVIII", "date": "2026-12-22", "items": [
        "Everything Jarvis brings up by itself now goes through one judge: it waits for a pause instead of cutting "
        "in, says what piled up together and once, and leaves out what is no longer true",
        "Quiet hours now hold for every feature: silent cards at night and one summary in the morning",
        "You're told on the device you're using: the other PC if you're at that one, otherwise the phone, and never twice",
        "Ask \"why did you tell me that?\", \"what did I miss?\", or say \"stop telling me about X\" and \"speak up less\"",
        "Remarks you keep cutting off turn into silent cards by themselves",
    ]},
    {"version": "CVII", "date": "2026-12-22", "items": [
        "The phone does more without the PC: it reads and adds to the calendar, tells the weather and the rain, and \"my day\" puts "
        "it all together",
        "Reminders on the phone for any date, once or repeating, or on arriving at or leaving a place it knows, with \"10 more minutes\"",
        "Shopping lists on the phone, in step with the PC's list whenever the two are linked",
        "\"What does this screenshot say?\": Jarvis can look at a photo or screenshot on the phone",
        "\"Where were we?\" works on the phone while the PC is off, from the encrypted sync copy",
        "Something you told the phone no longer disappears for a while when the sync copy is older than your last talk with the PC",
    ]},
    {"version": "CVI", "date": "2026-12-22", "items": [
        "A new PC says what it can already see of you: the setup checklist now lists a OneDrive sync folder or daily "
        "backups from your other PC and the exact step to use them, instead of only \"sync is off\"",
        "On a PC that doesn't know you yet, Get started opens with \"Bring over what Jarvis knows\"",
        "An unreadable memory file is never taken for an empty one, so it can't invite an overwrite",
    ]},
    {"version": "CV", "date": "2026-12-22", "items": [
        "Reminders and home announcements set as routines are read out while the internet is down. Without a local model they were "
        "silently lost",
        "A protocol that should start by itself while Jarvis is offline without a local model waits, and tells you if it couldn't "
        "run, instead of being counted as done. Alerts show as a card in that case",
        "scrub-history refuses to run while Jarvis is open on the same PC, and only says \"Done\" after checking that a single commit "
        "is left on GitHub",
        "Installing the always-on cloud server works again: its file list was missing two files and asked for two that don't exist",
        "The phone page says so when a typed request can't be answered because Jarvis isn't connected",
    ]},
    {"version": "CIV", "date": "2026-12-22", "items": [
        "On the phone, clear spoken commands (torch, volume, timers, AC, open an app) can run at once without Gemini, on Android 13 and later "
        "where the phone has its own speech recognition. Anything else goes to Gemini as before",
        "When the phone can't reach Gemini, or the key or its quota is refused, Jarvis says so aloud instead of staying silent",
        "If the PC was just switched off, the phone notices and answers itself instead of losing what you typed",
        "Fixes on the phone: a wrong replacement key no longer looks accepted, the wake phrase download retries by itself, the microphone "
        "comes back after another app used it, a muted conversation ends, and a missing microphone permission is asked for when you tap",
    ]},
    {"version": "CIII", "date": "2026-12-22", "items": [
        "Market prices checked against the live services: company names in capitals such as DBS are found, small exchange "
        "rates keep their digits, and the backup source answers when Yahoo doesn't",
    ]},
    {"version": "CII", "date": "2026-12-22", "items": [
        "Protocols can start by themselves: \"run the study protocol whenever I open VS Code\", when you get home or leave, "
        "10 minutes before a meeting, when someone emails you, on low battery, or when a mode starts",
        "\"Plan my day: thesis 2 hours, gym, call Mum\" fits it all, with to-dos and deadlines, into the free time on your "
        "calendar, keeps lunch free and says what won't fit. \"I'm behind, replan\" sorts out the rest of the day",
        "\"How was my month?\" and \"my year in review\", which Jarvis also brings up on New Year's Eve",
        "\"What do my good days have in common?\" compares sleep, mood, training, focus, habits and screen time, and says so "
        "when nothing is clear",
        "Markets: prices for stocks, indices, currencies and commodities, realised volatility against the VIX, charts, and "
        "alerts such as \"tell me if the VIX goes above 25\"",
    ]},
    {"version": "CI", "date": "2026-12-22", "items": [
        "Clear, common commands run straight away by rules, without waiting for Gemini: time and date, timers, reminders, "
        "AC, lights, volume, brightness, media keys, opening apps, shopping list, sums and conversions. Anything less than "
        "clear still goes to Gemini. They also work from the phone page and while Jarvis is reconnecting",
        "Spoken commands get the same shortcut if speech recognition (faster-whisper) is installed on the PC. "
        "Turn it off under ⚙ → PLUGIN SETTINGS",
        "Jarvis sends Gemini less than half as much at the start of each conversation: everyday abilities in full, the rest "
        "as a short list it looks up when needed. No ability is removed, and the ones you use move into the everyday set",
        "The window rests when nobody is there: far less processor use while asleep or untouched, full speed the moment you speak",
        "Fixed for running all day and night: \"are you at the PC\" broke after 25 days without a restart, a local model's "
        "conversation (screenshots included) grew without end in memory, and a failing connection was retried every 3 seconds forever",
    ]},
    {"version": "C", "date": "2026-12-22", "items": [
        "The phone app works on its own: with your Gemini key on the phone, Jarvis talks, answers typed questions, searches the "
        "web and runs the phone while every PC is off, and hands back to the PC when it is on",
        "\"Hey Jarvis\" is recognised on the phone itself in that mode; nothing is sent anywhere until you say it",
        "Clear commands on the phone (timers, alarms, volume, torch, AC, open an app, sums, the time) run at once by rule, without a Gemini call, "
        "when typed or sent from a widget or trigger",
        "What you tell Jarvis on the phone reaches the PC's memory, with the conversation, the next time they are linked",
        "Calls, messages and replies from the phone still wait for your yes, and text in messages or web pages can't set things off",
    ]},
    {"version": "XCVIII", "date": "2026-12-22", "items": [
        "An email, web page or document can't give Jarvis orders any more: right after reading one, he asks you before "
        "sending, typing, running, deleting or changing a routine. Say what you want in a new sentence and he won't ask. "
        "You can switch this off in PLUGIN SETTINGS, under the conversation settings",
        "A fact Jarvis picks up from outside text is saved as \"read\", never as something you said",
        "While a confirmation is on screen Jarvis can't click or type, a guest's \"yes\" doesn't count, and a \"yes\" "
        "meant for the last question no longer answers the next one",
        "Phone page: other websites can no longer reach it through your browser, and \"revoke all devices\" now ends "
        "connections that are already open",
        "Jarvis's file tools leave passwords, SSH keys, browser data and his own folder alone, and he only opens web "
        "links and known apps' links",
    ]},
    {"version": "XCVII", "date": "2026-12-22", "items": [
        "Device sync encrypts everything when a passphrase is set. Until now the general settings stayed readable in the "
        "shared copy: names, projects, city, budgets and which features are on",
        "If this PC can't encrypt, or can't open the shared keys, sync stops and says why. It used to carry on and could "
        "write your memory in plain text",
        "The shared history no longer records your git name, your email address or the PC's name, and a public repository "
        "is refused without a passphrase",
        "Every PC needs this version before it can sync again. After updating, run \"python jarvis_sync.py scrub-history\" "
        "once to remove the older readable copies",
    ]},
    {"version": "XCVI", "date": "2026-12-22", "items": [
        "Offline mode: when the internet goes, Jarvis says so and keeps working on this PC instead of retrying "
        "forever, then switches back by himself when it returns",
        "With a local model (Ollama) he can still hold a conversation offline. Without one, basic commands work: "
        "time, timers, volume, music keys, opening apps, notes, unit conversions and the last saved weather",
        "Questions he can't answer offline are kept, and he offers to pick them up once he's back online",
        "\"What works if the internet goes down?\" shows where you stand, \"get ready to work offline\" downloads "
        "speech recognition for it, and \"practise being offline\" tries it without unplugging anything",
    ]},
    {"version": "XCV", "date": "2026-12-22", "items": [
        "Your memory is safer: it is written in one step with an hourly backup, and a damaged file is put aside and "
        "restored instead of starting empty",
        "Sync between PCs can't spread a loss: a missing, locked or half-synced file on one side used to count as \"deleted\" "
        "and wipe memory, settings or keys everywhere. Now both sides are joined. Forgetting something still syncs",
        "When memory is full, Jarvis drops its own bookkeeping before anything it knows about you",
        "Phone link: the Windows firewall repair really removes the block (it never did), the page comes back after an "
        "engine crash, and a phone that leaves Wi-Fi no longer freezes the voice for up to 40 seconds",
        "Commands waiting for a PC now run when it starts with slow Wi-Fi, \"all my PCs\" hears every answer, and with no "
        "internet Jarvis says nothing was sent",
        "Fixed: YouTube summaries (copy the link and ask; they had stopped working altogether), about 15 tools that failed on an empty value, choosing "
        "a camera could erase settings, and undoing a bad update when Python is in Program Files",
    ]},
    {"version": "XCIII", "date": "2026-12-22", "items": [
        "Voice runs on Gemini 3.8 Live: Google set 17 November 2026 as the end date of both voice models Jarvis used before",
        "Jarvis keeps listening while a tool works: you can stop it, it can tell you how it's going, and a long job is no "
        "longer mistaken for a dead connection and thrown away",
        "When the connection fails, the real reason is read (used-up quota, wrong key, retired model, network) and acted on; "
        "before, most of them were hidden and Jarvis just kept retrying",
        "Google closes a voice connection about every ten minutes: Jarvis now changes over in a pause, without a word",
        "A PC with no microphone or no speakers works for typing and the phone, instead of reconnecting for ever",
        "Fixed: a camera that failed once blocked every later look at the screen; \"stop\" could fail with a phone as the mic; "
        "after a crash and restart every reminder and alert ran twice; typing didn't keep Jarvis awake",
    ]},
    {"version": "XCII", "date": "2026-12-22", "items": [
        "Signal lab: \"what frequencies are in this file?\", find peaks, smooth, filter, differentiate and integrate "
        "measured data, with a chart",
        "Circuit calculator: Ohm's law, dividers, RC/RL/LC filters, LED resistors, colour codes, nearest standard "
        "parts, and whole circuits from a netlist, at DC, at one frequency or as a sweep",
        "Chemistry: molar masses, balancing equations (ions too), making and diluting solutions, yields, pH",
        "Material properties: look up, compare and rank metals, plastics, ceramics and more, and thermal expansion",
        "Windows admin by voice: start, stop or restart a service, scheduled tasks, drive health, keyboard language, "
        "DNS lookup, flush and change. Service and DNS changes ask for your confirmation first",
        "Developer tools: which versions are installed, SSH servers (check or connect), listening ports, zip a folder",
        "Fixed: converting to km/hr failed with \"unknown unit\"",
    ]},
    {"version": "XCI", "date": "2026-12-22", "items": [
        "Always-on hub in one command: hub-setup.ps1 connects your memory, installs the voice parts, stops the PC "
        "sleeping while plugged in, opens the firewall for your phone and laptop, and starts Jarvis when you sign in",
        "Jarvis comes back by itself: on the hub, a Windows task checks every 5 minutes and starts him again if he "
        "crashed or froze. Quit him yourself and he stays closed until you open him or restart the PC",
        "One Jarvis at a time: opening the shortcut while he's running brings his window up instead of starting a second one",
        "The laptop knows the desktop is the hub: \"hub status\" says if it's up, \"open the hub\" opens its page without "
        "a key, and price watches, digests and exam prep run on the hub only (the laptop takes over if it's down)",
        "Fix: each PC keeps its own name, hub switch and remote-command permissions; sync used to copy them to the other PC",
        "Fix: the phone notification topics and email addresses are encrypted in the synced data now. The old topics "
        "were readable, so they are replaced once; if you use the ntfy app, subscribe to the new ones",
        "Fix: \"Secure phone link\", \"QR code uses\" and \"My own Tailscale devices\" in PHONE & DEVICES had no effect; they do now",
    ]},
    {"version": "XC", "date": "2026-12-12", "items": [
        "Crash reports: everything Jarvis prints now also goes to logs/jarvis.log, and if something crashes a "
        "report lands in logs/crashes. Next start shows it once with a COPY button, ready to paste into Claude Code",
        "Self-healing engine: if the voice engine dies, Jarvis restarts it (5 s, 10 s, 20 s …) instead of "
        "sitting there looking alive; after 5 crashes in 10 minutes it stops and says so",
        "\"python -m core.crash_guard bundle\" writes one file with the newest crash, the setup checklist and "
        "the log, and the setup checklist now lists crashes from the last week",
        "Behind the scenes: every change is now checked automatically on Windows and Linux (python run_tests.py "
        "runs the same checks on your PC)",
    ]},
    {"version": "LXXXIX", "date": "2026-12-12", "items": [
        "\"Sitrep\" / \"anything I should know?\": what matters in the next few hours, ranked GREEN, AMBER or RED: "
        "when to leave, rain, the next event, deadlines, missions, errands, important mail, what you missed, PC health",
        "\"When should I leave for the lab meeting?\": travel time by transit, car, bike or foot, with rain at departure. "
        "Set your home once (\"my home is ...\") and Jarvis says \"time to leave\" before events that have a place",
        "Errands with a route: \"add buy stamps at the post office before Friday\", then \"plan my errands\" orders the stops "
        "and warns when a shop will be shut by the time you get there; \"I'm going to Jurong Point, anything there?\"",
        "Missions: \"new mission: be ready for the Tokyo conference by the 20th\" becomes objectives; Jarvis researches its "
        "own in the background, tells you when they're done and nudges you about yours. Shown on the phone's missions panel",
        "Jarvis now speaks up on its own at the right moment, with a dry line: rain coming, a long stretch without a break, "
        "late nights, low battery, a deadline today, welcome back. Never while you're typing, talking or busy, at most twice "
        "an hour; \"be quieter\" / \"why did you say that?\"",
        "Holo display: \"open the holo display\" shows a full-screen situation board (glowing globe, sitrep, missions, "
        "vitals) in the browser, for a second monitor or a tablet",
    ]},
    {"version": "LXXXVIII", "date": "2026-12-12", "items": [
        "Grades: courses with weighted assessments. \"I got 72 on the quantum midterm\", \"how am I doing?\", \"what do "
        "I need on the final to get 80?\" and your GPA. The briefing warns the day before an assessment",
        "Meals and shopping: a recipe book, \"plan my week\", and one tap to put the ingredients on the shopping list. "
        "The list merges duplicates, sorts by aisle, remembers staples and has separate lists (hardware, Amazon)",
        "Race fuelling for the 70.3: a sweat test, your gels and electrolyte tabs, carbs, fluid and sodium per hour "
        "for any session (adjusted for Singapore heat), a full race-day plan and carb loading. General guidance, "
        "not medical advice",
        "Mock interviews: grad school, research internships, industry, behavioural or physics-panel questions on "
        "screen, feedback on your answers, and which kinds of question you're weakest at",
        "Watchlist: films, series, anime and talks; \"something light for 50 minutes\", episode tracking, ratings, "
        "and who gives the best recommendations",
    ]},
    {"version": "LXXXVII", "date": "2026-12-11", "items": [
        "Phone screen time: \"how long was I on my phone today?\", \"how long on Instagram?\" — by app, with how "
        "many times you unlocked it. Also live on the phone's SYSTEMS screen (new Biometrics panel)",
        "Steps: \"how many steps today?\" from the phone's own step counter, kept right across midnight and restarts",
        "Phone health: battery health, temperature and charge cycles, free storage and RAM, uptime",
        "Photos to PC: \"send me the last photo I took\" or \"my last screenshot\" saves it to Pictures/From phone "
        "and opens it; \"what were my last photos?\" lists them",
        "Charge alert: \"tell me when the phone is at 80%\" and Jarvis says so when it gets there",
        "Fix: phones with more than 30 abilities had the rest ignored by the PC (the cheapest-cab check was one)",
    ]},
    {"version": "LXXXVI", "date": "2026-12-12", "items": [
        "Phone as desk mic now works like a real PC mic: Jarvis's own voice from the PC speakers is cancelled out of "
        "what the phone hears, background noise is reduced, and talking over him stops him (only your voice, once "
        "you've taught him it). Wake word, \"wait\"/\"stop\" and who-are-you-talking-to all use the cleaned sound",
    ]},
    {"version": "LXXXV", "date": "2026-12-12", "items": [
        "Any IR remote through the phone: save codes for the TV, fan, speaker or projector, then \"TV volume up "
        "3 times\", \"fan speed up\", \"bedroom fan off\". Works in home routines too, without Home Assistant",
    ]},
    {"version": "LXXXIV", "date": "2026-12-11", "items": [
        "The knowledge graph now grows from your chats too: say \"Wei's in my lab group\" in passing and the link is "
        "learned after the session, like other facts",
        "Memory check-up: \"is my memory up to date?\" finds duplicates, facts that disagree (two different cities) "
        "and ones that went quiet. Each morning at most one \"you told me X, still true?\"; say yes or that it's "
        "outdated. \"Merge the duplicates\" tidies up",
        "Search more folders: add an Obsidian vault or a uni folder in KNOWLEDGE FOLDER settings (per computer). "
        "They are searched by words and meaning with your knowledge folder",
    ]},
    {"version": "LXXXIII", "date": "2026-12-11", "items": [
        "\"Make it a bit cooler\" / \"warmer\": the AC moves one degree from where Jarvis last set it",
        "\"Is the AC costing more than last month?\" compares this month so far with the same days last month",
        "AC filter reminder after 250 running hours; say \"I cleaned the AC filter\" to reset it",
        "The morning briefing mentions yesterday's AC hours and cost",
        "AC notices can also be said on the Echo while you're home (⚙ → AC COMFORT)",
    ]},
    {"version": "LXXXII", "date": "2026-12-12", "items": [
        "Voice check: \"Jarvis, test my voice setup\" (or ⚙ → TEST MY VOICE SETUP) checks your mic and speakers, "
        "plays a short chirp to measure echo, listens to the room for the wake word, checks your voiceprint and "
        "says exactly what to pip install for anything missing",
        "Guided setup: \"Jarvis, set up my voice\" walks through mic, echo, wake word, learning your voice and a "
        "test interruption, one step at a time; say \"skip\" to move on",
        "VOICE.md: every voice command in one place, Windows setup and fixes for \"he interrupts me\", "
        "\"he can't hear me\" and \"he wakes by himself\"",
    ]},
    {"version": "LXXXI", "date": "2026-12-11", "items": [
        "What's using electricity: \"what's using power right now?\", \"how much did the PC plug use this week?\", "
        "\"what used the most this month?\" and \"what's on standby?\", from smart plugs in Home Assistant",
        "Away watch: \"watch the house whenever I'm out\" sends an urgent phone alert when a door, window or "
        "motion sensor trips",
        "Vacation lights: lights go on and off at random in the evening while you're away",
        "Damp guard: a mention when the room has been above 70% humidity for three hours, with the AC's dry mode",
    ]},
    {"version": "LXXX", "date": "2026-12-11", "items": [
        "Knowledge graph: \"how do I know Wei?\", \"what's connected to my thesis?\", \"remember that Wei is in my "
        "lab group\". Jarvis links the people, projects and places it knows about and shows the chain between any two",
        "Conversation timeline on every computer: \"when did we last talk about the internship?\", \"what did we "
        "talk about last Tuesday?\". Each day becomes a short episode that syncs, encrypted; the full log stays on the PC",
        "Follow-ups: say \"I'll email Prof Lim tomorrow\" and the morning briefing asks if you did, twice at most. "
        "\"What did I say I'd do?\" lists them; \"I emailed Prof Lim\" closes it on its own",
        "\"You mentioned…\": when you bring up something from an earlier day, Jarvis quietly gets what you said then "
        "and can mention it. It never speaks up on its own for this. Switch off in LONG-TERM MEMORY",
        "Your documents are searched by meaning as well as words, and \"search everything for GPU\" looks through "
        "memory, past conversations, other computers' episodes and your documents at once",
    ]},
    {"version": "LXXIX", "date": "2026-12-11", "items": [
        "Where did I put it: \"I put my passport in the top desk drawer\", then \"where's my passport?\". He also "
        "remembers the place before that, and \"what's in the top drawer?\" works",
        "When did I last: \"I got a haircut today\", \"when did I last clean the bike?\" (with your usual gap). "
        "\"Remind me if I haven't cleaned the bike in 3 weeks\" puts it in the briefing when it's overdue",
        "Promises: \"I told Riya I'd send the lab notes by Friday\", \"Dev said he'd return the slides "
        "tomorrow\". The briefing lists what you promised for today and who is late on theirs",
    ]},
    {"version": "LXXVIII", "date": "2026-12-11", "items": [
        "AC on autopilot: \"every weeknight at 22:30 set the AC to 25\", \"AC on at 6pm only if it's above 30\", "
        "\"cool the room before I'm home at 7\", and a sleep curve that warms a degree an hour and turns off in "
        "the morning",
        "\"Keep the room at 25\": with a Home Assistant thermometer Jarvis nudges the AC's setpoint every 10 minutes",
        "What the AC costs: \"how much has the AC cost this month?\" in hours, kWh and S$, and a heads-up when "
        "it has been on 8 hours",
        "Scenes from the room as it is: \"save this as movie night\", then \"movie night\" brings the lights "
        "(and the AC) back",
        "Home health: \"is everything OK at home?\" finds offline devices, low batteries, stuck sensors and AC "
        "remote problems, and a daily check tells you only what's new",
    ]},
    {"version": "LXXVII", "date": "2026-12-11", "items": [
        "Goals with key results: \"goal for this quarter: race-ready for the 70.3\", \"key result: swim 40 km\". "
        "Key results named after something in your practice log or habits count by themselves; \"how are my goals "
        "going?\" says whether you're on pace, and Monday's briefing names the one falling behind",
        "Sleep: \"I slept from 11:30 to 7\". Average, sleep debt, how regular your bedtime is, and whether you train "
        "more after a full night. \"In bed by 11\" gives a wind-down reminder 30 minutes before",
        "Gear wear: running shoes, bike chain, tyres and wetsuit counted from your logged km and hours, with a "
        "warning at 90% of their life so nothing fails on race day",
        "Lent and owed: \"I lent Aarav my Kindle\", \"Riya owes me 25 for the concert\", \"who has my stuff?\". "
        "Money is netted per person, and the briefing reminds you of things lent out for over a month",
    ]},
    {"version": "LXXVI", "date": "2026-12-11", "items": [
        "Voice controls: \"speak faster\", \"slower\", \"louder\", \"quieter\" or \"normal\". Volume is kept per "
        "computer; pace follows you (⚙ → VOICE CONTROLS)",
        "Quiet hours, 11 pm to 7 am by default: softer and briefer, and non-urgent check-ins and alerts wait until "
        "morning. \"Quiet mode on\" or \"off\" any time",
        "\"Repeat that\" or \"what did you say?\" replays the last answer at once, without asking the model again",
        "On your own setup, a slow tool gets one \"Still on it.\" instead of silence",
        "Guest mode: when a voice that isn't yours asks, Jarvis still answers general questions but won't read out "
        "your messages, email, calendar, money or notes, or send anything for them. \"Who am I talking to?\" "
        "says whose voice he hears",
        "Fewer false wake-ups: in strict mode (or always, if ticked) a quick local check confirms you said "
        "\"Jarvis\" before he wakes",
    ]},
    {"version": "LXXV", "date": "2026-12-11", "items": [
        "Decision journal: \"log a decision: research internship over the job, 70% sure I'll be glad by September\". "
        "Jarvis asks how it turned out when the date comes and keeps your reasons from the time. \"How calibrated am "
        "I?\" compares your confidence with how often you were right",
        "Keep in touch: \"keep in touch with Aarav every two weeks\", \"I called Aarav, he got into the band\". "
        "\"Who should I catch up with?\" and one suggestion a morning, with what they told you last time",
        "Renewals: warranties (with the receipt), passport and visa, insurance and subscriptions. \"Is my laptop "
        "still under warranty?\", \"what do my subscriptions cost?\", and a warning the day before a subscription "
        "renews so you can cancel it",
        "On this day: \"what was I doing a year ago?\" pulls from your journal, practice log, trips, gigs and "
        "catch-ups, and \"compare this month with last year\" for your practice",
    ]},
    {"version": "LXXIV", "date": "2026-12-11", "items": [
        "Jarvis knows your voice: say \"Jarvis, learn my voice\" (or ⚙ → VOICE PROFILE) once. After that only you "
        "can interrupt him, and other people talking nearby don't",
        "He calls you by your name, keeps answers short unless you ask for more (\"be briefer\", \"more detail\"), "
        "and keeps one voice instead of switching when the language wobbles",
        "He waits until you have finished: Gemini listens for a longer pause before answering (\"wait longer\" makes "
        "it more patient), and alerts and reminders hold until you have been quiet for a couple of seconds",
        "Say anything while he talks, \"wait\" or \"stop\" included, and he stops and listens; the old answer "
        "no longer comes back afterwards",
        "He can tell when you are talking to him and when you are talking to someone else or on a call: he answers "
        "when named, during a back-and-forth or after the wake word, and stays quiet otherwise. "
        "\"Only answer when I say your name\" makes that strict (⚙ → WHO I'M TALKING TO)",
    ]},
    {"version": "LXXIII", "date": "2026-12-10", "items": [
        "Flashcards with spaced repetition: \"make flashcards on quantum spin from my notes\", \"add a card to Physics\", "
        "\"quiz me\". Cards come back on the right day and the morning briefing says how many are due",
        "Habits: \"track a habit: stretch every day at 9 pm\", \"I did my stretches\", \"how are my habits?\". "
        "Streaks, targets like 2 litres of water, and a reminder if a habit is still open near its time",
        "Race plan: \"plan my IRONMAN 70.3 on 14 June, about 8 hours a week\" builds base, build, peak and taper "
        "weeks; \"what's my training today?\", \"I missed this week\" adjusts the plan, and the briefing says today's session",
    ]},
    {"version": "LXXII", "date": "2026-12-10", "items": [
        "arXiv watch: \"watch arXiv for quantum error correction\" checks every morning and the briefing says what's "
        "new; \"search arXiv for …\", \"summarise the second one\", \"save it to my reading list\"",
        "Citations: \"add 10.1103/PhysRevLett.116.061102 to my library\", an arXiv id or just a title; \"cite it in "
        "APA / IEEE / BibTeX\" (copied to the clipboard), tags and bibliographies. Everything is also kept as JARVIS "
        "Library.bib for LaTeX and Overleaf",
        "Lab notebook: \"new experiment: pendulum damping\", \"log a run: length 0.5 m, period 1.41 s\", \"compare runs "
        "2 and 5\", \"which run had the lowest val loss?\", \"export it\". Amendments keep the old value and the "
        "reason, so data is never silently overwritten",
        "Meeting briefs: ten minutes before a meeting with people or a place, Jarvis briefs you (who's coming, recent "
        "email with them, notes that mention them, what to remember). \"Brief me on my next meeting\" any time",
    ]},
    {"version": "LXXI", "date": "2026-12-10", "items": [
        "Talking over Jarvis works properly now: the microphone is echo-cancelled and noise-suppressed before Gemini "
        "or your own setup hears it, a headset is recognised and interrupts faster, and he stops speaking at once",
        "The wake word has a sensitivity setting, ignores Jarvis's own voice, logs near misses and can measure your "
        "room (⚙ → PLUGIN SETTINGS → WAKE WORD). Custom wake models go in config/wake_models/",
        "New voices for your own setup: Kokoro, a British male voice that runs on this PC, and Microsoft's free "
        "Edge voices (Ryan). Numbers, prices, times and links are read out properly, he starts talking sooner and "
        "says \"One moment\" when a slow local model is still thinking",
        "Better hearing on your own setup: he waits for you to finish a sentence, knows your name and contacts, "
        "and ignores Whisper's made-up words on silence",
    ]},
    {"version": "LXX", "date": "2026-12-10", "items": [
        "Home routines: say \"goodnight\", \"I'm home\", \"I'm leaving\" or \"good morning\" and Jarvis does the house "
        "in one go: the AC, phone do not disturb, ringer and alarm, locking the PC, music, lights and the Echo. "
        "\"What does goodnight do?\" shows the steps; change them by voice (\"add alarm 7:30 to goodnight\")",
        "Routines can run by themselves: at a time (\"run goodnight at 23:30 on weeknights\"), when your phone joins "
        "or leaves home Wi-Fi (tick it in ⚙ → HOME ROUTINES), or from a webhook for Home Assistant, Tasker or a button",
        "The Echo: it can speak for Jarvis and run your Alexa routines (through Voice Monkey), and \"Alexa, tell Jarvis "
        "goodnight\" works with your own private Alexa skill. HOME.md has the setup",
    ]},
    {"version": "LXIX", "date": "2026-12-10", "items": [
        "Phone HUD widget: a big Jarvis widget for the home screen with the link and voice state, the PC's Mark and "
        "battery, active missions, Jarvis's last answer and four buttons: Talk, Focus 60, My day and AC",
        "Quick Settings tiles: Focus 60, AC on/off (through the IR blaster) and Desk mic join the Jarvis tile in the "
        "pull-down panel",
        "Lock-screen controls: the Jarvis notification now shows the last answer and has an Ask box, so you can type a "
        "command without opening the app, plus Talk and Focus 60 (or Mute and Stop while listening). Answers to "
        "anything started from a widget, tile or the lock screen arrive as a notification",
        "Smartwatch: those answers are ordinary notifications that a watch mirrors, with an Ask box that takes your "
        "voice on Wear OS. Switch on \"Replies to lock screen & watch\" (Protocols) to get every answer there",
        "Notification digest: everything that piled up on the phone, folded by app (\"WhatsApp ×7 · Mum, Ravi +2\"), "
        "answerable chats and missed calls first. It's on SYSTEMS (Signal intercepts), as a notification with Brief "
        "me and Clear, and Jarvis can read it: \"what's on my phone?\"",
        "Automation triggers on the phone: at a time (\"weekdays 7:30 → show me my day\") or when you arrive at or "
        "leave a place (\"arrive home → turn the AC on\"), Jarvis runs a command. Set them in Protocols (with presets) "
        "or just say \"when I get home, turn on the AC\" to Jarvis",
        "Long-press the Jarvis app icon for Talk, Focus 60, My day and the digest",
    ]},
    {"version": "LXVIII", "date": "2026-12-10", "items": [
        "Jarvis now learns from what you say: after each chat it saves the lasting facts you mentioned (your "
        "sister's new job, your gym days, how you take your coffee) without being told to. \"What have you picked "
        "up about me?\" lists them, and you can correct or forget any",
        "Memory search understands meaning, not just words, and runs on your PC: \"what did I say about the "
        "graphics card?\" finds the day you talked about the 5090, in your facts, past sessions and the full "
        "conversation log. For the best results: pip install fastembed (or Ollama with nomic-embed-text)",
        "\"What do you know about Ayse?\" builds one profile of a person from everything you've said; \"what do I "
        "like?\" does the same for your preferences",
        "\"Forget everything about X\" shows what it would remove, then really removes it: the facts, the session "
        "notes, the lines in the conversation log, and it won't quietly learn it again",
        "With a sync passphrase, your memory and the conversation handoff between computers are now encrypted on "
        "GitHub, not just your keys. Run python jarvis_sync.py scrub-history once to drop the old plain-text copies",
    ]},
    {"version": "LXVII", "date": "2026-12-10", "items": [
        "Local models work properly: on Ollama, Jarvis gives your model a 16k context window by itself (Ollama's "
        "default of 4k silently cut off Jarvis's instructions and tools), loads it before you speak and keeps it "
        "loaded. Setup steps are in LOCAL_MODELS.md",
        "New backup model (providers panel → IF THINKING FAILS): if Ollama isn't running or a cloud quota runs out, "
        "Gemini or any other model answers instead, and Jarvis goes back to the main one by itself",
        "Small local models no longer read tool code out loud. A tool call written as text (<tool_call>, JSON and "
        "others) is run instead, and models with no tool support get the tools as text",
    ]},
    {"version": "LXVI", "date": "2026-12-10", "items": [
        "When an update is ready, a card shows what's new (the new Mark's list, like this one) with an UPDATE NOW "
        "button. It appears once per update, not on every check, and an update that was rolled back isn't offered "
        "again until a newer one arrives. \"Any updates?\" shows the same list",
        "Jarvis looks for updates every 6 hours instead of once a day (⚙ → PLUGIN SETTINGS → UPDATES, 1 to 24)",
        "Updates are safer: only from main, never over the device-sync branch or a branch you checked out, never "
        "over commits of your own, and a new version with a broken file is put back before Jarvis even restarts",
    ]},
    {"version": "LXV", "date": "2026-12-10", "items": [
        "Ctrl+K opens the command palette: every button, switch and setting in one search box, plus everything "
        "you can say to Jarvis. Type a few letters and press Enter. Anything that doesn't match is sent to Jarvis "
        "as a question. \"/\" in an empty command box does the same, and the things you use most come first",
        "F1 is \"what can you do?\": the keyboard shortcuts and every phrase Jarvis understands, by topic. A phrase "
        "with a blank (\"text Aarav…\") goes into the command box for you to finish",
        "Setup checklist (Ctrl+K → Setup checklist, or python setup.py --check): Python, packages, the Gemini key, "
        "mic and speakers, self-update, device sync and the desktop shortcut, each with the one command or click "
        "that fixes it. setup.py now ends with it",
        "Self-update can't leave Jarvis broken any more: if the new version won't start, the previous one is put "
        "back and started by itself. \"Roll back the update\" (or Ctrl+K → Undo last update) does it by hand",
        "An UPDATE READY badge appears in the header when there's an update; one click installs it and restarts. "
        "New option: install updates by itself overnight (⚙ → PLUGIN SETTINGS → UPDATES)",
    ]},
    {"version": "LXIV", "date": "2026-12-10", "items": [
        "Practice and training log: \"log 30 minutes of guitar\", \"I swam 2 km today\", \"how's my training going this "
        "week?\" Streaks, weekly totals and a four-week trend; set a target (\"guitar 4 times a week\") and the morning "
        "briefing says when a streak is about to break or a target is falling behind. Sessions also go into your life "
        "profile's log",
        "Trips: \"I'm going to Tokyo from 3 to 10 March\" gives a countdown, \"make me a packing list\" builds one for "
        "the place and season, \"I've packed the charger\" ticks it off, \"what's left to pack?\". Tell Jarvis your "
        "passport's expiry date and it warns when it's under six months on a trip's return",
        "Night review: say \"night review\" for a two-minute check-in (what got done, tomorrow's one thing, anything to "
        "remember). It's kept as a journal you can read, and tomorrow's focus opens the next morning briefing",
        "Focus sessions: \"focus for 90 minutes on the physics set\" puts the phone on Do Not Disturb, nudges you when "
        "YouTube, a game or social media takes over, and in strict mode minimises it the second time. \"What distracted "
        "me this week?\" answers from a log the study timer now feeds too",
        "Send later: \"WhatsApp Mum at 6pm: on my way\", \"message Aarav in 2 hours saying happy birthday\". You confirm "
        "or edit it now, it goes at the time, and Jarvis says whether it went. If the PC was off at that time it is not "
        "sent late; Jarvis tells you instead",
        "Phone app: quick-protocol chips under the core (Focus 60, My day, Training, Trips, Night review, "
        "Distractions) send that command to the PC in one tap, and SYSTEMS has an Active missions panel: the focus "
        "session's time left, the next trip, your best streak and messages waiting to send",
        "The AC through the phone's IR blaster: \"AC on\", \"set the AC to 24\", \"AC on at 6pm\", \"turn the AC off "
        "in 2 hours\". The phone sends the code (it must be in the room). Codes for your AC's model are saved once by "
        "pasting them (\"save this code as AC on: 0000 006D …\"); schedules missed while the PC slept are skipped, "
        "never run late",
        "Desk mic: a PC without a good microphone can use the phone instead. In the phone app, Protocols, switch on "
        "\"Desk mic · PC speakers\": the phone listens (with \"Hey Jarvis\"), Jarvis answers from the PC's speakers, "
        "and the PC's own mic stays off while the phone is connected",
        "Important dates: \"Aarav's birthday is 14 March 2005\", \"what's coming up?\", \"gift ideas for Aarav under 50 "
        "dollars\". Jarvis says the age they turn, remembers what each person likes, and the morning briefing reminds you "
        "a week before, the day before and on the day",
        "Comedy notebook: \"save a bit: …\", \"that bit killed tonight, give it a 5\", \"build me a 5-minute set\", "
        "\"open mic at … on Saturday\", \"punch up the airport bit\". Set lists come from your best-rated bits and the "
        "briefing tells you when an open mic is close and whether your set is ready",
        "Music theory quiz for guitar and singing: \"quiz me on chords\", \"hard fretboard quiz\", \"what notes are in "
        "E minor 7?\", \"relative minor of G\". Chords, intervals, scales, key signatures, the fretboard and progressions, "
        "worked out offline and spelled right for every key",
        "Weekly review: on Sunday evenings Jarvis brings up your week (training against last week and your targets, "
        "focus and distractions, journal mood, study) and what's next week. Ask \"how did my week go?\" any time, or "
        "\"save this week's review\"",
    ]},
    {"version": "LXIII", "date": "2026-12-10", "items": [
        "The phone app is rebuilt as a HUD: a particle-sphere core that ripples with Jarvis's voice, wired to live "
        "readouts of your PC, and four screens (Core, Comms, Systems, Protocols) in angled glass panels. Anything "
        "that needs your OK is now press-and-hold, so it can't happen by an accidental tap",
        "The phone app updates itself: every change is built on GitHub and the app offers it under Protocols, "
        "System update. No more USB debugging or cable. One-time setup: android/README.md, \"Updates\"",
    ]},
    {"version": "LXII", "date": "2026-11-27", "items": [
        "\"What's the cheapest cab to Changi?\" — Jarvis checks Grab, Gojek, TADA and Zig on your phone one after another "
        "(it opens each app, enters the destination and reads the fare it quotes), shows them side by side with the "
        "place each app picked, and says the cheapest. \"Open the cheapest\" leaves that app on its fares screen for "
        "you to book: Jarvis never books or pays. Shared rides are left out unless you ask. Needs the phone unlocked "
        "and the Accessibility switch on; takes about a minute",
    ]},
    {"version": "LXI", "date": "2026-11-27", "items": [
        "Jarvis can operate any app on your phone when you ask: \"what's on my phone screen?\", \"tap Sign in\", "
        "\"scroll down\", \"type hello\", \"go back\", \"go home\", \"open my notifications\" — through the optional "
        "accessibility switch; taps on anything that sends, pays, buys, deletes or posts ask you first",
        "Windows by voice: \"switch to Chrome\", \"snap VS Code to the left\", \"move Spotify to my other screen\", "
        "\"maximise this\", \"minimise everything\", \"close Notepad\" (politely — it can still ask to save)",
        "Clipboard history: \"what did I copy earlier?\", \"copy that link again\", \"paste the address I copied\" — the "
        "last 40 things you copied, kept in memory only and never written to disk",
        "Real weather: \"what's the weather?\" now answers from a forecast service (it used to open a Google search) — "
        "now, when the rain comes, today / tomorrow / the week — for your home city unless you name one (set it in "
        "CONVERSATION & PRESENCE → Home city, or just tell Jarvis where you live)",
        "\"Show me my day\": one TODAY panel with your calendar, to-dos, weather and rain, study so far, what Jarvis is "
        "working on and your phone's battery, and a two-sentence summary",
        "From any app on the PC: Ctrl+Alt+S stops Jarvis talking and Ctrl+Alt+M mutes or unmutes the microphone "
        "(Esc and F4 only worked while Jarvis's window was in front); \"Hey Jarvis\" on the phone lights a PHONE "
        "satellite on the PC's hologram",
        "\"Take notes of this lecture\" (or meeting): everything said is written down as it's heard, Jarvis stays silent, "
        "and \"stop taking notes\" turns it into proper notes — summary, key points, action items and deadlines, things "
        "to look up — saved with the full transcript",
        "Interpreter: \"interpret between English and Spanish\" and Jarvis translates whatever anyone says into the other "
        "language until \"stop interpreting\" — handy on the phone abroad",
        "Screen time: \"how long have I been on YouTube today?\", \"where did my time go this week?\" — by app, and by site "
        "in the browser; idle time isn't counted (a playing video is), and it stays on this PC (switch off in "
        "CONVERSATION & PRESENCE)",
        "The laptop's battery is watched like the suit's power: Jarvis tells you at 20% and again at 10% (with the time "
        "left) when it isn't charging",
        "The phone app shows how the PC is doing under the top bar — its Mark, processor and memory load and the "
        "laptop's battery — updated every few seconds while linked",
        "While your phone is the microphone and speaker, the PC's state line says so (\"LISTENING · VIA PHONE\"), so a "
        "quiet PC never looks broken",
        "Careful mode: \"be careful\" / \"ask me before you do anything\" — Jarvis then says what it's about to do and waits "
        "for your yes before any action at all (questions still answered straight away); \"you can just do things again\" "
        "turns it off. Also a switch in CONVERSATION & PRESENCE",
        "\"Remember where I parked\" saves the phone's location; \"where did I park?\" sends the map link to the phone. "
        "\"Record my screen\" starts or stops Windows' own recorder, and \"open hotspot settings on my phone\" (also "
        "mobile data and NFC pages)",
        "Rain heads-up: \"rain likely within the hour\" before it starts (home city, 7am–9pm, at most every three hours)",
        "\"Switch to power saver\" / \"high performance\" (Windows power plans), \"eject my USB\", and \"put my phone on "
        "vibrate\" / \"silent\" / \"ring\"",
        "A Jarvis widget for the phone's home screen: it shows whether Jarvis is listening, waiting for \"Hey Jarvis\", "
        "speaking or off, and one tap opens it listening",
        "A boot sequence: when Jarvis starts, the dial sweeps in tick by tick, the rings fade up, the core grows into "
        "place, the globe and gauges arrive, and \"SYSTEMS ONLINE\" flashes under the core",
        "The hologram shows your phone's battery as a live PHONE gauge next to the processor, memory, network and "
        "graphics ones while the phone is linked (it turns red when the phone runs low)",
        "Releases are named by Mark only, everywhere — the What's new panel, \"which Mark are you?\", the phone app "
        "in Android's settings — never \"version\"",
    ]},
    {"version": "LX", "date": "2026-11-27", "items": [
        "Deep thinking no longer jumps in on its own: Jarvis answers itself unless you ask (\"think harder\", "
        "\"are you sure?\", \"second opinion\") or doubt it; a switch in PLUGIN SETTINGS → DEEP THINKING lets it "
        "decide for itself again",
        "Dictation: say \"take dictation\" before a long ramble (a feature list, ideas) and the app writes every "
        "word to a file as you say it while Jarvis stays silent; \"end dictation\" saves it to your notes and "
        "tells you how many words were kept and whether they reached the notes. Nothing depends on the AI remembering",
        "Jarvis may no longer say \"saved\" unless a tool said so; Notion notes longer than 100 lines used to be "
        "silently cut off and are now sent in full (or reported as failed); \"run a self-check\" tests screenshots, "
        "notes, Notion, dictation and the phone link for real and says exactly what is broken",
        "Jarvis stops forgetting: every conversation is now kept word for word on this PC (memory/conversations), "
        "and \"what did I tell you yesterday about…\" searches it; before, a whole session shrank to two "
        "sentences when it ended. \"Take a screenshot\" now actually saves one to Pictures/Screenshots",
        "Notion by name: \"add this to my Jarvis ideas page\" finds the page itself (no search-then-number step), "
        "and long pages are created in full. Remembering a fact now reports when it did NOT save, instead of "
        "always answering ok; session summaries keep every item of a list you gave",
        "\"Save this to Notion\" now really goes to Notion (it used to follow the default notes place and could "
        "still say Notion). Phone: \"send this to my phone\" (text, a link or the PC clipboard: copied there and "
        "shown as a notification), \"where's my phone?\" with a map link, Do Not Disturb on/off",
        "After you confirm something (a message, a reply, an install, organising a folder) Jarvis now tells you "
        "how it really went; before, the result only reached the log, so Jarvis could only guess",
        "PC care: Wi-Fi (what you're on, networks around, switch network, the Wi-Fi password), \"update all my apps\" "
        "(winget, confirmed), Recycle Bin size and emptying, an internet speed test, what starts with Windows, "
        "battery health (wear and cycles), and your local / Tailscale / public IP",
        "Daily backups of Jarvis's memory, conversation log and settings to OneDrive/JARVIS Backups (keys and "
        "passwords blanked unless you allow them); \"restore my Jarvis backup\" after a reinstall",
        "Phone app: a ⋮ button opens \"Permissions & setup\" (phones have no menu key, so those switches were "
        "out of reach), with a tick or cross for each permission and one tap to fix it, including battery "
        "restrictions that kill the link; \"Share → Jarvis (to my PC)\" from any app puts text on the PC "
        "clipboard and opens links there; the PC says when the phone battery is low; \"what did Mum text me?\" "
        "reads your texts; opening apps or links on the phone now says when Android blocked it instead of "
        "claiming it worked; headphones and Bluetooth headsets are used when connected",
        "Smaller fixes: repeated notices no longer stack up as identical cards; the header and footer use your "
        "name from memory when the setup name was 'sir'; WhatsApp from the PC presses Enter only when WhatsApp is "
        "in front and adds your country code to local numbers; organising Downloads leaves files that are still "
        "downloading; \"sleep\" really sleeps; temp cleanup leaves anything used in the last day; a forgotten "
        "dictation saves itself after four quiet minutes",
        "\"Take a screenshot\" was only opening the Snipping Tool and waiting for a drag, so nothing was ever "
        "saved; it now saves the whole screen (\"snip\" still opens the tool). Study sessions have a focus guard: "
        "if YouTube, a game or social media holds the screen for a minute during a block, Jarvis nudges you back",
        "Phone: \"set an alarm for 7 on my phone\", and with the accessibility switch on, \"take a screenshot on my "
        "phone\" and \"lock my phone\"; the phone timer's label and the send-to-phone heading now reach the phone",
        "If Jarvis says \"saved\", \"noted\" or \"I've added it\" in a turn where no tool ran, it is told at once "
        "to do it properly or say it isn't saved — the \"it said it saved it and hadn't\" problem, caught as it happens",
        "The always-listening phone no longer streams silence: it sends the microphone only while someone talks "
        "(plus a moment either side), which saves roughly 100 MB of mobile data an hour and battery; the PC "
        "microphone stays off the whole time the phone is your speaker (switch in ⋮ → Permissions & setup)",
        "\"Hey Jarvis\" on the phone: the phone listens all the time once the app is open (no button), and nothing it "
        "hears reaches Jarvis until the PC's wake-word detector hears \"Hey Jarvis\" in it — then the whole sentence "
        "goes through, with a chime and a buzz, and the conversation flows until it's quiet for a while. Tap the orb "
        "to talk without the phrase, long-press to send it back to waiting; the screen says which state it's in. "
        "If the PC hasn't got the wake word yet it sets it up once and listens to everything meanwhile",
        "Protocols, Tony-style: \"create a night protocol: lock the PC, phone on Do Not Disturb, lights off\", then "
        "\"initiate night protocol\" runs every step (anything that needs your OK still asks); \"what protocols do I "
        "have?\", add or delete steps by voice",
        "\"Run diagnostics\": a status readout of processor, memory, graphics, disks, temperatures, battery, internet "
        "latency, whether your Gemini key is answering (or blocked / out of quota), Tailscale, the phone link, backups "
        "and the wake word, with Jarvis saying only what needs attention",
        "A controllable agent: \"what are you working on?\" lists everything running in the background (installs, "
        "updates, deep thinking, speed tests, dictation, Claude Code jobs, agent tasks) and \"stop that\" / \"cancel "
        "the install\" stops it — or says plainly when something can't be stopped half-way",
        "Interrupting: \"stop\", \"wait\", \"hold on\" now just stop Jarvis (no \"okay, stopping\"), \"go on\" picks up "
        "where it was cut off, and tapping the orb on the phone while Jarvis talks cuts it off instantly on both devices",
        "A more alive hologram: a wireframe globe turns inside the core, a field of motes drifts in while Jarvis "
        "listens and is blown outward when it speaks, live processor / memory / network / graphics gauges sit "
        "around the dial, the whole thing leans slightly toward your mouse, and every new card is projected — a "
        "beam from the core, the frame drawing itself, a scan line revealing the content",
        "One Jarvis instead of a menu of agents: background work picks its own way of working (research with "
        "checked sources, price hunting, a study pack, a news digest, or general work) from what you ask — "
        "nobody has to choose a \"researcher\" or a \"general\" agent any more",
        "Easier to drive: the tray icon has a Quick menu (diagnostics, what's running, stop everything, screenshot, "
        "back up, what did I miss) and a wake-word switch, and a confirmation that goes up while Jarvis is hidden in "
        "the tray pops up a notification. Phone: a Jarvis tile in the pull-down Quick Settings, Mute and Stop on the "
        "listening notification (tap it to open the app), \"Tailscale looks off — tap to open it\" when the PC can't "
        "be reached, and long-press the conversation to copy it",
        "Talk to the display like Tony: \"close that\", \"close the weather\", \"clear the screen\", \"pin the calendar\", "
        "\"expand the email\", \"full screen\", \"switch to panels\", \"hide\" — and the phone's orb now has the same "
        "living layers as the PC (glow, drifting motes, ripples on loud moments, a turning globe in the core)",
        "\"Sir, Mum is calling your phone\": when your phone rings, the PC says who it is (or shows a card if you're "
        "busy), and \"answer it\" / \"decline it\" presses the call's own buttons on the phone (needs notification access)",
        "Confirm from the phone: when Jarvis needs your OK (a text, an install), the phone shows it with CONFIRM and "
        "CANCEL — in the app and as a notification you can answer from the lock screen; a stale card can never "
        "confirm a different request",
        "Fixed the Android build error (\"Can not extract resource\" in mergeDebugResources)",
        "Deep thinking is sturdier: a model your OpenAI key can't call is skipped for the next one, the real "
        "OpenAI error is shown instead of a guess, and after every route fails it waits five minutes instead "
        "of failing again and again",
    ]},
    {"version": "LIX", "date": "2026-11-26", "items": [
        "The phone is now Jarvis's microphone and speaker: it listens all the time (no button), plays "
        "Jarvis's own voice (same accent and personality as on the PC), the PC goes quiet while you use the "
        "phone so only one device answers, and what Jarvis shows on the PC appears on the phone too",
        "More hands: Bluetooth on/off and device list, install/uninstall apps (winget), run commands, "
        "tidy a messy folder by file type (with undo), open websites, and \"play my liked songs\"; on the "
        "phone: open any app or link, Bluetooth/Wi-Fi settings pages, volume, flashlight, timers, media keys, "
        "navigation. Anything that changes the PC asks you to confirm first; disk-wiping commands are refused",
        "Read and answer your phone's messages: \"any WhatsApp messages?\", \"reply to Aarav: on my way\" "
        "(shown for edit/confirm, sent through the notification's own Reply button, so it works for WhatsApp, "
        "Telegram, Messages and more), new chat messages announced as they arrive, \"did anyone call?\"; "
        "plus shut down / restart / sleep the PC (with a delay, confirmed) and clearing temp files",
        "WhatsApp that works: \"WhatsApp Mum I'm late\" finds her number (from your phone's contacts), shows "
        "the message to edit or confirm, opens the right chat and sends, from the PC or from the phone",
        "When Jarvis can't reach Google it now says why on screen (usage limit, blocked or invalid key, "
        "billing, Google overloaded, no network) instead of silently looking frozen",
        "The window footer credits you instead of the original author (the original credit stays in "
        "the README and LICENSE, as the licence requires)",
        "Jarvis can see inside the computer and act on it: which programs use the GPU/CPU/memory/disk/"
        "network/a port, find files on every drive (instant, from an index), what's taking disk space, "
        "delete to the Recycle Bin and close programs (always confirmed), and hand whole-computer jobs "
        "(\"clean up my D: drive\") to Claude Code, which proposes a plan first and runs it only on your confirm",
        "Hub mode: tell Jarvis \"this PC is my hub\" (or tick it in CONVERSATION & PRESENCE) and it stays awake "
        "while plugged in, starts at login and lives in the tray, so your phone can always reach it; ask "
        "\"hub status\" to see which phones are linked, the Tailscale address and what's holding it awake",
    ]},
    {"version": "LVIII", "date": "2026-11-26", "items": [
        "Releases are now numbered by Mark, like the project itself: this is Mark LVIII, "
        "the next will be Mark LIX (no more v1.x)",
        "Android app (android/): pair your phone with a Jarvis PC, talk or type, and make it "
        "the phone's assistant (long-press power); see android/README.md",
        "Jarvis can use your phone: \"call Mum\", \"text Aarav I'm running late\", \"find my phone\", "
        "\"how's my phone's battery\" — calls and texts always wait for your confirm",
        "Paired phones are remembered across Jarvis restarts (they used to be forgotten, which made "
        "the app ask to pair again); the PC stays awake on mains power while a phone is connected",
        "Deeper thinking on its own: when a question needs real reasoning, Jarvis isn't sure, or you "
        "doubt it in any words, it hands the question (with the conversation and your memory boxes) to "
        "a stronger model — your OpenAI keys (several, rotated when one runs out) or Claude through your "
        "subscription — and brings back the analysis; \"use Claude\" / \"add this OpenAI key\" by voice",
        "No more pairing code for your own devices: a phone on the same Tailscale account as the PC "
        "connects with just the address (others still need the key from Remote Control)",
    ]},
    {"version": "1.8", "date": "2026-11-30", "items": [
        "Phone pairing endpoint for the new Android app (android/): pair once with the Remote "
        "Control key and the phone is remembered",
    ]},
    {"version": "1.7", "date": "2026-11-29", "items": [
        "Memory boxes: 'WHO YOU ARE' (Jarvis's own character and rules) and 'THE ESSENTIALS' "
        "(what matters most about you) are always in front of Jarvis, in full, every session, "
        "and steer what it says. Tell it \"remember this always\" or \"this is who you are to me\"",
        "Claude on the web: opens your Chrome profile straight to your Jarvis session (or the "
        "Claude desktop app on a work laptop), pastes requests into it, and sends on your 'send it'. \"Add X to yourself\" drafts a proper "
        "feature request for Claude Code to build and open a pull request for",
        "'Diagnose Claude Code' and a phone-link check tell you exactly which step is broken "
        "and the one command that fixes it",
        "'Set up Notion' walks the setup step by step and takes the secret from your clipboard",
        "Jarvis lives in the system tray: closing the window keeps it listening, Ctrl+Alt+J brings "
        "it forward from any window, and Quit really quits",
        "Conversation handoff: the last turns follow you between devices (needs device sync); "
        "ask \"where were we on the desktop?\" any time",
        "'Send it' brings the Claude window forward itself, so it works from any window",
    ]},
    {"version": "1.6", "date": "2026-11-28", "items": [
        "Immersive layout: the holographic display fills the window; what Jarvis shows you "
        "slides out of the core as cards that drift away (pin or expand them), with live "
        "captions of the conversation and a slim command bar. F2 or ◫ switches to the panels",
        "Talking over Jarvis now stops it: real echo cancellation (the kind video calls use) "
        "tells your voice from its own, even on laptop speakers",
        "Phone dashboard over Tailscale: the firewall fix now also marks the Tailscale "
        "connection as private (and only that one)",
        "Updates no longer stop with 'files changed by hand' because of Jarvis's own settings",
        "One personality instead of voice presets: shape it by talking (\"be more sarcastic\", "
        "\"stop calling me sir\", \"a slight British accent\"); it applies at once, no reconnect, "
        "and is remembered. The persona presets are gone",
        "Changing the voice no longer loses the conversation: the last turns carry over, and "
        "it waits for the end of the sentence",
    ]},
    {"version": "1.5", "date": "2026-11-27", "items": [
        "Holographic HUD: rings that turn with what Jarvis is doing, a live voice spectrum, "
        "and satellites for each tool, panel and alert (HUD button cycles holo / face / core)",
        "Knows when you're talking to someone else and stays quiet; \"I'm talking to "
        "someone\" / \"I'm back\" pause and resume, with a summary of what you missed",
        "Busy or away? Alerts become cards that stay on screen (and a phone ping when you're "
        "away); when you're free it just tells you, and suggests what to do next",
        "Confirm or cancel by voice: say \"confirm\" or \"cancel\" instead of clicking",
        "Claude Code control: \"ask Claude Code to …\" in your projects — plan first, "
        "\"go ahead\", follow-ups, status, stop, open a window",
        "Voice personas: British butler, Irish co-pilot, mission control, Australian coach, "
        "deep mentor, Indian English, or your own; eight voices in Customize",
        "Audio follows your devices: headphones or Bluetooth connecting or disconnecting "
        "switches over by itself",
        "Phone dashboard works over Tailscale (QR code uses the 100.x address), with an "
        "optional secure link so the phone microphone works",
    ]},
    {"version": "1.4", "date": "2026-11-26", "items": [
        "Life profile: Jarvis remembers who you are and everything you tell it about your "
        "studies, work, music lessons, comedy and writing, travel goals and training — with "
        "goals and a dated log for each, kept in OneDrive so every device knows",
        "Version label in the header and this What's new panel, so you can see an update landed",
        "Ask \"what's new?\" or \"what can you do?\" and Jarvis answers from this list",
    ]},
    {"version": "1.3", "date": "2026-11-25", "items": [
        "Update yourself: say \"update yourself\" — no more reinstalling",
        "Phone link (ntfy): alerts on your phone when you're away, commands from your phone, "
        "PC-to-PC control, Wake-on-LAN, queued commands for a PC that is off, per-PC permissions",
        "Proactive agents: price-drop alerts, automatic exam and interview prep, daily digest",
        "Games: \"launch Valorant\", recently played (Steam, Epic, Riot, Battle.net)",
        "Morning briefing covers your day first: calendar, important email, to-dos, weather",
        "Study timer with study mode, break quizzes from your notes and weekly stats",
        "Screen helper: \"summarise this page\", \"explain this\", save the page for later",
        "Money tracker in a Google Sheet with budgets",
        "Reading & watch list in Google Tasks",
        "EDIT on confirmations; drafts, replies, notes and events open editable",
        "Talking over Jarvis now interrupts it (bug fixed, on by default)",
    ]},
    {"version": "1.2", "date": "2026-11-24", "items": [
        "Claude through your Claude subscription (Claude Code) — no API key",
        "Writing voice: emails and documents written in your style",
        "Proactive alerts: important email with suggested replies, calendar from email, reminders",
        "Modes: work, study, music, watching, gaming (automatic when a game starts)",
        "Spotify on a chosen device; Google Drive & Docs; Notion; notes",
    ]},
    {"version": "1.1", "date": "2026-11-24", "items": [
        "Gmail, Google Calendar and a to-do list in Google Tasks",
        "Spotify control, Claude with an API key, background agents (digest, study coach, deal hunter)",
        "Knowledge folder, smart home (Home Assistant), memory synced between PCs",
        "One-step Windows installer",
    ]},
]


_HONORIFICS = {"sir", "madam", "boss", "mr", "mrs", "ms", "miss", "maam", "ma'am", "master", "chief", "dear", "friend"}


def owner_first_name() -> str:
    """The owner's first name: the name typed at first launch, or, when that was an honorific like
    'sir', the name Jarvis has in memory (from 'my name is…' / 'call me…'). '' when neither is known."""
    try:
        from memory.config_manager import get_user_name
        parts = (get_user_name() or "").strip().split()
        if parts and parts[0].strip(".,").lower() not in _HONORIFICS:
            return parts[0].strip(".,")
    except Exception:
        pass
    try:
        from memory.memory_manager import load_memory
        ident = load_memory().get("identity", {}) or {}
        for key in ("name", "first_name", "preferred_name", "nickname"):
            v = ident.get(key)
            v = v.get("value") if isinstance(v, dict) else v
            parts = str(v or "").strip().split()
            if parts and parts[0].strip(".,").lower() not in _HONORIFICS:
                return parts[0].strip(".,")
    except Exception:
        pass
    return ""


def edition_name() -> str:
    """'YUGAM EDITION' from your name (first launch, or what Jarvis remembers), else 'PERSONAL EDITION'."""
    first = owner_first_name().upper()
    return f"{first} EDITION" if first else "PERSONAL EDITION"


def entry_tag(version: str) -> str:
    """'LVIII' -> 'MARK LVIII'. The fork's early updates ('1.8') were updates of Mark LVII:
    'MARK LVII · UPDATE 8'. Releases are named by Mark only — never 'version'."""
    if version[:1].isdigit():
        return f"MARK LVII · UPDATE {version.split('.')[-1]}"
    return f"MARK {version}"


def tag() -> str:
    """This release, for display: 'MARK LVIII'."""
    return entry_tag(VERSION)


def label() -> str:
    """The edition line; the Mark itself is shown beside it by the header."""
    return edition_name()


def whats_new_text(all_versions: bool = False) -> str:
    entries = CHANGELOG if all_versions else CHANGELOG[:1]
    out = []
    for e in entries:
        out.append(f"{entry_tag(e['version'])} — {e['date']}")
        out += [f"  • {i}" for i in e["items"]]
        out.append("")
    return "\n".join(out).strip()


def unseen() -> bool:
    """True once after each update (per computer)."""
    try:
        from memory.config_manager import get_plugin_setting
        return str(get_plugin_setting("edition", "last_seen", "") or "") != VERSION
    except Exception:
        return False


def never_seen() -> bool:
    try:
        from memory.config_manager import get_plugin_setting
        return not get_plugin_setting("edition", "last_seen", "")
    except Exception:
        return False


def marks_since_seen() -> int:
    """How many CHANGELOG entries are newer than the last one looked at on this computer."""
    try:
        from memory.config_manager import get_plugin_setting
        last = str(get_plugin_setting("edition", "last_seen", "") or "")
    except Exception:
        return 0
    for i, e in enumerate(CHANGELOG):
        if e["version"] == last:
            return i
    return len(CHANGELOG) if last else 0


def mark_seen() -> None:
    try:
        from memory.config_manager import save_plugin_config
        save_plugin_config("edition", {"last_seen": VERSION})
    except Exception:
        pass
