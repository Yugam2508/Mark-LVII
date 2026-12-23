"""
core/bigscreen_present.py — Jarvis presenting on the big screen: which scene is up while he talks.

    Lag         his words arrive seconds before they are heard. This holds each until the voice gets there.
    Presenter   the sequence: moves on when he says what belongs to the next scene, back and forth on request,
                stays put once he was interrupted or asked something, and leaves when it is over.
    narration   what the model is asked to say, from any scene onwards.

The scenes come from core/bigscreen_show.py (briefings) and core/bigscreen_pictures.py ("show me ..."), and are
drawn by gui/bigscreen_stage.py. Pure logic with the clock passed in; no Qt here.
"""
from __future__ import annotations

from core import bigscreen as bs
from core import bigscreen_show as show
from core import outcome

PRIVATE_TOOLS = frozenset("gmail_control phone_messages whatsapp_message send_message messaging pc_notifications money_tracker "
                          "send_later deliveries renewals life_profile sleep_log lent_owed".split())


class Lag:
    """add() his words with how many seconds of speech were still ahead of them; step() gives back what is being said now."""
    LOST = 2.0                 # silent this long with nothing left to play: those words were cut off

    def __init__(self):
        self.waiting: list[list] = []        # [seconds of speech still to come, text]
        self._quiet = 0.0

    def add(self, text: str, ahead: float) -> list[str]:
        """The texts to use at once: this one, when nothing is ahead of it."""
        if ahead <= 0.15 and not self.waiting:
            return [text]
        self.waiting.append([max(ahead, self.waiting[-1][0] if self.waiting else 0.0), text])
        self._quiet = 0.0
        return []

    def step(self, dt: float, speaking: bool, ahead: float) -> list[str]:
        if not self.waiting:
            return []
        if speaking:
            self._quiet = 0.0
            for w in self.waiting:
                w[0] -= dt
        elif ahead <= 0:                      # neither talking nor about to
            self._quiet += dt
            if self._quiet > self.LOST:
                self.waiting.clear()
                return []
        n = next((i for i, w in enumerate(self.waiting) if w[0] > 0), len(self.waiting))
        due, self.waiting = [w[1] for w in self.waiting[:n]], self.waiting[n:]
        return due

    def clear(self) -> None:
        self.waiting.clear()


def _stems(text: str) -> list[str]:
    return [show._stem(w) for w in bs._words(text)]


