package app.jarvis.assistant

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import java.nio.FloatBuffer

/**
 * "Hey Jarvis", heard on the phone itself: nothing leaves it until the phrase is said. The same openWakeWord
 * model as the PC (core/wake_word.py), run with ONNX Runtime: sound → mel spectrogram → speech embedding →
 * score, one score per 80 ms. Feed it 16 kHz mono PCM in any size.
 */
class WakeWord(melModel: ByteArray, embeddingModel: ByteArray, wakeModel: ByteArray,
               private val threshold: Float = 0.5f, private val patience: Int = 2) : AutoCloseable {
    private val env = OrtEnvironment.getEnvironment()
    private val opts = OrtSession.SessionOptions().apply { setIntraOpNumThreads(1); setInterOpNumThreads(1) }
    private val mel = env.createSession(melModel, opts)
    private val embedding = env.createSession(embeddingModel, opts)
    private val wake = env.createSession(wakeModel, opts)

    private val raw = FloatArray(STEP + CONTEXT)              // the newest 80 ms, and 30 ms before it
    private var filled = 0
    private val mels = Array(MEL_FRAMES) { FloatArray(BANDS) { 1f } }
    private val features = Array(FEATURES) { FloatArray(EMBEDDING) }
    private var steps = 0
    private var streak = 0
    var score = 0f
        private set

    /** True on the 80 ms step in which the phrase was recognised. */
    fun feed(pcm: ByteArray, length: Int = pcm.size): Boolean {
        var hit = false
        var i = 0
        while (i + 1 < length) {
            raw[CONTEXT + filled++] = ((pcm[i + 1].toInt() shl 8) or (pcm[i].toInt() and 0xFF)).toShort().toFloat()
            i += 2
            if (filled == STEP) { if (step()) hit = true; System.arraycopy(raw, STEP, raw, 0, CONTEXT); filled = 0 }
        }
        return hit
    }

    private fun step(): Boolean {
        val m = run(mel, raw, longArrayOf(1, raw.size.toLong()))          // [frames, 32]
        val n = m.size / BANDS
        for (k in 0 until MEL_FRAMES - n) mels[k] = mels[k + n]
        for (k in 0 until n) mels[MEL_FRAMES - n + k] = FloatArray(BANDS) { m[k * BANDS + it] / 10f + 2f }

        val e = run(embedding, flat(mels, BANDS), longArrayOf(1, MEL_FRAMES.toLong(), BANDS.toLong(), 1))
        for (k in 0 until FEATURES - 1) features[k] = features[k + 1]
        features[FEATURES - 1] = e
        steps++
        // Until the window has filled with real sound the score means nothing.
        score = if (steps < WARM_UP) 0f else run(wake, flat(features, EMBEDDING), longArrayOf(1, FEATURES.toLong(), EMBEDDING.toLong()))[0]
        streak = if (score >= threshold) streak + 1 else 0
        return streak == patience
    }

    private fun flat(a: Array<FloatArray>, w: Int) = FloatArray(a.size * w).also { out -> a.forEachIndexed { i, r -> System.arraycopy(r, 0, out, i * w, w) } }

    private fun run(s: OrtSession, x: FloatArray, shape: LongArray): FloatArray =
        OnnxTensor.createTensor(env, FloatBuffer.wrap(x), shape).use { t ->
            s.run(mapOf(s.inputNames.first() to t)).use { r ->
                val b = (r.get(0) as OnnxTensor).floatBuffer
                FloatArray(b.remaining()).also { b.get(it) } } }

    /** Start afresh, so the phrase that was just heard can't fire again. */
    fun reset() {
        mels.indices.forEach { mels[it] = FloatArray(BANDS) { 1f } }
        features.indices.forEach { features[it] = FloatArray(EMBEDDING) }
        raw.fill(0f); filled = 0; steps = 0; streak = 0; score = 0f
    }

    override fun close() { mel.close(); embedding.close(); wake.close() }

    companion object {
        private const val STEP = 1280
        private const val CONTEXT = 480
        private const val MEL_FRAMES = 76
        private const val BANDS = 32
        private const val FEATURES = 16
        private const val EMBEDDING = 96
        private const val WARM_UP = 5
    }
}
