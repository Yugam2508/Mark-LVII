# Jarvis data (private)

Jarvis's memory and settings, kept in step between your computers by
`plugins/device_sync.py` in the Mark LVII code. Keep this repository **private**.

| File | What it is |
| --- | --- |
| `long_term.json` | what Jarvis knows about you (merged entry by entry) |
| `settings.json` | shared settings: names, voice, plugins on/off, plugin options |
| `secrets.enc` | API keys and tokens, encrypted with your sync passphrase |
| `files/` | places, protocols and other small memory files |
| `handoff_*.json` | each computer's last few turns, so the other can carry on |

This can be its own repository, or a `jarvis-data` branch of a private code repository.

Not here, on purpose: microphone and speaker choices, window scale, folders and paths, the
routines (they would run twice), the word-for-word conversation log and screen time.

Edit nothing here by hand while Jarvis is running; change things in Jarvis instead.
