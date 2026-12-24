"""
What the pipeline engine SAYS, as opposed to what the model WROTE.

    python -m providers._tests      (the cases live there, with the others)

WHY A MODEL'S TEXT CANNOT GO STRAIGHT TO A VOICE
    A chat model writes for a screen. It answers in markdown, puts the weather
    in a table, writes "S$12.50", "14:30", "2026-12-10", "5-10%", "e.g." and
    "https://www.nea.gov.sg/...", and ends with an emoji. Gemini Live never had
    this problem because its audio is produced by the same model that chose the
    words. In the pipeline engine a separate TTS receives the raw text, and
    every voice we ship guesses differently at it:

        * Piper and the system voices phonemise with espeak, which reads
          "**Note:**" as "asterisk asterisk note", "S$12.50" as "S dollar twelve
          point five zero", "14:30" as "fourteen colon thirty" and a URL letter
          by letter for twenty seconds.
        * ElevenLabs guesses better and still says "two thousand twenty-six
          dash twelve dash ten".

    So the text is made speakable HERE, once, the same way for every voice,
    rather than hoping each one guesses right.

WHAT IS LANGUAGE-AWARE AND WHAT IS NOT
    The pipeline is multilingual — the system prompt and the model decide the
    language, not this file. Spelling numbers out in English inside a Turkish
    sentence would be worse than leaving the digits for the Turkish voice to
    read. So the work is split in two:

        universal   markdown, code blocks, links/URLs, emoji, whitespace —
                    things no voice in any language should read literally.
        English     numbers, money, units, times, dates, abbreviations and the
                    pronunciation lexicon — applied ONLY when the text is
                    English (see `looks_english`).

    When unsure, it leaves the text alone: a voice reading "23°C" slightly
    stiffly is a small fault; a voice saying "twenty-three degrees Celsius" in
    the middle of a Japanese sentence is a large one.

WHAT ELSE LIVES HERE
    `Chunker` decides WHEN text is handed to the voice — sentence by sentence,
    with the first chunk released early at a clause boundary so a slow local
    model starts speaking sooner — and `FILLERS` / `settings()` hold the
    "one moment" behaviour and the user's pronunciation lexicon.

    Pure Python and the standard library only: it runs on every turn of every
    pipeline conversation and must never be the reason the app does not start.
"""
from __future__ import annotations

import random
import re
from typing import Optional

# ─────────────────────────────────────────────────────────────────────────────
#  Settings
# ─────────────────────────────────────────────────────────────────────────────
# Stored in config/api_keys.json under "speech_text", read through
# memory/config_manager.py like every other setting. Every key is optional; a
# missing or malformed one falls back to the default below, so an empty config
# behaves exactly like a fresh install.
#
#   "speech_text": {
#       "normalise": true,             # make numbers, markdown etc. speakable
#       "early_first_chunk": true,     # start speaking at the first clause
#       "first_chunk_min_words": 5,
#       "filler": true,                # "one moment" when the model is slow
#       "filler_after_s": 1.8,
#       "filler_phrases": ["One moment.", ...],
#       "pronunciations": {"Yugam": "Yoo-gum", "GPU": "G P U"}
#   }
DEFAULTS = {
    "normalise": True,
    "early_first_chunk": True,
    "first_chunk_min_words": 5,
    "filler": True,
    "filler_after_s": 1.8,
    "filler_phrases": [],
    "pronunciations": {},
}

# Words the voices regularly get wrong, as they should be said. Case-sensitive
# and whole-word, so "API" is spelled out and "rapid" is not touched. The user's
# own "pronunciations" are laid over these; mapping a word to "" removes one of
# these defaults. English text only — see the module docstring.
#
# Mostly acronyms: espeak (Piper, the system voices) reads an all-capital word
# as a word when it looks pronounceable, so "GPU" comes out as "gpoo" and
# "JARVIS" is fine but "API" becomes "appy". The Singapore ones are here because
# that is where the user lives and they come up in answers about home.
DEFAULT_PRONUNCIATIONS = {
    "JARVIS": "Jarvis",
    "Yugam": "Yoo-gum",
    "SGD": "Singapore dollars",
    "GPU": "G P U",
    "GPUs": "G P Us",
    "CPU": "C P U",
    "API": "A P I",
    "APIs": "A P Is",
    "AI": "A I",
    "LLM": "L L M",
    "UI": "U I",
    "USB": "U S B",
    "PC": "P C",
    "SQL": "sequel",
    "JSON": "jason",
    "WhatsApp": "Whats App",
    "Wi-Fi": "Wi Fi",
    "WiFi": "Wi Fi",
    "iOS": "eye O S",
    "macOS": "mac O S",
    "GitHub": "Git Hub",
    "MRT": "M R T",
    "HDB": "H D B",
    "CPF": "C P F",
    "NEA": "N E A",
    "LTA": "L T A",
}

