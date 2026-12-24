"""
The second way to hold the conversation: speech in, a model, speech out.

WHAT IT IS
    Gemini Live is one socket carrying audio in, audio out, transcripts and tool
    calls together, with the turn boundary decided by the server. This is the
    same conversation assembled from three separate pieces — an STT, an LLM and
    a TTS — behind an object that emits the events main.py already reads.

    Everything upstream of `receive()` is unchanged: the avatar, the lip-sync,
    the self-echo guard, push-to-talk, the wake word, undo, the confirmation
    gate, memory, and every action and plugin. They cannot tell which engine is
    running, and that is the whole design.

WHAT IT HONESTLY COSTS
    Live answers in roughly 0.3-0.6s because there is no separate recognition
    step, no separate synthesis step and no round trip to find the end of a
    turn. Here there are all three, in series. On ordinary hardware expect
    1.5-4s, and a turn that calls a tool costs TWO model round trips rather than
    one, because a stateless chat API has to be asked again with the result.

    So this is not a faster assistant. It is the assistant continuing to work
    when the quota is gone, the network is down, or the microphone is not
    allowed to leave the building.

THE DEADLOCK THIS FILE IS SHAPED AROUND
    main.py calls `send_tool_response()` from INSIDE its `async for` over
    `receive()` — see the tool_call branch of `_receive_audio`. If that call
    waited for the generation it triggers, it would be waiting for events that
    only the loop it is blocking can consume. The whole turn would stop, once,
    on the first tool call, and look exactly like a model that hung.

    So every send method here does the same thing: record what happened, kick
    off work as a task, return. Nothing that main.py awaits ever waits for the
    model.

NO LANGUAGE LOGIC ANYWHERE IN THIS FILE
    Not a keyword, not a greeting, not a locale check. What language the
    assistant speaks is decided by the system prompt and the model, exactly as
    it is on Gemini. The STT is asked to detect rather than told what to expect,
    and the transcript is passed through without being inspected.
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import re
import sys
import time
from typing import Any, AsyncIterator, Optional

from . import schema, tool_choice
from .base import DEFAULT_CAPS, FunctionCall, Msg, ServerContent

_announcing = contextvars.ContextVar("announcing", default=False)       # Msg.announced for what is sent now

# How much conversation to carry. Gemini Live compresses its own context with a
# sliding window server-side; a stateless chat API has no such thing, so the
# window is kept here.
#
# Counted in characters rather than tokens on purpose: a real tokenizer would
# mean a dependency and a model-specific vocabulary, and the number it produces
# would still be an estimate for every model but one. Four characters per token
# is close enough for a budget whose only job is to stay well inside a context
# window.
_DEFAULT_HISTORY_CHARS = 24_000

# ── Finding the end of a turn ────────────────────────────────────────────────
# Gemini Live decides this on the server: it hears the user stop and closes the
# turn. Nothing here does that for us, so it is decided from the audio.
#
# Deliberately energy and silence, not a model. A neural voice-activity detector
# would be better at it and would also mean a second download, a second thing to
# warm up and a second thing that behaves differently per platform. Push-to-talk
# remains the exact answer for anybody who wants one; this is what makes the
# engine usable without it.
#
# The threshold is not a constant. A fixed one is wrong in both directions — it
# never triggers in a noisy room and never stops in a silent one — so the noise
# floor is measured continuously from the quietest recent frames and speech is
# whatever stands well above it.
_VAD_SILENCE_MS = 700      # quiet for this long after speech = the turn ended
_VAD_MIN_SPEECH_MS = 250   # shorter than this is a cough, a click, a door
_VAD_MAX_TURN_S = 30.0     # a runaway stream is flushed rather than kept for ever
_VAD_FLOOR_MARGIN = 3.5    # speech is this many times the measured noise floor
_VAD_ABSOLUTE_MIN = 0.006  # ...and never below this, so a silent room's own
                           # floor of near-zero cannot make hiss into speech

# ── Stopping a model that will not stop ──────────────────────────────────────
# Gemini Live ends a turn itself. A chat API does not: every tool result is a
# fresh request, and if the model answers it with the same tool call again, the
# loop has no floor.
#
# It happened on the first real attempt. "open whatsapp" opened WhatsApp four
# times — the tool worked, returned "Opened WhatsApp", and a small model asked
# for it again rather than replying. Every repeat launched the application
# again, on top of the copy already running.
#
# Two limits, because they catch different faults. A REPEATED call is a model
# that did not understand the result it got, and re-running the tool is
# actively harmful — so it is answered from what the tool already returned and
# never reaches the app twice. A long chain of DIFFERENT calls is a model
# wandering, which is not harmful but is not converging either, so it is capped
# and told to answer with what it has.
_MAX_TOOL_ROUNDS = 4

# ── A backup model ───────────────────────────────────────────────────────────
# After the main model fails, the backup answers every turn for this long
# before the main one is tried again. Long enough that a dead server costs one
# wait rather than one per turn; short enough that starting Ollama mid-session
# is noticed within a couple of minutes.
_PRIMARY_REST_S = 90.0


class PipelineEngine:
    """STT -> LLM -> TTS, wearing the Live session's interface."""

    def __init__(self, llm, stt=None, tts=None, *, config=None,
                 log=None, history_chars: int = _DEFAULT_HISTORY_CHARS,
                 backup=None, find_backup=None, small_config=None):
        self._llm = llm
        # A second model that answers when the first one cannot — Ollama not
        # running, a model that was never pulled, a cloud key out of quota. It
        # is only ever used for a turn that failed BEFORE a word was said, so
        # nobody hears half an answer from one model and the rest from another.
        self._backup = backup if backup is not llm else None
        # Asked once for a model nobody configured, when the main one fails and
        # there is no backup: () -> a model or None (core/offline.local_llm).
        self._find_backup = find_backup
        # (caps) -> the session config for a small model. A local backup behind a
        # hosted model cannot hold the instructions written for that one.
        self._small_config = small_config
        self._primary_rest_until = 0.0
        self._on_backup = False
        # Models that answered "does not support tools" — they are given the
        # tools as text instead, for the rest of the session.
        self._prompt_only: set[int] = set()
        self._prep: dict[int, dict] = {}
        self._pickers: dict[int, tool_choice.Picker] = {}
        self._small_parts: dict[int, tuple] = {}
        self._active = llm
        self._stt = stt
        self._tts = tts
        self._log = log or (lambda m: None)
        self._history_chars = history_chars

        self.caps = dict(DEFAULT_CAPS)
        llm_caps = getattr(llm, "caps", {}) or {}
        self.caps.update({
            "tools": bool(llm_caps.get("tools")),
            "tool_format": llm_caps.get("tool_format"),
            "max_tools": llm_caps.get("max_tools"),
            "max_tool_chars": llm_caps.get("max_tool_chars"),
            "vision": bool(llm_caps.get("vision")),
            "audio_out": tts is not None,
            # A local pipeline has no server deciding when the user has started
            # talking over it. Until an engine can do that, `interrupt()` stops
            # playback and this stays false rather than claiming otherwise.
            "barge_in": False,
            "non_blocking": False,
            "resumption": False,
        })

        # The system prompt and the tool declarations come from the config
        # main.py already built for the Live session — same prompt, same tools,
        # same identity, same memory. Nothing is composed twice.
        self._system = ""
        self._tools: Optional[list] = None
        self._declarations: list = []
        if config is not None:
            self._read_config(config)

        self._history: list[dict] = []
        self._queue: asyncio.Queue = asyncio.Queue()
        self._gen: Optional[asyncio.Task] = None
        self._closed = False
        # Tool calls handed out and not yet answered. A model that emits two
        # calls in one turn must have BOTH answered before the next generation,
        # or the second result arrives with no call to attach to and several
        # servers reject the whole request for it.
        self._awaiting: dict[str, str] = {}
        self._stale_ids: set[str] = set()      # calls cancelled by interrupt()
        self._loop = None                       # the loop the engine runs on
        self._patience_at = -1e9
        self._patience_val = 1.0
        # Voice consistency: see _tts_language.
        self._home_lang = ""
        self._lang_streak = ("", 0)
        self._speech_turns = 0       # user utterances heard (not injected text)
        self._lang_turn = -1
        self._lang_result = ""
        # What has already been run this turn: signature -> the result the tool
        # gave. Cleared when the user speaks again.
        self._done_calls: dict[str, str] = {}
        self._pending_sigs: dict[str, str] = {}
        self._rounds = 0
        # Speech-text track: one voice at a time (so a "one moment" filler can
        # never talk over the answer), and at most one filler per user turn.
        self._speak_lock = asyncio.Lock()
        self._filler_used = False
        self._filler_last = ""
        # Something arrived while a generation was running and still needs an
        # answer once that one is finished.
        self._followup = False
        self._mic: list[bytes] = []
        self._mic_bytes = 0
        # Turn detection state. `auto_turn` is off unless something switches it
        # on, so push-to-talk keeps behaving exactly as it does today.
        self.auto_turn = False
        self._on_turn_end = None          # set by main.py: what to do on a flush
        self.quick = None                 # set by main.py: async (text) -> a finished answer | None
        self.on_failure = None            # set by main.py: (failure line) -> the lines to say
        self._vad_floor = _VAD_ABSOLUTE_MIN
        self._vad_speech_ms = 0.0
        self._vad_quiet_ms = 0.0
        self._vad_started = False
        # Neural detector + adaptive end of turn (providers/stt_turn.py).
        # Loaded lazily on the first frame; None means "energy only".
        self._nvad = None
        self._nvad_tried = False
        self._partial: Optional[asyncio.Task] = None   # early recognition
        self._partial_text: Optional[str] = None
        # Per-turn stage timings, printed to the console when the turn ends.
        self._timing: dict = {}
        # Verdict of the last flushed turn's speaker (see flush_microphone); None
        # when no voice print is enrolled.
        self.turn_speaker: Optional[dict] = None

    # ── configuration ────────────────────────────────────────────────────────
    @staticmethod
    def _parts_of(config) -> tuple[str, list]:
        """(system prompt, tool declarations) out of the config main.py built."""
        si = getattr(config, "system_instruction", None) or ""
        decls: list = []
        for group in (getattr(config, "tools", None) or []):
            fd = (group.get("function_declarations") if isinstance(group, dict)
                  else getattr(group, "function_declarations", None))
            if fd:
                decls.extend(fd)
        return si if isinstance(si, str) else str(si), decls

    def _read_config(self, config) -> None:
        self._system, decls = self._parts_of(config)
        self._all_decls = decls
        self._base_system = self._system

        prep = self._prepare(self._llm)
        self._declarations = prep["declarations"]
        self._system = prep["system"]
        self._tools = prep["tools"]

        kept, total = len(self._declarations), len(decls)
        if prep.get("picker") and kept < total:
            self._log(f"SYS: {_name_of(self._llm)} gets the tools each request needs, "
                      f"{kept} of {total} at a time.")
        elif kept < total:
            self._log(f"SYS: {kept} of {total} tools declared "
                      f"({schema.payload_size(self._declarations):,} chars) — "
                      f"this model's budget.")

    def _prepare(self, llm) -> dict:
        """The system prompt, tool list and tool dialect for ONE model.

        Per model rather than per engine because the backup can be a different
        kind of model from the main one — Ollama with a 14-tool budget in front,
        Gemini with every tool behind it — and each must be offered what it can
        actually take."""
        key = id(llm)
        if key in self._prep:
            return self._prep[key]
        caps = getattr(llm, "caps", {}) or {}
        system, all_decls = getattr(self, "_base_system", self._system), getattr(self, "_all_decls", [])
        if caps.get("small") and self._small_config is not None \
                and not (getattr(self._llm, "caps", {}) or {}).get("small"):
            if key not in self._small_parts:
                try:
                    self._small_parts[key] = self._parts_of(self._small_config(caps))
                except Exception as e:
                    print(f"[Pipeline] no short instructions for {_name_of(llm)}: {e}")
                    self._small_parts[key] = (system, all_decls)
            system, all_decls = self._small_parts[key]
        # A small model is offered the tools this request needs, not the first
        # ones that fit (providers/tool_choice.py).
        picker = self._pickers.get(key)
        if picker is None and caps.get("small") and caps.get("tools"):
            picker = self._pickers[key] = tool_choice.Picker(
                all_decls, caps.get("max_tools"),
                caps.get("max_tool_chars"))
        decls = picker.tools() if picker is not None else schema.budget(
            all_decls,
            max_tools=caps.get("max_tools"),
            max_chars=caps.get("max_tool_chars"),
        )
        fmt = caps.get("tool_format")
        if key in self._prompt_only and caps.get("tools"):
            fmt = "prompt"
        if not caps.get("tools") or not decls:
            tools, fmt = None, None
        elif fmt == "prompt":
            # No native tool calling: the declarations become part of the
            # instructions and the reply is parsed. Less reliable than a real
            # tool API, and the engine says so through caps rather than
            # pretending the difference is not there.
            system = (system + "\n\n" + schema.to_prompt(decls)).strip()
            tools = None
        else:
            tools = schema.convert(decls, fmt)
        out = {"system": system, "tools": tools, "declarations": decls,
               "format": fmt, "picker": picker,
               # A model put in prompt mode by us, not by its declaration, still
               # speaks a chat API that may refuse tool-role messages.
               "flatten": fmt == "prompt" and caps.get("tool_format") != "prompt"}
        self._prep[key] = out
        return out

    def _choose_tools(self, llm) -> None:
        """Offer this model what the user's latest words need."""
        picker = self._prepare(llm).get("picker")
        if picker is None:
            return
        asked = next((m["content"] for m in reversed(self._history)
                      if m.get("role") == "user" and isinstance(m.get("content"), str)), "")
        # The app's own notes ("[SYSTEM_ALERT] …") are not requests.
        if not asked or asked.startswith("[") and not asked.startswith("[GUEST]"):
            return
        if picker.for_request(asked[:600]):
            self._new_tools(llm)

    def _new_tools(self, llm) -> None:
        self._prep.pop(id(llm), None)
        prep = self._prepare(llm)
        if llm is self._llm:
            self._declarations, self._tools = prep["declarations"], prep["tools"]

    def _pick_llm(self):
        """The main model, unless it failed moments ago and a backup exists."""
        if self._backup is not None and time.monotonic() < self._primary_rest_until:
            return self._backup
        if self._on_backup:
            self._on_backup = False
            self._log(f"SYS: trying {_name_of(self._llm)} again.")
        return self._llm

    def tool_names(self) -> list[str]:
        """What the model was actually offered. main.py uses this to decide what
        the assistant should be told it cannot do."""
        out = []
        for d in self._declarations:
            n = d.get("name") if isinstance(d, dict) else getattr(d, "name", "")
            if n:
                out.append(n)
        return out

    # ── history ──────────────────────────────────────────────────────────────
    def _messages(self, llm=None) -> list[dict]:
        prep = self._prepare(llm if llm is not None else self._llm)
        system = prep["system"]
        msgs = [{"role": "system", "content": system}] if system else []
        body = _lighter(self._trimmed(self._room(llm)), bool(prep.get("picker")),
                        (getattr(llm if llm is not None else self._llm, "caps", {}) or {}).get("vision", True))
        if prep.get("flatten"):
            body = _flatten_tools(body)
        return msgs + body

    def _room(self, llm=None) -> int:
        """Characters of conversation this model has room for beside its instructions.

        Only a model with a known window is held to it: past the end, a local
        server drops the oldest text without a word."""
        llm = llm if llm is not None else self._llm
        ctx = (getattr(llm, "caps", {}) or {}).get("context")
        if not ctx:
            return self._history_chars
        prep = self._prepare(llm)
        used = len(prep["system"] or "")
        if prep["tools"]:
            used += len(json.dumps(prep["tools"], ensure_ascii=False))
        # About 3.3 characters a token for English and JSON mixed, and 1,200
        # tokens left for the answer.
        return max(3000, min(self._history_chars, int((ctx - 1200) * 3.3) - used))

    def _trimmed(self, room: int = 0) -> list[dict]:
        """The tail of the conversation that fits the budget.

        Trimmed from the front, and never through the middle of an exchange: a
        tool result whose call has been trimmed away is an orphan that several
        servers reject outright, and a model that keeps the result without the
        request reads it as something the user said.
        """
        room = room or self._history_chars
        total, cut = 0, 0
        last = len(self._history) - 1
        for i in range(last, -1, -1):
            total += _weight(self._history[i])
            if total > room and i < last:       # the newest message always goes
                cut = i + 1
                break
        while cut < last and self._history[cut].get("role") == "tool":
            cut += 1
        return self._history[cut:]

    def _forget_old(self) -> None:
        """Drop what no longer fits for good, well below the limit for a local model:
        cutting a little every turn would make it read the conversation afresh every turn."""
        room = self._room()
        kept = self._trimmed(room)
        if len(kept) < len(self._history) and room < self._history_chars:
            kept = self._trimmed(int(room * 0.6))
        self._history = kept

    # ── the four methods main.py calls ───────────────────────────────────────
    async def send_realtime_input(self, *, audio) -> None:
        """Microphone PCM. Buffered until the turn ends; recognised then.

        Nothing is sent anywhere while the user is still speaking. With no STT
        configured the bytes are dropped rather than accumulated, so text-only
        operation does not grow a buffer nobody will ever read.
        """
        if self._stt is None or self._closed:
            return
        data = _pcm_of(audio)
        if not data:
            return
        self._mic.append(data)
        self._mic_bytes += len(data)
        if self.auto_turn:
            await self._watch_for_turn_end(data)

    async def _watch_for_turn_end(self, frame: bytes) -> None:
        """Decide from the audio whether the user has finished speaking."""
        from . import audio as _a

        samples = _a.to_float32(frame)
        if samples.size == 0:
            return
        import numpy as np

        ms = samples.size / _a.MIC_RATE * 1000.0
        loud = self._is_speech(samples)

        if loud:
            self._vad_speech_ms += ms
            self._vad_quiet_ms = 0.0
            # Speech resumed: any early recognition was of an unfinished turn.
            self._drop_partial()
            if self._vad_speech_ms >= _VAD_MIN_SPEECH_MS:
                self._vad_started = True
            return

        if not self._vad_started:
            # Nothing said yet. Do not let a long quiet stretch accumulate into
            # a buffer that will be transcribed as silence — keep only enough to
            # carry the leading consonant of whatever comes next.
            keep = int(_a.MIC_RATE * 0.3) * _a.SAMPLE_WIDTH
            while self._mic_bytes > keep and len(self._mic) > 1:
                self._mic_bytes -= len(self._mic.pop(0))
            self._vad_speech_ms = 0.0
            return

        self._vad_quiet_ms += ms
        max_bytes = int(_a.MIC_RATE * _VAD_MAX_TURN_S) * _a.SAMPLE_WIDTH
        if self._mic_bytes >= max_bytes:
            self._reset_vad()
            await self.flush_microphone()
            return

        if not self._adaptive():
            if self._vad_quiet_ms >= _VAD_SILENCE_MS * self._patience():
                self._reset_vad()
                await self.flush_microphone()
            return

        # ADAPTIVE: after a short pause recognise what we have IN THE
        # BACKGROUND, then let the words decide how much longer to wait. If the
        # turn really ended, that recognition is the final one, so it costs
        # nothing extra; it is wasted only when the user keeps talking.
        from . import stt_turn
        if self._partial is None and self._vad_quiet_ms >= stt_turn.QUICK_MS * 0.6:
            pcm = b"".join(self._mic)
            self._partial = asyncio.ensure_future(self._early_text(pcm))
            return
        if self._partial is not None and self._partial.done():
            if self._partial_text is None:
                try:
                    self._partial_text = self._partial.result()
                except Exception:
                    self._partial_text = ""
            text = self._partial_text
            # Nothing intelligible: do not keep waiting on silence.
            need = stt_turn.silence_needed(text) if text else stt_turn.QUICK_MS
            if self._vad_quiet_ms >= need * self._patience():
                self._reset_vad()
                await self.flush_microphone(text=text)
                return
        if self._vad_quiet_ms >= (stt_turn.HOLD_MS + 600) * self._patience():
            # Hard cap: never wait indefinitely for a sentence that is not coming.
            text = self._partial_text
            self._reset_vad()
            await self.flush_microphone(text=text)

    def _patience(self) -> float:
        """How much longer than the stock waits to hold a pause before deciding
        the user has finished (core/manners.py). Cached: this runs per frame."""
        now = time.monotonic()
        if now - self._patience_at > 5.0:
            self._patience_at = now
            try:
                from core import manners
                self._patience_val = manners.pipeline_patience_scale(
                    manners.settings()["patience"])
            except Exception:
                self._patience_val = 1.0
        return self._patience_val

    def _adaptive(self) -> bool:
        """Early recognition only for a local recogniser: against a hosted one
        every speculative pass is a billed request."""
        stt = self._stt
        return (getattr(stt, "backend", "") == "local"
                and getattr(stt, "end_of_turn", "fixed") == "adaptive")

    async def _early_text(self, pcm: bytes) -> str:
        try:
            return (await self._stt.transcribe(pcm, 16000)).strip()
        except Exception:
            return ""

    def _drop_partial(self) -> None:
        if self._partial is not None:
            self._partial.cancel()      # the worker thread finishes harmlessly
        self._partial = None
        self._partial_text = None

    def _is_speech(self, samples) -> bool:
        """Neural detector when available, otherwise the energy one."""
        import numpy as np
        from . import stt_turn

        if not self._nvad_tried:
            self._nvad_tried = True
            mode = stt_turn.pick_detector(
                getattr(self._stt, "vad_mode", "auto"),
                stt_turn.NeuralVAD.available())
            if mode == "neural":
                v = stt_turn.NeuralVAD()
                if v.load():
                    self._nvad = v
        if self._nvad is not None:
            try:
                return self._nvad.feed(samples)
            except Exception as e:
                print(f"[VAD] neural detector failed ({e}) - using energy")
                self._nvad = None

        rms = float(np.sqrt(np.mean(samples * samples)))
        # The floor tracks downward quickly and upward slowly: a room that goes
        # quiet should be recognised at once, while one loud moment must not
        # raise the bar so far that the next sentence is inaudible to it.
        if rms < self._vad_floor:
            self._vad_floor = rms
        else:
            self._vad_floor += (rms - self._vad_floor) * 0.002
        return rms >= max(self._vad_floor * _VAD_FLOOR_MARGIN, _VAD_ABSOLUTE_MIN)

    def _reset_vad(self) -> None:
        self._vad_speech_ms = 0.0
        self._vad_quiet_ms = 0.0
        self._vad_started = False
        self._drop_partial()
        if self._nvad is not None:
            self._nvad.reset()

    async def send_client_content(self, *, turns, turn_complete: bool = True) -> None:
        """A user turn: text, an image, or both. Starts a generation."""
        if self._closed:
            return
        parts = (turns or {}).get("parts") if isinstance(turns, dict) else None
        content = self._to_content(parts or [])
        if content in ("", []):
            return

        # NOT emitted as "what the user said" — see `heard_speech`.
        #
        # `send_client_content` is how main.py injects everything: a system
        # alert about GPU load, a captured screenshot, the morning briefing, a
        # proactive check-in. All of them are `role: user`, because that is the
        # only way to put text into a conversation.
        #
        # Emitting an input transcript for each of them put them in the activity
        # log as though the person had said them. A real one read:
        #
        #     You: heyyy open whatsapp [SYSTEM_ALERT] GPU load is at 96%. ...
        #
        # Gemini Live does not do that: its `input_transcription` reports what
        # the MICROPHONE heard and nothing else, so injected text never appears
        # there. The engine matches it — the transcript is emitted where speech
        # is actually recognised, in `flush_microphone`.
        # What no longer fits is never sent again; keeping it grew without end (screenshots
        # included) on a PC that stays on for weeks.
        self._forget_old()
        self._history.append({"role": "user", "content": content})
        if not turn_complete:
            return              # context for the next answer, not a request for one
        self._done_calls.clear()
        self._rounds = 0
        self._filler_used = False       # a new user turn may be filled again
        self._queue_generation()

    async def send_tool_response(self, *, function_responses) -> None:
        """Tool results. Returns immediately — see the module docstring."""
        if self._closed:
            return
        started = self._timing.get("tool_at")
        if started:
            self._tick("tools", time.monotonic() - started)
            self._timing["tool_names"] = ", ".join(
                sorted(set(self._awaiting.values()))) or ""
        fresh_result = False
        for fr in function_responses or []:
            call_id = str(getattr(fr, "id", "") or "")
            if call_id in self._stale_ids:
                # Answered "cancelled" when the user interrupted; the real
                # result must not resume that old answer.
                self._stale_ids.discard(call_id)
                continue
            fresh_result = True
            name = str(getattr(fr, "name", "") or self._awaiting.get(call_id, ""))
            payload = getattr(fr, "response", None)
            if isinstance(payload, dict) and "result" in payload:
                payload = payload["result"]
            sig = getattr(self, "_pending_sigs", {}).pop(call_id, "")
            if sig:
                self._done_calls[sig] = _stringify(payload)
            self._history.append({
                "role": "tool",
                "tool_call_id": call_id or name,
                "name": name,
                "content": _stringify(payload),
            })
            self._awaiting.pop(call_id, None)

        # Only ask the model again once every call it made has an answer.
        if fresh_result and not self._awaiting:
            self._start_generation()

    async def receive(self) -> AsyncIterator[Msg]:
        self._loop = asyncio.get_running_loop()
        while True:
            msg = await self._queue.get()
            if msg is None:
                return
            yield msg

    async def announce(self, text: str) -> None:
        """Say a fixed sentence without asking a model for it."""
        _announcing.set(True)
        try:
            await self._announce(text)
        finally:
            _announcing.set(False)

    async def _announce(self, text: str) -> None:
        await self._emit(Msg.said(text))
        await self._speak(text)
        await self._emit(Msg.turn_end())

    async def close(self) -> None:
        self._closed = True
        if self._gen and not self._gen.done():
            self._gen.cancel()
        await self._queue.put(None)

    async def warmup(self) -> None:
        """Get every part ready before the user speaks.

        Measured on the speech model: without this the FIRST thing anybody says
        is answered after 8.9 seconds and everything after it after 1.2. The
        eight seconds are a one-off cost of bringing the recogniser up, and the
        worst possible moment to spend them is the first sentence — a person who
        waits that long assumes it is broken and says it again, which produces
        two overlapping turns.
        """
        # Both ends, concurrently: the speech model and the voice each have a
        # one-off cost, and they do not need each other.
        jobs = []
        for part in (self._stt, self._tts):
            warm = getattr(part, "warmup", None)
            if warm is not None:
                jobs.append(warm(self._log))
        warm = getattr(self._llm, "warmup", None)
        if warm is not None:
            prep = self._prepare(self._llm)
            if prep["picker"] is not None:      # let it read its instructions now, not on the first question
                jobs.append(warm(self._log, [{"role": "system", "content": prep["system"]}]
                                 if prep["system"] else None, prep["tools"]))
            else:
                jobs.append(warm(self._log))
        if jobs:
            await asyncio.gather(*jobs, return_exceptions=True)

    # ── interruption ─────────────────────────────────────────────────────────
    def interrupt(self) -> None:
        """The user talked over the answer: stop it, and make sure it stays stopped.

        main.py calls this from a worker thread, and an asyncio task or queue
        may only be touched from the loop's own thread, so the work is handed
        to the loop when it is running.

        STOPPING IS NOT ENOUGH. Four things used to bring the old answer back or
        silence the new one, each found by reading the flow, not by luck:
          * audio already queued for main.py (not yet played) still played;
          * main.py keeps discarding audio until the engine says "interrupted"
            (the way Gemini's server does) - so with no such event the NEXT
            answer was thrown away too;
          * a tool that was still running finished later and its result started
            a fresh generation: the cancelled answer resumed after the user had
            moved on;
          * an injected alert waiting behind the answer ("followup") started a
            generation of its own afterwards.
        The history is left as it is - what was said was heard.
        """
        loop = getattr(self, "_loop", None)
        if loop is not None and loop.is_running():
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is not loop:
                loop.call_soon_threadsafe(self._interrupt_now)
                return
        self._interrupt_now()

    def _interrupt_now(self) -> None:
        if self._gen and not self._gen.done():
            self._gen.cancel()
        self._followup = False
        # A tool call the model made and nobody has answered: close it in the
        # history now (a call without a result is rejected by several servers),
        # and ignore the real result if it ever arrives.
        for cid, name in list(self._awaiting.items()):
            self._history.append({"role": "tool", "tool_call_id": cid or name,
                                  "name": name,
                                  "content": "(cancelled: the user interrupted)"})
            self._stale_ids.add(cid)
        self._awaiting.clear()
        self._pending_sigs.clear()
        # Drop everything the cancelled answer had queued for the speakers and
        # the log; keep what the USER said.
        keep = []
        while True:
            try:
                m = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            sc = getattr(m, "server_content", None)
            if m is None or (sc is not None and getattr(sc, "input_transcription", None)):
                keep.append(m)
        for m in keep:
            self._queue.put_nowait(m)
        self._queue.put_nowait(Msg(server_content=ServerContent(interrupted=True)))

    @property
    def user_speaking(self) -> bool:
        """True while the user is mid-turn (voice detected, turn not yet ended).
        main.py holds unprompted announcements back while this is set."""
        return bool(self._vad_started)

    # ── generation ───────────────────────────────────────────────────────────
    def _queue_generation(self) -> None:
        """Answer this, after whatever is already being answered.

        The first version cancelled the generation in flight. That is right for
        a person talking over the assistant — and `interrupt()` is what does
        that — but `send_client_content` is ALSO how a background monitor drops
        a GPU alert into the conversation, and it fired while the assistant was
        halfway through answering something else. The answer in progress was
        cancelled and replaced by a reply about the graphics card.

        Nothing that arrives this way is urgent enough to destroy an answer the
        user is waiting for. It waits its turn.
        """
        if self._gen and not self._gen.done():
            self._followup = True
            return
        self._gen = asyncio.create_task(self._generate())

    def _start_generation(self) -> None:
        """Generate now, replacing anything running. Only used where the
        conversation genuinely moved on — a tool result completing the turn."""
        if self._gen and not self._gen.done():
            self._gen.cancel()
        self._gen = asyncio.create_task(self._generate())

    async def _generate(self) -> None:
        """One answer, from the main model or — if it cannot — the backup."""
        llm = self._pick_llm()
        tried: set[int] = set()
        while True:
            tried.add(id(llm))
            try:
                await self._generate_with(llm)
                return
            except asyncio.CancelledError:
                raise
            except _Unspoken as u:
                e = u.exc
                # Ollama answers "registry.ollama.ai/library/x does not support
                # tools" for a model with no tool template. That model is still
                # perfectly able to talk — and to call tools, given them as text.
                if (_refuses_tools(e) and id(llm) not in self._prompt_only
                        and (getattr(llm, "caps", {}) or {}).get("tools")):
                    self._prompt_only.add(id(llm))
                    self._prep.pop(id(llm), None)
                    self._log(f"SYS: {_name_of(llm)} has no tool support — "
                              f"giving it the tools as text instead.")
                    continue
                if self._backup is None and self._find_backup is not None and llm is self._llm:
                    look, self._find_backup = self._find_backup, None
                    try:
                        found = await asyncio.to_thread(look)
                    except Exception as err:
                        print(f"[Pipeline] no backup found: {type(err).__name__}: {err}")
                        found = None
                    if found is not None and (getattr(found, "base", 0), found.model) != (
                            getattr(llm, "base", 1), getattr(llm, "model", "")):
                        self._backup = found
                other = self._backup if llm is self._llm else None
                if other is not None and id(other) not in tried:
                    self._report("the language model", llm, e)
                    # Rest the main model briefly, so every turn for the next
                    # minute and a half does not wait on the same timeout first.
                    self._primary_rest_until = time.monotonic() + _PRIMARY_REST_S
                    self._on_backup = True
                    self._log(f"SYS: answering with the backup model "
                              f"({_name_of(other)}) for now.")
                    llm = other
                    continue
                await self._fail(llm, e)
                return
            except Exception as e:
                await self._fail(llm, e)
                return

    def _checked(self, llm, call, picker, declared) -> tuple[FunctionCall, str]:
        """The call as it should have been written, or what to tell the model instead
        of running it (providers/tool_choice.py)."""
        decls = picker.by_name if picker is not None else {
            _decl_name(d): d for d in declared}
        if picker is not None and call.name.strip().lower() == tool_choice.MORE:
            need = str((call.args or {}).get("need") or next(iter((call.args or {}).values()), ""))
            found = [n for _s, n in picker.rank(need) if n not in picker.names()][:4]
            if not found:
                return call, "Nothing else fits that. Answer without a tool, or say you can't do it."
            picker.want(found)
            self._new_tools(llm)
            got = [n for n in found if n in picker.names()]
            return call, f"You now also have: {', '.join(got)}. Call the one that fits, if any does."
        if picker is None and call.name not in decls:
            return call, ""                 # not ours to judge: main.py answers it
        name, args, problem = tool_choice.repair(call.name, call.args, decls)
        if problem:
            self._log(f"SYS: {_name_of(llm)} asked for {call.name} wrongly - asking it to try again.")
        if picker is not None and name in picker.by_name and name not in picker.names():
            picker.want([name])
            self._new_tools(llm)
        return FunctionCall(id=call.id, name=name, args=args), problem

    async def _fail(self, llm, e: Exception) -> None:
        # A failed generation must still end the turn. Without this the UI
        # sits in THINKING for ever and the stall watchdog reconnects an
        # engine whose only problem was one bad request.
        self._report("the language model", llm, e)
        line = _failure_line("the language model", e)
        for said in self.on_failure(line) if self.on_failure is not None else [line]:
            await self._emit(Msg.said(said))
            if said != line:                # a reminder's own words: worth hearing, not only reading
                await self._speak(said)
            await self._emit(Msg.turn_end())

    async def _generate_with(self, llm) -> None:
        self._active = llm
        if self._rounds == 0:
            self._choose_tools(llm)
        prep = self._prepare(llm)
        said: list[str] = []
        calls: list[FunctionCall] = []
        t0 = time.monotonic()
        first_word = None
        thinking = _ReasoningFilter()
        # Hides a tool call that a local model wrote as TEXT — see the class.
        # In prompt mode that is the ONLY way a call arrives, and the JSON was
        # being spoken before it was parsed.
        toolish = _ToolTextFilter() if prep["format"] in ("openai", "prompt") \
            else None
        # Releases text to the voice: sentence by sentence, the first piece
        # early at a clause boundary (providers/speech_text.py explains why).
        cfg = _speech_cfg()
        chunker = _make_chunker(cfg)
        spoke = False           # has any real speech been released yet?
        filler = self._start_filler(cfg)
        try:
            try:
                async for ev in llm.chat(self._messages(llm), prep["tools"]):
                    if ev.get("text"):
                        visible = thinking.feed(ev["text"])
                        if toolish is not None:
                            visible = toolish.feed(visible)
                        if visible and first_word is None:
                            first_word = time.monotonic() - t0
                        if visible.strip() and not spoke:
                            spoke = True
                            if filler is not None:
                                filler.cancel()     # the model got there first
                        # Emit and speak a piece at a time - never a token.
                        #
                        # main.py joins transcript pieces with a space, because
                        # Gemini Live sends whole phrases. A chat API sends tokens,
                        # so emitting them as they arrive produced
                        # "Hel lo ! How c an I assis t y ou today?" in the activity
                        # log. Sentences join back together correctly, and they are
                        # also the unit the voice synthesises. The Chunker may
                        # release the FIRST piece at a comma so a slow model starts
                        # talking sooner; it never splits "Dr." or "3.5".
                        for sentence in chunker.feed(visible):
                            said.append(sentence)
                            await self._emit(Msg.said(sentence))
                            await self._speak(sentence)
                    if ev.get("tool_calls"):
                        calls.extend(ev["tool_calls"])
            except asyncio.CancelledError:
                raise
            except Exception as e:
                # Nothing has been SAID yet (hidden reasoning does not count), so
                # another model can still answer this turn without anybody
                # hearing the join.
                if not said and not calls:
                    raise _Unspoken(e) from e
                raise

            tail = thinking.flush()
            if toolish is not None:
                tail = toolish.feed(tail) + toolish.flush()
            if tail.strip() and first_word is None:
                first_word = time.monotonic() - t0
            if filler is not None and (tail.strip() or calls):
                filler.cancel()
            for sentence in chunker.feed(tail) + chunker.flush():
                said.append(sentence)
                await self._emit(Msg.said(sentence))
                await self._speak(sentence)
            if thinking.hid:
                self._timing["thought"] = thinking.hid

            text = " ".join(said)

            known = {n for n in (_decl_name(d) for d in prep["declarations"]) if n}
            picker = prep["picker"]
            if picker is not None:
                known |= set(picker.by_name)    # offered or not, it is a real tool

            # A prompt-mode model answers with JSON instead of a tool-call field.
            if not calls and prep["format"] == "prompt":
                parsed = _parse_prompt_call(
                    text or (toolish.held if toolish is not None else ""), known)
                if parsed:
                    calls, text = [parsed], ""

            # A model with native tools that wrote its call as text anyway —
            # common with local models whose chat template the server does not
            # parse (qwen's <tool_call>, llama's <|python_tag|>, mistral's
            # [TOOL_CALLS]). It was held back from the voice; run it.
            if not calls and toolish is not None and toolish.held:
                calls = _salvage_calls(toolish.held, known)
                if calls:
                    self._log(f"SYS: {_name_of(llm)} wrote a tool call as text "
                              f"— running it anyway.")
                elif toolish.held.strip() and not text:
                    # Not a call after all: say it rather than swallow it.
                    words = toolish.held.strip()
                    said.append(words)
                    text = words
                    await self._emit(Msg.said(words))
                    await self._speak(words)

            if calls:
                self._rounds += 1

                # A call this turn has already made is answered from what it
                # returned the first time. It never reaches main.py, so the
                # application is never launched twice — which is the difference
                # between a wasted round trip and four copies of WhatsApp.
                fresh, repeats, answered = [], [], []
                for c in calls:
                    c, problem = self._checked(llm, c, picker, prep["declarations"])
                    if problem:
                        answered.append((c, problem))
                    elif _signature(c) in self._done_calls:
                        repeats.append(c)
                        answered.append((c, self._done_calls[_signature(c)]))
                    else:
                        fresh.append(c)

                if repeats:
                    names = ", ".join(sorted({c.name for c in repeats}))
                    self._log(f"SYS: {names} was already done this turn - "
                              f"reusing the result instead of running it again.")
                for c, result in answered:
                    self._history.append({
                        "role": "assistant", "content": None,
                        "tool_calls": [{"id": c.id, "type": "function",
                                        "function": {"name": c.name,
                                                     "arguments": json.dumps(c.args)}}]})
                    self._history.append({
                        "role": "tool", "tool_call_id": c.id, "name": c.name,
                        "content": result})

                if self._rounds > _MAX_TOOL_ROUNDS:
                    # Wandering rather than converging. Stop asking for tools
                    # and make it answer with what it has.
                    self._log(f"SYS: stopping after {_MAX_TOOL_ROUNDS} tool "
                              f"rounds - answering with what it has.")
                    self._history.append({
                        "role": "user",
                        "content": ("Do not call any more tools. Answer now, "
                                    "briefly, using what the tools already "
                                    "returned.")})
                    fresh = []

                if not fresh:
                    # Everything was a repeat, or the cap was reached: go
                    # straight back to the model rather than emitting nothing
                    # and leaving the turn open for ever.
                    self._start_generation()
                    return

                calls = fresh
                for c in calls:
                    self._done_calls.setdefault(_signature(c), "")

                entry: dict[str, Any] = {"role": "assistant", "content": text or None,
                                         "tool_calls": [
                                             {"id": c.id, "type": "function",
                                              "function": {"name": c.name,
                                                           "arguments": json.dumps(c.args)}}
                                             for c in calls]}
                self._history.append(entry)
                self._awaiting = {c.id: c.name for c in calls}
                self._pending_sigs = {c.id: _signature(c) for c in calls}
                # Say the acknowledgement before running the tool.
                #
                # A model that is about to use a tool usually says something
                # first — "one moment", "opening it now" — and this used to
                # return without speaking it. The words reached the log and the
                # avatar's mouth and never reached the speakers, so the
                # assistant appeared to mouth a sentence in silence and then go
                # quiet for however long the tool took. That short reply is the
                # whole point of the instant-acknowledgement behaviour; it is
                # worth more here than anywhere else, because a tool call is
                # exactly when the wait is long enough to need one.
                self._tick("llm", time.monotonic() - t0, first_word, text)
                # Already spoken, sentence by sentence, as it arrived.
                self._timing["tool_at"] = time.monotonic()
                self._start_tool_filler(set(self._awaiting))
                await self._emit(Msg.calls(calls))
                # No turn_end here: the turn continues once the results arrive.
                # Emitting one would make main.py log a half-finished answer as
                # if it were the whole reply.
                return

            self._tick("llm", time.monotonic() - t0, first_word, text)
            if text:
                self._history.append({"role": "assistant", "content": text})

            self._log(f"SYS: replied in {time.monotonic() - t0:.1f}s")
            self._print_timing()
            await self._emit(Msg.turn_end())
            if self._followup:
                # Something was injected while this answer was being produced.
                self._followup = False
                self._gen = asyncio.create_task(self._generate())
        finally:
            if filler is not None:
                filler.cancel()     # no-op if it already ran or was cancelled

    def _start_filler(self, cfg: dict):
        """Arm the "one moment" line for a slow model, or return None.

        Why: a local 7B model on a laptop can take 5-10 s to its first word, and
        silence that long reads as "it did not hear me". If no speakable text
        has arrived after `filler_after_s`, say one short line - once per user
        turn, English only (the lines are English), and through `_speak_lock`
        so it can never overlap the real answer: the answer simply waits for
        the filler to finish, which is a second at most.
        """
        if (not cfg.get("filler") or self._tts is None or self._filler_used):
            return None
        lang = (getattr(self._stt, "detected_language", "") or "").lower()
        if lang and not lang.startswith("en"):
            return None

        async def run():
            await asyncio.sleep(cfg["filler_after_s"])
            if self._filler_used:
                return
            self._filler_used = True
            from . import speech_text
            phrase = speech_text.pick_filler(cfg.get("filler_phrases") or None,
                                             self._filler_last)
            self._filler_last = phrase
            self._log(f"SYS: model slow - saying '{phrase}'")
            await self._speak(phrase)

        return asyncio.create_task(run())

    def _start_tool_filler(self, ids: set) -> None:
        """One short "Still on it." when a tool round runs past ~2.5 s of silence.

        Why: after "opening it now" a slow tool leaves nothing but quiet, which
        reads as "it died". Once per tool round, English only (the lines are
        English), never while something is already being said, and only if the
        SAME round is still waiting - an interrupt or a result clears
        `_awaiting`, which is the whole cancellation logic."""
        try:
            from core import voicectl
            delay = voicectl.tool_filler_delay()
            lang = (getattr(self._stt, "detected_language", "") or "").lower()
            if delay is None or self._tts is None or (lang and not lang.startswith("en")):
                return
        except Exception:
            return

        async def run():
            await asyncio.sleep(delay)
            if (self._closed or not self._awaiting or set(self._awaiting) != ids
                    or self._speak_lock.locked()):
                return
            from . import speech_text
            phrase = speech_text.pick_filler(voicectl.TOOL_FILLERS, self._filler_last)
            self._filler_last = phrase
            self._log(f"SYS: tool slow - saying '{phrase}'")
            await self._speak(phrase)

        asyncio.create_task(run())

    def _tts_language(self, detected: str) -> str:
        """The language to hand the voice - which decides whether it changes voice.

        KEEP ONE VOICE. Voices that follow the language (Piper, Kokoro, Edge)
        swap to a different person the moment Whisper hears another language,
        including after one foreign word in an English sentence. The user wants
        the same voice always, so a switch needs the same non-home language on
        TWO turns in a row (and each voice still refuses when the chosen one can
        already speak it). The first language heard is "home"; English users
        stay English. With `keep_one_voice` off it follows every turn as before.
        """
        code = (detected or "").split("-")[0].split("_")[0].lower()
        if not code:
            return detected or ""
        # One decision per spoken turn, however many sentences it is said in.
        if self._lang_turn == self._speech_turns:
            return self._lang_result
        self._lang_turn = self._speech_turns
        self._lang_result = self._decide_language(detected, code)
        return self._lang_result

    def _decide_language(self, detected: str, code: str) -> str:
        try:
            from core import manners
            keep = manners.settings()["keep_one_voice"]
        except Exception:
            keep = False
        if not keep:
            return detected
        if not self._home_lang:
            self._home_lang = code
        last, n = self._lang_streak
        n = n + 1 if code == last else 1
        self._lang_streak = (code, n)
        if code == self._home_lang or n >= 2:
            return detected
        return self._home_lang

    async def _speak(self, text: str) -> None:
        if self._tts is None:
            return
        text = _speakable(text)
        text = _normalise_for_voice(text, getattr(self._stt, "detected_language", ""))
        if not text.strip():
            return
        from . import audio as _a
        try:
            from core import voicectl
            voicectl.apply_speed(self._tts)     # "speak faster / slower"
        except Exception:
            pass

        t0 = time.monotonic()
        first = None
        total = 0
        # The language the user was heard speaking, handed to a voice that has
        # one per language. A voice that does not take the argument never sees
        # it — this is the only place that knows both halves.
        kwargs = {}
        language = self._tts_language(getattr(self._stt, "detected_language", ""))
        if language and _accepts_language(self._tts):
            kwargs["language"] = language
        try:
            # One voice at a time: a filler and the answer must not interleave.
            async with self._speak_lock:
                async for pcm in self._tts.speak(text, **kwargs):
                    if pcm:
                        if first is None:
                            first = time.monotonic() - t0
                        total += len(pcm)
                        await self._emit(Msg.audio(pcm))
        except asyncio.CancelledError:
            raise
        except Exception as e:
            # Speech failing is NOT the model failing, and saying so was wrong
            # in a way that cost real time: with a broken voice the assistant
            # reported "I could not reach the model", which sent the search to
            # the language model — the one part that was working.
            self._report("the voice", self._tts, e)
            return

        # Accumulated rather than assigned: a turn that calls a tool speaks
        # twice, and the report should show what the voice cost for the whole
        # turn rather than for whichever half finished last.
        t = self._timing
        t["tts"] = t.get("tts", 0.0) + (time.monotonic() - t0)
        if t.get("tts_first") is None:
            t["tts_first"] = first
        # Seconds of sound produced, from the byte count: 16-bit mono at the
        # speaker's rate. Worth printing next to the time it took, because
        # "1.5s to make 2.1s of speech" and "1.5s to make 0.2s" are opposite
        # situations that a duration on its own cannot tell apart.
        t["spoke_s"] = t.get("spoke_s", 0.0) + (
            total / float(_a.SPEAKER_RATE * _a.SAMPLE_WIDTH))

    # ── where the seconds went ───────────────────────────────────────────────
    # A local pipeline is three services in series, and when a turn takes
    # nineteen seconds the only useful question is which of them took them. From
    # the outside all three look identical: silence.
    #
    # Printed to the console, never to the activity log — it is diagnostic
    # output, and the log is something the user reads. Set MARK_NO_TIMING=1 to
    # silence it.
    def _tick(self, key: str, value, first=None, text: str = "") -> None:
        t = self._timing
        t[key] = t.get(key, 0.0) + float(value or 0.0)
        if first is not None and t.get(f"{key}_first") is None:
            t[f"{key}_first"] = first
        if text:
            t["chars"] = t.get("chars", 0) + len(text)

    def _print_timing(self) -> None:
        import os

        if os.environ.get("MARK_NO_TIMING"):
            self._timing = {}
            return
        t, self._timing = self._timing, {}
        if not t:
            return

        def row(label: str, secs, detail: str) -> str:
            bar = "#" * min(30, int((secs or 0) * 2))
            return f"[Pipeline]   {label:<7}{(secs or 0):>7.2f}s  {bar:<30}  {detail}"

        lines = ["[Pipeline] -- turn " + "-" * 52]
        total = 0.0
        if "stt" in t:
            total += t["stt"]
            lines.append(row("hear", t["stt"],
                             f"{t.get('heard_s', 0):.1f}s of speech"
                             f"  |  {_name_of(self._stt)}"))
        if "llm" in t:
            total += t["llm"]
            first = t.get("llm_first")
            detail = (f"first word {first:.2f}s  |  " if first else "")
            hidden = t.get("thought", 0)
            lines.append(row("think", t["llm"],
                             f"{detail}{t.get('chars', 0)} chars"
                             + (f"  |  {hidden} thought (hidden)" if hidden else "")
                             + f"  |  {_name_of(self._llm)}"))
        if "tools" in t:
            total += t["tools"]
            lines.append(row("tools", t["tools"], t.get("tool_names", "")))
        if "tts" in t:
            total += t["tts"]
            first = t.get("tts_first")
            detail = (f"first sound {first:.2f}s  |  " if first else "")
            lines.append(row("speak", t["tts"],
                             f"{detail}{t.get('spoke_s', 0):.1f}s of audio"
                             f"  |  {_name_of(self._tts)}"))
        lines.append("[Pipeline]   " + "-" * 68)
        lines.append(f"[Pipeline]   {'total':<7}{total:>7.2f}s")
        _console("\n".join(lines))

    # ── saying what actually broke ───────────────────────────────────────────
    def _report(self, what: str, provider, exc: Exception) -> None:
        """Name the part, name the address, and put the traceback on the console.

        Two faults are being fixed here at once, both found by trying to debug a
        real failure from the activity log alone:

        THE LOG DID NOT SAY WHICH PART. Three services can fail in a local
        pipeline — recognition, the model, the voice — and every one of them
        produced the same "ConnectError: All connection attempts failed". That
        sentence names no host, so it cannot be acted on: it is equally
        consistent with Ollama being down and with ElevenLabs being unreachable.

        THE CONSOLE SAID NOTHING AT ALL. Everything here went to the activity
        log and nowhere else, so the terminal — where a person debugging this
        actually looks, and where main.py prints every other failure with a
        traceback — stayed empty.
        """
        import traceback

        where = _target_of(provider)
        detail = " ".join(str(exc).split())[:160] or exc.__class__.__name__
        self._log(f"SYS: {what} failed{f' ({where})' if where else ''} - "
                  f"{type(exc).__name__}: {detail}")
        _console(f"[Pipeline] {what} failed"
                 f"{f' at {where}' if where else ''}: "
                 f"{type(exc).__name__}: {detail}")
        traceback.print_exception(type(exc), exc, exc.__traceback__)

    async def _emit(self, msg: Msg) -> None:
        if not self._closed:
            msg.announced = _announcing.get()
            await self._queue.put(msg)

    # ── conversion ───────────────────────────────────────────────────────────
    def _to_content(self, parts: list) -> Any:
        from .llm_openai import parts_to_openai
        content = parts_to_openai(parts)
        if isinstance(content, list) and not self.caps.get("vision"):
            # The model cannot see. Keep the words rather than sending an image
            # the endpoint will reject, and say what was dropped — silently
            # losing a screenshot makes the assistant look like it ignored the
            # question.
            kept = [p["text"] for p in content if p.get("type") == "text"]
            dropped = len(content) - len(kept)
            if dropped:
                kept.append(f"[an image was attached; this model cannot see "
                            f"images, so it was not included]")
            return "\n".join(kept)
        return content

    # ── is this turn for us? (core/addressee.py) ─────────────────────────────
    async def _for_someone_else(self, text: str) -> bool:
        """True when `text` was plainly not meant for the assistant: the turn is
        dropped before the model sees it, so a conversation in the room costs no
        reply and no tokens. Any failure answers the turn - never lose a request."""
        try:
            from core import addressee
            d = addressee.judge(text, (getattr(self, "turn_speaker", None) or {}).get("label"))
            if not d.addressed:
                self._log(f"SYS: ignored (not for me): {d.reason}")
                self._not_addressed()
                return True
            cfg = addressee.settings()
            if d.ambiguous and cfg["mode"] == "smart" and cfg["ask_model"]:
                loop = asyncio.get_running_loop()
                ctx = addressee.gather(cfg)
                try:
                    verdict = await asyncio.wait_for(
                        loop.run_in_executor(None, addressee.ask_model, text, d, ctx), 2.0)
                except Exception:
                    verdict = None
                if verdict is False:
                    self._log("SYS: ignored (a fast model judged it not for me)")
                    self._not_addressed()
                    return True
        except Exception:
            pass
        return False

    def _not_addressed(self) -> None:
        try:
            from core import presence
            presence.note_not_addressed()
        except Exception:
            pass

    # ── speech recognition, at the end of a turn ─────────────────────────────
    async def flush_microphone(self, sample_rate: int = 16000,
                               text: Optional[str] = None) -> str:
        """Recognise what has been buffered and start a turn with it.

        Called by whatever decides a turn has ended — push-to-talk releasing,
        or voice activity detection. Kept separate from `send_realtime_input`
        because those two decisions belong to different parts of the app, and
        the engine should not be the thing guessing when someone stopped
        talking.

        `text` is a recognition already done by the adaptive end-of-turn pass;
        when given the audio is not recognised a second time.
        """
        if self._stt is None or not self._mic:
            return ""
        pcm, self._mic, self._mic_bytes = b"".join(self._mic), [], 0
        self._drop_partial()
        from . import audio as _a

        self._timing = {"heard_s": _a.duration_s(pcm, sample_rate)}
        # Whose voice was that? core/speaker_id.classify_turn answers None (and
        # costs nothing) unless a voice print is enrolled. The verdict
        # {'label': 'owner'|'other'|'unknown', 'score', 'ts'} is left on
        # `turn_speaker` for whatever decides if the turn is for JARVIS (it is
        # never used to drop a turn here). Run off the event loop: ~30-60 ms of CPU.
        self.turn_speaker = None
        try:
            from core import speaker_id as _sid
            if _sid.is_enrolled():
                self.turn_speaker = await asyncio.get_running_loop().run_in_executor(
                    None, _sid.classify_turn, pcm, sample_rate)
                if self.turn_speaker:
                    self._timing["speaker"] = self.turn_speaker["label"]
        except Exception:
            self.turn_speaker = None
        t0 = time.monotonic()
        try:
            if text is None:
                text = (await self._stt.transcribe(pcm, sample_rate)).strip()
        except Exception as e:
            self._report("speech recognition", self._stt, e)
            return ""
        self._timing["stt"] = time.monotonic() - t0
        if text and await self._for_someone_else(text):
            return ""
        if text:
            self._speech_turns += 1
            # THIS is what the user said, and the only thing that should reach
            # the activity log as "You:". Emitted here rather than in
            # `send_client_content`, which is also how the app injects system
            # alerts and screenshots — see the comment there.
            #
            # It also clears main.py's stall watchdog immediately, so a local
            # model taking its time never looks like a dead connection.
            await self._emit(Msg.heard(text))
            # "Repeat that": replay the last answer's audio, no model call
            # (core/voicectl.py). Falls through to the model when there is
            # nothing cached, so the user always gets an answer.
            try:
                from core import voicectl
                if voicectl.try_repeat(text):
                    self._log("SYS: replayed the last answer")
                    return text
            except Exception:
                pass
            # Guest privacy (core/guest_guard.py): tell the model a stranger's
            # voice said this, and let the tool gate know. The log line above
            # keeps the plain words.
            _model_text = text
            try:
                from core import guest_guard as _gg
                _lab = (getattr(self, "turn_speaker", None) or {}).get("label")
                _gg.note_turn(_lab)
                if _lab == "other" and _gg.enabled():
                    _model_text = "[GUEST] " + text
            except Exception:
                pass
            # A clear, common command needs no model (core/quick_commands.py).
            if self.quick is not None:
                said = None
                try:
                    said = await self.quick(_model_text)
                except Exception as e:
                    print(f"[Quick] {type(e).__name__}: {e}")
                if said is not None:
                    self._history += [{"role": "user", "content": _model_text},
                                      {"role": "assistant", "content": said}]
                    await self.announce(said)
                    return text
            try:
                from core import offline_brain
                if isinstance(self._llm, offline_brain.OfflineBrain):
                    offline_brain.note_user(text)
            except Exception:
                pass
            await self.send_client_content(
                turns={"role": "user", "parts": [{"text": _model_text}]})
        return text


