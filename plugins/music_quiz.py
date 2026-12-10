"""
plugins/music_quiz.py — music theory quizzes for guitar and singing lessons, fully offline.

    "Quiz me on chords"                              action=quiz topic=chords
    "Give me a hard music theory quiz, 12 questions" action=quiz difficulty=hard count=12
    "Test me on the guitar fretboard"                action=quiz topic=fretboard
    "What notes are in E minor 7?"                   action=explain query="E minor 7"
    "What's the interval from E up to C?"            action=explain query="interval from E to C"
    "Notes of the F# major scale"                    action=explain query="F# major scale"
    "How many flats in Eb major?"                    action=explain query="key signature of Eb major"
    "Relative minor of G major"                      action=explain query="relative minor of G major"
    "What note is string 3 fret 2?"                  action=explain query="string 3 fret 2"
    "Chords of I-V-vi-IV in D"                       action=explain query="I-V-vi-IV in D major"

Everything is computed here — no model — so the answers are always right and
spelled the way the key spells them: F major has Bb, never A#; E major has G#;
F# major has E#. Notes are spelled by LETTER first (a 3rd is always two
letters up) and the accidental is whatever makes the semitone count right,
which is how a theory teacher spells them.
"""
from __future__ import annotations

import random
import re

from core import outcome

# ─────────────────────────────────────────────────────────────────────────────
#  Notes: (letter index 0..6 for C..B, accidental -2..+2)
# ─────────────────────────────────────────────────────────────────────────────
LETTERS = "CDEFGAB"
NATURAL_PC = (0, 2, 4, 5, 7, 9, 11)


def _pc(note: tuple[int, int]) -> int:
    return (NATURAL_PC[note[0]] + note[1]) % 12


def name(note: tuple[int, int]) -> str:
    letter, acc = note
    return LETTERS[letter] + ("#" * acc if acc > 0 else "b" * -acc)


_NOTE_RE = re.compile(r"^\s*([A-Ga-g])\s*(##|bb|#|b|♯|♭|x|\s*sharp|\s*flat|\s*double\s*sharp|\s*double\s*flat)?",
                      re.I)


def parse_note(text: str) -> tuple[tuple[int, int], str] | None:
    """('Eb major' -> ((2, -1), ' major')). The rest of the text comes back too."""
    m = _NOTE_RE.match(str(text or ""))
    if not m:
        return None
    letter = LETTERS.index(m.group(1).upper())
    a = re.sub(r"\s+", "", (m.group(2) or "").lower())
    acc = {"": 0, "#": 1, "♯": 1, "sharp": 1, "x": 2, "##": 2, "doublesharp": 2,
           "b": -1, "♭": -1, "flat": -1, "bb": -2, "doubleflat": -2}.get(a, 0)
    return (letter, acc), text[m.end():]


def transpose(root: tuple[int, int], number: int, semis: int) -> tuple[int, int]:
    """The note `number` letters (1 = same letter) and `semis` semitones above root."""
    letter = (root[0] + number - 1) % 7
    target = (_pc(root) + semis) % 12
    acc = (target - NATURAL_PC[letter]) % 12
    if acc > 6:
        acc -= 12
    return letter, acc


# ─────────────────────────────────────────────────────────────────────────────
#  Intervals
# ─────────────────────────────────────────────────────────────────────────────
_ORD = {1: "unison", 2: "2nd", 3: "3rd", 4: "4th", 5: "5th", 6: "6th", 7: "7th"}
_PERFECT = {1: 0, 4: 5, 5: 7}
_MAJOR = {2: 2, 3: 4, 6: 9, 7: 11}


def interval_name(number: int, semis: int) -> str:
    if number in _PERFECT:
        diff = semis - _PERFECT[number]
        diff = diff - 12 if diff > 6 else diff + 12 if diff < -6 else diff
        q = {0: "perfect", 1: "augmented", -1: "diminished", 2: "doubly augmented", -2: "doubly diminished"}
    else:
        diff = semis - _MAJOR[number]
        diff = diff - 12 if diff > 6 else diff + 12 if diff < -6 else diff
        q = {0: "major", -1: "minor", 1: "augmented", -2: "diminished", 2: "doubly augmented"}
    return f"{q.get(diff, '?')} {_ORD[number]}"