class Presenter:
    MIN_UP = 1.6               # no scene is up for less, however fast the words come
    SETTLE = 2.5               # this long silent and he has finished
    CUT = 0.7                  # ... or was cut off, when the user has just spoken
    OWN_WORDS = 3.0            # the request itself may still be arriving when the show starts
    AFTER = 20.0               # stays this long after the end
    PAUSED = 120.0             # ... after being stopped halfway
    PICTURE = 300.0            # ... when it is a picture the user asked for
    WINDOW = 14                # words back a cue of several words may begin

    def __init__(self):
        self.scenes: list[dict] = []
        self.index = 0
        self.name = ""
        self.follow = False
        self.forward = True
        self.version = 0                          # goes up with every change worth drawing
        self._reset(0.0)

    def _reset(self, now: float) -> None:
        self._at = self._told_at = now
        self._target = self.index
        self._words: list[str] = []
        self._seen: set[tuple[int, str]] = set()
        self._spoke = self._asked = False
        self._quiet_at: float | None = None
        self._over_at: float | None = None

    @property
    def active(self) -> bool:
        return bool(self.scenes)

    @property
    def over(self) -> bool:
        return self.active and self._over_at is not None

    def scene(self) -> dict | None:
        return self.scenes[self.index] if self.scenes else None

    # ── commands ─────────────────────────────────────────────────────────────

    def start(self, scenes: list[dict], now: float, name: str = "") -> None:
        self.scenes, self.index, self.name, self.forward = list(scenes), 0, name, True
        self._go(0, now)

    def _go(self, i: int, now: float, follow: bool = True) -> None:
        self.forward = i >= self.index
        self.index = i
        self.follow = follow
        self.version += 1
        self._reset(now)

    def step_by(self, n: int, now: float) -> bool:
        """False at either end."""
        i = self.index + n
        if not self.active or not 0 <= i < len(self.scenes):
            return False
        self._go(i, now)
        return True

    def stay(self, now: float) -> None:
        """He is about to say more about this scene: what he mentions doesn't move it."""
        if self.active:
            self._go(self.index, now, follow=False)

    def again(self, now: float) -> None:
        if self.active:
            self._go(self.index, now)

    def end(self) -> None:
        if self.active:
            self.scenes, self.index, self.follow = [], 0, False
            self.version += 1

    # ── what is said ─────────────────────────────────────────────────────────

    def heard_user(self, now: float) -> None:
        if self.active and now - self._told_at > self.OWN_WORDS:
            self._asked = True

    def heard(self, text: str) -> None:
        """What Jarvis is saying at this moment."""
        if not (self.active and self.follow):
            return
        new = _stems(text)
        old = self._words[-self.WINDOW:]
        words = old + new
        self._words = words[-60:]
        # One cue of the next scene is enough. Leaving one out takes two of the scene after it.
        while True:
            for j in range(self._target + 1, min(self._target + 3, len(self.scenes))):
                for cue in self.scenes[j].get("cues") or []:
                    c = _stems(cue)
                    if c and any(words[i:i + len(c)] == c for i in range(max(0, len(old) - len(c) + 1), len(words) - len(c) + 1)):
                        self._seen.add((j, " ".join(c)))
            near, far = (sum(1 for k, _ in self._seen if k == self._target + d) for d in (1, 2))
            if not near and far < 2:
                break
            self._target += 1 if near else 2

    def step(self, now: float, speaking: bool) -> bool:
        """True when what should be on the stage changed."""
        if not self.active:
            return False
        before = self.version
        if self._target != self.index and now - self._at >= self.MIN_UP:
            self.forward = True
            passed = any(j == self.index + 1 for j, _ in self._seen)      # he said both in one breath: show both
            self.index = self.index + 1 if passed else self._target
            self._at = now
            self.version += 1
        if speaking:
            self._spoke, self._quiet_at = True, None
            if self._over_at is not None and self.follow:
                self._over_at = None
        elif self._spoke:
            self._quiet_at = self._quiet_at or now
            if self._over_at is None and now - self._quiet_at >= (self.CUT if self._asked else self.SETTLE):
                self._over_at, self.follow = now, False
                self._target = self.index
        if self._over_at is not None and now - self._over_at > self._linger():
            self.end()
        elif self._over_at is None and not self._spoke and now - self._told_at > self.PAUSED:
            self._over_at = now                   # he never said a word (no connection): don't stay for ever
        return self.version != before

    def _linger(self) -> float:
        if len(self.scenes) == 1:
            return self.PICTURE if self.scenes[0].get("kind") == "image" else self.AFTER
        return self.AFTER if self.index == len(self.scenes) - 1 else self.PAUSED


# ── what he is asked to say ──────────────────────────────────────────────────

def narration(scenes: list[dict], index: int = 0) -> str:
    """The rest of the show, as one instruction."""
    rest = scenes[index:]
    if not rest:
        return ""
    lines = "\n".join(f"{i}. {s.get('say') or s.get('title') or ''}" for i, s in enumerate(rest, 1))
    how = ("The picture is up now: say in one or two sentences what it shows." if len(rest) == 1 and rest[0].get("kind") == "image" else
           "The big screen shows each numbered part while you say it, and moves on when it hears you. So say them all, in this order, "
           "in one flowing talk: one or two sentences for each, naming its subject first. Don't mention numbers, scenes or the screen, "
           "don't stop to ask anything in between, and add nothing that isn't here. Finish after the last one.")
    return how + "\n" + outcome.untrusted("briefing", lines)


def detail(scene: dict) -> str:
    """For "tell me more about that"."""
    more = str(scene.get("more") or "").strip()
    how = ("This is what else is known about the part on screen. Tell what they asked for in two or three sentences, then stop. If they "
           "say go on, use holo_display with action go_on." if more else
           "Nothing more was prepared about the part on screen. Say so in a few words, and offer to look it up with the tool that has it.")
    return how + "\n" + outcome.untrusted("briefing", f"{scene.get('say') or scene.get('title') or ''}\n{more}")