# ─────────────────────────────────────────────────────────────────────────────
#  Helpers
# ─────────────────────────────────────────────────────────────────────────────
class _ReasoningFilter:
    """Removes a reasoning model's private thinking from what gets said.

    WHY THIS IS NOT OPTIONAL FOR LOCAL MODELS
        The models people actually run at home — qwen3, deepseek-r1, and every
        distill of them — think out loud before answering, inside
        `<think>...</think>`. Several servers pass that straight through as
        ordinary content.

        Without this the assistant reads its own reasoning aloud: half a minute
        of "the user is greeting me, I should respond warmly, let me consider..."
        spoken in full, before the greeting. It also lands in the activity log,
        the session summary and the avatar's mouth, and it is stored in the
        conversation history where it costs context on every later turn.

    WHY IT IS A FILTER AND NOT A REGEX
        The text arrives in stream chunks, and a tag is regularly split across
        two of them — "<thi" then "nk>". A pattern applied per chunk sees
        neither. So the tail of each chunk is held back until it is long enough
        to be sure it is not the beginning of a tag.
    """

    _OPEN = ("<think>", "<thinking>", "<reasoning>")
    _CLOSE = ("</think>", "</thinking>", "</reasoning>")
    _HOLD = max(len(t) for t in _OPEN + _CLOSE)

    def __init__(self) -> None:
        self._buf = ""
        self._inside = False
        self.hid = 0            # characters removed, for the timing report

    def feed(self, chunk: str) -> str:
        """Whatever of `chunk` is safe to say out loud."""
        self._buf += chunk
        out = []
        while True:
            if self._inside:
                idx, tag = _first_of(self._buf, self._CLOSE)
                if idx < 0:
                    break
                self.hid += idx + len(tag)
                self._buf = self._buf[idx + len(tag):]
                self._inside = False
                continue
            idx, tag = _first_of(self._buf, self._OPEN)
            if idx < 0:
                break
            out.append(self._buf[:idx])
            self._buf = self._buf[idx + len(tag):]
            self._inside = True

        # Hold back enough characters to recognise a tag that is still arriving,
        # WHETHER OR NOT we are inside a block.
        #
        # The first version cleared the buffer outright while inside, on the
        # reasoning that all of it was hidden anyway. It is — but the tail of it
        # may be the first half of the CLOSING tag, and dropping that means the
        # block never ends and the entire rest of the answer is swallowed.
        # Measured against a stream split character by character, the whole reply
        # disappeared.
        keep = self._HOLD - 1
        if self._inside:
            if len(self._buf) > keep:
                self.hid += len(self._buf) - keep
                self._buf = self._buf[-keep:]
            return "".join(out)

        if len(self._buf) > keep:
            out.append(self._buf[:-keep])
            self._buf = self._buf[-keep:]
        return "".join(out)

    def flush(self) -> str:
        """The tail, once the stream has ended."""
        if self._inside:
            # An unterminated block. Dropping it is right: it is reasoning that
            # never reached a conclusion, and saying it is worse than silence.
            self.hid += len(self._buf)
            self._buf = ""
            return ""
        tail, self._buf = self._buf, ""
        return tail