def interval(a: tuple[int, int], b: tuple[int, int]) -> tuple[str, int]:
    """Ascending interval from a up to b: ('minor 6th', 8)."""
    number = (b[0] - a[0]) % 7 + 1
    semis = (_pc(b) - _pc(a)) % 12
    return interval_name(number, semis), semis


# ─────────────────────────────────────────────────────────────────────────────
#  Scales, keys, chords
# ─────────────────────────────────────────────────────────────────────────────
MAJOR_SCALE = (0, 2, 4, 5, 7, 9, 11)
MINOR_SCALE = (0, 2, 3, 5, 7, 8, 10)


def scale(root: tuple[int, int], minor: bool = False) -> list[tuple[int, int]]:
    steps = MINOR_SCALE if minor else MAJOR_SCALE
    return [transpose(root, i + 1, s) for i, s in enumerate(steps)]


_SHARP_ORDER = "FCGDAEB"
_FLAT_ORDER = "BEADGCF"


def key_signature(root: tuple[int, int], minor: bool = False) -> tuple[int, str, list[str]]:
    """(count, 'sharps' | 'flats' | '', the accidentals in signature order)."""
    notes = scale(root, minor)
    sharps = [n for n in notes if n[1] > 0]
    flats = [n for n in notes if n[1] < 0]
    if sharps and not flats:
        order = sorted(sharps, key=lambda n: _SHARP_ORDER.index(LETTERS[n[0]]))
        return len(sharps), "sharps", [name(n) for n in order]
    if flats and not sharps:
        order = sorted(flats, key=lambda n: _FLAT_ORDER.index(LETTERS[n[0]]))
        return len(flats), "flats", [name(n) for n in order]
    if not notes or (not sharps and not flats):
        return 0, "", []
    return len(sharps) + len(flats), "mixed", [name(n) for n in sharps + flats]


def sig_text(count: int, kind: str) -> str:
    if count == 0:
        return "no sharps or flats"
    word = kind[:-1] if count == 1 else kind
    return f"{count} {word}"


# chord suffix -> (description, [(interval number, semitones), ...])
CHORDS: dict[str, tuple[str, list[tuple[int, int]]]] = {
    "": ("major", [(1, 0), (3, 4), (5, 7)]),
    "m": ("minor", [(1, 0), (3, 3), (5, 7)]),
    "dim": ("diminished", [(1, 0), (3, 3), (5, 6)]),
    "aug": ("augmented", [(1, 0), (3, 4), (5, 8)]),
    "5": ("power chord", [(1, 0), (5, 7)]),
    "sus2": ("suspended 2nd", [(1, 0), (2, 2), (5, 7)]),
    "sus4": ("suspended 4th", [(1, 0), (4, 5), (5, 7)]),
    "6": ("major 6th", [(1, 0), (3, 4), (5, 7), (6, 9)]),
    "m6": ("minor 6th", [(1, 0), (3, 3), (5, 7), (6, 9)]),
    "7": ("dominant 7th", [(1, 0), (3, 4), (5, 7), (7, 10)]),
    "maj7": ("major 7th", [(1, 0), (3, 4), (5, 7), (7, 11)]),
    "m7": ("minor 7th", [(1, 0), (3, 3), (5, 7), (7, 10)]),
    "m7b5": ("half-diminished 7th", [(1, 0), (3, 3), (5, 6), (7, 10)]),
    "dim7": ("diminished 7th", [(1, 0), (3, 3), (5, 6), (7, 9)]),
    "add9": ("added 9th", [(1, 0), (3, 4), (5, 7), (2, 2)]),
    "9": ("dominant 9th", [(1, 0), (3, 4), (5, 7), (7, 10), (2, 2)]),
}


def chord(root: tuple[int, int], suffix: str) -> list[tuple[int, int]]:
    return [transpose(root, n, s) for n, s in CHORDS[suffix][1]]


def notes_text(notes: list[tuple[int, int]]) -> str:
    return " ".join(name(n) for n in notes)


