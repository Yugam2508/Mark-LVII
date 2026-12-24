# How Jarvis is put together

For whoever changes the code. The rules to follow are in [AGENTS.md](../AGENTS.md).

```
 phone app (android/) ──┐                      ┌─ memory/      facts, people, backups
 browser, /home ────────┼─ dashboard/server.py ┤
 another PC, the hub ───┘   (over Tailscale)   ├─ core/        voice, tasks, routines, sync, safety
                                               │
 microphone ─► main.py ─► Gemini Live ─► tools ┼─ actions/     what drives the computer
              (or providers/: your own model)  └─ plugins/     everything else, one file per ability
                    │
                    └─► ui.py + gui/   the window
```

- **A conversation.** `main.py` streams the microphone to Gemini Live and plays what comes back. The model answers or calls a
  tool. A tool returns a short sentence that says what really happened (`core/outcome.py`), and the model says it.
- **Tools.** Every file in `actions/` and `plugins/` is found at start-up. A few everyday ones are declared to the model; it
  reaches the others through `use_ability` (`core/toolset.py`), which keeps the start of a conversation small.
- **Clear commands** ("volume to 40") run by rule, without waiting for the model.
- **Anything unprompted** goes through one judge, `core/attention.py`.
- **Anything risky** waits for a yes: `core/confirm.py`, `core/injection_guard.py`, `core/guest_guard.py`, `core/path_guard.py`.

## Folders

| Folder | What is in it |
|---|---|
| `core/` | The voice, wake word and echo; `core/tasks/` background work; `core/routines/` timed routines; `core/home/` AC, remotes, home routines and moving the home; `core/box.py` the hub without a screen; `core/gitsync.py` the encrypted sync; `core/edition.py` the Mark and changelog |
| `plugins/` | One ability per file. A leading `_` marks a helper or a test. `_template.py` is the start of a new one |
| `actions/` | Built-in abilities that drive the computer |
| `providers/` | Other engines: local or hosted models, speech recognition, voices. Not loaded unless one is chosen |
| `memory/` | What Jarvis remembers, how facts are merged, and encrypted backups |
| `gui/` | The window and the big screen; `ui.py` is what tools see as `player` |
| `dashboard/` | The web server for the phone app, the browser page and `/home` |
| `agents/` | Background agents, one Markdown file each |
| `android/` | The phone app (Kotlin), with its own [README](../android/README.md) |
| `changes/` | One small file for each change that has no Mark yet |
| `config/` | Keys and settings, made on first start and never committed |

## Tests

`python run_tests.py --jobs 4` compiles and imports everything, checks every tool as the app loads it, looks for keys in
the code and runs all self-tests, twelve simulated days among them (`--no-days` leaves those out). It needs no network, microphone, key or screen. GitHub runs it on Windows and Linux for
each pull request, builds and tests the phone app when `android/` changed, and does real installs when an installer changed.

Third-party asset: `core/face_model.obj` is the [MediaPipe](https://github.com/google-ai-edge/mediapipe) canonical face model
(Apache License 2.0).
