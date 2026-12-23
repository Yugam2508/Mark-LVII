# Voice guide

How to set up, check and fix JARVIS's voice on a PC. Nothing here is required:
every voice feature is optional and the app runs without any of them.

## 1. Setup on Windows

1. Pick how you will talk to it. Best to worst for echo: **headset**, **USB
   speakerphone**, **phone as desk mic + PC speakers**, **PC speakers + any mic**.
2. In JARVIS: open the audio panel (the gear), choose your microphone and speakers.
3. Install the optional parts (each one is independent; skip what you do not want):

   | Feature | Command |
   |---|---|
   | Microphone and speakers | `pip install sounddevice` |
   | Echo cancellation (needed on speakers) | `pip install livekit` |
   | "Hey Jarvis" wake word | `pip install openwakeword` |
   | **Faster replies**, longer waits on half sentences, stop-word backup, quick commands, local speech recognition | Installed by setup. If that failed: `python setup.py` again |
   | Recognising your voice vs others | `pip install sherpa-onnx` |
   | Local Kokoro voice | `pip install kokoro-onnx` |

4. Say **"Jarvis, test my voice setup"**. It listens to the room, plays a short
   sweep through the speakers, measures the wake word, and shows a panel with
   every missing package and the exact fix. There is also a button at
   gear, PLUGIN SETTINGS, VOICE SETUP.
5. Say **"Jarvis, set up my voice"** for the guided version: microphone, echo,
   wake word, your voiceprint, and a "say stop while I talk" trial. Say "skip"
   to pass any step.

## 2. Voice commands

| Say | Does |
|---|---|
| "test my voice setup", "run a voice check" | the checklist above |
| "set up my voice" | the guided wizard (go / skip / status) |
| "learn my voice", "forget my voice" | enrol or delete your voiceprint |
| "is that me?", "who am I talking to?" | live voice check |
| "voice recognition stricter / more relaxed" | voiceprint threshold |
| "call me Yugam" | how it addresses you |
| "be briefer", "give more detail" | answer length |
| "wait longer before answering", "stop cutting me off" | patience |
| "stop", "wait", "hold on", "pause", "quiet", "enough" | it stops at once and listens |
| "speak faster / slower", "louder / quieter" | its voice speed and volume |
| "quiet mode on / off", "night mode" | quiet hours |
| "repeat that", "say that again" | replays the last answer |
| "Jarvis, ..." or "hey Jarvis" | names you as the one it is addressed to |
| "I'm talking to someone" | private mode: it ignores speech unless named |

Who-I-am-talking-to has three modes (gear, WHO I'M TALKING TO): off, smart
(default) and strict. Wake word tuning is under WAKE WORD (sensitivity,
threshold override, model).

### How it takes turns

With `faster-whisper` installed, this PC reads along and decides when your sentence is
over, instead of leaving it to a fixed pause:

- "What's the weather tomorrow?" is passed on about 0.7 s after you stop (it was 1.4 s).
- "Open Spotify and..." gets about 2.4 s before he answers (it was 1.4 s).
- If you go on talking just as his reply is ready, he holds it.
- With your voiceprint enrolled, he goes silent the moment anyone talks over him, and picks
  up where he was if it wasn't you.
- Words clearly meant for someone else (another voice, "I'm talking to someone", a call) get
  no answer and run nothing. In strict mode that goes for anything without his name.

Switch the first two off under gear, PLUGIN SETTINGS, MANNERS. "Test my voice setup" shows how long his
first word has been taking.

The phone app does the same when it answers without the PC, with nothing to install: it goes by how
loud you are and by the words Gemini writes down. A finished sentence is passed on about 0.7 s after you
stop, an unfinished one after 2.4 s, and one with no words yet after 1.4 s. Speaking over him pauses him;
a cough lets him go on from the same place.

## 3. Troubleshooting

**He is slow to answer.**
Run the voice check and read "Reply speed". Without `faster-whisper` he waits 1.4 s after every
sentence; "answer faster" lowers that at the price of cutting in more often.

**Jarvis interrupts me / cuts me off mid-sentence.**
Say "wait longer before answering". If it stops itself while *talking*, it is
hearing its own voice: run the voice check, install `livekit`, lower the speaker
volume or use a headset. Set VOICE INTERRUPT sensitivity to careful.

**Jarvis does not stop when I say stop.**
It needs the cleaned mic. Run "set up my voice" and do the interruption step. On
speakers without `livekit` it cannot tell you from itself; install it, or use a
headset. `faster-whisper` gives a backup that catches a quiet "wait".

**It does not hear me.**
Voice check: "Room noise" fails with no signal means the mic is muted or the
wrong device. Pick the right microphone in the audio panel. If it hears you but
ignores you, the wake word threshold is too strict, or the voiceprint rejects
you: say "voice recognition more relaxed".

**It wakes by itself.**
Say "how is the wake word doing" for the numbers, then raise Threshold override
to the value the voice check suggests, or set sensitivity to strict. A TV or a
call in the room is the usual cause.

**Echo: it answers itself, or loops.**
Use a headset or a speakerphone, or `pip install livekit` and lower the speaker
volume. The echo test reports how many dB the canceller removes; under 15 dB is
weak.

**It answers other people.**
Enrol your voice ("learn my voice") and keep WHO I'M TALKING TO on smart or
strict.