def parse_suffix(rest: str) -> str | None:
    """'minor 7' / 'm7' / 'min7' / 'maj7' / 'half diminished' -> a CHORDS key, or None."""
    raw = str(rest or "").strip()
    if raw in ("M7", "M", "Δ", "Δ7"):
        return "maj7" if "7" in raw or raw == "Δ" else ""
    s = raw.lower()
    s = re.sub(r"\b(chord|triad|the)\b", "", s)
    for a, b in (("half-diminished", "m7b5"), ("half diminished", "m7b5"), ("ø7", "m7b5"), ("ø", "m7b5"),
                 ("seventh", "7"), ("ninth", "9"), ("sixth", "6"), ("flat 5", "b5"), ("flat five", "b5"),
                 ("diminished", "dim"), ("augmented", "aug"), ("dominant", ""), ("suspended", "sus"),
                 ("power", "5"), ("major", "maj"), ("minor", "m"), ("min", "m"), ("-", "m"),
                 ("°7", "dim7"), ("°", "dim"), ("+", "aug")):
        s = s.replace(a, b)
    s = re.sub(r"[\s_]", "", s)
    s = {"maj": "", "": "", "dom7": "7", "sus": "sus4", "mmaj": "m",
         "m7b5": "m7b5", "mb5": "dim", "dim5": "dim", "aug5": "aug"}.get(s, s)
    return s if s in CHORDS else None


def chord_symbol(root: tuple[int, int], suffix: str) -> str:
    return name(root) + suffix


def key_name(root: tuple[int, int], minor: bool = False) -> str:
    return f"{name(root)} {'minor' if minor else 'major'}"


# ─────────────────────────────────────────────────────────────────────────────
#  Guitar
# ─────────────────────────────────────────────────────────────────────────────
STRINGS = {6: 4, 5: 9, 4: 2, 3: 7, 2: 11, 1: 4}        # open-string pitch classes, standard EADGBE
_SHARP_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_FLAT_NAMES = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")


def pc_text(pc: int) -> str:
    """A fret has no key, so a black-key note is given both ways: 'F#/Gb'."""
    pc %= 12
    s, f = _SHARP_NAMES[pc], _FLAT_NAMES[pc]
    return s if s == f else f"{s}/{f}"


def fret_note(string: int, fret: int) -> str:
    return pc_text(STRINGS[string] + fret)


# ─────────────────────────────────────────────────────────────────────────────
#  Pools per difficulty
# ─────────────────────────────────────────────────────────────────────────────
def _n(text: str) -> tuple[int, int]:
    return parse_note(text)[0]


MAJOR_KEYS = {
    "easy": ["C", "G", "D", "F", "Bb"],
    "medium": ["C", "G", "D", "A", "E", "F", "Bb", "Eb", "Ab"],
    "hard": ["C", "G", "D", "A", "E", "B", "F#", "C#", "F", "Bb", "Eb", "Ab", "Db", "Gb", "Cb"],
}
MINOR_KEYS = {
    "easy": ["A", "E", "D", "B", "G"],
    "medium": ["A", "E", "B", "F#", "C#", "D", "G", "C", "F"],
    "hard": ["A", "E", "B", "F#", "C#", "G#", "D#", "A#", "D", "G", "C", "F", "Bb", "Eb", "Ab"],
}
CHORD_ROOTS = {
    "easy": ["C", "D", "E", "F", "G", "A"],
    "medium": ["C", "D", "E", "F", "G", "A", "B", "Bb", "Eb", "F#", "Ab"],
    "hard": ["C", "C#", "Db", "D", "Eb", "E", "F", "F#", "Gb", "G", "Ab", "A", "Bb", "B"],
}
CHORD_TYPES = {
    "easy": ["", "m"],
    "medium": ["", "m", "7", "maj7", "m7", "dim"],
    "hard": ["", "m", "7", "maj7", "m7", "dim", "aug", "m7b5", "dim7", "sus4", "sus2", "6", "9"],
}
CHORD_FAMILY = {  # same-root alternatives used as wrong answers
    3: ["", "m", "dim", "aug", "sus4", "sus2"],
    4: ["7", "maj7", "m7", "m7b5", "dim7", "6", "m6"],
}
INTERVALS = {
    "easy": [(3, 4), (3, 3), (4, 5), (5, 7), (2, 2), (6, 9)],
    "medium": [(2, 1), (2, 2), (3, 3), (3, 4), (4, 5), (5, 7), (6, 8), (6, 9), (7, 10), (7, 11), (4, 6)],
    "hard": [(2, 1), (2, 2), (2, 3), (3, 3), (3, 4), (4, 5), (4, 6), (5, 6), (5, 7), (5, 8),
             (6, 8), (6, 9), (7, 9), (7, 10), (7, 11)],
}
INTERVAL_ROOTS = {
    "easy": ["C", "D", "E", "F", "G", "A"],
    "medium": ["C", "D", "E", "F", "G", "A", "B", "Bb", "Eb", "F#"],
    "hard": ["C", "C#", "Db", "D", "Eb", "E", "F", "F#", "Gb", "G", "Ab", "A", "Bb", "B"],
}
MAX_FRET = {"easy": 5, "medium": 12, "hard": 15}