def _first_of(text: str, tags) -> tuple:
    """The earliest of several tags in `text`, as (index, tag)."""
    best, found = -1, ""
    for tag in tags:
        i = text.find(tag)
        if i >= 0 and (best < 0 or i < best):
            best, found = i, tag
    return best, found


# The same two rules the voice uses to split — a space is required after `.!?`
# so version numbers survive, and not after the CJK, Arabic and Devanagari
# stops, which are not written with one.
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|(?<=[。！？؟۔।])\s*")


# Characters that belong in writing but not in speech.
#
# A model ends a friendly sentence with an emoji, and espeak — which is what
# Piper and every system voice phonemise with — has a NAME for each one. So
# "How can I help? 😊" is read out as "How can I help? smiling face with
# smiling eyes", which is both absurd and, at three seconds, longer than the
# sentence it decorates.
#
# Removed on the way to the voice ONLY. The emoji stays in the activity log and
# in the conversation history, because the model did write it and the person
# reading the log should see what was written.
#
# Ranges, not a list: a list of emoji is out of date the year it is written, and
# this has to work for whatever the model reaches for.
# EVERY RANGE HERE IS NARROW ON PURPOSE, AND THAT IS THE WHOLE LESSON.
#
# The first version ended with the range U+24C2-U+1F251, which is what most
# "strip emoji" snippets use. It spans a hundred and twenty thousand code
# points - including all of CJK. Tested with one Japanese sentence, it removed
# the sentence:
#
#     '日本語も大丈夫です。'  ->  ''
#
# An assistant that falls silent in Japanese, Chinese and Korean, in the name of
# not reading an emoji aloud. Nothing but a multilingual test would have caught
# it, and a range copied without checking is exactly how a project written in
# one language quietly breaks in every other.
_UNSPEAKABLE = re.compile(
    "["
    "🀀-🫿"     # emoji, pictographs, flags, skin tones
    "☀-➿"     # misc symbols and dingbats
    "←-⇿"     # arrows
    "⬀-⯿"     # shapes and more arrows
    "︀-️"     # variation selectors
    "‍"                 # zero-width joiner, which welds them together
    "™ℹ⁉‼"   # tm, info, !?, !!
    "]+", flags=re.UNICODE)


