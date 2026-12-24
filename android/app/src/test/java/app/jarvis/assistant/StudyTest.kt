package app.jarvis.assistant

import android.app.Application
import android.content.Context
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.TextView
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
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.io.File
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZoneId
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/** Quizzes on the phone alone: the rules it shares with the PC's study coach, then whole quizzes with a pretend Gemini and PC. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], manifest = Config.NONE, instrumentedPackages = ["app.jarvis.assistant"])
class StudyTest {
    // ── the rules, against the PC's ──────────────────────────────────────────

    private val cases = JSONObject(listOf("../../core/study_cases.json", "core/study_cases.json").map(::File).first { it.exists() }.readText())
    private fun rows(k: String) = cases.getJSONArray(k).let { a -> (0 until a.length()).map { a.getJSONArray(it) } }
    private fun passages(a: JSONArray) = (0 until a.length()).map { i -> a.getJSONArray(i).let { StudyRules.Passage(it.getString(0), it.getString(1), it.getString(2)) } }
    private fun strings(a: JSONArray) = (0 until a.length()).map { a.getString(it) }

    /** Numbers as numbers, whatever their type. */
    private fun same(a: Any?, b: Any?): Boolean = when {
        a is JSONObject && b is JSONObject -> a.keys().asSequence().toSet() == b.keys().asSequence().toSet() && a.keys().asSequence().all { same(a.get(it), b.get(it)) }
        a is JSONArray && b is JSONArray -> a.length() == b.length() && (0 until a.length()).all { same(a.get(it), b.get(it)) }
        a is Number && b is Number -> Math.abs(a.toDouble() - b.toDouble()) < 1e-9
        else -> a == b
    }
    private fun check(what: String, want: Any?, got: Any?) = assertTrue("$what\nwant $want\ngot  $got", same(want, got))

    @Test fun textIsComparedAsOnThePc() {
        rows("same_topic").forEach { assertEquals("$it", it.getBoolean(2), StudyRules.sameTopic(it.getString(0), it.getString(1))) }
        rows("same_question").forEach { assertEquals("$it", it.getBoolean(2), StudyRules.sameQuestion(it.getString(0), it.getString(1))) }
        rows("contains").forEach { assertEquals("$it", it.getBoolean(2), StudyRules.contains(it.getString(0), it.getString(1))) }
        rows("blank").forEach { assertEquals("$it", it.getBoolean(1), StudyRules.blank(it.getString(0))) }
        rows("auto_grade").forEach { assertEquals("$it", it.opt(2).takeIf { v -> v is Boolean }, StudyRules.clear(it.getString(0), it.getString(1))) }
    }

    @Test fun questionsAreAskedForAndCheckedAsOnThePc() {
        val c = cases.getJSONObject("checked"); val p = passages(c.getJSONArray("passages")); val a = c.getJSONArray("cases")
        for (i in 0 until a.length()) {
            val want = a.getJSONArray(i).opt(1) as? JSONObject; val got = StudyRules.checked(a.getJSONArray(i).get(0), p)
            assertEquals("${a.getJSONArray(i).get(0)}", want == null, got == null)
            if (want != null && got != null) check("case $i", want, JSONObject().put("question", got.question).put("answer", got.answer).put("points", JSONArray(got.points))
                .put("topic", got.topic).put("quote", got.quote).put("where", got.where).put("passage", got.passage))
        }
        val ask = cases.getJSONObject("ask")
        assertEquals(ask.getString("prompt"), StudyRules.askPrompt(p, ask.getInt("count"), strings(ask.getJSONArray("avoid")), emptyList()))
        val m = cases.getJSONObject("mark"); val q = m.getJSONObject("question")
        assertEquals(m.getString("prompt"), StudyRules.markPrompt(StudyRules.Question("a", q.getString("question"), q.getString("answer"), strings(q.getJSONArray("points")),
            q.getString("topic"), q.getString("quote"), "Optics.pdf", "page 12", q.getString("passage")), m.getString("said")))
    }

    @Test fun topicsComeBackWhenThePcSaysSo() {
        val a = cases.getJSONArray("sm2")
        for (i in 0 until a.length()) a.getJSONObject(i).let { o -> val t = JSONObject(o.getJSONObject("card").toString()); StudyRules.sm2(t, o.getInt("q"), LocalDate.parse(o.getString("day"))); check("sm2 $i", o.getJSONObject("after"), t) }
        val r = cases.getJSONObject("record"); val marks = r.getJSONArray("marks"); val b = StudyRules.Book()
        for (i in 0 until marks.length()) {
            strings(marks.getJSONArray(i)).let { (q, f, t, p, v, d) -> b.mark(q, f, t, p, v, d) }
            check("after mark $i ${marks.get(i)}", r.getJSONArray("after").get(i), b.topics)
        }
        val due = cases.getJSONObject("due")
        assertEquals(strings(due.getJSONArray("topics")), b.due(LocalDate.parse(due.getString("day"))).map { it.getString("topic") })
        assertEquals(strings(cases.getJSONArray("weakest")), b.weakest(5).map { it.getString("topic") })
        // Told to the PC half-way, and put back on top of what it answers: the same in the end.
        for (cut in 0..marks.length()) {
            val c = StudyRules.Book()
            for (i in 0 until marks.length()) {
                strings(marks.getJSONArray(i)).let { (q, f, t, p, v, d) -> c.mark(q, f, t, p, v, d) }
                if (i == cut) { val said = maxOf(0, cut - 2); c.acknowledged(said); c.replace(JSONObject().put("topics", if (said == 0) JSONArray() else JSONArray(r.getJSONArray("after").get(said - 1).toString())), 1); assertEquals(cut + 1 - said, c.outbox.length()) }
            }
            check("heard up to $cut", b.topics, c.topics)
        }
        val back = StudyRules.Book.fromJson(b.toJson())!!; check("kept", b.topics, back.topics); assertEquals(b.nextId, back.nextId); assertNull(StudyRules.Book.fromJson("{"))
    }

    private operator fun <T> List<T>.component6() = this[5]

    @Test fun aLongChapterIsReadAllOver() {
        val many = (1..400).map { StudyRules.Passage("a.pdf", "page $it", "passage$it " + "word ".repeat(50)) }
        repeat(20) {
            val (shown, _) = StudyRules.sample(many, 5)
            assertEquals(setOf(0, 1, 2, 3, 4), shown.map { it / 80 }.toSet()); assertEquals(shown.sorted().distinct(), shown)
        }
        assertTrue(StudyRules.askPrompt(many, 5, List(40) { "Why is that? ".repeat(30) }, emptyList()).length < 16_000)
        assertTrue(StudyRules.askPrompt(listOf(StudyRules.Passage("a", "", "字".repeat(50_000))), 5, emptyList(), emptyList()).length < 16_000)
    }

    private fun source(id: String, title: String, file: String, text: String, lecture: Boolean = false) = StudyRules.Source(id, title, file, 0, listOf(StudyRules.Passage(file, "page 1", text)), lecture)

    @Test fun whatWasAskedForIsFound() {
        val all = listOf(source("1", "Lasers week 6, Wed 23 Dec", "2026-12-23 10-00-00 Lasers week 6 (phone).md", "Gain beats loss in a laser cavity", true),
            source("2", "Lecture, Tue 22 Dec", "2026-12-22 10-00-00 Lecture (phone).md", "Entropy never falls", true),
            source("3", "Chapter 3: Diffraction", "Optics.pdf", "A narrow slit spreads light"), source("4", "Chapter 3: Cells", "Biology.pdf", "Mitochondria"), source("5", "Chapter 13: Lenses", "Optics.pdf", "Focal length"))
        fun one(s: String) = StudyRules.find(s, all).let { f -> all.firstOrNull { it.passages == f.passages && it.title == f.title }?.id }
        assertEquals("1", one("my last lecture")); assertEquals("1", one("the lasers lecture")); assertEquals("1", one("week 6")); assertEquals("3", one("diffraction"))
        assertEquals("3", one("chapter three of optics")); assertEquals("4", one("chapter 3 biology")); assertEquals("5", one("chapter 13"))
        assertEquals(listOf("3", "4"), StudyRules.find("chapter 3", all).choices.map { it.id })
        assertEquals("Entropy never falls", StudyRules.find("entropy", all).passages.single().text)
        assertTrue(StudyRules.find("chapter 7", all).let { it.passages.isEmpty() && it.choices.isEmpty() }); assertTrue(StudyRules.find("the French revolution", all).passages.isEmpty())
        assertEquals("2026-12-23 10-02-03 Lasers week 6 (phone).md", StudyRules.lectureFile(1766484123000 + 31536000000, "Lasers: week 6", "lecture", ZoneId.of("UTC")))
        assertTrue(StudyRules.opens("open my quizzes")); assertFalse(StudyRules.opens("quiz me on optics"))
        val long = StudyRules.lecture("a.md", "SUMMARY\nshort", "One sentence here. ".repeat(400)); assertTrue(long.all { it.text.length <= 1400 }); assertEquals(400, long.drop(1).sumOf { it.text.split("sentence").size - 1 })
    }

    // ── whole quizzes ────────────────────────────────────────────────────────

    private val c: Application get() = RuntimeEnvironment.getApplication()
    private val server = MockWebServer()
    private val gemini = CopyOnWriteArrayList<String>()
    @Volatile private var up = true
    @Volatile private var verdict = "partly"
    @Volatile private var hold: CountDownLatch? = null
    @Volatile private var offer = ""
    private val text = "The gain of a laser must be larger than the loss in its cavity. The mirrors send light back through the medium many times."

    private fun set(o: Any, name: String, v: Any?) = o.javaClass.getDeclaredField(name).apply { isAccessible = true }.set(o, v)
    private fun raw(q: String, a: String, t: String, quote: String) = JSONObject().put("question", q).put("answer", a).put("points", JSONArray().put(a)).put("topic", t).put("passage", 1).put("quote", quote)

    @Before fun phone() {
        Study.forget(); Study.wait = 5000; Study.aloud = { false }
        c.getSharedPreferences("vault", Context.MODE_PRIVATE).edit().putString(SecretStore.GEMINI, "x").commit()
        @Suppress("UNCHECKED_CAST") (SecretStore::class.java.getDeclaredField("cache").apply { isAccessible = true }.get(null) as MutableMap<String, String>)[SecretStore.GEMINI] = "k-${System.nanoTime()}"
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                if (request.path == "/api/device-login") return MockResponse().setBody("""{"ok":true,"token":"t"}""")
                if (request.path.orEmpty().startsWith("/api/drop/")) return if (offer.isEmpty()) MockResponse().setResponseCode(404) else MockResponse().setBody(offer)
                if (!up) return MockResponse().setResponseCode(401)
                val body = request.body.readUtf8(); gemini += body
                val said = if ("Mark a spoken answer" in body) "{\"verdict\": \"$verdict\"}" else { hold?.await(20, TimeUnit.SECONDS)
                    "```json\n" + JSONObject().put("questions", JSONArray().put(raw("What must be larger than the loss?", "The gain", "Laser gain", "gain of a laser must be larger than the loss"))
                        .put(raw("What do the mirrors do?", "Send light back through the medium", "Mirrors", "mirrors send light back through the medium")).put(raw("Made up?", "Yes", "Nothing", "words that are not there at all"))) + "\n```" }
                return MockResponse().setBody(JSONObject().put("candidates", JSONArray().put(JSONObject().put("content", JSONObject().put("role", "model").put("parts", JSONArray().put(JSONObject().put("text", said)))))).toString())
            }
        }
        TextTalk.urlFor = { server.url("/$it").toString() }
        set(Hub, "connected", false)
        File(c.filesDir, "lectures/1766480000000").apply { mkdirs() }.let { d ->
            File(d, "job.json").writeText("""{"kind":"lecture","title":"Lasers","started":1766480000000,"ended":1766483600000,"way":"phone","state":"made"}"""); File(d, "notes.md").writeText(text) }
    }

    @After fun tidy() { hold?.countDown(); Study.forget(); Study.aloud = { SoloVoice.talking }; TextTalk.urlFor = Gemini::textUrl; set(Hub, "connected", false); try { server.shutdown() } catch (e: Exception) { } }

    private fun ask(vararg a: Pair<String, Any>) = PhoneTools.run(c, Study.TOOL, JSONObject(a.toMap()))
    private fun JSONObject.ok() = getString("status") == "done"
    private fun JSONObject.say() = getString("text")
    private fun until(what: String, ok: () -> Boolean) { var n = 0; while (!ok()) { shadowOf(Looper.getMainLooper()).idle(); Thread.sleep(5); if (++n > 1500) throw AssertionError("never happened: $what") } }
    private fun topics() = Study.use(c) { b -> b.list().associate { it.getString("topic") to it } }

    @Test fun aQuizFromTheLastLecture() {
        val r = ask("action" to "start", "about" to "my last lecture", "count" to 2); assertTrue(r.say(), r.ok())
        assertTrue("What must be larger than the loss?" in r.say() && "Questions left with this one: 2" in r.say()); assertEquals(2, Study.quiz!!.questions.size)
        assertTrue("What must be larger" in Solo.instructions(c, spoken = true)); assertFalse("What must be larger" in Solo.instructions(c, spoken = true, locked = true))
        val a = ask("action" to "answer", "said" to "it's the gain"); assertTrue(a.say(), "Marked: right" in a.say() && "What do the mirrors do?" in a.say())
        assertEquals("plain enough without Gemini", 1, gemini.size)
        val id = Study.quiz!!.questions[1].id
        val b = ask("action" to "answer", "said" to "they bounce it around"); assertTrue(b.say(), "Marked: partly" in b.say() && "1 right, 1 partly, 0 wrong" in b.say()); assertEquals(2, gemini.size)
        assertEquals(1, topics()["Mirrors"]!!.getInt("partly")); assertEquals("2025-12-23 08-53-20 Lasers (phone).md".takeLast(17), topics()["Mirrors"]!!.getString("file").takeLast(17))
        val put = ask("action" to "answer", "id" to id, "verdict" to "right"); assertTrue(put.say(), put.ok())
        assertEquals(0, topics()["Mirrors"]!!.getInt("partly")); assertEquals(1, topics()["Mirrors"]!!.getInt("right"))
        assertEquals("", Study.note())
        assertTrue("never on disk", File(c.filesDir, "study").listFiles()!!.none { "mirrors do?" in it.readText() })
    }

    @Test fun whatJarvisSaysAboutYourNotesStaysHere() {
        Solo.ready(c); ask("action" to "start", "about" to "lasers"); Solo.said("jarvis", "What must be larger than the loss?"); Solo.said("user", "The gain")
        val sent = JSONObject(PhoneMemory.message(c)).getJSONArray("turns").let { a -> (0 until a.length()).map { a.getJSONObject(it).getString("text") } }.takeLast(2)
        assertEquals(listOf(TurnLog.INSTEAD, "The gain"), sent)
        assertTrue(TurnLog.fromJson(TurnLog().apply { add("jarvis", "a", 1, true) }.toJson()).unsent().single().private)
    }

    @Test fun iDontKnowComesBackAsWeakAndSkipAndStopWork() {
        assertTrue(ask("action" to "start", "about" to "weak").let { !it.ok() && "Lasers" in it.say() })
        ask("action" to "start", "about" to "lasers"); assertTrue("Marked: wrong" in ask("action" to "answer", "said" to "I don't know", "verdict" to "right").say())
        assertTrue("0 right, 0 partly, 1 wrong, 1 skipped" in ask("action" to "skip").say())
        assertTrue("Weakest topics: Laser gain" in ask("action" to "overview").say() || "due again" in ask("action" to "overview").say())
        val r = ask("action" to "start", "about" to "what I'm weak at"); assertTrue(r.say(), "Weak topics: Laser gain" in r.say())
        assertTrue("Nothing was answered" in ask("action" to "stop").say()); assertNull(Study.quiz); assertFalse(ask("action" to "answer", "said" to "the gain").ok())
        assertTrue(ask("action" to "start", "about" to "the French revolution").say().startsWith("Nothing about that is on this phone"))
    }

    @Test fun aSlowOneIsAnnouncedAndOneThatWasStoppedNeverComes() {
        hold = CountDownLatch(1); Study.wait = 50
        Study.aloud = { true }
        fun lines() = Hub.recent(30).map { it.text }
        val before = lines().count { "is ready" in it }
        val r = ask("action" to "start", "about" to "lasers"); assertTrue(r.say(), r.ok() && "being written" in r.say()); assertFalse("larger" in r.say())
        hold!!.countDown(); until("the first question") { lines().count { "is ready" in it && "What must be larger" in it } == before + 1 }
        hold = CountDownLatch(1); ask("action" to "start", "about" to "lasers"); ask("action" to "stop"); hold!!.countDown(); Thread.sleep(400)
        assertNull(Study.quiz); assertEquals(before + 1, lines().count { "is ready" in it })
    }

    @Test fun withoutGeminiItSaysWhy() {
        up = false
        val r = ask("action" to "start", "about" to "lasers"); assertFalse(r.ok()); assertTrue(r.say(), "key" in r.say()); assertNull(Study.quiz)
    }

    private fun chapter(id: String = "0123456789abcdef", title: String = "Chapter 3: Diffraction") = JSONObject().put("id", id).put("title", title).put("file", "Optics.pdf").put("at", 1766480000)
        .put("passages", JSONArray().put(JSONObject().put("file", "Optics.pdf").put("where", "page 12").put("text", text))).toString()
    private fun hand(s: String) = run { offer = s; PhoneActions.run(c, Study.ABILITY, JSONObject().put("id", "abcdefghijklmnopqrstuvwx").put("name", "material.json").put("size", s.toByteArray().size)) }

    @Test fun aChapterFromThePc() {
        val p = Prefs(c); p.baseUrl = server.url("/").toString().trimEnd('/'); p.deviceToken = "d"
        assertTrue(Study.ABILITY in PhoneActions.abilities)
        assertTrue(hand(chapter()).let { it.text + it.ok }, hand(chapter()).ok); assertEquals(2, Study.sources(c).size)
        val r = ask("action" to "start", "about" to "chapter 3"); assertTrue(r.say(), "From Optics.pdf, page 12" in r.say())
        assertTrue(hand(chapter(title = "Chapter 3: Waves")).ok); assertEquals(listOf("Chapter 3: Waves"), Study.sources(c).filter { !it.lecture }.map { it.title })
        assertFalse(hand("{}").ok); assertFalse(hand(chapter(id = "../../evil")).ok); assertFalse(hand("not json").ok); offer = ""; assertFalse(PhoneActions.run(c, Study.ABILITY, JSONObject().put("id", "abcdefghijklmnopqrstuvwx").put("size", 5)).ok)
        assertFalse("a lecture isn't taken off", ask("action" to "remove", "about" to "lasers").ok())
        assertTrue(ask("action" to "remove", "about" to "chapter 3").ok()); assertEquals(1, Study.sources(c).size)
    }

    @Test fun inStepWithThePc() {
        ask("action" to "start", "about" to "lasers"); ask("action" to "answer", "said" to "the gain")
        val m = JSONObject(PhoneMemory.message(c)).getJSONObject("study"); assertEquals(1, m.getInt("last")); assertEquals("right", m.getJSONArray("marks").getJSONObject(0).getString("verdict")); assertTrue(m.getString("from").length > 5)
        val now = OffsetDateTime.now()
        val pc = JSONObject().put("topics", JSONArray().put(JSONObject("""{"topic":"Snell's law","file":"Optics.pdf","place":"page 3","first":"2026-12-01","right":0,"partly":0,"wrong":1,"day":{"wrong":1},"ef":2.5,"interval":1,"reps":0,"due":"2020-01-01","last":"2019-12-31","lapses":1,"last_q":1}""")))
            .put("sessions", JSONArray().put(JSONObject().put("title", "Lasers").put("topics", JSONArray().put("laser gain")).put("start", now.plusHours(1).toString()).put("end", now.plusHours(2).toString()).put("exam", "Optics exam")
                .put("exam_date", now.toLocalDate().plusDays(9).toString()).put("booked", true)))
        PhoneMemory.onPc(c, JSONObject().put("memory", JSONObject())); assertEquals("a PC that says nothing about it", 1, Study.message(c).getJSONArray("marks").length())
        PhoneMemory.onPc(c, JSONObject().put("memory", JSONObject()).put("study", JSONObject(pc.toString()))); assertEquals(setOf("Snell's law", "Laser gain"), topics().keys)
        PhoneMemory.onPc(c, JSONObject().put("memory", JSONObject()).put("study", JSONObject(pc.toString())).put("study_ack", 1)); assertEquals(setOf("Snell's law"), topics().keys); assertEquals(0, Study.message(c).getJSONArray("marks").length())
        val o = ask("action" to "overview").say(); assertTrue(o, "Next revision: Lasers for Optics exam" in o && "Optics exam in 9 days" in o && "due again: Snell's law" in o)
        val r = ask("action" to "start", "about" to "my revision"); assertTrue(r.say(), r.ok()); assertTrue("Snell's law" in PhoneTools.run(c, "my_day", JSONObject()).say())
        val from = m.getString("from"); Study.forget(); assertEquals(from, Study.message(c).getString("from")); assertEquals(1, Study.message(c).getInt("last"))
    }

    // ── on screen ────────────────────────────────────────────────────────────

    private fun views(v: View): List<View> = listOf(v) + if (v is ViewGroup) (0 until v.childCount).flatMap { views(v.getChildAt(it)) } else emptyList()
    private fun QuizActivity.all() = views(window.decorView)
    private fun QuizActivity.shows(s: String) = all().any { it is TextView && s in it.text }
    private fun QuizActivity.press(s: String) = all().first { it is HudButton && it.text.toString() == s.uppercase() }.performClick()

    @Test fun aQuizOnScreen() {
        val a = Robolectric.buildActivity(QuizActivity::class.java).setup(); val p = a.get()
        until("the list") { p.shows("Lasers") }; p.press("Quiz me"); until("asked") { p.shows("What must be larger than the loss?") }
        assertEquals("not asked aloud as well", "", Study.note())
        p.all().filterIsInstance<EditText>().last().setText("the gain"); p.press("Check"); until("marked") { p.shows("RIGHT") }; assertTrue(p.shows("The gain")); p.press("Next")
        up = false; p.all().filterIsInstance<EditText>().last().setText("they are shiny"); p.press("Check"); until("your turn") { p.shows("How was it?") }
        assertTrue(topics()["Mirrors"] == null); p.press("Wrong"); assertEquals(1, topics()["Mirrors"]!!.getInt("wrong")); p.press("Partly"); assertEquals(0, topics()["Mirrors"]!!.getInt("wrong"))
        p.press("See the result"); assertTrue(p.shows("1 right, 1 partly, 0 wrong")); assertTrue(p.shows("Mirrors: ")); p.press("Done"); until("the list again") { p.shows("What I'm weak at".uppercase()) }; a.pause().stop().destroy()
    }
}