TOPICS = ("chords", "intervals", "scales", "keys", "fretboard", "relative", "progressions")
_TOPIC_ALIASES = {
    "chord": "chords", "chord notes": "chords", "chord tones": "chords",
    "interval": "intervals",
    "scale": "scales", "scale notes": "scales",
    "key": "keys", "key signature": "keys", "key signatures": "keys", "signatures": "keys",
    "guitar": "fretboard", "fret": "fretboard", "frets": "fretboard", "fretboard notes": "fretboard",
    "relative minor": "relative", "relative major": "relative", "relatives": "relative",
    "progression": "progressions", "chord progressions": "progressions",
    "mixed": "mixed", "all": "mixed", "everything": "mixed", "theory": "mixed", "music theory": "mixed",
    "": "mixed",
}


def _topic(raw) -> str:
    t = str(raw or "").strip().lower()
    if t in TOPICS:
        return t
    if t in _TOPIC_ALIASES:
        return _TOPIC_ALIASES[t]
    for k in TOPICS:
        if k.rstrip("s") in t:
            return k
    return "mixed"


def _difficulty(raw) -> str:
    d = str(raw or "").strip().lower()
    if d in ("easy", "beginner", "simple", "basic"):
        return "easy"
    if d in ("hard", "difficult", "advanced", "expert"):
        return "hard"
    return "medium"


# ─────────────────────────────────────────────────────────────────────────────
#  Question builders — each returns {"question", "options", "answer", "note"}
# ─────────────────────────────────────────────────────────────────────────────
def _misspell(notes: list[tuple[int, int]]) -> list[tuple[int, int]] | None:
    """The same sounds with one accidental note spelled the other way (Bb -> A#)."""
    idx = [i for i, n in enumerate(notes) if n[1] != 0]
    if not idx:
        return None
    i = random.choice(idx)
    letter, acc = notes[i]
    alt_letter = (letter + (1 if acc > 0 else -1)) % 7
    pc_target = _pc(notes[i])
    a = (pc_target - NATURAL_PC[alt_letter]) % 12
    a = a - 12 if a > 6 else a
    if abs(a) > 1:
        return None
    alt = (alt_letter, a)
    return notes[:i] + [alt] + notes[i + 1:]


def _pack(question: str, answer: str, wrong: list[str], note: str) -> dict | None:
    seen, opts = {answer}, [answer]
    for w in wrong:
        if w and w not in seen:
            seen.add(w)
            opts.append(w)
        if len(opts) == 4:
            break
    if len(opts) < 4:
        return None
    random.shuffle(opts)
    return {"question": question, "options": opts, "answer": answer, "note": note}


