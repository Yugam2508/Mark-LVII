"""
core/aec.py — hear the user over JARVIS's own voice, the way video calls do.

WHY
    Talking over JARVIS should stop it. On a laptop's speakers the microphone
    hears JARVIS as loudly as it hears you, so "is the mic loud?" can't tell
    the two apart, and core/echo.py's spectral comparison could only guess:
    two voices look alike in coarse bands. In practice interrupting rarely
    worked.

WHAT
    Real acoustic echo cancellation — the WebRTC module every video-call app
    uses, from the `livekit` package (prebuilt for Windows, macOS and Linux).
    It is told what is being played and removes it from the microphone signal.
    What is left is you. Measured on a simulated laptop (echo as loud as the
    user, speaker-to-mic delay 40-400 ms, the delay hint off by 300 ms): the
    echo left over is 0.0006, a voice 0.010-0.035 — 13 to 54 times louder.

    Then the decision is simple and fast: clean level above a floor learned
    from this room's leftover echo, counted with a leaky score (a pause
    between syllables lowers it, it doesn't reset it), about a quarter of a
    second of speech to interrupt.

    If the package is missing, main.py falls back to core/echo.py.

WHAT ELSE IT DOES (Mark LXIV)
    * The cleaned signal is also what goes UP — to Gemini Live and to the
      local pipeline's speech-to-text — instead of the raw microphone. Their
      own voice detectors then hear you, not JARVIS's last sentence coming
      back through the speakers. Each processed block is left in
      `last_clean` for main.py to send.
    * The quarter second of you that it took to decide you were interrupting
      is kept (`take_preroll()`), so the model hears "wait, make it Tuesday"
      rather than "...ke it Tuesday".
    * Long speaker-to-mic delays. The WebRTC canceller finds the delay itself,
      but only up to roughly half a second; measured here it gave up at 600 ms
      and then cut JARVIS off with his own voice. Bluetooth speakers and a
      phone used as the microphone sit right there (150-500 ms and more). So
      the delay is measured from the signals themselves — cross-correlation
      (GCC-PHAT) of what was played against what the mic heard — and what is
      handed to the canceller is shifted to line up. See `estimate_delay`.
    * Modes for the output device (`set_mode`): a headset puts no JARVIS into
      the mic, so it interrupts after about half the evidence.
"""
from __future__ import annotations

import threading
import time

import numpy as np

_FRAME = 160                 # 10 ms at 16 kHz — what the WebRTC module takes
BAR_MIN = 0.0025             # cleaned level a voice must clear, at least
BAR_MULT = 3.0               # ...and this many times what this room's echo leaves
SCORE_TO_FIRE = 4.0          # leaky score (64 ms blocks) before interrupting
VOICED_FRACTION = 0.35       # share of a block's 10 ms slices that must carry a voice
_SR = 16000

# Delay alignment (see estimate_delay). Every _EST_EVERY_S of microphone, the
# last _EST_WINDOW_S of played-vs-heard audio is correlated. Only lags inside
# [_EST_MIN_LAG_S, _EST_MAX_LAG_S] are searched; once two estimates in a row
# agree, what is handed to the canceller is shifted so the echo arrives about
# _EST_TARGET_S after its reference — well inside what the canceller tracks
# on its own — but only when the delay has strayed outside _EST_OK_S.
_EST_WINDOW_S = 4.0
_EST_EVERY_S = 1.0
_EST_MIN_LAG_S = -0.3
_EST_MAX_LAG_S = 1.2
_EST_TARGET_S = 0.05
_EST_OK_S = (0.0, 0.18)
_EST_AGREE_S = 0.03
_EST_MIN_PEAK = 6.0          # GCC peak over its mean magnitude, to be believed
_PREROLL_S = 0.8             # cleaned audio kept while JARVIS speaks, sent on barge-in

try:
    from livekit import rtc as _rtc
except Exception:            # not installed / no wheel for this platform
    _rtc = None


def available() -> bool:
    return _rtc is not None


