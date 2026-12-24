package app.jarvis.assistant

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.io.File
import java.time.LocalTime
import java.util.Random
import kotlin.math.PI
import kotlin.math.sin
import kotlin.math.sqrt

/** The PC's core/_moment_tests.py checks the same file, and the same made-up sound. */
class MomentTest {
    private val cases = JSONObject(File("../../core/moment_cases.json").readText())
    private fun each(key: String, check: (JSONArray) -> Unit) = cases.getJSONArray(key).let { a -> assertTrue(a.length() > 0); for (i in 0 until a.length()) check(a.getJSONArray(i)) }

    @Test fun theSameAsOnThePc() {
        each("syllables") { assertEquals(it.getString(0), it.getInt(1), Ear.Judge.syllables(it.getString(0))) }
        each("hurry") { assertEquals(it.getString(0), if (it.isNull(1)) null else it.getBoolean(1), Ear.Judge.hurry(it.getString(0))) }
        each("whisper") { assertEquals("$it", it.getBoolean(3), Ear.Judge.whisper(it.getInt(0), it.getInt(1), it.getBoolean(2))) }
        each("noisy") { assertEquals("$it", it.getBoolean(3), Ear.Judge.noisy(it.getDouble(0), it.getDouble(1), it.getBoolean(2))) }
        each("rushed") { assertEquals("$it", it.getBoolean(3), Ear.Judge.rushed(it.getInt(0), it.getDouble(1), it.getDouble(2))) }
    }

    private val rnd = Random(7)
    private var now = 1_000_000L
    private val ear = Ear { now }
    private fun quiet(s: Double) = DoubleArray((s * 16000).toInt())
    /** A syllable every 200 ms: a buzz at 120 Hz with its overtones, or breath. */
    private fun voice(s: Double, level: Double = 0.05, whisper: Boolean = false): DoubleArray {
        val x = DoubleArray((s * 16000).toInt()) { i -> val t = i / 16000.0
            (if (whisper) rnd.nextGaussian() else (1..11).sumOf { sin(2 * PI * 120 * it * t) / it }) * (0.55 + 0.45 * sin(2 * PI * 5 * t)) }
        val r = sqrt(x.sumOf { it * it } / x.size)
        return DoubleArray(x.size) { x[it] * level / r }
    }
    private fun clicks(s: Double) = quiet(s).also { x -> for (at in 1000 until x.size - 400 step 3200) for (i in 0 until 320) x[at + i] = rnd.nextGaussian() * 0.2 }
    private fun hear(vararg parts: DoubleArray, room: Double = 0.002) {
        val x = parts.fold(DoubleArray(0)) { a, b -> a + b }
        for (at in 0..x.size - 640 step 640) {
            val f = ByteArray(1280)
            for (i in 0 until 640) { val v = ((x[at + i] + rnd.nextGaussian() * room).coerceIn(-1.0, 1.0) * 32767).toInt(); f[2 * i] = v.toByte(); f[2 * i + 1] = (v shr 8).toByte() }
            ear.feed(f, Protocol.rms(f))
        }
    }

    @Test fun aWhisperUntilYouSpeakUp() {
        hear(quiet(2.0), voice(1.5, whisper = true))
        assertEquals("sound alone is not judged", emptySet<String>(), ear.cues())
        ear.words("what time is it"); ear.answered()
        assertEquals(setOf("whisper"), ear.cues())
        hear(quiet(1.0), voice(0.3)); ear.words("yes"); ear.answered()
        assertEquals("one word changes nothing", setOf("whisper"), ear.cues())
        hear(quiet(2.0), voice(1.5)); ear.words("and tomorrow")
        assertEquals(emptySet<String>(), ear.cues())
        hear(quiet(2.0), voice(1.5, whisper = true)); ear.answered(); ear.words("good night then")
        now += 600_001
        assertFalse("whisper" in ear.cues())
    }

