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
    private val next = ArrayDeque<String>()
    @Volatile private var until = 0L
    @Volatile private var last = ""
    private var count = 0

    /** The microphone must not take this for you. */
    val talking: Boolean get() = System.currentTimeMillis() < until

    /** After what is being said now, not over it. */
    @Synchronized fun say(c: Context, text: String) {
        next.addLast(text)
        if (ready) { speak(); return }
        if (tts == null) tts = TextToSpeech(c.applicationContext) { status -> started(status == TextToSpeech.SUCCESS) }
    }

    @Synchronized private fun started(ok: Boolean) {
        if (!ok) { tts = null; next.clear(); return }
        ready = true
        tts?.setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
        tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(id: String?) = Unit
            override fun onDone(id: String?) { if (id == last) until = System.currentTimeMillis() + 300 }
            @Deprecated("Deprecated in Java") override fun onError(id: String?) { until = 0L }
        })
        speak()
    }

    private fun speak() {
        while (true) {
            val t = next.removeFirstOrNull() ?: return
            val now = System.currentTimeMillis()
            until = maxOf(until, now) + 2000 + t.length * 90L                // in case the end is never reported
            last = "jarvis${++count}"
            tts?.speak(t, TextToSpeech.QUEUE_ADD, null, last)
        }
    }

    @Synchronized fun stop() { next.clear(); until = 0L; try { tts?.stop() } catch (e: Exception) { } }
}
