package app.jarvis.assistant

import android.content.Context
import org.json.JSONObject
import java.time.LocalTime
import kotlin.math.abs
import kotlin.math.sqrt
import kotlin.math.tanh

/**
 * How you are speaking right now and how loud the room is, so that Jarvis answers a whisper quietly and briefly, is short
 * when you are rushed, and speaks up in a noisy place. The same as core/moment.py on the PC, where the reasons are;
 * core/moment_cases.json is checked by both, so change the two together. Only for the talk on the phone alone: with a PC
 * linked, the PC does it. It keeps a few numbers for each stretch of speech, in memory: no sound, nothing in storage.
 */
class Ear(private val clock: () -> Long = System::currentTimeMillis) {
    private class Stretch { var active = 0; var voiced = 0; val levels = ArrayList<Float>(); var first = 0.0; var last = 0.0; var pauses = 0.0 }

    private val room = ArrayDeque<Float>()                      // 10 s of levels
    private var floor = 0f
    private var n = 0
    private var t = 0.0                                         // seconds of sound heard
    private val run = ArrayList<Pair<Float, Boolean>>()         // the start of a sound, until it is long enough to count
    private var long = false
    private var now = Stretch()
    private var text = ""
    private val rates = ArrayDeque<Double>()
    private var whisper = false; private var noisy = false; private var rushed = false
    private var at = Long.MIN_VALUE / 2; private var hurryUntil = Long.MIN_VALUE / 2

    /** 40 ms of the microphone, not while Jarvis is speaking. */
    @Synchronized fun feed(frame: ByteArray, level: Float) {
        t += 0.04
        room.addLast(level); if (room.size > 250) room.removeFirst()
        if (n++ % 5 == 0) floor = maxOf(1e-5f, room.sorted()[room.size * 15 / 100])
        if (level <= floor * ABOVE) { run.clear(); long = false; return }
        val f = level to (Judge.voicing(frame) > VOICED)
        if (long) { count(f); return }
        run += f
        if (run.size == RUN) { begin(t - RUN * 0.04); run.forEach(::count); run.clear(); long = true }
    }

    private fun begin(from: Double) {
        val gap = from - now.last
        if (now.active > 0 && gap > GAP_S && text.isEmpty()) now = Stretch()        // nobody made words of that
        if (now.active == 0) now.first = from else if (gap > PAUSE_S) now.pauses += gap
    }

    private fun count(f: Pair<Float, Boolean>) {
        now.active++; if (f.second) now.voiced++
        now.last = t
        if (now.levels.size < 500) now.levels += f.first
    }

    /** A piece of what you said, as Gemini understood it. */
    @Synchronized fun words(piece: String) {
        text = "$text $piece".trim().replace(Regex("\\s+"), " ")
        Judge.hurry(text)?.let { hurryUntil = if (it) clock() + HURRY_MS else Long.MIN_VALUE / 2 }
        if (now.active < ENOUGH) {
            // "Yes" says nothing about how. A sentence that hardly stands out from the room does.
            if (floor > Judge.NOISY_FLOOR && text.split(' ').size >= 4) { at = clock(); noisy = true; whisper = false }
            return
        }
        at = clock()
        noisy = Judge.noisy(now.levels.map { it.toDouble() }.median(), floor.toDouble(), noisy)
        whisper = Judge.whisper(now.active, now.voiced, noisy)
        rushed = Judge.rushed(Judge.syllables(text), spoken(), if (rates.size >= 5) rates.toList().median() else 0.0)
    }

    private fun spoken() = now.last - now.first - now.pauses
    private fun List<Double>.median() = sorted().let { (it[(it.size - 1) / 2] + it[it.size / 2]) / 2 }

    /** The exchange is over: what comes next is judged afresh. The cues hold until then. */
    @Synchronized fun answered() {
        if (text.isEmpty()) return
        val count = Judge.syllables(text)
        if (count >= 8 && spoken() >= 0.8 && !whisper) { rates.addLast(count / spoken()); if (rates.size > 20) rates.removeFirst() }
        now = Stretch(); text = ""
    }

    /** Of "whisper", "rushed" and "noisy". */
    @Synchronized fun cues(): Set<String> {
        val c = clock(); val fresh = c - at < KEEP_MS
        return setOfNotNull("whisper".takeIf { fresh && whisper }, "noisy".takeIf { fresh && noisy }, "rushed".takeIf { c < hurryUntil || fresh && rushed })
    }

    private companion object {
        const val VOICED = 0.55; const val ABOVE = 2.2f; const val RUN = 4; const val ENOUGH = 12
        const val GAP_S = 1.2; const val PAUSE_S = 0.28
        const val KEEP_MS = 600_000L; const val HURRY_MS = 300_000L
    }