    @Test fun typingAndAKettleAreNoWhisper() {
        hear(quiet(2.0), voice(1.5), quiet(0.3), clicks(6.0)); ear.words("open the kitchen window")
        assertEquals(emptySet<String>(), ear.cues()); ear.answered()
        hear(quiet(2.0), voice(3.0, whisper = true), quiet(1.5), voice(1.5)); ear.words("open the kitchen window")
        assertEquals(emptySet<String>(), ear.cues())
    }

    @Test fun aNoisyPlace() {
        hear(quiet(3.0), voice(2.0, 0.09), room = 0.03); ear.words("where is my gate")
        assertEquals(setOf("noisy"), ear.cues())
    }

    @Test fun aHurry() {
        val line = "could you tell me when the next train to the city leaves"
        repeat(6) { hear(quiet(1.5), voice(3.0)); ear.words(line); assertEquals(emptySet<String>(), ear.cues()); ear.answered() }
        hear(quiet(1.5), voice(1.6)); ear.words(line); assertEquals(setOf("rushed"), ear.cues()); ear.answered()
        hear(quiet(1.5), voice(3.0)); ear.words(line); assertEquals(emptySet<String>(), ear.cues()); ear.answered()
        ear.words("I'm in "); ear.words("a hurry"); assertEquals(setOf("rushed"), ear.cues())
        now += 300_001
        assertEquals(emptySet<String>(), ear.cues())
    }

    @Test fun howLoud() {
        assertEquals(0.5f, Moment.gain(false, true, setOf("whisper")))
        assertEquals("not halved twice", 0.5f, Moment.gain(true, true, setOf("whisper", "noisy")))
        assertEquals(1.5f, Moment.gain(false, true, setOf("noisy")))
        assertEquals(1f, Moment.gain(false, false, setOf("whisper")))
        val pcm = byteArrayOf(0xE8.toByte(), 0x03, 0x18, 0xFC.toByte(), 0x30, 0x75, 0xD0.toByte(), 0x8A.toByte())       // 1000, -1000, 30000, -30000
        fun values(b: ByteArray) = (0 until b.size step 2).map { ((b[it].toInt() and 0xFF) or (b[it + 1].toInt() shl 8)) }
        assertEquals(listOf(500, -500, 15000, -15000), values(Moment.scaled(pcm, 0.5f)))
        val loud = values(Moment.scaled(pcm, 2f))
        assertEquals(listOf(2000, -2000), loud.take(2)); assertTrue("$loud", loud[2] in 32001..32767 && loud[3] in -32768..-32001)
        assertSame(pcm, Moment.scaled(pcm, 1f))
    }

    @Test fun quietHours() {
        fun at(h: Int, m: Int = 0) = LocalTime.of(h, m)
        assertTrue(Moment.inside(at(23, 30), "23:00", "07:00") && Moment.inside(at(3), "23:00", "07:00"))
        assertFalse(Moment.inside(at(7), "23:00", "07:00") || Moment.inside(at(12), "23:00", "07:00"))
        assertFalse(Moment.inside(at(2), "", "") || Moment.inside(at(2), "07:00", "07:00") || Moment.inside(at(2), "x", "7"))
    }

    @Test fun whatGeminiIsTold() {
        val usual = Solo.prompt("Sam", "Tuesday", "UTC", "", "", spoken = true)
        assertTrue(usual.contains("whisper back") && usual.contains("One sentence by default"))
        assertFalse("typed words can't be whispered", Solo.prompt("Sam", "Tuesday", "UTC", "", "", spoken = false).contains("whisper"))
        val plain = Moment.manner("detailed", fit = false, soft = false, noisy = true, spoken = true)
        assertTrue(plain.contains("explain")); assertFalse(plain.contains("whisper") || plain.contains("noisy"))
    }

    @Test fun theSyncCopy() {
        val f = SyncVault.pick(JSONObject("""{"[\"plugin_config\",\"manners\",\"verbosity\"]":"detailed","[\"plugin_config\",\"voicectl\",\"fit\"]":false,"[\"plugin_config\",\"voicectl\",\"quiet_start\"]":"22:00"}"""))
        assertEquals("detailed", f.style.getString("length")); assertFalse(f.style.getBoolean("fit")); assertEquals("22:00", f.style.getString("quiet_from"))
    }
}
