package app.jarvis.assistant

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener

/**
 * Says aloud why Jarvis can't answer (no signal, a refused key, no quota left). Its own voice comes from Gemini,
 * which is what is missing then, so this is the phone's built-in one; silence would leave you talking to nobody.
 */
object Announcer {
    private class Line(val text: String, val aside: Boolean)

    private var tts: TextToSpeech? = null
    private var ready = false
    private val next = ArrayDeque<Line>()
    @Volatile private var until = 0L
    @Volatile private var last = ""
    private var count = 0
    @Volatile private var aside = false                     // the last line is news while on the move, over quieter music
    private var focus: AudioFocusRequest? = null
    private var ctx: Context? = null
    private var loud = 0

    /** The microphone must not take this for you. */
    val talking: Boolean get() = System.currentTimeMillis() < until

    /** After what is being said now, not over it. */
    @Synchronized fun say(c: Context, text: String) = add(c, Line(text, false))

    /** Something Jarvis brings up by himself ([GoMode]): the music goes quiet for it. */
    @Synchronized fun aside(c: Context, text: String) = add(c, Line(text, true))

    @Synchronized fun stopAside() { if (aside) stop() }

    /**
     * How loud the microphone is while this talks. With headphones on the phone doesn't hear itself, so a voice that lasts
     * a fifth of a second is yours, and this stops at once. Over the loudspeaker it would only stop for its own echo.
     */
    fun heard(level: Float) {
        loud = if (level > 0.03f) loud + 1 else 0
        if (loud >= 5) { loud = 0; if (ctx?.let { GoOffer.device(it).isNotEmpty() } == true) stop() }
    }

    private fun add(c: Context, line: Line) {
        if (line.text.isBlank()) return
        ctx = c.applicationContext
        next.addLast(Line(Names.spoken(line.text, Names.taught(c)), line.aside))
        woman = Prefs(c).voice in WOMEN
        if (ready) { speak(); return }
        if (tts == null) tts = TextToSpeech(c.applicationContext) { status -> started(status == TextToSpeech.SUCCESS) }
    }

    @Synchronized private fun started(ok: Boolean) {
        if (!ok) { tts = null; next.clear(); return }
        ready = true
        tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(id: String?) = Unit
            override fun onDone(id: String?) { if (id == last) { until = System.currentTimeMillis() + 300; quiet() } }
            @Deprecated("Deprecated in Java") override fun onError(id: String?) { until = 0L; quiet() }
        })
        speak()
    }

    private var woman = false
    private val WOMEN = setOf("Kore", "Aoede", "Leda", "Zephyr")
    private val BRITISH = mapOf(false to listOf("rjs", "gbb", "gbd"), true to listOf("gbc", "gba", "gbg"))
    private val AMERICAN = mapOf(false to listOf("iom", "iol", "tpd"), true to listOf("sfg", "iob", "iog", "tpc", "tpf"))

    /**
     * Of the installed [voices] (Google's names, such as en-gb-x-rjs-local), the one nearest to Jarvis's own: British,
     * and a [woman] or a man like the voice he has with Gemini. The PC's backup voices go by the same rule
     * (providers/voice_match.py). Null leaves the phone's own choice.
     */
    fun nearest(voices: Collection<String>, woman: Boolean): String? =
        (BRITISH.getValue(woman).map { "en-gb-x-$it-local" } + AMERICAN.getValue(woman).map { "en-us-x-$it-local" })
            .firstNotNullOfOrNull { want -> voices.firstOrNull { it.equals(want, true) } }

    private fun likeJarvis() = try {
        val there = tts?.voices.orEmpty().filter { !it.isNetworkConnectionRequired && TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED !in it.features.orEmpty() }
        nearest(there.map { it.name }, woman)?.let { n -> tts?.voice = there.first { it.name == n } }
    } catch (e: Exception) { }                                          // some engines have no list

    private fun speak() {
        likeJarvis()
        while (true) {
            val line = next.removeFirstOrNull() ?: return
            val now = System.currentTimeMillis()
            loud = 0; aside = line.aside
            until = maxOf(until, now) + 2000 + line.text.length * 90L        // in case the end is never reported
            last = "jarvis${++count}"
            // While Jarvis listens it must come out where a call would; otherwise where directions do, also in a car.
            val how = AudioAttributes.Builder().setUsage(if (aside && !LiveAudio.running) AudioAttributes.USAGE_ASSISTANCE_NAVIGATION_GUIDANCE else AudioAttributes.USAGE_VOICE_COMMUNICATION)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()
            tts?.setAudioAttributes(how)
            if (aside && focus == null) focus = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK).setAudioAttributes(how).build()
                .also { ctx?.getSystemService(AudioManager::class.java)?.requestAudioFocus(it) }
            tts?.speak(line.text, TextToSpeech.QUEUE_ADD, null, last)
        }
    }

    /** The music may be loud again. */
    @Synchronized private fun quiet() { focus?.let { ctx?.getSystemService(AudioManager::class.java)?.abandonAudioFocusRequest(it) }; focus = null }

    @Synchronized fun stop() { next.clear(); until = 0L; try { tts?.stop() } catch (e: Exception) { }; quiet() }
}
