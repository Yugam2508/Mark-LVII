package app.jarvis.assistant

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import app.jarvis.assistant.RoutineBook.Companion.Verdict
import java.io.File
import java.time.LocalDateTime
import java.time.ZoneId

/** Home routines without a PC: what is due, who does it, and that nothing is ever done twice or the AC put on late. */
class RoutineBookTest {
    private val zone = ZoneId.of("Asia/Singapore")
    private fun t(s: String) = RoutineBook.millis(LocalDateTime.parse(s), zone)
    private val code = { a: JSONObject -> "${a.optString("device")}-${a.optString("button")}-code" }

    /** The PC's own timetable, checked there by core/home/_phone_clock_tests.py. */
    private fun table() = JSONObject(File("../../core/home/phone_clock_example.json").readText())
    private fun book(at: String = "2026-12-22T12:00") = RoutineBook().apply { update(table(), t(at)); looked = t(at) }
    private fun RoutineBook.due(at: String) = due(t(at), zone).map { it.key }

    @Test fun readsThePcsTimetable() {
        val b = book()
        assertEquals(listOf("routine:goodnight", "routine:paused", "plan:p1", "plan:p2", "ac:t1"), b.items.map { it.id })
        assertEquals(28800, b.offset)
        assertEquals(listOf("ir", "ir", "wait", "dnd", "say", "pc"), b.items[0].steps.map { it.act })
        assertEquals("temp_26", b.items[0].steps[0].ac)
        assertFalse(b.items[1].timed)
        assertTrue(b.items.drop(2).all { it.acOnly && it.timed })
        assertEquals(b.toJson(), RoutineBook(b.toJson()).toJson())
        assertTrue(RoutineBook("rubbish").items.isEmpty())
    }

    @Test fun findsWhatIsDue() {
        val b = book()
        assertEquals(emptyList<String>(), b.due("2026-12-22T23:29"))
        assertEquals(listOf("routine:goodnight@2026-12-22T23:30"), b.due("2026-12-22T23:30"))
        // Off overnight: Wednesday's AC off as well, oldest first.
        assertEquals(listOf("routine:goodnight@2026-12-22T23:30", "plan:p1@2026-12-23T07:00"), b.due("2026-12-23T08:00"))
        // Off for days: only the latest of each, and nothing more than a day old.
        assertEquals(listOf("routine:goodnight@2026-12-25T23:30"), b.due("2026-12-26T12:00"))
        b.looked = t("2026-12-23T08:00")
        assertEquals(emptyList<String>(), b.due("2026-12-23T08:01"))
        assertEquals(t("2026-12-23T14:15"), b.next(t("2026-12-23T08:01"), zone))
        assertEquals(t("2026-12-28T07:00"), b.items[2].next(LocalDateTime.parse("2026-12-25T07:00"))!!.let { RoutineBook.millis(it, zone) })   // not at the weekend
    }

    @Test fun aNewTimeCountsFromNow() {
        val b = book()
        val later = table().apply { getJSONArray("items").getJSONObject(0).put("at", "11:00") }
        b.update(later, t("2026-12-22T12:05"))
        assertEquals(emptyList<String>(), b.due("2026-12-22T12:06"))
        b.update(later, t("2026-12-22T20:00"))                          // the same again changes nothing
        assertEquals(listOf("plan:p1@2026-12-23T07:00", "routine:goodnight@2026-12-23T11:00"), b.due("2026-12-23T11:00"))
    }

    @Test fun oneRunIsNeverDoneByBoth() {
        val now = t("2026-12-22T23:30"); val key = "routine:goodnight@2026-12-22T23:30"
        val ac = RoutineBook.mark("ir_send", JSONObject().put("code", "xyz").put("ac", "temp_26").put("due", key))
        // The PC was first.
        val b = book(); val d = b.due(now, zone).single()
        assertNull(b.answer(key, ac, now, code))
        assertFalse(b.take(d, now)); assertEquals(emptyList<String>(), b.due("2026-12-22T23:31")); assertTrue(b.open().isEmpty())
        // The phone was first: also what it hasn't got to yet is answered, after a restart too.
        val p = book(); assertTrue(p.take(p.due(now, zone).single(), now)); assertFalse(p.take(d, now))
        val again = RoutineBook(p.toJson())
        for (x in listOf(p, again)) {
            assertNotNull(x.answer(key, ac, now, code))
            assertNotNull(x.answer(key, RoutineBook.mark("ir_send", JSONObject().put("code", "tv-power-code")), now, code))
            assertNotNull(x.answer(key, RoutineBook.mark("dnd", JSONObject().put("on", true)), now, code))
            assertNull(x.answer(key, RoutineBook.mark("dnd", JSONObject().put("on", false)), now, code))     // not in this run
            assertNull(x.answer("routine:goodnight@2026-12-23T23:30", ac, now, code))                         // another evening
        }
    }