def _signature(call) -> str:
    """What makes two tool calls the same request.

    Name plus arguments, with the arguments sorted so key order cannot make an
    identical call look new. The call id is deliberately NOT part of it — the
    model issues a fresh id every time it repeats itself, which is exactly the
    case this exists to catch."""
    try:
        args = json.dumps(call.args or {}, sort_keys=True, ensure_ascii=False)
    except Exception:
        args = str(getattr(call, "args", ""))
    return f"{call.name}({args})"


def _speakable(text: str) -> str:
    """What is left of a reply once the parts a voice cannot say are gone."""
    cleaned = _UNSPEAKABLE.sub(" ", text or "")
    # Collapse the gaps the removal leaves, without touching line structure.
    return re.sub(r"[ 	]{2,}", " ", cleaned).strip()


def _speech_cfg() -> dict:
    """The user's speech_text settings; defaults if anything is wrong."""
    try:
        from . import speech_text
        return speech_text.settings()
    except Exception:
        return {"normalise": True, "early_first_chunk": False, "filler": False,
                "first_chunk_min_words": 5, "filler_after_s": 1.8,
                "filler_phrases": [], "pronunciations": {}}


def _make_chunker(cfg: dict):
    """The sentence splitter for one generation. Falls back to the plain
    regex splitter below if speech_text cannot be imported."""
    try:
        from . import speech_text
        return speech_text.Chunker(early=cfg.get("early_first_chunk", True),
                                   min_words=cfg.get("first_chunk_min_words", 5))
    except Exception:
        class _Plain:
            buf = ""

            def feed(self, t):
                self.buf += t
                out, self.buf = _take_sentences(self.buf)
                return out

            def flush(self):
                out, self.buf = ([self.buf.strip()] if self.buf.strip() else []), ""
                return out
        return _Plain()