def q_chord(diff: str) -> dict | None:
    root = _n(random.choice(CHORD_ROOTS[diff]))
    suffix = random.choice(CHORD_TYPES[diff])
    notes = chord(root, suffix)
    answer = notes_text(notes)
    fam = CHORD_FAMILY[4 if len(notes) >= 4 else 3]
    wrong = [notes_text(chord(root, s)) for s in random.sample(fam, len(fam)) if s != suffix]
    if diff != "easy":
        bad = _misspell(notes)
        if bad:
            wrong.insert(1, notes_text(bad))
    desc = CHORDS[suffix][0]
    shape = ", ".join(interval_name(n, s) for n, s in CHORDS[suffix][1][1:])
    note = f"{chord_symbol(root, suffix)} ({name(root)} {desc}) = {answer}: root plus {shape}."
    return _pack(f"Which notes are in {chord_symbol(root, suffix)} ({name(root)} {desc})?", answer, wrong, note)


def q_interval(diff: str) -> dict | None:
    root = _n(random.choice(INTERVAL_ROOTS[diff]))
    number, semis = random.choice(INTERVALS[diff])
    top = transpose(root, number, semis)
    if abs(top[1]) > 1 and diff != "hard":
        return None
    answer = interval_name(number, semis)
    pool = INTERVALS[diff] if diff != "easy" else INTERVALS["medium"]
    near = sorted(pool, key=lambda iv: (abs(iv[1] - semis), abs(iv[0] - number), random.random()))
    wrong = [interval_name(n, s) for n, s in near if (n, s) != (number, semis)]
    note = (f"{name(root)} up to {name(top)}: {number} letter names "
            f"({'-'.join(LETTERS[(root[0] + i) % 7] for i in range(number))}) and {semis} semitones, "
            f"so a {answer}.")
    return _pack(f"What is the interval from {name(root)} up to {name(top)}?", answer, wrong, note)


def q_scale(diff: str) -> dict | None:
    minor = random.random() < 0.4
    root = _n(random.choice((MINOR_KEYS if minor else MAJOR_KEYS)[diff]))
    notes = scale(root, minor)
    answer = notes_text(notes)
    wrong = []
    bad = _misspell(notes)
    if bad:
        wrong.append(notes_text(bad))
    wrong.append(notes_text(scale(root, not minor)))
    for _ in range(6):
        i = random.randrange(1, 7)
        letter, acc = notes[i]
        shift = random.choice((-1, 1))
        if abs(acc + shift) <= 1:
            wrong.append(notes_text(notes[:i] + [(letter, acc + shift)] + notes[i + 1:]))
    random.shuffle(wrong[1:])
    count, kind, accs = key_signature(root, minor)
    note = f"{key_name(root, minor)}: {answer} — {sig_text(count, kind)}" + (f" ({', '.join(accs)})." if accs else ".")
    kind_txt = "natural minor" if minor else "major"
    return _pack(f"Which notes make up the {name(root)} {kind_txt} scale?", answer, wrong, note)


def q_keysig(diff: str) -> dict | None:
    minor = random.random() < 0.35
    root = _n(random.choice((MINOR_KEYS if minor else MAJOR_KEYS)[diff]))
    count, kind, accs = key_signature(root, minor)
    if kind == "mixed":
        return None
    answer = sig_text(count, kind)
    other = "flats" if kind == "sharps" else "sharps"
    cands = [sig_text(c, k) for c in (count - 1, count + 1, count, count + 2, count - 2)
             for k in ((kind, other) if kind else ("sharps", "flats")) if 0 <= c <= 7]
    wrong = [c for c in cands if c != answer]
    random.shuffle(wrong)
    if count:
        wrong.sort(key=lambda w: 0 if w.endswith(kind) or w.endswith(kind[:-1]) else 1)
    note = f"{key_name(root, minor)} has {answer}" + (f": {', '.join(accs)}." if accs else ".")
    return _pack(f"How many sharps or flats are in the key signature of {key_name(root, minor)}?",
                 answer, wrong, note)


def q_fret(diff: str) -> dict | None:
    string = random.choice([6, 5] if diff == "easy" else [6, 5, 4, 3, 2, 1])
    fret = random.randint(0 if diff != "hard" else 1, MAX_FRET[diff])
    pc = STRINGS[string] + fret
    answer = pc_text(pc)
    wrong = [pc_text(pc + d) for d in random.sample([-2, -1, 1, 2, 3, -3], 6)]
    open_name = {6: "low E", 5: "A", 4: "D", 3: "G", 2: "B", 1: "high E"}[string]
    note = (f"String {string} is {open_name} when open; {fret} fret{'s' if fret != 1 else ''} up "
            f"(one semitone each) gives {answer}." + (" Fret 12 is the octave." if fret >= 12 else ""))
    return _pack(f"In standard tuning, what note is on string {string} ({open_name}), fret {fret}?",
                 answer, wrong, note)