# Short, in-character, and deliberately without "sir": the user can tell the
# assistant to stop calling them that ("call me Yugam"), and a filler that
# ignores the request sounds like a recording because it is one.
FILLERS = (
    "One moment.",
    "Working on it.",
    "Just a second.",
    "Let me check.",
    "Bear with me a moment.",
    "On it.",
)

_SETTINGS_KEY = "speech_text"


def settings() -> dict:
    """The user's speech settings over the defaults. Never raises."""
    out = dict(DEFAULTS)
    try:
        from memory.config_manager import load_api_keys
        stored = load_api_keys().get(_SETTINGS_KEY)
    except Exception:
        stored = None
    if isinstance(stored, dict):
        for key, default in DEFAULTS.items():
            if key not in stored:
                continue
            val = stored[key]
            if isinstance(default, bool):
                out[key] = bool(val)
            elif isinstance(default, (int, float)):
                try:
                    out[key] = type(default)(val)
                except (TypeError, ValueError):
                    pass
            elif isinstance(default, list) and isinstance(val, list):
                out[key] = [str(v) for v in val if str(v).strip()]
            elif isinstance(default, dict) and isinstance(val, dict):
                out[key] = {str(k): str(v) for k, v in val.items()}
    out["filler_after_s"] = max(0.3, min(10.0, float(out["filler_after_s"])))
    out["first_chunk_min_words"] = max(2, min(20, int(out["first_chunk_min_words"])))
    return out


def lexicon(user: Optional[dict] = None) -> dict:
    """The built-in pronunciations with the user's laid over them."""
    merged = dict(DEFAULT_PRONUNCIATIONS)
    for k, v in (user or {}).items():
        k = str(k).strip()
        if not k:
            continue
        if str(v).strip():
            merged[k] = str(v)
        else:
            merged.pop(k, None)
    return merged


def pick_filler(phrases=None, last: str = "") -> str:
    """A filler that is not the one used last time — the same phrase twice in a
    row is what makes it sound canned."""
    pool = [p for p in (phrases or FILLERS) if p and p != last] or list(phrases or FILLERS)
    return random.choice(pool)


# ─────────────────────────────────────────────────────────────────────────────
#  Is this English?
# ─────────────────────────────────────────────────────────────────────────────
_ENGLISH_WORDS = frozenset("""
the a an and or but is are was were be been being am i you he she it we they
me my your our their this that these those to of in on at for with from by
as not no yes do does did have has had will would can could should shall
what which who when where why how there here it's i'm you're don't can't
about all any some just now then than so if up out over into one more most
very also only let let's please sure okay ok thanks thank sir done
""".split())

# Short words that are common in other Latin-script languages and rare in
# English. Their presence vetoes English even when nothing is accented
# ("Tamam, hazirim" typed without Turkish letters).
_FOREIGN_WORDS = frozenset("""
de la el los las und der die das ist nicht ein eine le les est une et pas
que y es por para con una ve bir bu da ile var het een niet och att och je
il che per sono non tamam evet hayır ja nein oui si sim não com uma um
saya dan yang ini itu tidak ke di untuk dengan pergi boleh apa
""".split())

_NON_LATIN = re.compile(
    "[Ͱ-ϿЀ-ӿ֐-׿؀-ۿऀ-ॿ"
    "฀-๿぀-ヿ㐀-䶿一-鿿가-힯]")
# Letters an English sentence essentially never contains. Accented loanwords
# ("café", "résumé") are one or two letters, so a couple are tolerated.
_FOREIGN_LETTERS = re.compile("[ßçğışñõãåøæœäöüàèìòùâêîôûáíóúýÿčřšžłńśźżő]")       # lower case only: with re.I, "ı" takes every i


def looks_english(text: str, hint: str = "") -> bool:
    """Whether the English-only rules may be applied to `text`.

    `hint` is the language the speech recogniser heard ("en", "tr", "" for
    unknown). The text itself wins when it is clearly one or the other, because
    a user speaking Turkish can still ask for an English answer.
    """
    text = text or ""
    if _NON_LATIN.search(text):
        return False
    words = re.findall(r"[A-Za-zÀ-ɏ']+", text.lower())
    if not words:
        # Digits and punctuation only. Follow the recogniser; an unknown
        # language with no words in it is safe to read the English way.
        return not hint or hint.lower().startswith("en")
    if len(_FOREIGN_LETTERS.findall(text.lower())) > 2:
        return False
    foreign = sum(1 for w in words if w in _FOREIGN_WORDS)
    english = sum(1 for w in words if w in _ENGLISH_WORDS)
    if foreign > english:
        return False
    if hint and not hint.lower().startswith("en"):
        # Heard another language: only overrule it with strong evidence.
        return len(words) >= 4 and english / len(words) >= 0.3
    if len(words) < 4:
        return foreign == 0
    if hint and foreign == 0:
        return True               # heard English, nothing says otherwise
    return english / len(words) >= 0.1


# ─────────────────────────────────────────────────────────────────────────────
#  Numbers as words (British English: Singapore says "one hundred and five")
# ─────────────────────────────────────────────────────────────────────────────
_ONES = ("zero one two three four five six seven eight nine ten eleven twelve "
         "thirteen fourteen fifteen sixteen seventeen eighteen nineteen").split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