def _normalise_for_voice(text: str, language: str = "") -> str:
    """Markdown, numbers, units, URLs... as words (speech_text.normalise),
    with the user's pronunciation lexicon. Never raises; on any problem the
    text goes to the voice as it was."""
    try:
        from . import speech_text
        cfg = speech_text.settings()
        if not cfg.get("normalise", True):
            return text
        from core import names
        return speech_text.normalise(
            text, language, speech_text.lexicon({**cfg.get("pronunciations", {}), **names.lexicon()}))
    except Exception:
        return text


def _take_sentences(buf: str) -> tuple:
    """(complete sentences, whatever is left over).

    Only complete ones are returned, so a sentence is never emitted twice and a
    half-formed one is never spoken. A buffer that has grown long without any
    punctuation at all — which happens, in several languages — is released at
    the last space rather than held for ever.

    Delegates to speech_text, whose splitter knows "Dr.", "e.g." and "3.5" are
    not sentence ends; the regex below is the fallback if it cannot be
    imported."""
    try:
        from . import speech_text
        return speech_text.take_sentences(buf)
    except Exception:
        pass
    out = []
    while True:
        m = _SENTENCE_END.search(buf)
        if not m:
            break
        piece = buf[:m.end()].strip()
        if piece:
            out.append(piece)
        buf = buf[m.end():]
    if len(buf) > 320:
        cut = buf.rfind(" ", 0, 320)
        if cut > 0:
            out.append(buf[:cut].strip())
            buf = buf[cut:].lstrip()
    return out, buf