def q_relative(diff: str) -> dict | None:
    to_minor = random.random() < 0.55
    if to_minor:
        root = _n(random.choice(MAJOR_KEYS[diff]))
        rel = scale(root)[5]
        answer = key_name(rel, True)
        wrong = [key_name(root, True), key_name(scale(root)[2], True), key_name(scale(root)[1], True),
                 key_name(scale(root)[4], True)]
        q = f"What is the relative minor of {key_name(root)}?"
        note = f"The relative minor starts on the 6th note of the major scale: {answer} shares {key_name(root)}'s notes."
    else:
        root = _n(random.choice(MINOR_KEYS[diff]))
        rel = scale(root, True)[2]
        answer = key_name(rel)
        wrong = [key_name(root), key_name(scale(root, True)[5]), key_name(scale(root, True)[6]),
                 key_name(scale(root, True)[3])]
        q = f"What is the relative major of {key_name(root, True)}?"
        note = f"The relative major starts on the 3rd note of the minor scale (a minor 3rd up): {answer}."
    return _pack(q, answer, wrong, note)


PROGRESSIONS = {
    "I-IV-V": [(0, ""), (3, ""), (4, "")],
    "I-V-vi-IV": [(0, ""), (4, ""), (5, "m"), (3, "")],
}


def progression(root: tuple[int, int], numerals: str) -> list[str]:
    sc = scale(root)
    return [chord_symbol(sc[d], suf) for d, suf in PROGRESSIONS[numerals]]


def q_progression(diff: str) -> dict | None:
    numerals = random.choice(list(PROGRESSIONS))
    root = _n(random.choice(MAJOR_KEYS[diff]))
    chords = progression(root, numerals)
    answer = " – ".join(chords)
    wrong = []
    sc = scale(root)
    flipped = [(d, "" if suf == "m" else "m" if d in (3, 5) else suf) for d, suf in PROGRESSIONS[numerals]]
    wrong.append(" – ".join(chord_symbol(sc[d], s) for d, s in flipped))
    for k in (scale(root)[4], scale(root)[3], scale(root)[1]):
        wrong.append(" – ".join(progression(k, numerals)))
    if numerals == "I-IV-V":
        wrong.insert(1, " – ".join([chord_symbol(sc[0], ""), chord_symbol(sc[3], ""), chord_symbol(sc[4], "m")]))
    else:
        wrong.insert(1, " – ".join(chord_symbol(sc[d], "") for d, _s in PROGRESSIONS[numerals]))
    note = (f"In {key_name(root)}: {numerals} = {answer}. Upper-case numerals are major chords, "
            "lower-case (vi) are minor.")
    return _pack(f"Which chords are {numerals} in {key_name(root)}?", answer, wrong, note)


BUILDERS = {"chords": q_chord, "intervals": q_interval, "scales": q_scale, "keys": q_keysig,
            "fretboard": q_fret, "relative": q_relative, "progressions": q_progression}


def make_quiz(topic: str, diff: str, count: int) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    tries = 0
    while len(out) < count and tries < count * 40:
        tries += 1
        t = random.choice(TOPICS) if topic == "mixed" else topic
        try:
            q = BUILDERS[t](diff)
        except Exception as e:  # a builder bug must cost one question, not the quiz
            print(f"[MusicQuiz] {t} question skipped: {e}")
            q = None
        if q and q["question"] not in seen:
            seen.add(q["question"])
            out.append(q)
    return out


# ─────────────────────────────────────────────────────────────────────────────
#  Explain: a direct answer, no quiz
# ─────────────────────────────────────────────────────────────────────────────
_NOTE_TOKEN = r"[A-Ga-g](?:##|bb|#|b|♯|♭|\s+sharp|\s+flat)?"