    /** The decisions, without the sound. */
    object Judge {
        const val NOISY_FLOOR = 0.008f
        private val HURRY = Regex("\\b(?:in a (?:hurry|rush)|(?:i'?m|i am|we'?re|we are) (?:running )?late\\b(?! (?:for|on) the (?:bus|rent))|no time|" +
            "(?:real|really|super) quick|make it quick|be quick|quickly|hurry up|(?:got|have) to (?:run|dash))\\b", RegexOption.IGNORE_CASE)
        private val NO_HURRY = Regex("\\b(?:not|n'?t|no) (?:in a (?:hurry|rush)|(?:running )?late)\\b|\\bno (?:hurry|rush)\\b|\\btake your time\\b", RegexOption.IGNORE_CASE)
        private val WORD = Regex("[a-z']+|\\d"); private val VOWELS = Regex("[aeiouy]+")

        fun syllables(text: String): Int = WORD.findAll(text.lowercase()).sumOf { m ->
            val w = m.value
            if (w[0].isDigit()) 2 else { var v = VOWELS.findAll(w).count(); if (v > 1 && w.endsWith("e") && !w.endsWith("le")) v--; maxOf(1, v) }
        }

        /** True or false when the words say so, null when they don't. */
        fun hurry(text: String): Boolean? = if (NO_HURRY.containsMatchIn(text)) false else if (HURRY.containsMatchIn(text)) true else null
        /** In a loud room the noise hides the pitch, and nobody whispers there. */
        fun whisper(active: Int, voiced: Int, noisy: Boolean) = !noisy && active >= ENOUGH && voiced < 0.25 * active
        fun noisy(voice: Double, floor: Double, was: Boolean) = floor > NOISY_FLOOR && voice < floor * (if (was) 5.0 else 3.5)
        /** [usual]: your syllables a second, 0 when not known yet. */
        fun rushed(count: Int, seconds: Double, usual: Double): Boolean {
            if (count < 8 || seconds < 0.8) return false
            return count / seconds >= if (usual == 0.0) 7.0 else maxOf(5.5, usual * 1.3)
        }

        /** 0 to 1: how much 40 ms of 16 kHz sound repeats itself at a voice's pitch (70 to 400 Hz). A whisper has none. */
        fun voicing(pcm: ByteArray): Double {
            val x = DoubleArray(pcm.size / 4) { i -> (at(pcm, 2 * i) + at(pcm, 2 * i + 1)) / 65536.0 }           // at 8 kHz
            val n = x.size - 114
            if (n < 40) return 0.0
            val mean = x.average(); for (i in x.indices) x[i] -= mean
            val sums = DoubleArray(x.size + 1); for (i in x.indices) sums[i + 1] = sums[i] + x[i] * x[i]
            if (sums[n] <= 1e-9) return 0.0
            var best = 0.0
            for (lag in 20..114) {
                var r = 0.0; for (i in 0 until n) r += x[i] * x[i + lag]
                best = maxOf(best, r / sqrt(sums[n] * (sums[lag + n] - sums[lag]) + 1e-12))
            }
            return best
        }
        private fun at(b: ByteArray, i: Int) = ((b[2 * i].toInt() and 0xFF) or (b[2 * i + 1].toInt() shl 8)).toDouble()
    }
}

/** What follows from it: how loud the voice is, and what Gemini is told. The wishes are the PC's too ([PhoneMemory]). */
object Moment {
    @Volatile var ear = Ear()
        internal set
    private const val QUIET = 0.5f
    private const val LOUD = 1.5f

    /** Late, or quiet was asked for. [from] and [to] are the PC's quiet hours, empty when it has none. */
    fun inside(now: LocalTime, from: String, to: String): Boolean {
        val s = minutes(from) ?: return false; val e = minutes(to) ?: return false; val n = now.hour * 60 + now.minute
        return if (s == e) false else if (s < e) n in s until e else n >= s || n < e
    }
    private fun minutes(t: String) = Regex("(\\d{1,2}):(\\d{2})").matchEntire(t.trim())?.destructured?.let { (h, m) -> (h.toInt() * 60 + m.toInt()).takeIf { it < 1440 } }

    fun soft(c: Context): Boolean = Prefs(c).let { System.currentTimeMillis() < it.quietUntil || it.fitMoment && inside(LocalTime.now(), it.quietFrom, it.quietTo) }

    fun gain(soft: Boolean, fit: Boolean, cues: Set<String>): Float = if (soft || fit && "whisper" in cues) QUIET else if (fit && "noisy" in cues) LOUD else 1f