def _accepts_language(tts) -> bool:
    """Whether this voice can be told what language to speak.

    Asked rather than assumed, because the three voices differ and all three are
    valid: ElevenLabs detects it from the text itself, the system voice cannot
    change language at all, and Piper has one model per language and needs to be
    told. Introspection keeps that a property of each provider rather than a
    list kept here that goes stale."""
    import inspect
    try:
        return "language" in inspect.signature(tts.speak).parameters
    except Exception:
        return False


def _console(text: str) -> None:
    """Print, on a console that may not be able to spell.

    THIS PROJECT HAS ALREADY BEEN KILLED BY THIS ONCE. A status line carrying an
    emoji raised UnicodeEncodeError on a non-UTF-8 console - cp1254 on a Turkish
    Windows, cp1251 on a Russian one, cp932 on a Japanese one - and because the
    print sat outside the tool's own try/except it escaped into the receive loop
    and took the session down. Mark LV fixed that occurrence.

    The first version of the timing report brought it straight back, with
    box-drawing characters, and made it worse: this print sits INSIDE
    `_generate`'s try, so the failure was caught and reported as "the language
    model failed". A diagnostic that blames the wrong component is worse than no
    diagnostic, and it was the tests that noticed rather than a user.

    So the report is ASCII, and this is the second line of defence - an
    exception's own text can contain any character at all.
    """
    try:
        print(text)
    except Exception:
        try:
            enc = getattr(sys.stdout, "encoding", None) or "ascii"
            print(text.encode(enc, "replace").decode(enc, "replace"))
        except Exception:
            pass                # a message is never worth an exception