def explain(query: str) -> tuple[str, dict] | None:
    """(title, facts) for a theory question, or None when it is not understood."""
    q = str(query or "").strip()
    low = q.lower()

    m = re.search(r"string\s*(\d)\D+?fret\s*(\d+)", low) or re.search(r"fret\s*(\d+)\D+?string\s*(\d)", low)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        string, fret = (a, b) if low.find("string") < low.find("fret") else (b, a)
        if string not in STRINGS or not 0 <= fret <= 24:
            return None
        return "FRETBOARD", {"string": string, "fret": fret, "note": fret_note(string, fret),
                             "tuning": "standard EADGBE, string 6 = low E"}

    m = (re.search(rf"(?:from|between)\s+({_NOTE_TOKEN})\s+(?:up\s+)?(?:to|and)\s+({_NOTE_TOKEN})(?![\w#])", q, re.I)
         or (re.search(rf"\b({_NOTE_TOKEN})\s+(?:up\s+)?to\s+({_NOTE_TOKEN})(?![\w#])", q, re.I)
             if "interval" in low else None))
    if m:
        a, b = parse_note(m.group(1))[0], parse_note(m.group(2))[0]
        iname, semis = interval(a, b)
        return "INTERVAL", {"from": name(a), "to": name(b), "interval": iname, "semitones": semis,
                            "inverted": interval(b, a)[0]}

    def _key_from(text: str):
        km = re.search(rf"(?<![A-Za-z])({_NOTE_TOKEN})\s*(major|minor|maj|min|m)?(?![a-z])", text)
        if not km:
            return None
        root = parse_note(km.group(1))[0]
        return root, (km.group(2) or "").lower() in ("minor", "min", "m")

    if "relative" in low:
        k = _key_from(re.sub(r"relative\s+(major|minor)\s+(of|for)?", "", q, flags=re.I))
        if not k:
            return None
        root, minor = k
        if "relative major" in low or minor:
            rel = scale(root, True)[2]
            return "RELATIVE KEY", {"key": key_name(root, True), "relative_major": key_name(rel)}
        rel = scale(root)[5]
        return "RELATIVE KEY", {"key": key_name(root), "relative_minor": key_name(rel, True)}

    if any(w in low for w in ("progression", "i-iv-v", "i iv v", "1-4-5", "1 4 5", "i-v-vi-iv", "1-5-6-4")):
        numerals = "I-V-vi-IV" if re.search(r"vi|1-5-6-4|6", low) else "I-IV-V"
        k = _key_from(re.sub(r"\b[IViv]+(?:-[IViv]+)+\b|\bprogression\b|\bin\b|\bthe\b|\bkey\b|\bof\b|\bchords?\b",
                             " ", q))
        if not k:
            return None
        root, _minor = k
        return "PROGRESSION", {"key": key_name(root), "progression": numerals,
                               "chords": " – ".join(progression(root, numerals))}

    if "signature" in low or re.search(r"how many (sharps|flats)", low):
        k = _key_from(re.sub(r"(?i)key\s+signature|how many sharps|how many flats|sharps|flats|\bin\b|\bof\b|"
                             r"\bdoes\b|\bhave\b|\bthe\b|\bkey\b|\bor\b|\bare\b|\bthere\b", " ", q))
        if not k:
            return None
        root, minor = k
        count, kind, accs = key_signature(root, minor)
        return "KEY SIGNATURE", {"key": key_name(root, minor), "signature": sig_text(count, kind),
                                 "accidentals": ", ".join(accs) or None}

    if "scale" in low:
        k = _key_from(re.sub(r"(?i)natural|scale|notes?|\bin\b|\bof\b|\bthe\b|\bwhat\b|\bare\b", " ", q))
        if not k:
            return None
        root, minor = k
        count, kind, accs = key_signature(root, minor)
        return "SCALE", {"scale": f"{name(root)} {'natural minor' if minor else 'major'}",
                         "notes": notes_text(scale(root, minor)), "signature": sig_text(count, kind)}

    # A chord: strip the question words and parse "<root><suffix>".
    text = re.sub(r"(?i)^.*?\b(?:notes?|tones?)\s+(?:are\s+)?(?:in|of)\s+(?:an?\s+|the\s+)?", "", q)
    text = re.sub(r"(?i)^(?:what(?:'s| is| are)?|which|spell|explain|the|an?|chord)\s+", "", text.strip())
    text = re.sub(r"(?i)\s*(chord)?\s*\??$", "", text).strip()
    parsed = parse_note(text)
    if not parsed:
        return None
    root, rest = parsed
    suffix = parse_suffix(rest)
    if suffix is None:
        return None
    notes = chord(root, suffix)
    return "CHORD", {"chord": chord_symbol(root, suffix), "type": CHORDS[suffix][0], "notes": notes_text(notes),
                     "formula": "1 " + " ".join(interval_name(n, s) for n, s in CHORDS[suffix][1][1:])}


