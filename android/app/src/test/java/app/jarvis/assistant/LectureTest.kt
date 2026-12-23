package app.jarvis.assistant

import android.Manifest
import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.content.Context
import android.os.Looper
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.io.File
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import kotlin.math.sin

/** Lecture notes from "take notes" to the PC, with the app's own code on a pretend phone, microphone, recogniser, Gemini and PC. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], manifest = Config.NONE, instrumentedPackages = ["app.jarvis.assistant"])
class LectureTest {
    private val c: Application get() = RuntimeEnvironment.getApplication()
    private val server = MockWebServer()
    private val gemini = CopyOnWriteArrayList<String>()
    private val pc = CopyOnWriteArrayList<JSONObject>()
    private val heard = CopyOnWriteArrayList<Int>()
    private val said = LinkedBlockingQueue<String>()
    @Volatile private var up = true
    @Volatile private var ear = true
    @Volatile private var pcKnowsLectures = true

    private val notes = "SUMMARY\nLasers need gain.\n\nKEY POINTS\n- Gain beats loss\n\nFORMULAS\n- g = N * sigma"
    private val speech = "The gain of the laser must be larger than the loss which is why the mirrors matter so much. ".repeat(3).trim()

    /** A microphone that gives what [play] put in, and waits when there is no more. */
    private val sound = LinkedBlockingQueue<ByteArray>()
    private fun play(vararg seconds: ByteArray) = seconds.forEach { sound.add(it) }
    private fun talk(n: Int) = Array(n) { tone(6000) }
    private fun hush(n: Int) = Array(n) { tone(20) }
    private fun tone(loud: Int) = ByteArray(LectureRules.SECOND).also { b -> for (i in 0 until LectureRules.RATE) { val v = (sin(i * 0.2) * loud).toInt(); b[2 * i] = v.toByte(); b[2 * i + 1] = (v shr 8).toByte() } }

    private fun set(o: Any, name: String, v: Any?) = o.javaClass.getDeclaredField(name).apply { isAccessible = true }.set(o, v)

    @Before fun phone() {
        shadowOf(c).grantPermissions(Manifest.permission.RECORD_AUDIO)
        c.getSharedPreferences("vault", Context.MODE_PRIVATE).edit().putString(SecretStore.GEMINI, "x").commit()
        @Suppress("UNCHECKED_CAST") (SecretStore::class.java.getDeclaredField("cache").apply { isAccessible = true }.get(null) as MutableMap<String, String>)[SecretStore.GEMINI] = "k-${System.nanoTime()}"
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val body = request.body.readUtf8()
                return when (request.path) {
                    "/api/device-login" -> MockResponse().setBody("""{"ok":true,"token":"t"}""")
                    "/api/lecture" -> if (!pcKnowsLectures) MockResponse().setResponseCode(404) else { pc += JSONObject(body); MockResponse().setBody("""{"ok":true}""") }
                    else -> {
                        if (!up) return MockResponse().setResponseCode(401)
                        gemini += body
                        val text = if ("inlineData" in body) speech else notes
                        MockResponse().setBody(JSONObject().put("candidates", JSONArray().put(JSONObject().put("content", JSONObject().put("role", "model")
                            .put("parts", JSONArray().put(JSONObject().put("text", text)))))).toString())
                    }
                }
            }
        }
        TextTalk.urlFor = { server.url("/$it").toString() }
        Lecture.openMic = { object : Lecture.Mic {
            override fun read(into: ByteArray): Int = sound.poll(20, TimeUnit.MILLISECONDS)?.let { it.copyInto(into); it.size } ?: if (Lecture.active) read(into) else -1
            override fun close() = Unit
        } }
        Lecture.canHear = { ear }
        Lecture.hear = { _, pcm -> heard += pcm.size; if (!ear) null else said.poll() ?: "" }
        Lecture.squeeze = { it.copyOf(100) to "audio/aac" }
        Lecture.pause = 5L
        set(Hub, "connected", false)
    }

    @After fun tidy() {
        Lecture.stop(c); idle()
        TextTalk.urlFor = Gemini::textUrl; set(Hub, "connected", false)
        try { server.shutdown() } catch (e: Exception) { }
    }

    private fun idle() = shadowOf(Looper.getMainLooper()).idle()
    private fun until(what: String, ok: () -> Boolean) {
        var n = 0
        while (!ok()) { idle(); Thread.sleep(5); if (++n > 1500) throw AssertionError("never happened: $what; notes: ${shown()}; ${Lecture.jobs(c).map { it.o }}") }
    }
    private fun shown() = shadowOf(c.getSystemService(NotificationManager::class.java)).allNotifications.map { "${it.extras.getString(Notification.EXTRA_TITLE)}: ${it.extras.getCharSequence(Notification.EXTRA_TEXT)}" }
    private fun ask(vararg a: Pair<String, Any>) = Lecture.run(c, JSONObject(a.toMap())).also { idle() }
    private fun job() = Lecture.jobs(c).single()
    private fun start(vararg a: Pair<String, Any>) = ask("action" to "start", *a).also { assertTrue(it.text, it.ok) }
    private fun link() { val p = Prefs(c); p.baseUrl = server.url("/").toString().trimEnd('/'); p.deviceToken = "d"; set(Hub, "connected", true) }

    @Test fun fromTakeNotesToStopTakingNotes() {
        said += listOf(speech, "Jarvis, stop taking notes")
        val r = start("title" to "Lasers week 6"); assertTrue(r.text, "Ask the others" in r.text && "stays on this phone" in r.text)
        assertTrue(Lecture.active); assertTrue(Lecture.line().startsWith("RECORDING LECTURE"))
        val sign = Lecture.sign(c, "x")!!; assertEquals("STOP", sign.actions.single().title); assertTrue(sign.flags and Notification.FLAG_ONGOING_EVENT != 0)
        LiveAudio.start(c); assertFalse("Jarvis doesn't listen meanwhile", LiveAudio.running)
        play(*talk(6), *hush(2), *talk(4), *hush(2))
        until("notes") { shown().any { "Your notes are ready" in it } }
        assertFalse(Lecture.active); assertNull(Lecture.sign(c, "x"))
        assertEquals(speech, job().words.readText().trim()); assertEquals(notes, job().notes.readText())
        assertFalse("the sound is gone", job().sound.exists())
        assertTrue("only the text went to Gemini", gemini.size == 1 && "inlineData" !in gemini[0] && "Lasers week 6" in gemini[0])
        assertTrue(ask("action" to "read", "title" to "my lasers lecture").text.contains("Gain beats loss")); assertFalse(ask("action" to "read", "title" to "biology").ok)
        // The PC wasn't there. An older one that doesn't know lectures loses nothing either.
        link(); pcKnowsLectures = false; Lecture.goOn(c); Thread.sleep(300); assertFalse(job().o.optBoolean("sent"))
        pcKnowsLectures = true; Lecture.goOn(c); until("sent") { job().o.optBoolean("sent") }
        val m = pc.single(); assertEquals("Lasers week 6", m.getString("title")); assertEquals(speech, m.getString("words")); assertEquals(notes, m.getString("notes")); assertTrue(m.getDouble("ended") >= m.getDouble("started"))
        Lecture.goOn(c); Thread.sleep(200); assertEquals("once is enough", 1, pc.size)
    }

    @Test fun aPhoneThatCannotHearSaysSoAndAsksGeminiOnlyAfterTheEnd() {
        ear = false
        assertTrue(start("kind" to "meeting").text.contains("the sound goes to Gemini when you stop"))
        assertTrue(Lecture.sign(c, "x")!!.extras.getCharSequence(Notification.EXTRA_TEXT)!!.contains("Gemini"))
        play(*talk(5), *hush(1)); until("on disk") { job().sound.length() == 6L * LectureRules.SECOND }
        assertTrue(gemini.isEmpty()); assertTrue(ask("action" to "stop").ok)
        until("notes") { shown().any { "Your notes are ready" in it } }
        assertTrue("inlineData" in gemini[0] && "aac" in gemini[0]); assertEquals(speech, job().words.readText().trim()); assertTrue(heard.isEmpty())
        assertFalse(job().sound.exists())
    }

    @Test fun whenThePhoneStopsUnderstandingNothingIsSentWithoutAYes() {
        said += speech
        start(); play(*talk(4), *hush(1)); until("first piece") { job().words.exists() }
        ear = false; play(*talk(20), *hush(1)); until("on disk") { job().sound.length() == 26L * LectureRules.SECOND }
        ask("action" to "stop"); until("asked") { shown().any { "Shall Gemini do it" in it } }
        assertTrue(gemini.isEmpty()); assertTrue("the sound waits", job().sound.length() > 0)
        Lecture.goOn(c); Thread.sleep(100); assertTrue(gemini.isEmpty())
        Lecture.choose(c, Lecture.GEMINI, job().dir.name); until("notes") { job().notes.exists() && !job().sound.exists() }
        assertTrue("inlineData" in gemini[0]); assertEquals("$speech\n$speech", job().words.readText().trim())
    }

    @Test fun leavingThatPartOutSendsNoSound() {
        said += speech
        start(); play(*talk(4), *hush(1)); until("first piece") { job().words.exists() }
        ear = false; play(*talk(20)); until("on disk") { job().sound.length() == 25L * LectureRules.SECOND }
        ask("action" to "stop"); until("asked") { shown().any { "Shall Gemini do it" in it } }
        Lecture.choose(c, Lecture.SKIP, job().dir.name); until("notes") { job().notes.exists() }
        assertTrue(gemini.none { "inlineData" in it }); assertFalse(job().sound.exists())
    }

    @Test fun aRecordingAndroidCutShortIsFinishedLater() {
        val d = File(c.filesDir, "lectures/1766480000000").apply { mkdirs() }
        File(d, "sound.pcm").writeBytes((talk(6) + hush(1)).reduce { a, b -> a + b }); File(d, "words.txt").writeText("$speech\n")
        File(d, "job.json").writeText("""{"kind":"class","title":"","started":1766480000000,"way":"phone","state":"recording","heard":${3 * LectureRules.SECOND}}""")
        said += "and the end"; Lecture.goOn(c)
        until("notes") { shown().any { "Your notes are ready" in it } }
        assertEquals("$speech\nand the end", job().words.readText().trim()); assertTrue("only what was not heard yet", heard.sum() in 3 * LectureRules.SECOND..4 * LectureRules.SECOND); assertTrue(job().ended > 0); assertTrue(shown().any { "Android closed Jarvis at" in it })
    }

    @Test fun withoutGeminiTheWordsWaitAndAreNotLost() {
        up = false; said += speech
        start(); play(*talk(4), *hush(1)); until("words") { job().words.exists() }
        ask("action" to "stop"); until("told") { shown().any { "safe on this phone" in it } }
        assertTrue(ask("action" to "status").text.contains("1 still without notes"))
        up = true; assertTrue(ask("action" to "retry").ok); until("notes") { job().notes.exists() }
        assertEquals(notes, job().notes.readText())
    }

    @Test fun silenceFromAndroidIsNoticed() {
        start(); play(*Array(9) { ByteArray(LectureRules.SECOND) })
        until("ended") { !Lecture.active }; until("told") { shown().any { it.startsWith("No notes") || "gives Jarvis no sound" in it } }
        until("nothing is kept") { Lecture.jobs(c).isEmpty() }
    }

    @Test fun oneAtATimeAndOnlyWhenItCanBeShown() {
        start("kind" to "class"); assertFalse(ask("action" to "start").ok)
        shadowOf(c.getSystemService(android.net.ConnectivityManager::class.java)).setDefaultNetworkActive(true)
        assertTrue(Interpreter.start(c, "English", "Mandarin").let { !it.ok && ("recording a class" in it.text || "offline" in it.text) }); assertFalse(Interpreter.active)
        ask("action" to "stop"); assertFalse(ask("action" to "stop").ok)
        shadowOf(c.getSystemService(NotificationManager::class.java)).setNotificationsEnabled(false)
        assertFalse(ask("action" to "start").ok); assertFalse(Lecture.active)
    }

    @Test fun aTriggerNeverStartsARecording() {
        @Suppress("UNCHECKED_CAST") val own = Solo.javaClass.getDeclaredField("own").apply { isAccessible = true }.get(Solo) as ThreadLocal<Solo.Guard?>
        own.set(Solo.Guard())
        try { assertTrue("starts by itself" in ask("action" to "start").text); assertFalse(Lecture.active) } finally { own.remove() }
        start(); assertTrue(Lecture.active)                            // the same when you ask
    }

    // ── the rules ────────────────────────────────────────────────────────────

    @Test fun whatCountsAsAsking() {
        fun hit(s: String) = CommandRules.onPhone(s)?.takeIf { it.tool == "lecture_notes" }?.args
        for (s in listOf("Take notes", "Jarvis, take notes of this lecture", "start taking notes for the lecture", "please take lecture notes", "record this lecture on my phone", "Take notes on my phone"))
            assertEquals(s, "start", hit(s)?.getString("action"))
        assertEquals("meeting", hit("Record this meeting")!!.getString("kind")); assertFalse(hit("take notes")!!.has("kind"))
        for (s in listOf("Stop taking notes.", "stop recording", "stop the recording", "end the lecture notes")) assertEquals(s, "stop", hit(s)?.getString("action"))
        for (s in listOf("take a note: buy milk", "take notes, it's thermodynamics week 6", "how do I take notes well", "record a video", "read my notes", "don't take notes")) assertNull(s, hit(s))
        assertFalse(LockRules.harmless("take notes")); assertFalse(LockRules.harmlessTool("lecture_notes", JSONObject().put("action", "start")))
    }

    @Test fun whoSaysStop() {
        assertEquals("", LectureRules.beforeStop("stop taking notes")); assertEquals("and that is all.", LectureRules.beforeStop("and that is all. Stop taking notes, thanks."))
        assertEquals("so that is entropy", LectureRules.beforeStop("so that is entropy hey Jarvis stop taking notes"))
        for (s in listOf("you can stop taking notes for this part", "please don't stop taking notes", "when I say stop taking notes you listen")) assertNull(s, LectureRules.beforeStop(s))
    }

    @Test fun cutsWhereNobodySpeaks() {
        fun j(vararg a: Array<ByteArray>) = a.flatMap { it.toList() }.fold(ByteArray(0)) { x, y -> x + y }
        assertEquals("waits for more", 0, LectureRules.cut(j(talk(10)), false)); assertEquals(10 * LectureRules.SECOND, LectureRules.cut(j(talk(10)), true))
        val at = LectureRules.cut(j(talk(6), hush(2), talk(4)), false) / LectureRules.SECOND.toDouble(); assertTrue("$at", at > 6.0 && at < 8.0)
        assertTrue(LectureRules.cut(j(talk(26)), false) in 12 * LectureRules.SECOND..26 * LectureRules.SECOND)
        assertFalse("a fan", LectureRules.talk(LectureRules.levels(j(talk(5))))); assertTrue(LectureRules.talk(LectureRules.levels(j(talk(3), hush(3)))))
        assertTrue("the back of a loud hall", LectureRules.talk(LectureRules.levels(j(talk(3), Array(3) { tone(4400) }))))
    }

    @Test fun longLecturesAreReadInParts() {
        val t = "One two three four five. ".repeat(6000); val p = LectureRules.parts(t)
        assertEquals(t, p.joinToString("")); assertTrue(p.size >= 3 && p.all { it.length <= LectureRules.PART * 1.2 } && p.dropLast(1).all { it.endsWith(".") || it.endsWith(" ") })
        assertEquals("Lasers need gain.", LectureRules.summary(notes)); assertTrue("FORMULAS" !in LectureRules.prompt("meeting", "x", "y"))
        assertEquals("1:02:03", LectureRules.clock(3_723_000))
    }

    @Test fun aacFramesStandInAFile() {
        val h = LectureRules.adts(200).map { it.toInt() and 0xFF }
        assertEquals(0xFFF, (h[0] shl 4) or (h[1] shr 4)); assertEquals(8, (h[2] shr 2) and 15); assertEquals(1, ((h[2] and 1) shl 2) or (h[3] shr 6))
        assertEquals(207, ((h[3] and 3) shl 11) or (h[4] shl 3) or (h[5] shr 5))
    }
}
