package app.jarvis.assistant

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import java.nio.FloatBuffer
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.ln
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * Who is speaking: the PC's voice model (core/speaker_id.py, "campplus") run on the phone. A few seconds of speech
 * become 512 numbers that point the same way for the same person. No Android types.
 */
class VoicePrint(model: ByteArray) : AutoCloseable {
    private val env = OrtEnvironment.getEnvironment()
    private val session = env.createSession(model, OrtSession.SessionOptions().apply { setIntraOpNumThreads(2) })

    /** [pcm]: 16-bit little-endian mono at 16 kHz. Null when it is too short to say anything. */
    @Synchronized fun of(pcm: ByteArray): FloatArray? {
        val x = FloatArray(pcm.size / 2) { ((pcm[2 * it + 1].toInt() shl 8) or (pcm[2 * it].toInt() and 0xFF)).toShort().toFloat() }
        val f = Fbank.of(x)
        if (f.size < 20) return null
        val flat = FloatArray(f.size * Fbank.BANDS)
        for (b in 0 until Fbank.BANDS) {
            val mean = f.sumOf { it[b].toDouble() }.toFloat() / f.size
            for (i in f.indices) flat[i * Fbank.BANDS + b] = f[i][b] - mean
        }
        val v = OnnxTensor.createTensor(env, FloatBuffer.wrap(flat), longArrayOf(1, f.size.toLong(), Fbank.BANDS.toLong())).use { t ->
            session.run(mapOf(session.inputNames.first() to t)).use { r ->
                val b = (r.get(0) as OnnxTensor).floatBuffer
                FloatArray(b.remaining()).also { b.get(it) } } }
        return unit(v)
    }

    override fun close() = session.close()

    companion object {
        fun unit(v: FloatArray): FloatArray { val n = sqrt(v.sumOf { (it * it).toDouble() }).toFloat(); return if (n > 0f) FloatArray(v.size) { v[it] / n } else v }
        fun alike(a: FloatArray, b: FloatArray): Float = if (a.size != b.size) 0f else a.indices.sumOf { (a[it] * b[it]).toDouble() }.toFloat()
        fun mean(l: List<FloatArray>): FloatArray = unit(FloatArray(l[0].size) { i -> l.sumOf { it[i].toDouble() }.toFloat() })
    }
}

/** The sound features the model was trained on: Kaldi's 80-band log mel filter bank, 25 ms every 10 ms. */
object Fbank {
    const val BANDS = 80
    private const val RATE = 16000
    private const val WINDOW = 400
    private const val SHIFT = 160
    private const val FFT = 512
    private val povey = FloatArray(WINDOW) { (0.5 - 0.5 * cos(2 * PI * it / (WINDOW - 1))).pow(0.85).toFloat() }
    private fun mel(hz: Double) = 1127.0 * ln(1.0 + hz / 700.0)
    private val filters: Array<FloatArray> = run {
        val low = mel(20.0); val step = (mel(RATE / 2 - 400.0) - low) / (BANDS + 1)
        Array(BANDS) { b ->
            val left = low + b * step; val centre = left + step; val right = centre + step
            FloatArray(FFT / 2) { i -> val m = mel(i * RATE.toDouble() / FFT)
                if (m <= left || m >= right) 0f else (if (m <= centre) (m - left) / step else (right - m) / step).toFloat() }
        }
    }

    /** [x] in 16-bit units. */
    fun of(x: FloatArray): Array<FloatArray> {
        if (x.isEmpty()) return emptyArray()
        val re = DoubleArray(FFT); val im = DoubleArray(FFT); val w = FloatArray(WINDOW); val power = DoubleArray(FFT / 2)
        return Array((x.size + SHIFT / 2) / SHIFT) { f ->
            val start = f * SHIFT + SHIFT / 2 - WINDOW / 2
            for (i in 0 until WINDOW) {                               // past the ends the sound is mirrored
                var k = start + i
                while (k < 0 || k >= x.size) k = if (k < 0) -k - 1 else 2 * x.size - 1 - k
                w[i] = x[k]
            }
            val dc = w.sum() / WINDOW
            for (i in w.indices) w[i] -= dc
            for (i in WINDOW - 1 downTo 1) w[i] -= 0.97f * w[i - 1]
            w[0] -= 0.97f * w[0]
            re.fill(0.0); im.fill(0.0)
            for (i in w.indices) re[i] = (w[i] * povey[i]).toDouble()
            fft(re, im)
            for (i in power.indices) power[i] = re[i] * re[i] + im[i] * im[i]
            FloatArray(BANDS) { b -> var e = 0.0; val h = filters[b]; for (i in h.indices) if (h[i] != 0f) e += h[i] * power[i]; ln(max(e, 1.1920929e-7)).toFloat() }
        }
    }

    private fun fft(re: DoubleArray, im: DoubleArray) {
        val n = re.size
        var j = 0
        for (i in 1 until n) {
            var bit = n shr 1
            while (j and bit != 0) { j = j xor bit; bit = bit shr 1 }
            j = j xor bit
            if (i < j) { val t = re[i]; re[i] = re[j]; re[j] = t; val u = im[i]; im[i] = im[j]; im[j] = u }
        }
        var len = 2
        while (len <= n) {
            val a = -2 * PI / len
            for (k in 0 until len / 2) {
                val c = cos(a * k); val s = sin(a * k)
                var i = k
                while (i < n) {
                    val m = i + len / 2
                    val xr = re[m] * c - im[m] * s; val xi = re[m] * s + im[m] * c
                    re[m] = re[i] - xr; im[m] = im[i] - xi; re[i] += xr; im[i] += xi
                    i += len
                }
            }
            len = len shl 1
        }
    }
}

/** The voice in one turn: the frames with speech in them, the newest five seconds. */
class Utterance {
    private var gate = SpeechGate(preRollFrames = 2, hangFrames = 4)
    private val kept = ArrayDeque<ByteArray>()
    private var voiced = 0

    @Synchronized fun clear() { gate = SpeechGate(preRollFrames = 2, hangFrames = 4); kept.clear(); voiced = 0 }
    @Synchronized fun add(frame: ByteArray, level: Float) {
        gate.feed(frame, level).forEach(kept::addLast)
        if (gate.voice) voiced++
        while (kept.size > 125) kept.removeFirst()
    }
    /** Milliseconds with a voice in them. */
    @get:Synchronized val ms: Int get() = min(voiced, kept.size) * 40
    @Synchronized fun sound(): ByteArray = ByteArray(kept.sumOf { it.size }).also { out -> var at = 0; for (f in kept) { System.arraycopy(f, 0, out, at, f.size); at += f.size } }
}
