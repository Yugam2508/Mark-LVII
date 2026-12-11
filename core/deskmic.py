"""
core/deskmic.py — the phone as a desk microphone, through the same audio pipeline as a PC mic.

WHY
    Yugam has no PC microphone: the phone sits on the desk, listens, and JARVIS answers from the PC
    speakers (Android "Desk mic · PC speakers"). Before this module those phone frames bypassed
    everything the PC mic gets: the speakers' echo went straight upstream (so JARVIS heard itself and
    Gemini's own voice detector kept firing), the PC wake-word detector was fed JARVIS's own voice, the
    speaker-recognition monitor never heard the phone, and while JARVIS talked the phone audio was simply
    dropped, so talking over it could not stop it (only tapping the orb did).

WHAT
    DeskMic wraps one core/aec.Canceller (WebRTC echo cancellation + noise suppression + barge-in score)
    and adapts it to what a phone link is like:

    * The far-end reference is what the PC speakers play (main.py hands every playback batch to
      feed_far, just as it does for the PC mic's canceller). The echo comes back late: speaker -> room
      -> phone mic -> phone buffer -> Wi-Fi -> here, 150-600 ms and not constant. Canceller already
      measures such delays itself (GCC-PHAT, see aec.estimate_delay); this class only has to give it a
      believable microphone clock.
    * The phone's frames arrive in whatever sizes and bursts the network produces, and the phone sends
      sound only while someone talks (SpeechGate), so there are gaps. Handing arrival times straight to
      the canceller would make a burst of five frames look like five frames at the same instant. Instead
      the mic gets its own clock that advances by exactly the audio received (see `_stamp`), is
      re-anchored to the wall clock after a gap, and fills a gap with silence so the canceller's view of
      time stays continuous.
    * Frames are re-cut into the 1024-sample blocks (64 ms) that Canceller.barge() is tuned for.

    Per call it returns the cleaned audio to send upstream (nothing while JARVIS speaks), whether the
    user talked over JARVIS, and the cleaned start of that interruption. main.py does the rest with the
    same objects it uses for the PC mic (speaker monitor: owner-only barge gate; stop-word spotter;
    interrupt()), so the two paths cannot drift apart.

    Needs `livekit` (optional); without it `make()` returns None and main.py keeps the old behaviour.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np

from core import aec as _aec

RATE = 16000
BLOCK = 1024                  # what Canceller.barge() counts in: 64 ms at 16 kHz
GAP_TOL_S = 0.8               # a hole shorter than this is jitter, not silence: the phone's gate
                              # (SpeechGate) only closes after ~1.8 s of quiet, so a real gap is longer,
                              # while a late burst of frames is 0.1-0.5 s and must not be 'filled'
MAX_FILL_S = 2.0              # longest silence made up for; beyond it the clock just re-anchors
LEAD_TOL_S = 0.03             # the mic clock may not run further than this ahead of the wall clock
FAR_KEEP_S = 6.0
SETTLE_S = 1.5                # ...and this long after each measurement, while the filter converges
WARM_S = 5.0                  # longest an interrupt is held back waiting for the delay measurement


@dataclass
class DeskResult:
    clean: bytes = b""                         # cleaned audio to send to the model (empty while JARVIS speaks)
    fired: bool = False                        # the user talked over JARVIS
    preroll: bytes = b""                       # cleaned start of that interruption (send before `clean`)
    heard: bytes = b""                         # all cleaned audio of this call, for speaker id / stop words
    voiced: bool = False                       # the last block still carried a voice after cleaning
    blocks: int = 0
    score: float = 0.0
    _extra: dict = field(default_factory=dict)


class DeskMic:
    def __init__(self, canceller=None, rate: int = RATE):
        if canceller is None:
            canceller = _aec.Canceller()
        self.aec = canceller
        self.rate = rate
        self._carry = b""                       # odd byte / partial block between calls
        self._buf = np.zeros(0, dtype=np.int16)  # samples not yet a whole block
        self._end: float | None = None          # mic clock: time at the end of what was processed
        self._was_speaking = False
        self.gaps_filled = 0
        self._warm = 0.0
        self._settle = 0.0
        self._last_meas = None

    # ── far end ──────────────────────────────────────────────────────────
    def feed_far(self, pcm: bytes, sr: int, now: float | None = None) -> None:
        """What the PC speakers are playing (call as each batch is written)."""
        now = time.monotonic() if now is None else now
        self.aec.feed_far(pcm, sr, now=now)
        # No microphone block may arrive for a long while (the phone is quiet); don't hoard.
        self.aec.prune_far(now, FAR_KEEP_S)

    def flush_far(self) -> None:
        self.aec.flush_far()

    def speaking_stopped(self) -> None:
        self.aec.speaking_stopped()

    # ── settings mirrored from the PC canceller ──────────────────────────
    def set_noise_suppression(self, on: bool) -> None:
        self.aec.set_noise_suppression(on)

    def set_mode(self, kind: str) -> None:
        self.aec.set_mode(kind)

    def set_play_delay(self, s: float) -> None:
        self.aec.set_play_delay(s)

    @property
    def floor(self) -> float:
        return self.aec.floor

    @property
    def score(self) -> float:
        return getattr(self.aec, "_score", 0.0)

    def voice_now(self) -> bool:
        return self.aec.voice_now()

    @property
    def measured_delay(self):
        return self.aec.measured_delay

    # ── the mic clock ────────────────────────────────────────────────────
    def _stamp(self, arrival: float, n: int) -> tuple[float, int]:
        """Mic-clock time at the end of what has been processed so far, and the number of silent samples
        to process before this chunk. The clock advances by the audio received, not by when it arrived,
        which keeps a burst contiguous. Two things move it onto the wall clock:
          * a real gap (the phone was quiet): jump forward to the arrival time, filling the hole;
          * audio that arrives faster than real time (a late burst being delivered): the clock may never
            run ahead of the wall clock, so pull it back. This also undoes a gap that was only a late
            burst, because the burst's remaining frames show up all at once."""
        dur = n / self.rate
        held = len(self._buf) / self.rate          # received earlier, not yet processed
        fill = 0
        if self._end is None:
            self._end = arrival - dur - held
        else:
            gap = (arrival - dur) - (self._end + held)
            if gap > GAP_TOL_S:
                fill = int(min(gap, MAX_FILL_S) * self.rate)
                self._end = arrival - dur - held   # the silence (or its unfilled remainder) is over
            elif self._end + held + dur > arrival + LEAD_TOL_S:
                self._end = arrival - dur - held   # faster than real time: a burst, not the future
        return self._end, fill

    # ── the near end ─────────────────────────────────────────────────────
    def process(self, pcm: bytes, speaking: bool, now: float | None = None, sr: int | None = None,
                barge_extra: int = 0, barge: bool = True) -> DeskResult:
        """One frame from the phone (int16 mono little-endian, any length). `speaking`: JARVIS is
        talking now. `barge`: voice interrupt is on."""
        arrival = time.monotonic() if now is None else now
        res = DeskResult()
        try:
            data = self._carry + bytes(pcm)
            usable = len(data) // 2 * 2
            self._carry = data[usable:]
            x = np.frombuffer(data[:usable], dtype="<i2")
            sr = sr or self.rate
            if sr != self.rate and len(x):
                x = _aec._resample(x, sr, self.rate).astype(np.int16)
            if not len(x):
                return res
            if self._was_speaking and not speaking:
                self.aec.speaking_stopped()
            self._was_speaking = bool(speaking)

            t, fill = self._stamp(arrival, len(x))
            if fill:
                self._silence(fill, t)
            self._buf = np.concatenate([self._buf, x])
            heard, send = [], []
            while len(self._buf) >= BLOCK:
                blk, self._buf = self._buf[:BLOCK], self._buf[BLOCK:]
                self._end += BLOCK / self.rate
                if speaking:
                    hit = bool(self.aec.barge(blk, barge_extra, now=self._end)) if barge else False
                    if self._unsettled():
                        hit = False
                    if barge is False:
                        self.aec.process(blk, self._end)
                    if hit and not res.fired:
                        res.fired = True
                        res.preroll = self.aec.take_preroll()
                        send = []               # earlier blocks are inside the preroll
                    elif res.fired:
                        send.append(self.aec.last_clean.tobytes())
                else:
                    self.aec.observe_idle(blk, now=self._end)
                    send.append(self.aec.last_clean.tobytes())
                heard.append(self.aec.last_clean.tobytes())
                res.blocks += 1
            res.clean = b"".join(send)
            res.heard = b"".join(heard)
            res.voiced = res.blocks > 0 and self.aec.voice_now()
            res.score = self.score
        except Exception as e:                  # never take the relay down
            print(f"[DeskMic] {e}")
        return res

    def _unsettled(self) -> bool:
        """Call once per block while JARVIS speaks. Until the room's speaker-to-phone delay has been
        measured, and for a moment after every realignment while the echo filter re-converges, a
        sentence's own echo (arriving 300-600 ms late) is not yet cancelled and looks like a voice.
        Interrupts are held back only for that: the first seconds of the first answer (at most
        WARM_S), then SETTLE_S after each re-measurement."""
        m = self.aec.measured_delay
        if m is not None and (self._last_meas is None or abs(m - self._last_meas) > 0.03):
            self._last_meas = m               # first measurement, or a real realignment
            self._settle = SETTLE_S
        if m is None:
            self._warm += BLOCK / self.rate
            return self._warm < WARM_S
        if self._settle > 0:
            self._settle -= BLOCK / self.rate
            return True
        return False

    def _silence(self, n: int, t_end: float) -> None:
        """Keep the canceller's time continuous across a quiet stretch (not scored, not sent)."""
        z = np.zeros(BLOCK, dtype=np.int16)
        t = t_end - n / self.rate
        done = 0
        while done < n:
            k = min(BLOCK, n - done)
            t += k / self.rate
            self.aec.process(z[:k], t)
            done += k
        self.gaps_filled += 1


def make():
    """A DeskMic, or None when echo cancellation (livekit) isn't available."""
    try:
        if not _aec.available():
            return None
        return DeskMic()
    except Exception as e:
        print(f"[DeskMic] unavailable ({e})")
        return None
