package app.jarvis.assistant

import android.content.Context
import android.content.Intent
import android.media.AudioFormat
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import java.util.Locale
import java.util.concurrent.LinkedBlockingQueue

/**
 * One sentence through Android's on-device speech recognition, fed with the sound Jarvis already has (Android 13 and
 * later). It costs nothing and sends nothing. Where the phone has no such recogniser, or it fails, [open]
 * returns null and speech goes straight to Gemini as before.
 */
@android.annotation.TargetApi(33)
class QuickEar private constructor(private val c: Context, private val partial: (String) -> Unit, private val done: (String?) -> Unit) : RecognitionListener {
    private val sound = LinkedBlockingQueue<ByteArray>()
    private var recognizer: SpeechRecognizer? = null
    @Volatile private var over = false
    private val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
        .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
        .putExtra(RecognizerIntent.EXTRA_LANGUAGE, Locale.getDefault().takeIf { it.language == "en" }?.toLanguageTag() ?: "en-US")
        .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)

    private fun begin() = main.post {
        if (over) return@post
        try {
            val (read, write) = ParcelFileDescriptor.createPipe().let { it[0] to it[1] }
            Thread {
                try { ParcelFileDescriptor.AutoCloseOutputStream(write).use { out -> while (true) { val b = sound.take(); if (b.isEmpty()) break; out.write(b) } } } catch (e: Exception) { }
            }.apply { name = "jarvis-ear"; isDaemon = true; start() }
            val r = SpeechRecognizer.createOnDeviceSpeechRecognizer(c)
            recognizer = r
            r.setRecognitionListener(this)
            r.startListening(Intent(intent).putStringArrayListExtra(RecognizerIntent.EXTRA_BIASING_STRINGS, ArrayList(Names.vocabulary(c))).putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE, read)
                .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_CHANNEL_COUNT, 1)
                .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_ENCODING, AudioFormat.ENCODING_PCM_16BIT)
                .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_SAMPLING_RATE, 16000))
            read.close()                                             // the recogniser has its own copy
        } catch (e: Exception) { broken = true; finish(null) }
    }

    fun hear(frame: ByteArray) { if (!over) sound.offer(frame) }
    /** The sentence is over: ask for the result now. */
    fun end() { sound.offer(ByteArray(0)) }
    fun cancel() { over = true; sound.offer(ByteArray(0)); main.post { release() } }

    private fun finish(text: String?) {
        if (over) return
        over = true; sound.offer(ByteArray(0)); release()
        done(text)
    }
    private fun release() { try { recognizer?.destroy() } catch (e: Exception) { }; recognizer = null }
    private fun words(b: Bundle?) = b?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull().orEmpty()

    override fun onPartialResults(b: Bundle?) { val t = words(b); if (!over && t.isNotEmpty()) partial(t) }
    override fun onResults(b: Bundle?) { failures = 0; finish(words(b)) }
    override fun onError(error: Int) {
        when (error) {
            SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> Unit
            SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE -> { broken = true; try { recognizer?.triggerModelDownload(intent) } catch (e: Exception) { } }   // there next time
            else -> if (++failures >= 3) broken = true
        }
        finish(null)
    }
    override fun onReadyForSpeech(b: Bundle?) = Unit
    override fun onBeginningOfSpeech() = Unit
    override fun onRmsChanged(v: Float) = Unit
    override fun onBufferReceived(b: ByteArray?) = Unit
    override fun onEndOfSpeech() = Unit
    override fun onEvent(t: Int, b: Bundle?) = Unit

    companion object {
        private val main = Handler(Looper.getMainLooper())
        /** Not usable on this phone; asked again when the app next starts. */
        @Volatile private var broken = false
        private var failures = 0

        /** [partial] and [done] come on the main thread; [done] once, with null when it heard nothing it understood. */
        fun open(c: Context, partial: (String) -> Unit, done: (String?) -> Unit): QuickEar? =
            if (usable(c)) QuickEar(c, partial, done).also { it.begin() } else null

        fun usable(c: Context): Boolean = Build.VERSION.SDK_INT >= 33 && !broken &&
            try { SpeechRecognizer.isOnDeviceRecognitionAvailable(c) } catch (e: Exception) { false }

        /** Worth another try, because somebody asked: its language may have been downloaded since. */
        fun again() { broken = false; failures = 0 }
    }
}
