package app.jarvis.assistant

import android.content.Context
import okhttp3.Request
import java.io.File
import java.security.MessageDigest

/**
 * The three small "Hey Jarvis" models (3.7 MB), fetched once from openWakeWord's own release and checked against
 * the fingerprints below. They aren't in this repository because the wake phrase model has its own licence
 * (CC BY-NC-SA 4.0).
 */
object WakeFiles {
    private const val FROM = "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/"
    private val FILES = listOf(
        "melspectrogram.onnx" to "ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f",
        "embedding_model.onnx" to "70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f",
        "hey_jarvis_v0.1.onnx" to "94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb")
    @Volatile private var fetching = false
    @Volatile private var failedAt = 0L
    /** The files are right but the listener doesn't run on this phone: tap to talk still works. */
    @Volatile var unusable = false
        private set

    private fun dir(c: Context) = File(c.filesDir, "wake").apply { mkdirs() }
    private fun good(b: ByteArray, sha: String) = MessageDigest.getInstance("SHA-256").digest(b).joinToString("") { "%02x".format(it) } == sha

    /** A listener for the phrase, or null when the files aren't here yet. Reads and checks files: not on the main thread. */
    fun open(c: Context): WakeWord? = try {
        val b = FILES.map { (name, sha) -> File(dir(c), name).takeIf { it.exists() }?.readBytes()?.takeIf { good(it, sha) } }
        if (unusable || b.any { it == null }) null else try { WakeWord(b[0]!!, b[1]!!, b[2]!!) } catch (e: Throwable) { unusable = true; null }
    } catch (e: Exception) {
        null
    }

    /** Fetches what is missing in the background, then calls [done] (true when all three are here). */
    fun fetch(c: Context, done: (Boolean) -> Unit) {
        if (unusable || fetching || System.currentTimeMillis() - failedAt < 60_000L) return
        fetching = true
        Solo.background {
            val ok = try {
                FILES.forEach { (name, sha) ->
                    val f = File(dir(c), name)
                    if (f.exists() && good(f.readBytes(), sha)) return@forEach
                    val bytes = Hub.client.newCall(Request.Builder().url(FROM + name).build()).execute().use { if (it.isSuccessful) it.body?.bytes() else null }
                    if (bytes == null || !good(bytes, sha)) throw java.io.IOException(name)
                    val tmp = File(dir(c), "$name.part"); tmp.writeBytes(bytes)
                    if (!tmp.renameTo(f)) throw java.io.IOException(name)
                }
                true
            } catch (e: Exception) { failedAt = System.currentTimeMillis(); false }
            fetching = false
            done(ok)
        }
    }
}