_SCALES = ((10 ** 12, "trillion"), (10 ** 9, "billion"),
           (10 ** 6, "million"), (1000, "thousand"))


def _below_1000(n: int) -> str:
    parts = []
    if n >= 100:
        parts.append(f"{_ONES[n // 100]} hundred")
        n %= 100
        if n:
            parts.append("and")
    if n >= 20:
        parts.append(_TENS[n // 10] + (f"-{_ONES[n % 10]}" if n % 10 else ""))
    elif n or not parts:
        parts.append(_ONES[n])
    return " ".join(parts)


def int_words(n: int) -> str:
    """12345 -> 'twelve thousand three hundred and forty-five'."""
    if n < 0:
        return "minus " + int_words(-n)
    if n >= 10 ** 15:
        return digit_words(str(n))
    if n < 1000:
        return _below_1000(n)
    parts = []
    for size, name in _SCALES:
        if n >= size:
            parts.append(f"{_below_1000(n // size)} {name}")
            n %= size
    if n:
        # "one thousand and five", not "one thousand five".
        parts.append(("and " if n < 100 else "") + _below_1000(n))
    return " ".join(parts)


_ORDINAL_IRREGULAR = {"one": "first", "two": "second", "three": "third",
                      "five": "fifth", "eight": "eighth", "nine": "ninth",
                      "twelve": "twelfth"}


def ordinal_words(n: int) -> str:
    """21 -> 'twenty-first'."""
    words = int_words(n)
    head, sep, last = words.rpartition(" ")
    pre, dash, tail = last.rpartition("-")
    if tail in _ORDINAL_IRREGULAR:
        tail = _ORDINAL_IRREGULAR[tail]
    elif tail.endswith("y"):
        tail = tail[:-1] + "ieth"
    else:
        tail += "th"
    return head + sep + pre + dash + tail


def year_words(n: int) -> str:
    """2026 -> 'twenty twenty-six', 1905 -> 'nineteen oh five'."""
    if 2000 <= n <= 2009 or not 1100 <= n <= 2099:
        return int_words(n)
    hi, lo = divmod(n, 100)
    if lo == 0:
        return f"{int_words(hi)} hundred"
    if lo < 10:
        return f"{int_words(hi)} oh {_ONES[lo]}"
    return f"{int_words(hi)} {int_words(lo)}"


def digit_words(digits: str) -> str:
    """'91234567' -> 'nine one two three four five six seven'."""
    return " ".join(_ONES[int(d)] for d in digits if d.isdigit())


def number_words(text: str) -> str:
    """'1,234.5' -> 'one thousand two hundred and thirty-four point five'."""
    text = text.replace(",", "")
    neg = text.startswith("-")
    text = text.lstrip("-+")
    whole, _, frac = text.partition(".")
    out = int_words(int(whole or "0"))
    if frac:
        out += " point " + digit_words(frac)
    return ("minus " if neg else "") + out


# ─────────────────────────────────────────────────────────────────────────────
#  Universal cleanup — any language
# ─────────────────────────────────────────────────────────────────────────────
# The same narrow ranges engine_pipeline uses, for the same reason (read the
# comment above `_UNSPEAKABLE` there before widening any of them: a wide range
# once deleted all of CJK).
_EMOJI = re.compile(
    "["
    "\U0001F000-\U0001FAFF"
    "☀-➿"
    "←-⇿"
    "⬀-⯿"
    "︀-️"
    "‍"
    "™ℹ⁉‼"
    "]+")

CODE_LINE = "I've put the code on screen."

_FENCE = re.compile(r"```[^\n]*\n?.*?(?:```|$)", re.S)
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\((?:[^)]*)\)")
_URL = re.compile(r"\b(?:https?://|www\.)[^\s<>()\"']+", re.I)
_HEADER = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$", re.M)
_BULLET = re.compile(r"^\s*(?:[-*+•]|\d{1,3}[.)])\s+", re.M)
_QUOTE = re.compile(r"^\s*>\s?", re.M)
_RULE = re.compile(r"^\s*([-*_])(?:\s*\1){2,}\s*$", re.M)
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?\s*$", re.M)
_BOLD = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1")
_ITALIC = re.compile(r"(?<![\w*])([*_])(?=\S)([^*_\n]+?)(?<=\S)\1(?![\w*])")
_STRIKE = re.compile(r"~~(.+?)~~")


def _domain(url: str, english: bool) -> str:
    host = re.sub(r"^(?:https?://)?(?:www\.)?", "", url, flags=re.I)
    host = re.split(r"[/?#:]", host, 1)[0].rstrip(".,;")
    if not host:
        return ""
    return host.replace(".", " dot ") if english else host


def _cleanup(text: str, english: bool) -> str:
    text = _FENCE.sub(lambda m: f" {CODE_LINE} " if english else " ", text)
    text = _IMAGE.sub(lambda m: m.group(1), text)
    text = _LINK.sub(lambda m: m.group(1), text)
    text = _URL.sub(lambda m: _domain(m.group(0), english), text)
    text = _INLINE_CODE.sub(lambda m: m.group(1), text)
    text = _TABLE_SEP.sub("", text)
    text = _RULE.sub("", text)
    text = _HEADER.sub(lambda m: m.group(1), text)
    text = _QUOTE.sub("", text)
    text = _BULLET.sub("", text)
    text = _BOLD.sub(lambda m: m.group(2), text)
    text = _ITALIC.sub(lambda m: m.group(2), text)
    text = _STRIKE.sub(lambda m: m.group(1), text)
    text = _EMOJI.sub(" ", text)

    # Table rows: "| Mon | 31°C |" -> "Mon, 31°C". Then each line becomes a
    # sentence, because a list item or a table row ends where the line ends —
    # without a stop the voice runs every row together in one breath.
    lines = []
    for line in text.split("\n"):
        line = line.strip()
        if "|" in line and line.count("|") >= 2:
            line = ", ".join(c.strip() for c in line.strip("|").split("|") if c.strip())
        line = line.strip()
        if not line:
            continue
        if english and lines and not re.search(r"[.!?:;,…]$", lines[-1]):
            lines[-1] += "."
        lines.append(line)
    text = " ".join(lines)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


# ─────────────────────────────────────────────────────────────────────────────
#  English rules
# ─────────────────────────────────────────────────────────────────────────────
_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"

_MONTHS = {
    "january": "January", "february": "February", "march": "March",
    "april": "April", "may": "May", "june": "June", "july": "July",
    "august": "August", "september": "September", "october": "October",
    "november": "November", "december": "December",
    "jan": "January", "feb": "February", "mar": "March", "apr": "April",
    "jun": "June", "jul": "July", "aug": "August", "sep": "September",
    "sept": "September", "oct": "October", "nov": "November", "dec": "December",
}
_MONTH_LIST = [None, "January", "February", "March", "April", "May", "June",
               "July", "August", "September", "October", "November", "December"]
# Capitalised only: "may 5" in lower case is usually the verb.
_MONTH_RE = ("(" + "|".join(sorted({k.capitalize() for k in _MONTHS},
                                   key=len, reverse=True)) + r")\.?")

# (pattern, replacement). Word boundaries are explicit because several of these
# end in a full stop, which \b does not treat as part of a word.
_ABBREVIATIONS = (
    (r"\be\.\s?g\.(?=\W|$),?", "for example,"),
    (r"\bi\.\s?e\.(?=\W|$),?", "that is,"),
    (r"\betc\.(?=\s*$)", "etcetera."),
    (r"\betc\.", "etcetera"),
    (r"\bvs\.?(?=\s)", "versus"),
    (r"\bapprox\.(?=\s)", "approximately"),
    (r"\bapprox(?=\s+\d)", "approximately"),
    (r"\bMr\.(?=\s)", "Mister"),
    (r"\bMrs\.(?=\s)", "Missus"),
    (r"\bMs\.(?=\s)", "Miz"),
    (r"\bDr\.(?=\s+[A-Z])", "Doctor"),
    (r"\bProf\.(?=\s+[A-Z])", "Professor"),
    (r"\bSt\.(?=\s+[A-Z])", "Saint"),
    (r"\b[Nn]o\.(?=\s*\d)", "number"),
    (r"(?<!\w)#(?=\d)", "number "),
    (r"\bw/(?=\s)", "with"),
    (r"\bw/o(?=\s)", "without"),
    (r"\s&\s", " and "),
    (r"(?<=\d)\s*[x×]\s*(?=\d)", " by "),
    (r"(?<!\w)~\s?(?=\d)", "about "),
    (r"\s=\s", " equals "),
    (r"\s\+\s", " plus "),
)
_ABBREVIATIONS = tuple((re.compile(p), r) for p, r in _ABBREVIATIONS)

# currency code / symbol -> (singular, plural, minor singular, minor plural)
_CURRENCIES = {
    "S$": ("Singapore dollar", "Singapore dollars", "cent", "cents"),
    "SGD": ("Singapore dollar", "Singapore dollars", "cent", "cents"),
    "US$": ("US dollar", "US dollars", "cent", "cents"),
    "USD": ("US dollar", "US dollars", "cent", "cents"),
    "$": ("dollar", "dollars", "cent", "cents"),
    "EUR": ("euro", "euros", "cent", "cents"),
    "€": ("euro", "euros", "cent", "cents"),
    "GBP": ("pound", "pounds", "penny", "pence"),
    "£": ("pound", "pounds", "penny", "pence"),
    "INR": ("rupee", "rupees", "paisa", "paise"),
    "₹": ("rupee", "rupees", "paisa", "paise"),
    "Rs.": ("rupee", "rupees", "paisa", "paise"),
    "Rs": ("rupee", "rupees", "paisa", "paise"),
}
_SCALE_WORDS = {"k": "thousand", "K": "thousand", "m": "million", "M": "million",
                "mn": "million", "b": "billion", "B": "billion", "bn": "billion",
                "thousand": "thousand", "million": "million",
                "billion": "billion", "trillion": "trillion"}
_SYMBOLS = sorted(_CURRENCIES, key=len, reverse=True)
_SYM_RE = "|".join(re.escape(s) for s in _SYMBOLS)
_SCALE_RE = r"(?:\s?(thousand|million|billion|trillion|bn|mn|[kKmMbB])(?![\w]))?"
_MONEY_PREFIX = re.compile(
    rf"(?<![\w$])(-)?({_SYM_RE})\s?({_NUM}){_SCALE_RE}")
_MONEY_SUFFIX = re.compile(
    rf"(?<![\w.,])({_NUM}){_SCALE_RE}\s?(SGD|USD|EUR|GBP|INR)\b")


def _money(sign, code, amount, scale) -> str:
    one, many, minor_one, minor_many = _CURRENCIES[code]
    amount = amount.replace(",", "")
    neg = "minus " if sign else ""
    if scale:
        return f"{neg}{number_words(amount)} {_SCALE_WORDS[scale]} {many}"
    whole, _, cents = amount.partition(".")
    w = int(whole or "0")
    if cents and len(cents) <= 2:
        c = int(cents.ljust(2, "0"))
        cent_words = f"{int_words(c)} {minor_one if c == 1 else minor_many}"
        if w == 0:
            return neg + cent_words
        if c:
            return f"{neg}{int_words(w)} {one if w == 1 else many} and {cent_words}"
    elif cents:
        return f"{neg}{number_words(amount)} {many}"
    return f"{neg}{int_words(w)} {one if w == 1 else many}"


_UNITS = {
    "km/h": ("kilometre per hour", "kilometres per hour"),
    "kmh": ("kilometre per hour", "kilometres per hour"),
    "kph": ("kilometre per hour", "kilometres per hour"),
    "mph": ("mile per hour", "miles per hour"),
    "km": ("kilometre", "kilometres"),
    "cm": ("centimetre", "centimetres"),
    "mm": ("millimetre", "millimetres"),
    "kg": ("kilogram", "kilograms"),
    "mg": ("milligram", "milligrams"),
    "ml": ("millilitre", "millilitres"),
    "TB": ("terabyte", "terabytes"),
    "GB": ("gigabyte", "gigabytes"),
    "MB": ("megabyte", "megabytes"),
    "KB": ("kilobyte", "kilobytes"),
    "kB": ("kilobyte", "kilobytes"),
    "ms": ("millisecond", "milliseconds"),
    "GHz": ("gigahertz", "gigahertz"),
    "MHz": ("megahertz", "megahertz"),
    "Hz": ("hertz", "hertz"),
    "kWh": ("kilowatt hour", "kilowatt hours"),
    "kW": ("kilowatt", "kilowatts"),
    "hrs": ("hour", "hours"),
    "hr": ("hour", "hours"),
    "mins": ("minute", "minutes"),
    "min": ("minute", "minutes"),
    "secs": ("second", "seconds"),
    "sec": ("second", "seconds"),
}
_UNIT_RE = re.compile(
    rf"(?<![\w.])(-?)({_NUM})\s?("
    + "|".join(re.escape(u) for u in sorted(_UNITS, key=len, reverse=True))
    + r")(?![\w/])")
_TEMP_RE = re.compile(rf"(?<![\w.])([-−]?)({_NUM})\s?°\s?([CF])?(?![a-zA-Z])")
_PERCENT_RE = re.compile(rf"(?<![\w.])(-?)({_NUM})\s?%")

_ISO_DATE = re.compile(r"(?<![\w-])(\d{4})-(\d{2})-(\d{2})(?![\w-])")
_SLASH_DATE = re.compile(r"(?<![\w/])(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?![\w/])")
_DAY_MONTH = re.compile(
    rf"(?<![\w])(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH_RE}(?:,?\s+(\d{{4}}))?(?!\w)")
_MONTH_DAY = re.compile(
    rf"(?<![\w]){_MONTH_RE}\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?(?![\w:])")
_MONTH_YEAR = re.compile(rf"(?<![\w]){_MONTH_RE}\s+(\d{{4}})(?!\w)")

_AMPM = r"\s?([AaPp])\.?\s?[Mm]\.?(?![A-Za-z])"
_TIME_12 = re.compile(rf"(?<![\w:.])(1[0-2]|0?[1-9])(?::([0-5]\d))?{_AMPM}")
_TIME_24 = re.compile(r"(?<![\w:.])([01]?\d|2[0-3]):([0-5]\d)(?::[0-5]\d)?(?![\w:])")

_ORDINAL = re.compile(r"(?<![\w.])(\d+)(st|nd|rd|th)(?!\w)")
_PHONE = re.compile(r"(?<![\w.])(\+?\d{1,4})((?:[ -]\d{3,4}){1,3})(?![\w.])")
_LONG_DIGITS = re.compile(r"(?<![\w.,])(?:0\d+|\d{8,})(?![\w.,])")
_RANGE = re.compile(rf"(?<![\w.,-])({_NUM})\s?[-–]\s?({_NUM})(?![\w.,]|-\d)")
_VERSION = re.compile(r"(?<![\w.])\d+(?:\.\d+){2,}(?![\w.])")
_NUMBER = re.compile(rf"(?<![\w.,])(-?)({_NUM})(?![\w]|[.,]\d)")
_YEAR_CONTEXT = re.compile(
    r"(?:\b(?:in|since|by|from|until|till|of|year|before|after|during|"
    + "|".join(_MONTH_LIST[1:]) + r")\s+|,\s)$", re.I)


def _is_year(n: int) -> bool:
    return 1100 <= n <= 2099


def _time_words(h: int, m: int, ampm: str = "") -> str:
    if ampm:
        hour = int_words(h)
        mins = "" if m == 0 else (f" oh {_ONES[m]}" if m < 10 else f" {int_words(m)}")
        return f"{hour}{mins} {'A M' if ampm.lower() == 'a' else 'P M'}"
    if m == 0:
        if h == 0:
            return "midnight"
        if h == 12:
            return "twelve noon"
        return f"{int_words(h)} hundred" if h > 12 else f"{int_words(h)} o'clock"
    mins = f"oh {_ONES[m]}" if m < 10 else int_words(m)
    return f"{'zero' if h == 0 else int_words(h)} {mins}"


def _date_words(day: int, month: int, year: Optional[int]) -> str:
    out = f"the {ordinal_words(day)} of {_MONTH_LIST[month]}"
    return out + (f", {year_words(year)}" if year else "")


def _english(text: str, lex: dict) -> str:
    if lex:
        text = _apply_lexicon(text, lex)

    for pat, rep in _ABBREVIATIONS:
        text = pat.sub(rep, text)

    # Dates before times and ranges: "2026-12-10" is not "2026 to 12 to 10".
    def iso(m):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return _date_words(d, mo, y)
        return m.group(0)
    text = _ISO_DATE.sub(iso, text)

    def slash(m):
        # Day first: that is how Singapore (and most of the world) writes it.
        # A first number over 12 cannot be a month either way; a second one
        # over 12 means the writer used the American order.
        a, b, y = int(m.group(1)), int(m.group(2)), m.group(3)
        year = int(y) + (2000 if len(y) == 2 else 0)
        day, month = (b, a) if b > 12 >= a else (a, b)
        if not (1 <= month <= 12 and 1 <= day <= 31):
            return m.group(0)
        return _date_words(day, month, year)
    text = _SLASH_DATE.sub(slash, text)

    def day_month(m):
        d = int(m.group(1))
        if not 1 <= d <= 31:
            return m.group(0)
        mo = _MONTH_LIST.index(_MONTHS[m.group(2).lower()])
        return _date_words(d, mo, int(m.group(3)) if m.group(3) else None)
    text = _DAY_MONTH.sub(day_month, text)

    def month_day(m):
        d = int(m.group(2))
        if not 1 <= d <= 31:
            return m.group(0)
        out = f"{_MONTHS[m.group(1).lower()]} {ordinal_words(d)}"
        return out + (f", {year_words(int(m.group(3)))}" if m.group(3) else "")
    text = _MONTH_DAY.sub(month_day, text)
    text = _MONTH_YEAR.sub(
        lambda m: f"{_MONTHS[m.group(1).lower()]} {year_words(int(m.group(2)))}", text)

    # Times. "10am-2pm" becomes "ten A M to two P M".
    text = _TIME_12.sub(lambda m: _time_words(int(m.group(1)), int(m.group(2) or 0),
                                              m.group(3)), text)
    text = _TIME_24.sub(lambda m: _time_words(int(m.group(1)), int(m.group(2))), text)
    text = re.sub(r"(?<=[AP] M)\s?[-–]\s?", " to ", text)

    # Phone numbers and other digit strings that are read digit by digit,
    # before anything can turn "9123 4567" into nine thousand-odd.
    def phone(m):
        digits = re.sub(r"\D", "", m.group(0))
        groups = [g for g in re.split(r"[ -]", m.group(2)) if g]
        if len(digits) < 8:
            return m.group(0)
        # A year range ("1990-2000") is not a phone number.
        if (len(groups) == 1 and len(m.group(1)) == 4 and "-" in m.group(2)
                and _is_year(int(m.group(1))) and _is_year(int(groups[0]))):
            return m.group(0)
        head = m.group(1)
        spoken = ("plus " if head.startswith("+") else "") + digit_words(head)
        return ", ".join([spoken] + [digit_words(g) for g in groups])
    text = _PHONE.sub(phone, text)
    text = _LONG_DIGITS.sub(lambda m: digit_words(m.group(0)), text)

    text = _MONEY_PREFIX.sub(lambda m: _money(m.group(1), m.group(2),
                                              m.group(3), m.group(4)), text)
    text = _MONEY_SUFFIX.sub(lambda m: _money("", m.group(3),
                                              m.group(1), m.group(2)), text)

    def rng(m):
        a, b = m.group(1), m.group(2)
        try:
            fa, fb = float(a.replace(",", "")), float(b.replace(",", ""))
        except ValueError:
            return m.group(0)
        if fb <= fa:
            return m.group(0)        # "3-2" is a score, not a range
        return f"{a} to {b}"
    text = _RANGE.sub(rng, text)

    def temp(m):
        sign = "minus " if m.group(1) else ""
        scale = {"C": " Celsius", "F": " Fahrenheit"}.get(m.group(3) or "", "")
        n = m.group(2)
        unit = "degree" if n == "1" and not sign else "degrees"
        return f"{sign}{number_words(n)} {unit}{scale}"
    text = _TEMP_RE.sub(temp, text)
    text = _PERCENT_RE.sub(
        lambda m: f"{'minus ' if m.group(1) else ''}{number_words(m.group(2))} percent",
        text)

    def unit(m):
        one, many = _UNITS[m.group(3)]
        n = m.group(2)
        return (f"{'minus ' if m.group(1) else ''}{number_words(n)} "
                f"{one if n == '1' else many}")
    text = _UNIT_RE.sub(unit, text)
    # The second half of a range keeps its unit; the first half has none.
    text = _ORDINAL.sub(lambda m: ordinal_words(int(m.group(1))), text)
    text = _VERSION.sub(lambda m: " point ".join(
        int_words(int(p)) for p in m.group(0).split(".")), text)

    def num(m):
        raw = m.group(2)
        if "." not in raw and "," not in raw:
            n = int(raw)
            if _is_year(n) and _YEAR_CONTEXT.search(text[:m.start()]):
                return ("minus " if m.group(1) else "") + year_words(n)
        sign = m.group(1)
        if sign and m.start() > 0 and text[m.start() - 1].isdigit():
            return m.group(0)
        return ("minus " if sign else "") + number_words(raw)
    text = _NUMBER.sub(num, text)
    return text


_LEX_CACHE: dict = {}


def _apply_lexicon(text: str, lex: dict) -> str:
    key = tuple(sorted(lex.items()))
    pat = _LEX_CACHE.get(key)
    if pat is None:
        words = sorted(lex, key=len, reverse=True)
        pat = re.compile(r"(?<![\w-])(" + "|".join(re.escape(w) for w in words)
                         + r")(?![\w-])")
        _LEX_CACHE.clear()          # one lexicon in use at a time
        _LEX_CACHE[key] = pat
    return pat.sub(lambda m: lex.get(m.group(1), m.group(1)), text)


# ─────────────────────────────────────────────────────────────────────────────
#  The entry point
# ─────────────────────────────────────────────────────────────────────────────
def normalise(text: str, language: str = "", lexicon_map: Optional[dict] = None) -> str:
    """`text` as it should be SAID.

    `language` is a hint (the language the user was heard speaking); the text
    is checked too. `lexicon_map` defaults to the built-in pronunciations; pass
    {} for none. Never raises — on any internal error the text is returned with
    only the universal cleanup, because a reply that is spoken slightly wrong
    is better than one that is not spoken at all.
    """
    if not text or not text.strip():
        return ""
    english = looks_english(_URL.sub(" ", _FENCE.sub(" ", text)), language)
    try:
        out = _cleanup(text, english)
    except Exception:
        out = text
    if english and out:
        try:
            out = _english(out, DEFAULT_PRONUNCIATIONS if lexicon_map is None
                           else lexicon_map)
        except Exception:
            pass
    return re.sub(r"[ \t]{2,}", " ", out).strip()


# ─────────────────────────────────────────────────────────────────────────────
#  When text is handed to the voice
# ─────────────────────────────────────────────────────────────────────────────
# Where a sentence can end. Newlines count, because a markdown list item or a
# table row is finished when its line is, punctuation or not.
_BOUNDARY = re.compile(r"[.!?…]+[\"'”’)\]]*\s+|[。！？؟۔।]+\s*|\n+")
# A full stop after one of these is not the end of a sentence. The old
# `_SENTENCE_END` split "Mr. Stark is here." into "Mr." and "Stark is here.",
# and "e.g. this" into two chunks the voice read with a full stop's pause.
_NO_END = frozenset("""
mr mrs ms dr prof st sr jr vs approx e.g i.e etc no fig incl est dept
jan feb mar apr jun jul aug sep sept oct nov dec mon tue wed thu fri sat sun
""".split())
_CLAUSE = re.compile(r"[,;:]\s+|\s[–—-]\s+")
_CJK = re.compile("[぀-ヿ㐀-䶿一-鿿가-힯]")
_MAX_CHUNK = 320


def _weight(text: str) -> int:
    """Roughly how many words, counting CJK characters (which have no spaces)
    as half a word each."""
    return len(text.split()) + len(_CJK.findall(text)) // 2


def _real_boundary(buf: str, m: re.Match) -> bool:
    punct = m.group(0).strip()
    if not punct or not punct.startswith("."):
        return True
    tok = re.search(r"(\S+)$", buf[:m.start()])
    if not tok:
        return False
    word = tok.group(1).lower().rstrip(".").lstrip("(\"'")
    if word in _NO_END:
        # "etc." does end sentences; trust it when a capital follows.
        nxt = buf[m.end():m.end() + 1]
        return word == "etc" and nxt.isupper()
    if re.fullmatch(r"[a-z]", word):              # an initial: "J. R. R."
        return False
    if re.fullmatch(r"\d{1,3}", word):
        # "1. First item" — a list marker at the start of a line.
        line_start = buf.rfind("\n", 0, tok.start()) + 1
        if not buf[line_start:tok.start()].strip():
            return False
    return True


class Chunker:
    """Turns a token stream into the pieces the voice is given.

    THE TRADE-OFF IT MAKES
        Smaller pieces start sooner; larger pieces sound better. A voice given
        "Well," then "the forecast" then "says rain" reads three short
        sentences with a full stop's fall at the end of each, which sounds like
        a robot. A voice given the whole paragraph sounds natural and starts
        speaking only after a slow local model has written all of it.

        So: the FIRST piece of each answer may be released early, at a comma,
        colon or dash, once it has `min_words` words — that is when the
        silence is felt, and a clause is a natural place for a voice to pause.
        After that it goes sentence by sentence, and a sentence of fewer than
        three words is held and joined to the next ("Yes. It is." is one
        piece, not two).

    Code fences are kept whole, so a code block is never read half and then
    cut off; `normalise` then replaces it with one line.
    """

    def __init__(self, early: bool = True, min_words: int = 5,
                 min_later_words: int = 3):
        self.early = early
        self.min_words = min_words
        self.min_later = min_later_words
        self.buf = ""
        self.released = 0

    def feed(self, text: str) -> list:
        self.buf += text or ""
        return self._take(final=False)

    def flush(self) -> list:
        out = self._take(final=True)
        tail, self.buf = self.buf.strip(), ""
        if tail:
            out.append(tail)
            self.released += 1
        return out

    def _take(self, final: bool) -> list:
        out: list = []
        while True:
            fence = self.buf.find("```")
            if fence < 0:
                out += self._sentences(self.buf, final, whole=False)
                break
            close = self.buf.find("```", fence + 3)
            before = self.buf[:fence]
            if close < 0:
                # An open code block: everything before it is finished (the
                # model has moved on to the code), the block itself is held.
                out += self._sentences(before, final, whole=True)
                self.buf = self.buf[fence:]
                break
            end = self.buf.find("\n", close + 3)
            end = len(self.buf) if end < 0 else end + 1
            out += self._sentences(before, final, whole=True)
            block = self.buf[fence:end].strip()
            self.buf = self.buf[end:]
            out.append(block)
            self.released += 1
        return out

    def _sentences(self, text: str, final: bool, whole: bool) -> list:
        """Release what is ready in `text`. With `whole`, all of `text` is
        finished and is released even without a final stop; otherwise the
        unfinished tail is left in `self.buf`."""
        out = []
        start = 0
        for m in _BOUNDARY.finditer(text):
            if not _real_boundary(text, m):
                continue
            piece = text[start:m.end()].strip()
            if not piece:
                start = m.end()
                continue
            first = self.released == 0 and not out
            is_stop = bool(m.group(0).strip())
            # The first sentence goes as soon as it is complete, however short
            # ("Certainly."): that is the one the listener is waiting for.
            enough = (_weight(piece) >= self.min_later
                      or (first and is_stop))
            if enough:
                out.append(piece)
                start = m.end()
                self.released += 1
        rest = text[start:]

        if not whole and not out and self.released == 0 and self.early:
            m = self._clause(rest)
            if m is not None:
                out.append(rest[:m].strip())
                rest = rest[m:]
                self.released += 1

        if whole:
            if rest.strip():
                out.append(rest.strip())
                self.released += 1
            self.buf = ""
            return out
        if len(rest) > _MAX_CHUNK:
            # A long run with no punctuation at all, which happens in several
            # languages: released at the last space rather than held for ever.
            cut = rest.rfind(" ", 0, _MAX_CHUNK)
            if cut > 0:
                out.append(rest[:cut].strip())
                rest = rest[cut:].lstrip()
                self.released += 1
        self.buf = rest
        return out

    def _clause(self, text: str) -> Optional[int]:
        """Where the first clause of `text` ends, if it is long enough to say
        on its own. Commas between digits ("1,234") do not count: the regex
        needs a space after the comma."""
        if "|" in text or "`" in text:
            return None          # a table row or inline code: not prose
        for m in _CLAUSE.finditer(text):
            head = text[:m.end()]
            if _weight(head) >= self.min_words:
                return m.end()
        return None


def take_sentences(buf: str) -> tuple:
    """Stateless: (complete sentences in `buf`, the unfinished rest). Kept for
    callers that only want the abbreviation-aware split."""
    c = Chunker(early=False, min_later_words=1)
    c.released = 1                   # no first-chunk leniency, no clause split
    out = c.feed(buf)
    return out, c.buf
