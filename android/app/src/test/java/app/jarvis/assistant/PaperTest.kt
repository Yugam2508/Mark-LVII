package app.jarvis.assistant

import android.app.AlarmManager
import android.app.Application
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Looper
import android.view.View
import android.view.ViewGroup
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
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/** Practice papers on the phone alone: the rules it shares with the PC, how marks are settled, then whole papers with a pretend Gemini and PC. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], manifest = Config.NONE, instrumentedPackages = ["app.jarvis.assistant"])
class PaperTest {
    // ── the rules, against the PC's ──────────────────────────────────────────

    private val cases = JSONObject(listOf("../../core/paper_cases.json", "core/paper_cases.json").map(::File).first { it.exists() }.readText())
    private fun rows(k: String) = cases.getJSONArray(k).let { a -> (0 until a.length()).map { a.getJSONArray(it) } }
    private fun JSONArray.all() = (0 until length()).map { getJSONObject(it) }
    private fun JSONArray.words() = (0 until length()).map { getString(it) }
    private fun found(a: JSONArray) = (0 until a.length()).map { i -> a.getJSONArray(i).let { p -> with(PaperRules) { p.getJSONArray(0).ints() } to p.getJSONObject(1) } }

    /** Numbers as numbers, whatever their type. */
    private fun same(a: Any?, b: Any?): Boolean = when {
        a is JSONObject && b is JSONObject -> a.keys().asSequence().toSet() == b.keys().asSequence().toSet() && a.keys().asSequence().all { same(a.get(it), b.get(it)) }
        a is JSONArray && b is JSONArray -> a.length() == b.length() && (0 until a.length()).all { same(a.get(it), b.get(it)) }
        a is Number && b is Number -> Math.abs(a.toDouble() - b.toDouble()) < 1e-9
        else -> a == b
    }
    private fun check(what: String, want: Any?, got: Any?) = assertTrue("$what\nwant $want\ngot  $got", same(want, got))

    @Test fun questionNumbersAreReadAsOnThePc() {
        rows("qid").forEach { assertEquals("$it", it.getString(1), PaperRules.qid(it.getString(0))) }
        rows("label").forEach { assertEquals("$it", it.getString(1), PaperRules.label(it.getString(0))); assertEquals("$it", it.getString(2), PaperRules.main(it.getString(0))) }
        rows("match").forEach { assertEquals("$it", it.getJSONArray(2).words(), PaperRules.match(it.getString(0), it.getJSONArray(1).words())) }
        rows("number").forEach { assertEquals("$it", it.getDouble(1), PaperRules.number(it.opt(0)), 0.0) }
    }

    @Test fun papersAndSchemesAreReadAsOnThePc() {
        cases.getJSONArray("papers").all().forEach { c ->
            val p = PaperRules.paper(found(c.getJSONArray("found")), emptyList(), "file")!!
            check(c.getString("name"), c.getJSONObject("paper"), p.json().put("total", p.total))
            check("kept", p.json(), PaperRules.Paper.from(JSONObject(p.json().toString())).json())
        }
        cases.getJSONArray("paper_prompt").all().forEach { c -> assertEquals(c.getString("prompt"), PaperRules.paperPrompt(with(PaperRules) { c.getJSONArray("run").ints() }, c.getJSONArray("known").words())) }
        val s = cases.getJSONObject("scheme"); val qs = s.getJSONArray("questions").all().map { PaperRules.Question(it.getString("id"), it.getString("text"), it.getDouble("marks"), it.getInt("page"), it.getString("kind"), it.getString("topic"), it.getBoolean("figure")) }
        assertEquals(s.getString("prompt"), PaperRules.schemePrompt(listOf(3, 4), qs))
        check("scheme", s.getJSONObject("entries"), JSONObject().also { o -> PaperRules.scheme(s.getJSONArray("found").all(), qs).forEach { (id, e) -> o.put(id, JSONObject().put("answer", e.answer).put("notes", e.notes)
            .put("points", JSONArray(e.points.map { JSONObject().put("marks", it.marks).put("code", it.code).put("for", it.what).put("answer", it.answer) }))) } })
    }

    @Test fun marksAddUpAsOnThePc() {
        val s = cases.getJSONObject("sums"); val p = PaperRules.Paper.from(cases.getJSONArray("papers").getJSONObject(s.getInt("paper")).getJSONObject("paper"))
        s.getJSONArray("cases").all().forEach { c ->
            val r = c.getJSONArray("results").all().map { PaperRules.Result.from(it) }.associateBy { it.id }; val t = PaperRules.total(p, r)
            check("total", c.getJSONObject("total"), JSONObject().put("got", t.got).put("low", t.low).put("high", t.high).put("of", t.of))
            assertEquals(c.getJSONArray("counted").words(), PaperRules.counted(p, r).sorted()); assertEquals(c.getJSONArray("not_reached").words(), PaperRules.notReached(p, r))
        }
        rows("verdict").forEach { assertEquals("$it", it.getString(2), PaperRules.verdict(PaperRules.Result.from(it.getJSONObject(0)), it.getInt(1))) }
    }

    // ── the phone's own ──────────────────────────────────────────────────────

    @Test fun answersAreComparedAsNumbersWithTheirUnits() {
        fun same(a: String, b: String) = assertEquals("$a / $b", true, PaperRules.agrees(a, b))
        fun differ(a: String, b: String) = assertEquals("$a / $b", false, PaperRules.agrees(a, b))
        fun unsure(a: String, b: String) = assertNull("$a / $b", PaperRules.agrees(a, b))
        same("v = 9.9 m/s", "9.90 m/s"); same("so v = sqrt(98) = 9.9 m s⁻¹", "9.9 m s^-1"); same("3.0 × 10⁸ m/s", "3e8 m/s"); same("E = 1.6 x 10^-19 J", "1.6*10^-19 J"); same("1,500 N", "1500 N"); same("-4", "−4"); same("x ≈ 0.33", "0.3333")
        same("14 m/s", "14.28 m/s"); same("12 kg m^2", "12 kg·m²"); same("30°", "30 degrees"); same("5 kΩ", "5 kohm"); same("p = .05", "0.05")
        differ("10 m/s", "9.0 m/s"); differ("1 m/s", "1.4 m/s"); differ("4", "-4"); differ("3e8 m/s", "3e7 m/s"); differ("14.5 m/s", "14.28 m/s")
        unsure("9.9", "9.9 m/s"); unsure("36 km/h", "10 m/s"); unsure("5 mW", "5 MW"); unsure("v = 2gh", "9.9 m/s"); unsure("1/2", "0.5"); unsure("the speed is the same", "3"); unsure("", "3"); unsure("x = 2 or 3", "2"); unsure("9.9 m/s^2", "9.9 m/s")
    }

    private fun q(kind: String = "calc", marks: Double = 3.0) = PaperRules.Question("1.a", "Find v", marks, 1, kind, "free fall", false)
    private fun lines(vararg s: String) = s.mapIndexed { i, t -> PaperRules.Line(t, i == s.size - 1) }
    private fun p(marks: Number, earned: Boolean, line: Int = 1, final: Boolean = false, sure: Boolean = true, point: Int = 0) =
        JSONObject().put("point", point).put("marks", marks).put("for", "a step").put("earned", earned).put("line", line).put("final", final).put("sure", sure)
    private fun raw(vararg p: JSONObject) = JSONObject().put("points", JSONArray(p.toList())).put("comment", "Mind the square root.")
    private fun settle(q: PaperRules.Question, l: List<PaperRules.Line>, e: PaperRules.Entry?, worked: String?, r: JSONObject?) = PaperRules.settle(q, l, e, PaperRules.check(q, l, e, worked), r)
    private fun PaperRules.Result.all() = listOf(got, low, high)

    @Test fun marksAreOnlySureWhenSomethingBacksThem() {
        val good = lines("v^2 = 2gh", "v = 9.9 m/s"); val bad = lines("v^2 = 2gh", "v = 98 m/s")
        val both = raw(p(2, true), p(1, true, 2, final = true))
        assertEquals("worked out twice, and the same", listOf(3.0, 3.0, 3.0), settle(q(), good, null, "9.90 m/s", both).all())
        settle(q(), good, null, null, both).let { r -> assertEquals("nothing to hold it against", listOf(3.0, 0.0, 3.0).let { listOf(3.0, 0.0, 3.0) }, r.all()); assertTrue(r.doubts().single(), "could check" in r.doubts().single()) }
        settle(q(), bad, null, "9.90 m/s", both).let { r -> assertEquals("not given for a wrong answer, and not sure", listOf(2.0, 0.0, 3.0), r.all()); assertTrue(r.doubts().any { "got 9.90 m/s" in it }) }
        val e = PaperRules.Entry("9.9 m/s", listOf(PaperRules.Point(2.0, "M2", "uses energy", false), PaperRules.Point(1.0, "A1", "9.9 m/s", true)), "")
        assertEquals("the mark scheme's answer settles it", listOf(2.0, 2.0, 2.0), settle(q(), bad, e, null, raw(p(2, true, point = 1), p(1, true, 2, final = true, point = 2))).all())
        assertEquals("also when Gemini kept it back", listOf(3.0, 3.0, 3.0), settle(q(), good, e, null, raw(p(2, true, point = 1), p(1, false, 0, final = true, point = 2))).all())
        assertEquals("a point it said nothing about", listOf(2.0, 2.0, 2.0), settle(q(), lines("v^2 = 2gh", "so it is fast"), e, null, raw(p(2, true, point = 1), p(1, false, 0, point = 2))).all())
        settle(q(), good, PaperRules.Entry("", e.points, ""), null, raw(p(2, true, point = 1))).let { assertEquals(listOf(2.0, 2.0, 3.0), it.all()); assertEquals("1 mark: I couldn't mark this part", it.doubts().single()) }
        settle(q(), good, null, "9.90 m/s", null).let { assertEquals("unmarked", it.status); assertEquals(3.0, it.high, 0.0); assertEquals("", PaperRules.verdict(it)) }
        assertEquals("never more than there are", 3.0, settle(q(), good, null, "9.9 m/s", raw(p(9, true), p(9, true))).got, 0.0)
        assertEquals("a line that isn't there", listOf(3.0, 0.0, 3.0), settle(q("words"), lines("Because"), null, null, raw(p(3, true, 7))).all())
        assertEquals("words, and it is sure", listOf(3.0, 3.0, 3.0), settle(q("words"), lines("Because"), null, null, raw(p(3, true))).all())
        listOf("proof", "drawing").forEach { assertEquals(it, listOf(3.0, 0.0, 3.0), settle(q(it), lines("QED"), null, null, raw(p(3, true))).all()) }
        assertEquals("blank", settle(q(), emptyList(), e, null, both).status)
        val letter = PaperRules.Entry("B", emptyList(), "")
        assertEquals(listOf(1.0, 1.0, 1.0), settle(q("choice", 1.0), lines("(b)"), letter, null, null).all()); assertEquals(listOf(0.0, 0.0, 0.0), settle(q("choice", 1.0), lines("C"), letter, null, raw(p(1, true))).all())
        PaperRules.byHand(settle(q(), bad, null, "9.90 m/s", both), 9.0).let { assertEquals(listOf(3.0, 3.0, 3.0), it.all()); assertTrue(it.doubts().isEmpty()) }
    }

    @Test fun twoRunsHaveToAgree() {
        fun of(vararg a: Pair<String, String>) = JSONObject().put("answers", JSONArray(a.map { JSONObject().put("question", it.first).put("answer", it.second) }))
        val qs = listOf(q()); assertEquals(mapOf("1.a" to "9.9 m/s"), PaperRules.solved(of("1(a)" to "9.9 m/s"), of("1a" to "9.90 m/s"), qs))
        assertTrue(PaperRules.solved(of("1(a)" to "9.9 m/s"), of("1a" to "19.8 m/s"), qs).isEmpty()); assertTrue(PaperRules.solved(of("1(a)" to "9.9 m/s"), null, qs).isEmpty()); assertTrue(PaperRules.solved(of("1(a)" to ""), of("1(a)" to ""), qs).isEmpty())
        assertEquals("v = sqrt(2gh)", PaperRules.solved(of("1(a)" to "v = sqrt(2gh)"), of("1(a)" to "v=sqrt(2gh)"), qs)["1.a"])
    }

    @Test fun hintsGiveNoAnswerAway() {
        val q = PaperRules.Question("1.a", "A ball falls 5 m. Find v.", 3.0, 1, "calc", "free fall", false)
        assertEquals("What becomes of the energy it has at 5 m?", PaperRules.hint("{\"hint\": \"What becomes of the energy it has at 5 m?\"}", q)); assertEquals("", PaperRules.hint("{\"hint\": \"It comes to 9.9 m/s\"}", q)); assertEquals("", PaperRules.hint("no idea", q))
    }

    @Test fun whatIsSaidWithoutGemini() {
        assertEquals("screen", PaperRules.rule("open my practice papers", false)); assertEquals("", PaperRules.rule("how long left", false)); assertEquals("time", PaperRules.rule("how much time is left", true)); assertEquals("time", PaperRules.rule("how long do i have left", true))
        assertEquals("pause", PaperRules.rule("pause the paper", true)); assertEquals("resume", PaperRules.rule("resume the exam", true)); assertEquals("hand_in", PaperRules.rule("i'm done with the paper", true)); assertEquals("", PaperRules.rule("how long is the flight", true)); assertEquals("", PaperRules.rule("pause the music", true))
        assertEquals("1:30:00", PaperRules.clock(5_400_000)); assertEquals("0:01", PaperRules.clock(1)); assertEquals("+1:05", PaperRules.clock(-65_000)); assertEquals(listOf("half", "last", "over"), PaperRules.calls(90).map { it.first }); assertEquals(listOf("over"), PaperRules.calls(10).map { it.first })
    }

    // ── whole papers ─────────────────────────────────────────────────────────

    private val c: Application get() = RuntimeEnvironment.getApplication()
    private val server = MockWebServer()
    private val gemini = CopyOnWriteArrayList<String>()
    @Volatile private var up = true
    @Volatile private var time = 1_800_000_000_000L
    @Volatile private var marks: (String) -> Boolean = { true }
    @Volatile private var hold: CountDownLatch? = null
    @Volatile private var speed = "v = 9.9 m/s"

    private fun set(o: Any, name: String, v: Any?) = o.javaClass.getDeclaredField(name).apply { isAccessible = true }.set(o, v)
    private fun question(n: String, t: String, m: Int, kind: String, topic: String, page: Int = 1) = JSONObject().put("number", n).put("text", t).put("marks", m).put("kind", kind).put("topic", topic).put("page", page).put("figure", false)
    private fun line(q: String, t: String, final: Boolean = false) = JSONObject().put("question", q).put("text", t).put("final", final)

    private fun reply(body: String): JSONObject = when {
        "List every question on them" in body -> JSONObject().put("title", "Mechanics 2023").put("subject", "Physics").put("minutes", 60).put("total", 8).put("scheme_pages", JSONArray().put(2)).put("questions", JSONArray()
            .put(question("1(a)", "A ball falls 5 m. Find its speed.", 3, "calc", "Free fall")).put(question("1(b)", "Why does it slow down?", 2, "words", "Air resistance")).put(question("2", "Draw the forces.", 3, "drawing", "Forces")))
        "Copy what each mark is given for" in body -> JSONObject().put("answers", JSONArray().put(JSONObject().put("number", "1(a)").put("answer", "9.9 m/s").put("points", JSONArray().put(JSONObject().put("marks", 2).put("code", "M2").put("for", "energy").put("final", false))
            .put(JSONObject().put("marks", 1).put("code", "A1").put("for", "9.9 m/s").put("final", true)))))
        "Copy what the student wrote" in body -> JSONObject().put("lines", JSONArray().put(line("1(a)", "v^2 = 2gh")).put(line("", speed, true)).put(line("1(b)", "Drag grows with speed")).put(line("unclear", "scribble")))
        "Work out the final answer" in body -> JSONObject().put("answers", JSONArray().put(JSONObject().put("question", "1(a)").put("answer", "9.9 m/s")))
        "Mark these exam answers" in body -> JSONObject().put("marked", JSONArray().apply {
            if (marks("1.a")) put(JSONObject().put("question", "1(a)").put("comment", "Check the root.").put("points", JSONArray().put(p(2, true, 1, point = 1)).put(p(1, true, 2, final = true, point = 2))))
            if (marks("1.b")) put(JSONObject().put("question", "1(b)").put("comment", "Say which way it acts.").put("points", JSONArray().put(p(1, true)).put(p(1, false, 0)))) })
        "asks for a hint" in body -> JSONObject().put("hint", "What becomes of its energy?")
        else -> JSONObject()
    }

    @Before fun phone() {
        Papers.forget(); File(c.filesDir, "papers").deleteRecursively(); Study.forget(); File(c.filesDir, "study").deleteRecursively()
        Papers.now = { time }; Papers.open = { _, u -> if (u.lastPathSegment == "bad") throw Papers.Trouble("Only photos and PDFs can be read here.") else (0 until (u.getQueryParameter("n") ?: "1").toInt()).map { ByteArray(20) { it.toByte() } } }
        c.getSharedPreferences("vault", Context.MODE_PRIVATE).edit().putString(SecretStore.GEMINI, "x").commit()
        @Suppress("UNCHECKED_CAST") (SecretStore::class.java.getDeclaredField("cache").apply { isAccessible = true }.get(null) as MutableMap<String, String>)[SecretStore.GEMINI] = "k-${System.nanoTime()}"
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val body = request.body.readUtf8(); gemini += body; hold?.await(20, TimeUnit.SECONDS)
                if (!up) return MockResponse().setResponseCode(401)
                return MockResponse().setBody(JSONObject().put("candidates", JSONArray().put(JSONObject().put("content", JSONObject().put("role", "model").put("parts", JSONArray().put(JSONObject().put("text", "```json\n${reply(body)}\n```")))))).toString())
            }
        }
        TextTalk.urlFor = { server.url("/$it").toString() }
        set(Hub, "connected", false)
    }

    @After fun tidy() { hold?.countDown(); until("quiet") { Papers.busy.isEmpty() }; Papers.forget(); Papers.now = System::currentTimeMillis; Study.forget(); TextTalk.urlFor = Gemini::textUrl; try { server.shutdown() } catch (e: Exception) { } }

    private fun until(what: String, ok: () -> Boolean) { var n = 0; while (!ok()) { shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(50)); Thread.sleep(5); if (++n > 1500) throw AssertionError("never happened: $what (${Papers.busy} ${Papers.trouble})") } }
    private fun settled() = until("done") { Papers.busy.isEmpty() }
    private fun file(name: String, n: Int = 1) = Uri.parse("content://files/$name?n=$n")
    private fun add(kind: String, n: Int = 1) { Papers.add(c, kind, listOf(file(kind, n))); settled() }
    private fun opened() { add("paper", 2); Papers.read(c); settled(); assertEquals(Papers.trouble, Papers.Stage.READY, Papers.current(c)!!.stage) }
    private fun ask(vararg a: Pair<String, Any>) = PhoneTools.run(c, Papers.TOOL, JSONObject(a.toMap()))
    private fun JSONObject.say() = getString("text")
    private fun minutes(m: Int) { time += m * 60_000L }
    private fun topics() = Study.use(c) { b -> b.list().associate { it.getString("topic") to it } }
    private fun notes() = shadowOf(c.getSystemService(NotificationManager::class.java)).allNotifications.map { it.extras.getCharSequence("android.title").toString() }
    private fun nextAlarm() = shadowOf(c.getSystemService(AlarmManager::class.java)).scheduledAlarms.map { it.triggerAtTime }

    @Test fun aWholePaper() {
        opened(); val s = Papers.current(c)!!
        assertEquals(60, s.minutes); assertEquals(8.0, s.paper!!.total, 0.0); assertEquals("the answers on page 2 stay hidden", 1, Papers.shown(c).size)
        assertTrue(PaperRules.warnings(s.paper!!).single().contains("aren't shown until you hand in")); assertEquals("", Papers.note(c))
        assertTrue(ask("action" to "begin").say().contains("60 minutes")); assertTrue(Papers.on); assertTrue("PRACTICE PAPER" in Solo.instructions(c, spoken = true))
        assertEquals(listOf(time + 30 * 60_000), nextAlarm()); minutes(12); assertTrue(ask("action" to "time").say(), "48 minutes left. At an even pace: question 1(a)" in ask("action" to "time").say())
        assertTrue(ask("action" to "hint", "question" to "1").say().contains("1(a), 1(b)")); assertTrue(ask("action" to "hint", "question" to "1a").say().contains("What becomes of its energy?"))
        assertFalse("the mark scheme isn't read before", gemini.any { "each mark is given for" in it })
        minutes(28); ask("action" to "hand_in"); assertEquals(Papers.Stage.DONE, s.stage); minutes(500); assertEquals(40 * 60_000L, s.used(time)); assertTrue(nextAlarm().isEmpty() && notes().isEmpty())
        Papers.mark(c); settled(); assertTrue(Papers.trouble, "Add a photo" in Papers.trouble)
        add("work"); Papers.mark(c); settled(); assertEquals("", Papers.trouble); assertNull(Papers.current(c))
        val o = Papers.olds(c).single(); assertEquals(Papers.last, o.id); assertEquals(40, o.used); assertTrue(o.scheme); assertFalse("nothing to work out with the answer in the scheme", gemini.any { "Work out the final answer" in it })
        assertEquals(listOf(3.0, 1.0, 0.0), o.results.values.map { it.got }); assertEquals("4 of 8", "${PaperRules.n(o.total.got)} of ${PaperRules.n(o.total.of)}"); assertEquals("blank", o.results["2"]!!.status)
        assertEquals("free fall was with a hint, forces weren't reached", listOf("Free fall", "Air resistance"), o.weak()); assertEquals(setOf("Free fall", "Air resistance"), topics().keys); assertEquals("Physics papers", topics()["Free fall"]!!.getString("file"))
        assertTrue("the photos are gone", File(c.filesDir, "papers/now").listFiles().isNullOrEmpty())
        val say = ask("action" to "results").say(); assertTrue(say, "Mechanics 2023" in say && "4 of 8" in say && "with the mark scheme" in say); val one = ask("action" to "results", "question" to "1b").say(); assertTrue(one, "Drag grows with speed" in one && "1 of 2" in one)
    }

    @Test fun theClockSurvivesTheAppBeingClosed() {
        opened(); Papers.begin(c); minutes(20); Papers.pause(c, true); minutes(15); Papers.pause(c, false); assertEquals(40 * 60_000L, Papers.current(c)!!.left(time))
        val id = Papers.current(c)!!.id; Papers.forget(); assertFalse(Papers.on); minutes(12); Papers.back(c); val s = Papers.current(c)!!; assertEquals(id, s.id); assertTrue(Papers.on)
        assertEquals(28 * 60_000L, s.left(time)); assertEquals("half was missed while it was closed: now", listOf(time), nextAlarm())
        Papers.onAlarm(c); assertTrue("${notes()}", "Half of the time is gone." in notes()); assertEquals(listOf(time + 18 * 60_000), nextAlarm()); Papers.onAlarm(c); assertEquals("not twice", setOf("half"), s.told.toSet())
        minutes(18); Papers.onAlarm(c); assertTrue("${notes()}", "10 minutes left." in notes()); minutes(10); Papers.onAlarm(c); assertTrue("${notes()}", "Time is up." in notes()); assertTrue(nextAlarm().isEmpty())
        minutes(3); assertTrue("Time is up, by 3 minutes" in ask("action" to "time").say()); Papers.drop(c); assertTrue(notes().isEmpty()); assertFalse(Papers.on); assertTrue(ask("action" to "time").getString("status") == "failed")
    }

    @Test fun withoutASchemeTheAnswerIsWorkedOutTwice() {
        add("paper"); Papers.read(c); settled(); Papers.handIn(c); speed = "v = 98 m/s"
        Papers.type(c, mapOf("1.a" to "v^2 = 2gh\nv = 98 m/s", "1.b" to "", "2" to "two arrows")); marks = { it == "1.a" }
        File(c.filesDir, "papers/now/state.json").let { it.writeText(it.readText().replace("\"scheme_pages\":[2]", "\"scheme_pages\":[]")) }; Papers.forget()
        assertEquals("typed answers are kept", "two arrows", Papers.current(c)!!.typed["2"])
        Papers.mark(c); settled(); assertEquals("", Papers.trouble); val o = Papers.olds(c).single()
        assertEquals(2, gemini.count { "Work out the final answer" in it }); assertFalse("not told what the student wrote", gemini.filter { "Work out the final answer" in it }.any { "98" in it }); assertFalse(gemini.any { "Copy what the student wrote" in it })
        val r = o.results["1.a"]!!; assertEquals("9.9 m/s", r.answer); assertEquals(listOf(2.0, 0.0, 3.0), r.all()); assertEquals("unmarked", o.results["2"]!!.status); assertEquals("blank", o.results["1.b"]!!.status); assertEquals(-1, o.used); assertFalse(o.scheme)
        assertEquals("the one that got no marks was asked about again", 2, gemini.count { "Mark these exam answers" in it }); assertEquals(setOf("Free fall", "Air resistance"), topics().keys)
    }

    @Test fun whenGeminiCantNothingIsLost() {
        up = false; add("paper", 2); Papers.read(c); settled(); assertTrue(Papers.trouble, "key" in Papers.trouble); assertEquals(Papers.Stage.NEW, Papers.current(c)!!.stage); assertEquals(2, Papers.pages(c, "paper").size)
        up = true; Papers.read(c); settled(); Papers.handIn(c); add("work", 2); up = false; Papers.mark(c); settled(); assertTrue(Papers.trouble, "key" in Papers.trouble); assertEquals(Papers.Stage.DONE, Papers.current(c)!!.stage); assertEquals(2, Papers.pages(c, "work").size)
        up = true; marks = { false }; Papers.mark(c); settled(); assertTrue(Papers.trouble, "didn't work" in Papers.trouble); assertTrue(Papers.olds(c).isEmpty()); val read = gemini.count { "Copy what the student wrote" in it }
        marks = { true }; Papers.mark(c); settled(); assertEquals(1, Papers.olds(c).size); assertEquals("not read again", read, gemini.count { "Copy what the student wrote" in it })
        Papers.add(c, "paper", listOf(file("bad"))); settled(); assertEquals("Only photos and PDFs can be read here.", Papers.trouble); add("paper", 30); Papers.add(c, "paper", listOf(file("paper", 11))); settled(); assertTrue("40 pages" in Papers.trouble); assertEquals(30, Papers.pages(c, "paper").size)
    }

    @Test fun oneThatWasPutAwayNeverComesBack() {
        add("paper", 2); hold = CountDownLatch(1); Papers.read(c); until("asked") { gemini.isNotEmpty() }; Papers.drop(c); hold!!.countDown(); Thread.sleep(300); shadowOf(Looper.getMainLooper()).idle()
        assertNull(Papers.current(c)); assertEquals("", Papers.trouble); Papers.forget(); assertNull(Papers.current(c)); assertTrue(Papers.pages(c, "paper").isEmpty())
    }

    @Test fun inStepWithThePc() {
        opened(); Papers.begin(c); minutes(30); Papers.handIn(c); add("work"); Papers.mark(c); settled()
        val sent = JSONObject(PhoneMemory.message(c)).getJSONObject("study"); val row = sent.getJSONArray("papers").getJSONObject(0)
        assertEquals("Mechanics 2023", row.getString("title")); assertEquals(4.0, row.getDouble("got"), 0.0); assertEquals(30, row.getInt("used")); assertEquals(3, row.getJSONArray("questions").length()); assertFalse("no question and no answer", "Drag grows" in sent.toString() || "falls 5 m" in sent.toString())
        fun pc(ack: JSONArray?) = PhoneMemory.onPc(c, JSONObject().put("memory", JSONObject()).put("study", JSONObject().put("topics", JSONArray())).put("study_ack", 0).put("paper_ack", ack))
        pc(null); assertEquals("a PC that says nothing about it", 1, Papers.unsent(c).length())
        val o = Papers.olds(c).single(); Papers.settle(c, o, "1.b", 2.0); pc(JSONArray().put(JSONArray().put(o.id).put(1))); assertEquals("changed since", 5.0, Papers.unsent(c).getJSONObject(0).getDouble("got"), 0.0)
        assertEquals(1, topics()["Air resistance"]!!.getInt("right")); assertEquals(0, topics()["Air resistance"]!!.getInt("partly"))
        pc(JSONArray().put(JSONArray().put(o.id).put(2))); assertEquals(0, Papers.unsent(c).length()); Papers.forget(); assertEquals(5.0, Papers.olds(c).single().total.got, 0.0)
        assertFalse(Papers.remove(c, "../../memory")); assertTrue(Papers.remove(c, o.id)); assertTrue(Papers.olds(c).isEmpty())
    }

    // ── on screen ────────────────────────────────────────────────────────────

    private fun views(v: View): List<View> = listOf(v) + if (v is ViewGroup) (0 until v.childCount).flatMap { views(v.getChildAt(it)) } else emptyList()
    private fun PaperActivity.all() = views(window.decorView)
    private fun PaperActivity.shows(s: String) = all().any { it is TextView && s in it.text }
    private fun PaperActivity.press(s: String, n: Int = 0) = all().filter { it is HudButton && it.text.toString() == s.uppercase() }[n].performClick()
    private fun PaperActivity.picked(vararg u: Uri) { val i = shadowOf(this).nextStartedActivityForResult; assertEquals(Intent.ACTION_OPEN_DOCUMENT, i.intent.action)
        shadowOf(this).receiveResult(i.intent, android.app.Activity.RESULT_OK, Intent().setData(u[0])) }

    @Test fun onScreen() {
        val a = Robolectric.buildActivity(PaperActivity::class.java).setup(); val p = a.get(); until("the start") { p.shows("Take a photo of each page") }
        p.press("Choose files"); p.picked(file("paper", 2)); until("two pages") { p.shows("2 pages") }; p.press("Read it"); until("read") { p.shows("3 questions, 8 marks · Physics") }
        p.press("+5"); assertEquals(65, Papers.current(c)!!.minutes); until("redrawn") { p.shows("65 minutes") }; p.press("Start the clock"); until("the clock") { p.shows("1:05:00") }; assertTrue("${p.all().filterIsInstance<TextView>().map { it.text }}", p.shows("Page 1 of 1"))
        shadowOf(Looper.getMainLooper()).idle(); p.window.decorView.let { it.measure(View.MeasureSpec.makeMeasureSpec(1080, View.MeasureSpec.EXACTLY), View.MeasureSpec.makeMeasureSpec(2000, View.MeasureSpec.EXACTLY)); it.layout(0, 0, 1080, 2000) }
        p.all().filterIsInstance<android.widget.ImageView>().single().let { v -> assertEquals("the page fits the screen, whatever its size", v.layoutParams.width, v.width) }
        p.press("Hint"); p.press("1(a)"); until("a hint") { p.shows("What becomes of its energy?") }; minutes(5); until("ticking") { p.shows("1:00:00") }
        p.press("Pause"); until("paused") { p.shows("Paused") }; assertFalse("the questions are hidden", p.shows("Page 1 of 1")); p.press("Go on"); until("going") { p.shows("Page 1 of 1") }
        p.press("Hand in"); until("handed in") { p.shows("WHAT YOU WROTE") }; p.press("Type answers instead"); p.all().filterIsInstance<HudField>().first().setText("v^2 = 2gh\nv = 9.9 m/s"); a.pause(); assertEquals("kept when you leave", 1, Papers.current(c)!!.typed.size); a.resume()
        until("back") { p.shows("WHAT YOU WROTE") }; p.press("Mark it"); until("marked") { p.shows("3 OF 8") }; assertTrue(p.shows("Marked with the mark scheme.")); p.press("Look"); assertTrue(p.shows("1. v^2 = 2gh") && p.shows("Answer: 9.9 m/s") && p.shows("With a hint"))
        p.press("−1"); until("less") { p.shows("2 OF 8") }; p.press("Done"); until("the list") { p.shows("Marked papers".uppercase()) }; assertTrue(p.shows("2 of 8")); p.press("Delete"); assertEquals(1, Papers.olds(c).size); p.press("Tap again"); until("gone") { !p.shows("2 of 8") }; a.pause().stop().destroy()
    }

    @Test fun theCameraNeedsItsPermission() {
        val a = Robolectric.buildActivity(PaperActivity::class.java).setup(); val p = a.get(); until("the start") { p.shows("Take a photo of each page") }
        p.press("Take a photo"); assertFalse("not before it is allowed", shadowOf(p).nextStartedActivityForResult?.intent?.action == "android.media.action.IMAGE_CAPTURE"); p.onRequestPermissionsResult(1, arrayOf("x"), intArrayOf(-1)); assertTrue(p.shows("needs the camera permission"))
        shadowOf(c).grantPermissions(android.Manifest.permission.CAMERA); p.press("Take a photo"); val i = shadowOf(p).nextStartedActivityForResult.intent
        assertEquals(PaperShot.uri, @Suppress("DEPRECATION") i.getParcelableExtra("output")); PaperShot.file(c).writeText("x"); shadowOf(p).receiveResult(i, android.app.Activity.RESULT_OK, null); until("added") { p.shows("1 page") }; a.pause().stop().destroy()
    }
}