    @Volatile private var known = 1f; private var knownAt = 0L; private var knownCues: Set<String> = emptySet()
    /** For the player, for every piece of sound: the settings are looked at once a second. */
    fun gain(c: Context): Float {
        val now = System.currentTimeMillis(); val cues = ear.cues()
        if (now - knownAt !in 0..1000 || cues != knownCues) { known = gain(soft(c), Prefs(c).fitMoment, cues); knownAt = now; knownCues = cues }
        return known
    }

    /** Louder rounds the peaks off rather than cut them, which would crackle. */
    fun scaled(pcm: ByteArray, gain: Float): ByteArray {
        if (abs(gain - 1f) < 0.01f) return pcm
        val out = ByteArray(pcm.size and 1.inv())
        for (i in out.indices step 2) {
            var v = ((pcm[i].toInt() and 0xFF) or (pcm[i + 1].toInt() shl 8)) * gain
            if (gain > 1f && abs(v) > KNEE) v = (if (v < 0) -1 else 1) * (KNEE + (32767 - KNEE) * tanh((abs(v) - KNEE) / (32767 - KNEE)))
            val s = v.toInt(); out[i] = s.toByte(); out[i + 1] = (s shr 8).toByte()
        }
        return out
    }
    private const val KNEE = 23_000f

    /** For the instructions: how long answers are, and how to fit in. [spoken]: a talk, not typed words. */
    fun manner(length: String, fit: Boolean, soft: Boolean, noisy: Boolean, spoken: Boolean): String = buildString {
        append(when (length) {
            "detailed" -> "The answer comes first; then explain and give context when it helps, without padding. "
            "normal" -> "The answer or result comes first. Two or three sentences for most things, more when the question needs it. "
            else -> "The answer or result comes first, then stop. One sentence by default, two at most, more only when asked. "
        })
        if (!spoken) return@buildString
        if (fit) append("Fit how you speak to how they speak, without mentioning it: if they whisper, whisper back in one short sentence; if they talk fast or say they are in a hurry, give only the answer. ")
        if (soft) append("It is late or they asked for quiet: speak softly, one short sentence unless they ask for more. ")
        else if (fit && noisy) append("It is noisy where they are: speak clearly, in short sentences. ")
    }
    fun manner(c: Context, spoken: Boolean): String = Prefs(c).let { manner(it.answerLength, it.fitMoment, soft(c), "noisy" in ear.cues(), spoken) }

    /** "Speak normally", "always be brief": kept here at once, and for the PC until it has heard ([PhoneMemory]). */
    fun wish(c: Context, voice: String, length: String): String {
        val p = Prefs(c); val said = ArrayList<String>()
        val news = p.styleNews ?: JSONObject()
        if (length in LENGTHS) { p.answerLength = length; news.put("length", length); said += "answers $length from now on, on the PC too" }
        when (voice) {
            "normal" -> { p.fitMoment = false; p.quietUntil = 0L; news.put("fit", false); said += "normal voice, volume and length whatever the moment, on the PC too" }
            "fit" -> { p.fitMoment = true; news.put("fit", true); said += "fitting the moment: whisper back, short in a hurry" }
            "quiet" -> { p.quietUntil = untilMorning(p.quietTo); said += "quiet until morning, on this phone" }
        }
        if (length in LENGTHS || voice == "normal" || voice == "fit") { p.styleNews = news.put("at", System.currentTimeMillis() / 1000.0); Hub.shareMemory() }
        knownAt = 0L
        return said.joinToString("; ")
    }
    val LENGTHS = setOf("brief", "normal", "detailed")
    private fun untilMorning(to: String): Long {
        val now = java.time.ZonedDateTime.now(); val m = minutes(to) ?: (7 * 60)
        val at = now.withHour(m / 60).withMinute(m % 60).withSecond(0).withNano(0)
        return (if (at.isAfter(now)) at else at.plusDays(1)).toInstant().toEpochMilli()
    }

    /** The PC's settings, unless something was wished here that it hasn't heard yet. [heardAt]: the time of the wish it answers. */
    fun fromPc(c: Context, style: JSONObject, heardAt: Double) {
        val p = Prefs(c)
        p.styleNews?.let { if (abs(it.optDouble("at") - heardAt) < 0.001) p.styleNews = null else return }
        style.optString("length").takeIf { it in LENGTHS }?.let { p.answerLength = it }
        (style.opt("fit") as? Boolean)?.let { p.fitMoment = it }
        if (style.has("quiet_from")) p.quietFrom = style.optString("quiet_from")
        if (style.has("quiet_to")) p.quietTo = style.optString("quiet_to")
        knownAt = 0L
    }
}
