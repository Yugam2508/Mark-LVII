"""
"JARVIS polish" — an optional finish applied to a local voice before it plays.

WHAT IT IS
    A neural voice straight out of the model is dry and close: every sample is
    exactly what the network produced, with nothing of a room or a microphone
    around it. That is correct, and it is also why a local voice can sound like a
    reading app rather than a presence in the room. The film voice the user is
    after is not a different voice so much as a FINISHED one — a little clarity
    in the consonants, a little less mud, and a hint of space behind it.

    So this is three small things, all of them mild enough to switch on and
    forget:

        a high-pass around 90 Hz     rumble and plosive thumps out; laptop
                                     speakers cannot play them anyway and they
                                     waste headroom
        a presence lift at ~3.5 kHz  where intelligibility lives; the voice reads
                                     clearly at lower volume, which matters when
                                     a phone on the desk is the microphone and
                                     the assistant has to be quiet enough not to
                                     be heard by it
        a few early reflections      7-29 ms, quiet and decaying. Not a reverb
                                     tail — that would smear words and feed the
                                     echo canceller something it has to learn —
                                     just enough to put the voice in a space

WHY IT IS ONE FFT AND NOTHING ELSE
    The obvious way to build an equaliser is a chain of biquad filters, and the
    obvious way to run those is scipy.signal.lfilter. scipy is not a dependency
    of this app and is not going to become one for a voice effect; a biquad
    written as a Python loop runs at a few hundred thousand samples a second,
    which is slower than real time once there are three of them.

    Instead the whole effect — EQ curve and reflections together — is one
    multiplication in the frequency domain: transform the sentence, multiply by
    (gain curve x spectrum of the reflections), transform back. numpy only,
    zero-phase EQ (no smearing of transients), and measured at well under a
    millisecond per second of speech. It works on a whole sentence at a time,
    which is exactly what every local voice here already produces before it is
    chunked for playback, so there is no filter state to carry between calls.

OFF BY DEFAULT
    Nothing changes for anyone who does not ask for it. The providers that offer
    it (Kokoro, Edge, Piper) expose a "Voice finish" setting whose default is
    "off", and with "off" this module is not even imported.
"""
from __future__ import annotations

from functools import lru_cache

# Presets: (high-pass Hz, presence dB, presence centre Hz, air dB above 8 kHz,
#           reflection level). "subtle" is meant to be left on permanently;
#           "strong" is the more obviously processed, film-assistant sound.
PRESETS: dict[str, tuple[float, float, float, float, float]] = {
    "subtle": (90.0, 2.5, 3500.0, 1.5, 0.10),
    "strong": (120.0, 4.0, 3200.0, 3.0, 0.20),
}
CHOICES = ("off",) + tuple(PRESETS)

# Early reflections: (delay ms, relative gain). Spread unevenly so they do not
# reinforce one frequency into a metallic comb, and decaying so the last is
# about a third of the first.
_TAPS = ((7.0, 1.0), (11.0, -0.8), (17.0, 0.6), (23.0, -0.45), (29.0, 0.35))
_TAIL_MS = 35.0


def normalise(name) -> str:
    """A stored setting -> a preset name, or "off". Forgiving on purpose: a
    settings file written by hand, or "1"/"true" from a checkbox-shaped field,
    should not turn into an exception on every sentence."""
    s = str(name or "").strip().lower()
    if s in PRESETS:
        return s
    if s in ("1", "true", "on", "yes", "jarvis"):
        return "subtle"
    return "off"


@lru_cache(maxsize=16)
def _response(n_fft: int, rate: int, preset: str):
    """The complex frequency response for one transform size — cached, because
    sentences come in a handful of lengths once rounded to a power of two."""
    import numpy as np

    hp, pres_db, pres_hz, air_db, room = PRESETS[preset]
    f = np.fft.rfftfreq(n_fft, 1.0 / rate)

    # High-pass: a smooth second-order-ish magnitude, (f/fc)^2 / (1 + (f/fc)^2).
    # Zero-phase, so no group delay on the low end.
    x = (f / hp) ** 2
    gain = x / (1.0 + x)

    # Presence: a gaussian bump on a log-frequency axis, about an octave wide.
    with np.errstate(divide="ignore"):
        octaves = np.log2(np.maximum(f, 1.0) / pres_hz)
    gain *= 10.0 ** ((pres_db * np.exp(-0.5 * (octaves / 0.6) ** 2)) / 20.0)

    # Air: a gentle shelf above ~8 kHz (Kokoro and Edge are both 24 kHz, so
    # there is content up to 12 kHz to lift).
    shelf = 1.0 / (1.0 + np.exp(-(f - 8000.0) / 1200.0))
    gain *= 10.0 ** ((air_db * shelf) / 20.0)

    # Reflections: the impulse response is a unit spike plus the taps; its
    # spectrum is a sum of complex exponentials, computed directly rather than
    # by transforming a mostly-zero array.
    resp = np.ones_like(f, dtype=np.complex128)
    for ms, g in _TAPS:
        resp += room * g * np.exp(-2j * np.pi * f * (ms / 1000.0))
    return gain * resp


def apply(pcm: bytes, rate: int = 24000, preset: str = "subtle") -> bytes:
    """16-bit mono PCM in, the same out with the finish applied.

    Returns the input untouched for "off", for empty input, and on ANY error:
    a voice effect that fails must cost the effect, never the sentence."""
    preset = normalise(preset)
    if preset == "off" or not pcm or len(pcm) < 4:
        return pcm
    try:
        import numpy as np

        from .audio import to_float32, to_pcm16

        x = to_float32(pcm)
        tail = int(rate * _TAIL_MS / 1000.0)
        n = x.size + tail
        n_fft = 1 << (n - 1).bit_length()
        spec = np.fft.rfft(x, n_fft) * _response(n_fft, rate, preset)
        y = np.fft.irfft(spec, n_fft)[:n]

        # Keep the loudness where it was. The presence lift and the reflections
        # both add energy; without this "on" would simply sound louder, which
        # people mistake for better and which costs headroom (clipping) on a
        # voice that was already normalised by its model.
        rms_in = float(np.sqrt(np.mean(x ** 2)))
        rms_out = float(np.sqrt(np.mean(y ** 2)))
        if rms_out > 1e-9:
            y *= rms_in / rms_out
        # ...and never clip: if matching the loudness pushed a peak past full
        # scale, bring the whole sentence down rather than flattening the peak.
        peak = float(np.max(np.abs(y)))
        if peak > 0.98:
            y *= 0.98 / peak
        return to_pcm16(y)
    except Exception:
        return pcm
