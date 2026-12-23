# Running Jarvis on a local model

Jarvis can think with a model on your own PC (Ollama, LM Studio, llama.cpp,
vLLM, Jan) instead of Gemini. Your voice, transcript and tool calls then stay
on the machine. This page covers setup on Windows, and what Jarvis now handles
for you automatically.

## The easy way

Tell Jarvis **"get ready to work offline"** and confirm on the screen. It looks at
the graphics card, memory and disk, installs Ollama if it is missing, downloads the
model that suits this PC (it says which one and how big first), gives it a trial
command, and gets speech recognition ready too. You can keep working meanwhile, and
asking again carries on where a download stopped.

| Graphics memory | Model | Download |
|---|---|---|
| 22 GB or more | qwen3.5:27b | 17 GB |
| 10 GB or more | qwen3.5:9b | 6.6 GB |
| 6 GB or more | qwen3.5:4b | 3.4 GB |
| 4 GB, or none but 8 GB of memory | qwen3.5:2b | 2.7 GB |

That model then stands by. Nothing else has to be chosen: it takes over when the
internet or the Gemini quota runs out. Try it with "practise being offline".
Follow the steps below only if you want a local model to do **all** the thinking,
or prefer another program than Ollama.

## Setup by hand (Windows, about 15 minutes)

1. **Install Ollama** from <https://ollama.com/download> and start it. A
   llama icon shows in the tray when it is running.
2. **Pull a model that can use tools.** In PowerShell:

   ```powershell
   ollama pull qwen3.5:9b      # 12 GB+ GPU
   # or: ollama pull qwen3:8b  # 8-10 GB GPU
   # or: ollama pull granite4.2:3b   # small GPU or CPU only
   ```

   Jarvis needs a model with tool support (listed at
   <https://ollama.com/search?c=tools>). A model without it still works,
   because Jarvis gives it the tools as text, but it gets them wrong more often.
3. **Optional but recommended: keep the model loaded.** In PowerShell, then
   restart Ollama from the tray:

   ```powershell
   setx OLLAMA_KEEP_ALIVE "-1"
   ```

4. **In Jarvis, open the providers panel and pick MY OWN SETUP.**
   - ① HEARING: *Whisper on this computer*
   - ② THINKING: *Ollama*. Press REFRESH, pick your model, then TEST.
   - **↺ IF THINKING FAILS: *Google Gemini*.** This step is optional. It uses
     the Gemini key you already have.
   - ③ SPEAKING: Piper, your system voice, or ElevenLabs.
5. Press **SAVE & APPLY**. The log should show:
   - `SYS: qwen3.5:9b can now read 16,384 tokens at once`
   - `SYS: qwen3.5:9b loaded in Ollama and kept ready for 30m`

LM Studio works the same way. Start its server (Developer tab → Start Server,
port 1234), load a model, and pick *LM Studio* in ② THINKING. For llama.cpp,
start `llama-server` with `--jinja`. Without that flag it refuses tool lists.

## What Jarvis now does on its own

| Problem | What happens now |
|---|---|
| Ollama reads only **4,096 tokens** on GPUs under 23 GB and on CPU. It cuts the start of the prompt without saying so, and the start is the system prompt and the tool list. | On connect, Jarvis makes `jarvis-<model>:16k`, a settings-only copy that shares the same weights and downloads nothing, with a 16k window, and talks to that copy instead. You can change the size under MORE → *Context window (Ollama)*. Use 8192 on a small GPU. 4096 leaves Ollama alone. |
| The first question after a restart waits for the model to load. | The model is loaded before you speak, and kept loaded for *Keep loaded (Ollama)*, which defaults to 30m. |
| A local model writes its tool call as text, for example `<tool_call>{…}</tool_call>`, `<\|python_tag\|>`, `[TOOL_CALLS]` or bare JSON. Jarvis used to read it aloud, and the tool never ran. | The call is held back from the voice and run. Text that is not a call is still said. |
| A model without tool support answers `does not support tools`, so every turn failed. | Jarvis switches that model to tools-as-text for the session and retries the same turn. |
| A small model can hold 14 tools, and Jarvis has almost 190, so most could never be used. | A few everyday tools are always there and the rest are chosen from your words, for each request. If the choice was wrong, the model can ask for more. |
| A small model writes `volumeUp` for `volume_up` or `app` for `app_name`. | What can only mean one thing is corrected. Anything else goes back to the model with what was wrong, and never runs. |
| Gemini's instructions were 52,000 characters, more than a local model can read. | Models on your own hardware get their own short instructions (`core/prompt_local.txt`). |
| Searching your files and memories by meaning needed a model you had to know about. | "Get ready to work offline" downloads EmbeddingGemma (0.34 GB) too. It is used for "what do my notes say about…" and for memories. |
| Models like qwen3.5 think silently before every answer. | Thinking is switched off for spoken answers. |
| The Gemini voice runs out of quota. | Jarvis says so and carries on: Google's text models if they still answer (a separate quota), otherwise the local model. It checks after 5, 10, 20 and then every 30 minutes, and goes back between two sentences, never in the middle of one. |
| Ollama isn't running, the model isn't pulled, or a cloud quota is gone. | If you chose a backup model, it answers the turn, as long as the main model hadn't said a word yet. Jarvis tries the main model again about 90 seconds later. The switch is always written to the log. |

## Checking it

- `ollama ps` should show the `jarvis-…` model with CONTEXT 16384.
- Without a microphone, type in the Jarvis chat box: "open notepad". It should
  open Notepad, and you should not hear any JSON.
- Stop Ollama and ask something. With a backup set, Gemini answers and the log
  says `answering with the backup model`.

## Developer notes

- Tests: `python -m providers._tests`, `providers._tests_tool_choice` and
  `core._offline_tests`. They need no network and use mock servers.
- Tried for real in December 2026 with Ollama 0.40 and qwen3.5:2b on four processor
  cores: 26 of 28 spoken-style requests used the right tool or rightly none. An answer
  took 2 to 20 seconds; reading the tools is the slow part, at about 160 tokens a
  second, so a PC without a graphics card is offered fewer at a time. Describing the
  extra tools in the message instead of the tool list was tried and does not work:
  the model ignores them.
- Code: `providers/engine_pipeline.py` (backup model, `_ToolTextFilter`,
  `_salvage_calls`, tools-as-text retry) and `providers/llm_openai.py`
  (`warmup`, `_ollama_prepare`), `providers/tool_choice.py` (which tools, and
  repairing calls), `core/local_setup.py` (hardware, installing, downloading) and
  `core/offline.py` (when to switch, and to what).
- The backup is stored as `providers.pipeline.llm_backup` in
  `config/api_keys.json`.