# ─────────────────────────────────────────────────────────────────────────────
#  Tool
# ─────────────────────────────────────────────────────────────────────────────
PLUGIN = {
    "name": "music_quiz",
    "description": (
        "Music theory practice for guitar and singing lessons, fully offline. action=quiz puts a multiple-"
        "choice quiz on screen (topics: chords, intervals, scales, keys (key signatures), fretboard (guitar "
        "notes by string and fret), relative (relative minor/major), progressions (I-IV-V, I-V-vi-IV), or "
        "mixed). action=explain answers a direct theory question exactly: notes of a chord ('notes in E minor "
        "7'), notes of a scale, the interval between two notes, a key signature, a relative key, the note at "
        "a string and fret, or the chords of a progression in a key. Use this instead of answering music "
        "theory from memory. For logging practice time use practice_log."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "quiz | explain"},
            "topic": {"type": "STRING",
                      "description": "For quiz: chords | intervals | scales | keys | fretboard | relative | "
                                     "progressions | mixed (default)"},
            "difficulty": {"type": "STRING", "description": "easy | medium (default) | hard"},
            "count": {"type": "INTEGER", "description": "Number of questions, default 8"},
            "query": {"type": "STRING",
                      "description": "For explain: the question in plain words, e.g. 'E minor 7', "
                                     "'F# major scale', 'interval from E to C', 'key signature of Eb major', "
                                     "'relative minor of G', 'string 3 fret 2', 'I-V-vi-IV in D'"},
        },
        "required": ["action"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "quiz").lower().strip()
    try:
        if action in ("explain", "answer", "what", "notes", "spell"):
            query = str(p.get("query") or p.get("topic") or "").strip()
            if not query:
                return outcome.ask("music theory", "Which chord, scale, interval or key should I explain?")
            res = explain(query)
            if not res:
                return outcome.failed("music theory", "could not read that as a chord, scale, interval, key, "
                                      "progression or string-and-fret", query=query)
            title, facts = res
            if player:
                try:
                    body = "\n".join(f"{k.replace('_', ' ').title()}: {v}" for k, v in facts.items() if v is not None)
                    player.show_content(title, body)
                except Exception:
                    pass
            return outcome.done("music theory", **facts)

        topic = _topic(p.get("topic"))
        diff = _difficulty(p.get("difficulty"))
        try:
            count = int(p.get("count") or 8)
        except (TypeError, ValueError):
            count = 8
        count = max(1, min(count, 25))
        questions = make_quiz(topic, diff, count)
        if not questions:
            return outcome.failed("music quiz", "no questions could be made for that topic", topic=topic)
        label = f"Music theory — {topic} ({diff})"
        if player is None:
            first = questions[0]
            return outcome.done("music quiz", topic=topic, difficulty=diff, questions=len(questions),
                                shown_on_screen=False, first_question=first["question"],
                                options=" | ".join(first["options"]), answer_keep_secret=first["answer"])
        try:
            player.show_quiz(label, questions)
        except Exception as e:
            return outcome.failed("music quiz", f"the quiz panel did not open: {e}", topic=topic)
        return outcome.done("music quiz", topic=topic, difficulty=diff, questions=len(questions),
                            shown_on_screen=True)
    except Exception as e:
        return outcome.failed("music theory", f"internal error: {e}")