def _name_of(provider) -> str:
    """What to call a provider in a timing line — the model or voice actually in
    use, because "think 16.2s" is only actionable once you know which model."""
    if provider is None:
        return "none"
    # `last_voice` first: a language-following voice picks per turn, and the
    # report has to name what actually spoke rather than what was configured.
    for attr in ("last_voice", "model", "model_name", "voice"):
        value = getattr(provider, attr, "")
        if value:
            extra = ""
            if getattr(provider, "device", ""):
                extra = f"/{provider.device}"
            return f"{value}{extra}"
    engine = getattr(provider, "_engine", "")
    return str(engine) if engine else provider.__class__.__name__


def _target_of(provider) -> str:
    """Where a provider was pointed, for an error message that can be acted on.

    "All connection attempts failed" is httpx's wording and it names no host, so
    on its own it cannot tell anybody whether their local server is down or a
    hosted one is unreachable. The provider knows; it just was not being asked.
    """
    for attr in ("base", "base_url", "endpoint"):
        value = getattr(provider, attr, "")
        if value:
            return str(value)
    for attr in ("voice_id", "model", "model_name"):
        value = getattr(provider, attr, "")
        if value:
            return str(value)
    return provider.__class__.__name__ if provider is not None else ""


def _failure_line(what: str, exc: Exception) -> str:
    """What the assistant SAYS when a part of itself is broken.

    Spoken out loud, so it is a sentence rather than a stack trace — but it says
    which part, because "please try again" on a server that is not running is
    advice that cannot work and wastes the listener's time."""
    name = type(exc).__name__.lower()
    if "connect" in name or "timeout" in name:
        return (f"I could not reach {what}. It looks like the server is not "
                f"running or the address is wrong — the details are in the log.")
    return f"Something went wrong with {what}. The details are in the log."


def _pcm_of(audio: Any) -> bytes:
    """The raw samples out of whatever `send_realtime_input` was handed.

    THIS IS WHERE THE ENGINE FIRST MET THE REAL CALLER AND LOST.
        main.py sends `audio=types.Blob(data=..., mime_type=...)` — an SDK
        object, because that is what the Live API wants. Every test here had
        passed a plain dict, so the engine read a dict, got a Blob, took `len()`
        of it, and raised.

        That exception is not survivable where it happens: `_send_realtime` is a
        member of the session's TaskGroup, so one TypeError cancels the receive
        loop, the microphone, playback and every monitor with it, and the connect
        loop starts over. The symptom is an assistant that reconnects every few
        seconds, reloads its speech model each time, and comes back asleep — with
        nothing in the log to say why.

        The lesson is not "handle Blob". It is that a contract written against
        the caller has to be tested against the caller.
    """
    if audio is None:
        return b""
    if isinstance(audio, (bytes, bytearray, memoryview)):
        return bytes(audio)
    if isinstance(audio, dict):
        return bytes(audio.get("data") or b"")
    data = getattr(audio, "data", None)          # types.Blob and anything like it
    if isinstance(data, (bytes, bytearray, memoryview)):
        return bytes(data)
    if isinstance(data, str):
        # Some SDK paths carry base64 rather than raw bytes.
        import base64
        try:
            return base64.b64decode(data)
        except Exception:
            return b""
    return b""


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content
                         if isinstance(p, dict) and p.get("type") == "text").strip()
    return ""


