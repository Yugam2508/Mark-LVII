"""core/home — home routines ("I'm home", "goodnight", "leaving"), presence, and the Alexa bridge.

    steps.py     a step in plain words -> something that runs without a model
    runner.py    runs a routine's steps through a host (this PC today, the Raspberry Pi hub later)
    store.py     memory/home_routines.json and the starter routines
    presence.py  home/away from the phone's Wi-Fi, with debouncing
    alexa.py     Echo speaks / Alexa routines (Voice Monkey), and the "tell Jarvis …" Alexa skill
    service.py   glue on this machine: triggers (time, presence, webhook, Alexa) and the desktop host

Everything but service.py is standard library (+ requests/cryptography in alexa.py), so it moves to the hub.
"""
