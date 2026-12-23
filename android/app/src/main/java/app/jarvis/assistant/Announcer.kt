package app.jarvis.assistant

import android.content.Context
import android.media.AudioAttributes
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener

/**
 * Says aloud why Jarvis can't answer (no signal, a refused key, no quota left). Its own voice comes from Gemini,
 * which is what is missing then, so this is the phone's built-in one; silence would leave you talking to nobody.
 */
object Announcer {
    private var tts: TextToSpeech? = null
    private var ready = false
    private var next: String? = null
    @Volatile private var until = 0L
    @Volatile private var aside = false                     // news while on the move, over quieter music
    private var focus: android.media.AudioFocusRequest? = null
    private var ctx: Context? = null
    private var loud = 0

    /** The microphone must not take this for you. */
    val talking: Boolean get() = System.currentTimeMillis() < until

    @Synchronized fun say(c: Context, text: String) { aside = false; begin(c, text) }

    /** Something Jarvis brings up by itself ([GoMode]): the music goes quiet for it, and your voice stops it. */
    @Synchronized fun aside(c: Context, text: String) { aside = true; begin(c, text) }

    @Synchronized fun stopAside() { if (aside) stop() }

    /**
     * How loud the microphone is while this talks. With headphones on the phone doesn't hear itself, so a voice that lasts
     * a fifth of a second is yours, and this stops at once. Over the loudspeaker it would only stop for its own echo.
     */
    fun heard(level: Float) {
        loud = if (level > 0.03f) loud + 1 else 0
        if (loud >= 5) { loud = 0; if (ctx?.let { GoOffer.device(it).isNotEmpty() } == true) stop() }
    }

    private fun begin(c: Context, text: String) {
        if (text.isBlank()) return
        ctx = c.applicationContext
        next = text
        until = System.currentTimeMillis() + 3000                             // the first time, the voice has to load
        if (ready) { speak(); return }
        if (tts == null) tts = TextToSpeech(c.applicationContext) { status -> started(status == TextToSpeech.SUCCESS) }
    }

    @Synchronized private fun started(ok: Boolean) {
        if (!ok) { tts = null; until = 0L; return }
        ready = true
        tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(id: String?) = Unit
            override fun onDone(id: String?) { until = System.currentTimeMillis() + 300; quiet() }
            @Deprecated("Deprecated in Java") override fun onError(id: String?) { until = 0L; quiet() }
        })
        speak()
    }

    private fun speak() {
        val t = next ?: return
        next = null; loud = 0
        until = System.currentTimeMillis() + 2000 + t.length * 90L           // in case the end is never reported
        // While Jarvis listens it must come out where a call would; otherwise where the music does, also in a car.
        val how = AudioAttributes.Builder().setUsage(if (aside && !LiveAudio.running) AudioAttributes.USAGE_ASSISTANCE_NAVIGATION_GUIDANCE else AudioAttributes.USAGE_VOICE_COMMUNICATION)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()
        tts?.setAudioAttributes(how)
        if (aside && focus == null) focus = android.media.AudioFocusRequest.Builder(android.media.AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK).setAudioAttributes(how).build()
            .also { ctx?.getSystemService(android.media.AudioManager::class.java)?.requestAudioFocus(it) }
        tts?.speak(t, TextToSpeech.QUEUE_FLUSH, null, "jarvis")
    }

    @Synchronized private fun quiet() { focus?.let { ctx?.getSystemService(android.media.AudioManager::class.java)?.abandonAudioFocusRequest(it) }; focus = null }

    @Synchronized fun stop() { next = null; until = 0L; try { tts?.stop() } catch (e: Exception) { }; quiet() }
}