def _stringify(value: Any) -> str:
    """A tool's result, as the string a chat API expects."""
    if isinstance(value, str):
        return value
    if value is None:
        return "ok"
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        return str(value)


# ─────────────────────────────────────────────────────────────────────────────
#  Local models: tool calls written as text, and models with no tools at all
# ─────────────────────────────────────────────────────────────────────────────
class _Unspoken(Exception):
    """The model failed before a single word reached the speaker — so another
    model can still answer this turn without anybody hearing the join."""

    def __init__(self, exc: Exception):
        super().__init__(str(exc))
        self.exc = exc


def _refuses_tools(exc: Exception) -> bool:
    """A server saying this MODEL cannot take a tool list, as opposed to the
    request being wrong. Ollama: "... does not support tools". llama.cpp started
    without --jinja: "tools param requires --jinja flag"."""
    msg = str(exc).lower()
    return any(s in msg for s in ("does not support tools", "--jinja",
                                  "tools are not supported",
                                  "tool use is not supported",
                                  "does not support function"))


class _ToolTextFilter:
    """Keeps a tool call that a local model wrote AS TEXT out of the voice.

    A model asked for a tool through the API is supposed to answer in the
    `tool_calls` field. Small local models regularly do not: the server's chat
    template does not recognise what they wrote, and the call comes back as
    ordinary content — `<tool_call>{"name": "open_app", ...}</tool_call>` from
    qwen and hermes, `<|python_tag|>{...}` from llama 3.1, `[TOOL_CALLS][...]`
    from mistral, or a bare JSON object. Without this the assistant reads the
    JSON aloud, brace by brace, and the tool never runs.

    Held text is kept in `held`; the engine tries to turn it into calls when the
    stream ends, and says it after all if it was not one.
    """

    # opening marker -> closing marker, or None for "to the end of the reply"
    _TAGS = {
        "<tool_call>": "</tool_call>",
        "<function=": "</function>",
        "<|tool_call|>": "<|/tool_call|>",
        "<|python_tag|>": None,
        "[TOOL_CALLS]": None,
        '{"tool":': None,       # after a sentence: "One moment. {"tool": …"
        '{"name":': None,
    }
    _KEEP = ("<function=", '{"tool":', '{"name":')     # part of the call itself
    _HOLD = max(len(t) for t in _TAGS)

    def __init__(self) -> None:
        self._buf = ""
        self._start = True      # nothing visible seen yet
        self._all = False       # the whole reply looks like JSON: hold it all
        self._close: Optional[str] = None
        self._inside = False
        self.held = ""

    def feed(self, chunk: str) -> str:
        self._buf += chunk
        if self._start:
            lead = self._buf.lstrip()
            if not lead:
                return ""
            if lead.startswith("{") or lead.startswith("```"):
                self._all = True
            elif "```".startswith(lead):
                return ""       # one or two backticks: wait for the third
            self._start = False
        if self._all:
            self.held += self._buf
            self._buf = ""
            return ""

        out = []
        while True:
            if self._inside:
                if self._close is None:
                    self.held += self._buf
                    self._buf = ""
                    return "".join(out)
                idx = self._buf.find(self._close)
                if idx < 0:
                    keep = len(self._close) - 1
                    if len(self._buf) > keep:
                        self.held += self._buf[:-keep]
                        self._buf = self._buf[-keep:]
                    return "".join(out)
                self.held += self._buf[:idx] + "\n"
                self._buf = self._buf[idx + len(self._close):]
                self._inside = False
                continue
            idx, tag = _first_of(self._buf, tuple(self._TAGS))
            if idx < 0:
                break
            out.append(self._buf[:idx])
            self._buf = self._buf[idx + len(tag):]
            self._inside, self._close = True, self._TAGS[tag]
            if tag in self._KEEP:
                self.held += tag
        keep = self._HOLD - 1
        if len(self._buf) > keep:
            out.append(self._buf[:-keep])
            self._buf = self._buf[-keep:]
        return "".join(out)

    def flush(self) -> str:
        if self._all or self._inside or (self._start and self._buf.strip()):
            self.held += self._buf
            self._buf = ""
            return ""
        tail, self._buf = self._buf, ""
        return tail


def _decl_name(d) -> str:
    return str((d.get("name") if isinstance(d, dict) else getattr(d, "name", ""))
               or "")


def _salvage_calls(text: str, known: set[str]) -> list[FunctionCall]:
    """Tool calls out of text a model wrote instead of using the tool field.

    Only names that were actually declared count: anything else is the model
    talking, and is said rather than run."""
    calls: list[FunctionCall] = []
    dec = json.JSONDecoder()

    def add(name, args) -> None:
        name = tool_choice._same(str(name or "").strip(), known)
        if name is None:
            return
        if isinstance(args, str):
            args = tool_choice.lenient_json(args)
        if not isinstance(args, dict):
            args = {}
        calls.append(FunctionCall(id=f"call_{name}_{len(calls)}",
                                  name=name, args=args))

    def take(obj) -> None:
        if isinstance(obj, list):
            for o in obj:
                take(o)
            return
        if not isinstance(obj, dict):
            return
        fn = obj.get("function") if isinstance(obj.get("function"), dict) else {}
        name = obj.get("name") or obj.get("tool") or fn.get("name")
        args = (obj.get("arguments") if "arguments" in obj else
                obj.get("parameters") if "parameters" in obj else
                obj.get("args") if "args" in obj else fn.get("arguments", {}))
        add(name, args)

    # <function=open_app>{"app_name": "chrome"} from llama, and qwen's
    # <function=open_app><parameter=app_name>chrome</parameter></function>
    for name, args in tool_choice.xml_calls(text):
        add(name, args)
    if calls:
        return calls

    i = 0
    while i < len(text):
        if text[i] in "{[":
            try:
                obj, end = dec.raw_decode(text, i)
            except Exception:
                i += 1
                continue
            take(obj)
            i = end
        else:
            i += 1
    if not calls and "{" in text:           # nearly JSON
        take(tool_choice.lenient_json(text))
    return calls


def _weight(message: dict) -> int:
    """Characters a message costs. A picture is a few hundred tokens to the model, not
    the hundreds of kilobytes it is on the wire."""
    content = message.get("content")
    if isinstance(content, list):
        return sum(1500 if p.get("type") == "image_url" else len(str(p.get("text") or ""))
                   for p in content if isinstance(p, dict))
    return len(json.dumps(message, ensure_ascii=False))


_LONG_RESULT = 6000


def _lighter(history: list[dict], small: bool, sees: bool = True) -> list[dict]:
    """Only the newest picture is sent again, and none to a small model without eyes; and a small model gets the start of a long
    tool result rather than losing the conversation to it."""
    out, seen = [], small and not sees
    for m in reversed(history):
        content = m.get("content")
        if isinstance(content, list) and any(p.get("type") == "image_url" for p in content):
            if seen:
                texts = [p for p in content if p.get("type") != "image_url"]
                m = {**m, "content": " ".join([str(p.get("text") or "") for p in texts]
                                              + ["[a picture that is no longer shown]"]).strip()}
            seen = True
        elif small and m.get("role") == "tool" and len(content or "") > _LONG_RESULT:
            cut = content[:_LONG_RESULT].rsplit(" ", 1)[0] + "\n[the rest was too long to show]"
            if "<<<UNTRUSTED" in cut and "<<<END UNTRUSTED>>>" not in cut:
                cut += "\n<<<END UNTRUSTED>>>"
            m = {**m, "content": cut}
        out.append(m)
    return out[::-1]


def _flatten_tools(history: list[dict]) -> list[dict]:
    """The conversation with tool turns rewritten as plain text.

    For a model that was switched to tools-as-text because its server refused a
    tool list: the same server may refuse `tool` messages and `tool_calls`
    fields too, and a model that sees its own earlier call in the format it was
    asked to use repeats it correctly."""
    out = []
    for m in history:
        if m.get("role") == "assistant" and m.get("tool_calls"):
            calls = []
            for tc in m["tool_calls"]:
                fn = tc.get("function") or {}
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except Exception:
                    args = {}
                calls.append(json.dumps({"tool": fn.get("name"), "args": args}))
            text = ((m.get("content") or "") + "\n" + "\n".join(calls)).strip()
            out.append({"role": "assistant", "content": text})
        elif m.get("role") == "tool":
            out.append({"role": "user",
                        "content": f"[Result of {m.get('name') or 'the tool'}] "
                                   f"{m.get('content') or ''}"})
        else:
            out.append(m)
    return out


def _parse_prompt_call(text: str, known: set[str]) -> Optional[FunctionCall]:
    """A tool call out of a prompt-mode model's reply.

    The model was asked for {"tool": ..., "args": {...}} and nothing else, and
    it will often wrap it in a code fence or a sentence anyway. The name is
    checked against the tools actually declared: a model that invents one is
    answering, not calling, and the reply should reach the user as words.
    """
    if not text or "{" not in text:
        return None
    calls = _salvage_calls(text, known)
    return calls[0] if calls else None


def _make(cfg: dict) -> PipelineEngine:
    """Built from the ids stored in the panel, resolved through the registry."""
    from memory.config_manager import get_provider_config
    from . import registry

    def part(slot: str):
        pid = str(cfg.get(slot) or "").strip()
        return registry.build(pid, get_provider_config(pid)) if pid else None

    llm = part("llm")
    if llm is None:
        raise RuntimeError("the pipeline engine needs a language model")
    try:
        backup = part("llm_backup")
    except Exception:
        backup = None       # a broken backup must never stop the main model
    return PipelineEngine(llm, part("stt"), part("tts"),
                          config=cfg.get("live_config"), log=cfg.get("log"),
                          backup=backup)


PROVIDER = {
    "id": "pipeline",
    "kind": "engine",
    "label": "Local pipeline",
    "hint": "Speech recognition, a language model and speech synthesis, assembled",
    "requires": (),
    "needs": (),        # its parts are chosen in the panel, not typed in
    "caps": {},         # taken from whatever fills its slots
    "factory": _make,
}
