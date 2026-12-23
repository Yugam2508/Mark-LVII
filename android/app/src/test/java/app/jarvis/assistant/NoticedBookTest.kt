package app.jarvis.assistant

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.time.LocalDateTime

/** The counting, on the cases it shares with the PC (core/patterns_cases.json), and what may become an automation. */
class NoticedBookTest {
    private val shared = JSONObject(File("../../core/patterns_cases.json").readText())
    private fun o(vararg p: Pair<String, Any>) = JSONObject(p.toMap())
    private fun list(a: JSONArray) = (0 until a.length()).map { a.get(it) }
    private val night = LocalDateTime.of(2026, 11, 2, 23, 0)
    private val ac = NoticedBook.step("remote", JSONObject().put("device", "ac").put("button", "on"))!!
    private fun week(b: NoticedBook = NoticedBook(), s: NoticedBook.Step = ac) = b.apply { (0L..8L).forEach { asked(s, night.plusDays(it)) } }
    private val then = night.plusDays(9).withHour(12)

    @Test fun findsWhatThePcFinds() {
        val cases = shared.getJSONArray("cases")
        assertTrue(cases.length() > 20)
        for (n in 0 until cases.length()) {
            val c = cases.getJSONObject(n)
            val b = NoticedBook()
            // All of them, as they are in a file: what is turned down is judged when looking, too.
            list(c.getJSONArray("asks")).forEach { (it as JSONArray).let { a -> b.asked(NoticedBook.Step(a.getString(1), "x", JSONObject()), LocalDateTime.parse(a.getString(0))) } }
            b.share(c.getJSONObject("settled"))
            val got = b.groups(LocalDateTime.parse(c.getString("now"))).map { g -> listOf(g.steps.map { it.text }, g.at, g.days.sorted(), g.why(), g.offered) }
            val want = list(c.getJSONArray("groups")).map { (it as JSONObject).let { g -> listOf(list(g.getJSONArray("what")), g.getString("at"), list(g.getJSONArray("days")), g.getString("why"), g.getBoolean("offered")) } }
            assertEquals(c.getString("name"), want, got)
        }
        shared.getJSONObject("marks").let { m -> m.keys().forEach { assertEquals(it, m.getString(it), NoticedBook.mark(NoticedBook.key(it))) } }
    }

    @Test fun onlyHarmlessThingsBecomeSteps() {
        for ((tool, a) in listOf("call" to o("who" to "Sam"), "text" to o("who" to "Sam", "message" to "hi"), "open_url" to o("url" to "https://x.y"), "forget" to o("what" to "all"),
            "open_app" to o("name" to "https://x.y"), "remote" to o("device" to "ac", "button" to "power"), "remote" to o("device" to "tv", "button" to "volume_up"), "leave_for_pc" to o("command" to "delete it")))
            assertNull(tool, NoticedBook.step(tool, a))
        // Whatever is written into an automation, it is checked again when it goes off.
        val evil = NoticedBook.DO + """[{"tool":"text","args":{"who":"Sam","message":"hi"}},{"tool":"dnd","args":{"on":true}}]"""
        assertEquals(listOf("phone do not disturb on"), NoticedBook.steps(evil).map { it.text })
        assertTrue(NoticedBook.steps("do:not json").isEmpty())
    }

    @Test fun anAutomationShowsItsWordsAndNotItsInside() {
        val a = NoticedBook.action(listOf(ac, NoticedBook.step("open_app", o("name" to "Spotify"))!!))
        assertEquals("AC on, open Spotify", Triggers.describeAction(a)); assertEquals(a, Triggers.parseAction(a))
        val r = Triggers.Rule("t1", Triggers.TIME, a, 23, 0)
        assertEquals("AC on, open Spotify", Triggers.listJson(listOf(r)).getJSONObject(0).getString("do"))
        assertEquals(listOf(r), Triggers.fromJson(Triggers.toJson(listOf(r))))
    }

    @Test fun notesOutliveTheAppAndSharingTellsNothingOfThem() {
        val b = NoticedBook(week().toJson()); val g = b.groups(then).single()
        assertEquals("AC on", g.what)
        b.settle(g, forget = false)
        assertEquals(1, b.settled.length()); assertFalse("AC" in b.settled.toString()); assertTrue(NoticedBook(b.toJson()).groups(then).single().offered)
        assertNull(b.next(then, 0))
    }

    @Test fun turnedDownElsewhereIsNeverNotedAgain() {
        val b = week(); b.settle(b.groups(then).single(), forget = true)
        assertEquals(0, b.size)
        val other = NoticedBook(); assertTrue(other.share(b.settled)); assertFalse(other.share(b.settled))
        assertFalse(other.asked(ac, night)); assertTrue(other.asked(ac, night.withHour(8)))
        val k = b.settled.keys().next()                                     // an offer doesn't undo a no
        other.share(o(k to "offered")); assertEquals("forgotten", other.settled.getString(k))
        assertFalse(other.share(o("AC on at 23:00" to "offered", "0123456789ab@5" to "whatever")))
    }

    @Test fun anAppHereIsNotTheSameAsOnThePc() {
        val s = NoticedBook.step("open_app", o("name" to "WhatsApp"))!!
        assertTrue(NoticedBook.mark(s.key) != NoticedBook.mark(NoticedBook.key("open WhatsApp")))
    }

    @Test fun oneOfferADay() {
        val b = week(); b.lastOffer = 1_000_000_000L
        assertNull(b.next(then, 1_000_000_000L + 19 * 3_600_000L)); assertEquals("AC on", b.next(then, 1_000_000_000L + 21 * 3_600_000L)?.what)
        assertNull(b.next(then, 1_000_000_000L + 21 * 3_600_000L) { true })
    }

    @Test fun thePlainSentences() {
        for ((t, want) in listOf("what have you noticed about me" to "list", "what did you notice" to "list", "stop noticing" to "off", "stop noticing what i ask for" to "off",
            "start noticing again" to "on", "forget everything you noticed" to "forget_all", "stop" to null, "what have you done" to null, "stop looking for my keys" to null)) assertEquals(t, want, NoticedBook.rule(t))
        assertEquals("noticed", CommandRules.onPhone("What have you noticed about me?")?.tool); assertEquals("off", CommandRules.onPhone("Stop noticing.")?.args?.getString("action"))
    }
}