def _resample(x: np.ndarray, src: int, dst: int) -> np.ndarray:
    if src == dst or len(x) == 0:
        return x
    n = int(round(len(x) * dst / src))
    t_src = np.arange(len(x)) / src
    t_dst = np.arange(n) / dst
    return np.interp(t_dst, t_src, x.astype(np.float32)).astype(np.int16)


def estimate_delay(far: np.ndarray, mic: np.ndarray, sr: int = _SR,
                   min_lag_s: float = _EST_MIN_LAG_S, max_lag_s: float = _EST_MAX_LAG_S):
    """How much later `mic` hears `far`, in seconds — or None if unsure.

    GCC-PHAT: cross-correlate with every frequency weighted equally, so the
    answer comes from the fine timing of the waveform rather than from the
    loudness envelope. That matters for speech: its syllables repeat about
    every quarter second, so an envelope correlation finds a "match" at the
    wrong syllable as readily as at the right one. Robust to the room's
    reverb and to the speaker's colouring for the same reason.

    Both arrays must cover the same stretch of time, sample for sample.
    Returns (delay seconds, confidence) — confidence is the peak over the mean
    magnitude, and below _EST_MIN_PEAK the result is None.
    """
    try:
        f = np.asarray(far, dtype=np.float32).reshape(-1)
        m = np.asarray(mic, dtype=np.float32).reshape(-1)
        n = min(len(f), len(m))
        if n < sr // 2:
            return None
        f, m = f[-n:], m[-n:]
        # Nothing playing (or nothing heard) — nothing to measure.
        if np.sqrt(np.mean(f * f)) < 30.0 or np.sqrt(np.mean(m * m)) < 5.0:
            return None
        # Half the rate is plenty for 10 ms accuracy and a quarter the work.
        f = f[: n // 2 * 2].reshape(-1, 2).mean(axis=1)
        m = m[: n // 2 * 2].reshape(-1, 2).mean(axis=1)
        sr2 = sr / 2.0
        size = 1 << int(np.ceil(np.log2(len(f) * 2)))
        F = np.fft.rfft(f, size)
        M = np.fft.rfft(m, size)
        X = M * np.conj(F)
        X /= np.abs(X) + 1e-9
        r = np.fft.irfft(X, size)
        lo, hi = int(min_lag_s * sr2), int(max_lag_s * sr2)
        # negative lags wrap to the end of the array
        lags = np.arange(lo, hi + 1)
        vals = r[lags % size]
        k = int(np.argmax(vals))
        peak = float(vals[k])
        conf = peak / (float(np.mean(np.abs(vals))) + 1e-9)
        if conf < _EST_MIN_PEAK:
            return None
        return float(lags[k] / sr2), conf
    except Exception:
        return None


def _level(x: np.ndarray) -> float:
    if len(x) == 0:
        return 0.0
    f = x.astype(np.float32) / 32768.0
    return float(np.sqrt(np.mean(f * f)))


class Canceller:
    """Echo canceller + 'is the user talking over us?' detector.

    feed_far()  — from the playback thread, with each batch just before it is
                  written to the speakers (any sample rate, int16 mono)
    process()   — from the microphone callback, with each 16 kHz block; returns
                  (cleaned level, raw level)
    barge()     — from the microphone callback while JARVIS speaks; True when
                  the user has been talking over it long enough to stop
    """

    def __init__(self, delay_ms: int = 40, play_delay_s: float = 0.0,
                 noise_suppression: bool = True):
        if _rtc is None:
            raise RuntimeError("livekit is not installed")
        self._delay_ms = int(delay_ms)
        self._ns = bool(noise_suppression)
        self._apm = self._make_apm()
        self._lock = threading.Lock()
        self._far = np.zeros(0, dtype=np.int16)
        # What JARVIS plays is handed over when it is WRITTEN, but heard only
        # after the speaker buffer drains. Queue it and pass it to the canceller
        # at the moment it is actually audible, so the two signals line up.
        self._play_delay = float(play_delay_s)
        self._pending: list[tuple[float, np.ndarray]] = []
        self._near = np.zeros(0, dtype=np.int16)
        self._floor_hist: list[float] = []
        self._floor = 0.004
        self._score = 0.0
        self._blocks_speaking = 0
        self._idle_hist: list[float] = []
        self._idle_floor = 0.0
        # What the last process()/barge()/observe_idle() produced: the
        # microphone with JARVIS (and, if on, steady noise) removed. int16.
        self.last_clean = np.zeros(0, dtype=np.int16)
        self._pre: list[np.ndarray] = []          # cleaned audio while speaking
        self._fire_score = SCORE_TO_FIRE
        self._warmup = 3
        self.mode = "speakers"
        # Delay alignment: played and heard audio, sample for sample in step.
        self._extra = 0.0                          # seconds added to release times
        self._ring_far = np.zeros(0, dtype=np.int16)
        self._ring_mic = np.zeros(0, dtype=np.int16)
        self._since_est = 0
        self._last_est: float | None = None
        self.measured_delay: float | None = None   # last trusted estimate, seconds

    def _make_apm(self):
        apm = _rtc.AudioProcessingModule(echo_cancellation=True, noise_suppression=self._ns,
                                         high_pass_filter=True, auto_gain_control=False)
        apm.set_stream_delay_ms(self._delay_ms)
        return apm

    def set_noise_suppression(self, on: bool) -> None:
        """Turn the canceller's noise suppression on or off. Rebuilds the
        module, so it re-learns the room — cheap, and only on a change."""
        on = bool(on)
        if on == self._ns:
            return
        try:
            with self._lock:
                self._ns = on
                self._apm = self._make_apm()
        except Exception:
            pass

    @property
    def noise_suppression(self) -> bool:
        return self._ns

    def set_mode(self, kind: str) -> None:
        """What the output is: "speakers", "headset" or "speakerphone".

        A headset leaks nothing into the microphone, so there is no echo to
        wait out — interrupt after about half the evidence, and skip most of
        the settling at the start of each answer. A speakerphone cancels its
        own echo in hardware and leaves a small residue, which the learned
        floor absorbs.

        In both, the canceller is NOT shown what is being played. Measured:
        WebRTC's canceller, given a reference signal and a microphone that
        contains no echo of it, treats a voice that starts after a quiet spell
        as the echo and removes it (50 dB down). With no reference it is just
        a noise suppressor and high-pass, which is all these outputs need.
        """
        kind = kind if kind in ("speakers", "headset", "speakerphone") else "speakers"
        self.mode = kind
        if kind != "speakers":
            with self._lock:
                self._pending = []
        if kind == "headset":
            self._fire_score, self._warmup = 2.5, 1
        elif kind == "speakerphone":
            self._fire_score, self._warmup = SCORE_TO_FIRE, 2
        else:
            self._fire_score, self._warmup = SCORE_TO_FIRE, 3

    @property
    def extra_delay(self) -> float:
        """Seconds the measured speaker-to-mic delay added beyond the hint."""
        return self._extra

    def set_play_delay(self, seconds: float) -> None:
        """The speaker buffer's latency (main.py measures it when playback opens)."""
        self._play_delay = max(0.0, min(0.8, float(seconds)))

    def set_delay(self, ms: float) -> None:
        try:
            with self._lock:
                self._apm.set_stream_delay_ms(int(max(0, min(500, ms))))
        except Exception:
            pass

    # ── the far end: what JARVIS is playing ──────────────────────────────
    def feed_far(self, pcm: bytes | np.ndarray, sr: int, now: float | None = None) -> None:
        """Call with each batch as it is written to the speakers."""
        try:
            x = np.frombuffer(pcm, dtype=np.int16) if isinstance(pcm, (bytes, bytearray)) \
                else np.asarray(pcm, dtype=np.int16).reshape(-1)
            if self.mode != "speakers":
                return          # see set_mode: no reference for outputs that don't echo
            x = _resample(x, sr, _SR)
            t = (time.monotonic() if now is None else now) + self._play_delay
            with self._lock:
                # contiguous audio: continue where the queued audio ends
                if self._pending:
                    last_t, last_x = self._pending[-1]
                    t = max(t, last_t + len(last_x) / _SR)
                self._pending.append((t, x))
        except Exception:
            pass

    def flush_far(self) -> None:
        """Forget audio that was queued to play but never will be (an
        interruption drained the playback queue). Without this the canceller
        would go on subtracting a sentence the room never heard."""
        with self._lock:
            self._pending = []

    def prune_far(self, now: float, keep_s: float = 6.0) -> None:
        """Drop queued far-end audio that ended more than `keep_s` before `now`.
        A canceller whose microphone is only sometimes there (the phone sends
        sound only while someone talks) would otherwise collect everything JARVIS
        ever said, waiting for a microphone block that releases it."""
        with self._lock:
            self._pending = [(t, x) for t, x in self._pending
                             if t + len(x) / _SR >= now - keep_s]

    def _release_far(self, now: float) -> np.ndarray:
        """Hand the canceller what has become audible by `now` (lock held).
        Returns what was handed over, for the delay measurement."""
        ready, keep = [], []
        now = now - self._extra       # a measured long delay holds it back
        for t, x in self._pending:
            if t >= now:
                keep.append((t, x))
                continue
            k = min(len(x), int((now - t) * _SR))
            if k > 0:
                ready.append(x[:k])
            if k < len(x):
                keep.append((t + k / _SR, x[k:]))
        self._pending = keep
        if not ready:
            return np.zeros(0, dtype=np.int16)
        try:
            buf = np.concatenate([self._far] + ready)
            n = len(buf) // _FRAME * _FRAME
            for i in range(0, n, _FRAME):
                fr = _rtc.AudioFrame(buf[i:i + _FRAME].tobytes(), _SR, 1, _FRAME)
                self._apm.process_reverse_stream(fr)
            self._far = buf[n:]
        except Exception:
            pass       # never disturb the microphone
        return np.concatenate(ready)

    def _track_delay(self, released: np.ndarray, mic: np.ndarray) -> None:
        """Keep played and heard audio in step and, now and then, measure the
        delay between them (lock held).

        The two are kept in lockstep by construction: for each microphone
        block, exactly as many samples of "what was released to the canceller
        during this block" are appended — padded with silence if nothing was
        playing, trimmed to the newest if a backlog was released at once.
        """
        k = len(mic)
        if k == 0:
            return
        if len(released) >= k:
            rel = released[-k:]
        else:
            rel = np.concatenate([np.zeros(k - len(released), dtype=np.int16), released])
        keep = int(_EST_WINDOW_S * _SR)
        self._ring_far = np.concatenate([self._ring_far, rel])[-keep:]
        self._ring_mic = np.concatenate([self._ring_mic, mic])[-keep:]
        self._since_est += k
        if self._since_est < int(_EST_EVERY_S * _SR) or len(self._ring_far) < keep // 2:
            return
        self._since_est = 0
        got = estimate_delay(self._ring_far, self._ring_mic)
        if got is None:
            return
        lag, _conf = got
        prev, self._last_est = self._last_est, lag
        if prev is None or abs(prev - lag) > _EST_AGREE_S:
            return                       # wait for a second opinion
        self.measured_delay = lag + self._extra
        if _EST_OK_S[0] <= lag <= _EST_OK_S[1]:
            return                       # the canceller copes with this itself
        new = max(-self._play_delay, min(1.0, self._extra + lag - _EST_TARGET_S))
        if abs(new - self._extra) < 0.02:
            return
        total = lag + self._extra
        self._extra = new
        self._last_est = None
        # The rings now describe the old alignment; start them afresh.
        self._ring_far = np.zeros(0, dtype=np.int16)
        self._ring_mic = np.zeros(0, dtype=np.int16)
        print(f"[JARVIS] 🔊 Echo canceller: speaker-to-mic delay ≈ "
              f"{total * 1000:.0f} ms — realigned")

    # ── the near end: the microphone ─────────────────────────────────────
    def process(self, block, now: float | None = None) -> tuple[float, float]:
        """Run one mic block through the canceller. (clean level, raw level)."""
        clean, raw, _ = self._process(block, now)
        return clean, raw

    def _process(self, block, now: float | None = None) -> tuple[float, float, np.ndarray]:
        """(clean level, raw level, clean level of each 10 ms slice)."""
        x = np.asarray(block, dtype=np.int16).reshape(-1)
        raw = _level(x)
        try:
            with self._lock:
                released = self._release_far(time.monotonic() if now is None else now)
                try:
                    self._track_delay(released, x)
                except Exception:
                    pass
                buf = np.concatenate([self._near, x])
                n = len(buf) // _FRAME * _FRAME
                out = np.empty(n, dtype=np.int16)
                for i in range(0, n, _FRAME):
                    fr = _rtc.AudioFrame(buf[i:i + _FRAME].tobytes(), _SR, 1, _FRAME)
                    self._apm.process_stream(fr)
                    out[i:i + _FRAME] = np.frombuffer(bytes(fr.data), dtype=np.int16)
                self._near = buf[n:]
            self.last_clean = out
            slices = np.array([_level(out[i:i + _FRAME]) for i in range(0, n, _FRAME)]) \
                if n else np.zeros(0)
            return _level(out), raw, slices
        except Exception:
            self.last_clean = x
            return raw, raw, np.full(max(1, len(x) // _FRAME), raw)

    def barge(self, block, sensitivity_extra: int = 0, now: float | None = None) -> bool:
        """Call for every mic block while JARVIS is speaking."""
        clean, raw, slices = self._process(block, now)
        self._blocks_speaking += 1
        self._pre.append(self.last_clean)
        total = sum(len(p) for p in self._pre)
        while len(self._pre) > 1 and total - len(self._pre[0]) >= int(_PREROLL_S * _SR):
            total -= len(self._pre.pop(0))
        # The first few blocks of every answer let the canceller settle.
        # (And until this room's leftover echo has been measured at all —
        # only the first answer of a session pays that, about half a second.)
        if self._blocks_speaking <= self._warmup:
            return False
        warm = len(self._floor_hist) >= (2 if self.mode == "headset" else 6)
        bar = max(BAR_MIN, self._floor * BAR_MULT, self._idle_floor * BAR_MULT)
        # A voice fills the block; a key click or a tap fills one 10 ms slice.
        voiced = float(np.mean(slices > bar)) if len(slices) else 0.0
        if voiced >= VOICED_FRACTION and raw > 0.01 and warm:
            self._score += 0.5 + voiced          # a fully voiced block counts 1.5
        else:
            self._score = max(0.0, self._score - 0.5)
            # learn what this room leaves behind when it is only us talking
            self._floor_hist.append(clean)
            if len(self._floor_hist) > 80:
                del self._floor_hist[:-80]
            if len(self._floor_hist) >= 10:
                # 75th percentile: a few key clicks among them don't lift it
                self._floor = float(np.percentile(self._floor_hist, 75))
        if self._score >= self._fire_score + sensitivity_extra:   # ~0.25-0.5 s of you
            self._score = 0.0
            return True
        return False

    def observe_idle(self, block, now: float | None = None) -> None:
        """Every mic block while JARVIS is silent: keeps the canceller's state
        running and learns this room's background noise after cleaning, so a
        loud fan raises the bar instead of interrupting. `now` is for a mic
        whose blocks do not arrive in real time (core/deskmic.py)."""
        clean, _ = self.process(block, now)
        self._idle_hist.append(clean)
        if len(self._idle_hist) > 150:
            del self._idle_hist[:-150]
        if len(self._idle_hist) >= 10:
            self._idle_floor = float(np.percentile(self._idle_hist, 75))

    def take_preroll(self) -> bytes:
        """The cleaned audio of the last ~0.8 s while JARVIS spoke — the start
        of whatever the user said to interrupt. Emptied by the call."""
        out = b"".join(p.tobytes() for p in self._pre)
        self._pre = []
        return out

    def voice_now(self) -> bool:
        """Did the last processed block carry a voice after cleaning? Used for
        the echo tail, where the canceller's verdict beats the heuristic."""
        bar = max(BAR_MIN, self._floor * BAR_MULT, self._idle_floor * BAR_MULT)
        return _level(self.last_clean) > bar

    def speaking_stopped(self) -> None:
        self._score = 0.0
        self._blocks_speaking = 0
        self._pre = []

    @property
    def floor(self) -> float:
        return self._floor