    @Test fun carriesOnAfterAWaitAndNeverRepeatsAStep() {
        var b = book(); val now = t("2026-12-22T23:30")
        val key = b.due(now, zone).single().key; b.take(b.due(now, zone).single(), now)
        val (n, s) = b.step(key, now)!!; assertEquals(0, n)
        b = RoutineBook(b.toJson())                                     // killed while sending the first one
        val (m, tv) = b.step(key, now)!!; assertEquals(1, m)
        b.result(key, n, s, true, "", now); b.result(key, m, tv, false, "no such remote", now)
        assertNull(b.step(key, now))                                    // ten minutes' wait
        assertFalse(b.finished(key)); assertEquals(now + 600_000, b.next(now, zone))
        // What didn't work here, the PC may still do. What did, not.
        assertNull(b.answer(key, "ir:tv-power-code", now, code)); assertNotNull(b.answer(key, "ac:temp_26", now, code))
        assertEquals(listOf("dnd", "say", "pc"), generateSequence { b.step(key, now + 600_000)?.second?.act }.toList())
        assertTrue(b.finished(key))
        val r = b.report().getJSONObject(0)
        assertEquals(key, r.getString("due")); assertTrue(r.getBoolean("finished"))
        assertEquals("temp_26", r.getJSONArray("results").getJSONObject(0).getString("ac"))
        assertFalse(r.getJSONArray("results").getJSONObject(1).has("ac"))
    }

    @Test fun offDuringTheWait() {
        val b = book(); val now = t("2026-12-22T23:30"); val d = b.due(now, zone).single(); b.take(d, now)
        b.step(d.key, now); b.step(d.key, now); assertNull(b.step(d.key, now))
        assertNull(b.step(d.key, now + 3 * 3600_000)); assertTrue(b.finished(d.key))
        assertEquals(3, b.results(d.key).count { !it.getBoolean("ok") })
    }

    @Test fun byHandIsNotReported() {
        val b = book(); b.byHand(b.items[1], t("2026-12-22T13:00"))
        assertEquals(1, b.open().size); assertEquals(0, b.report().length())
    }

    @Test fun neverTheAcOnLate() {
        val (night, _, off) = book().items; val on = book().items.last()
        val at = t("2026-12-22T23:30"); val min = 60_000L; val h = 60 * min
        fun v(i: RoutineBook.Item, late: Long, acOff: Boolean? = false, changed: Long = 0, toggle: Boolean = false, newer: Boolean = false) =
            RoutineBook.verdict(i, late, at, acOff, changed, toggle, newer)
        assertEquals(Verdict.DO, v(on, 15 * min)); assertEquals(Verdict.DO, v(night, 15 * min))
        assertEquals(Verdict.MISS, v(on, 16 * min)); assertEquals(Verdict.MISS, v(night, 16 * min)); assertEquals(Verdict.MISS, v(on, 6 * h, acOff = null))
        // Only off is still sent, and not when that could turn it on or someone has used the AC since.
        assertEquals(Verdict.DO, v(off, 6 * h)); assertEquals(Verdict.DO, v(off, 6 * h, acOff = null)); assertEquals(Verdict.MISS, v(off, 13 * h))
        assertEquals(Verdict.MISS, v(off, 6 * h, toggle = true))
        assertEquals(Verdict.DROP, v(off, 6 * h, acOff = true)); assertEquals(Verdict.DROP, v(off, 6 * h, changed = at + 1)); assertEquals(Verdict.DROP, v(off, 6 * h, newer = true))
        assertEquals(Verdict.DROP, v(on, 5 * min, newer = true))
        assertEquals(Verdict.DO, v(on, 5_000, changed = at + 1))
    }

    @Test fun knowsHome() {
        val home = listOf("192.168.1.0/24", "10.0.")
        assertTrue(RoutineBook.atHome("192.168.1.77", home)); assertTrue(RoutineBook.atHome("10.0.3.4", home))
        assertFalse(RoutineBook.atHome("192.168.2.77", home)); assertFalse(RoutineBook.atHome("", home)); assertFalse(RoutineBook.atHome("rubbish", home))
        assertTrue(RoutineBook.atHome("172.16.5.1", listOf("172.16.0.0/12"))); assertFalse(RoutineBook.atHome("172.32.5.1", listOf("172.16.0.0/12")))
    }

    @Test fun findsByWords() {
        val b = book()
        for (s in listOf("goodnight", "Good night", "run the goodnight routine", "Goodnight!")) assertEquals(s, "routine:goodnight", b.find(s)?.id)
        assertNull(b.find("")); assertNull(b.find("breakfast")); assertNull(b.find("AC off"))
    }
}
