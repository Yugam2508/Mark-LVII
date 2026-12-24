package app.jarvis.assistant

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.time.LocalDate
import java.time.MonthDay

/** What the phone knows about people: the PC's cards (memory/people_cases.json), and staying in step with the PCs. */
class PeopleBookTest {
    private val shared = JSONObject(File("../../memory/people_cases.json").readText())
    private val today = LocalDate.parse(shared.getString("today"))
    private val facts = shared.getJSONObject("facts")

    private fun fromPc(records: JSONObject = shared.getJSONObject("records")) = JSONObject().put("records", records).put("lines", shared.getJSONArray("lines")).put("open", shared.getJSONArray("open"))
    private fun book() = PeopleBook().apply { replace(JSONObject(fromPc().toString())) }
    private fun strings(o: JSONObject, k: String) = o.optJSONArray(k)?.let { a -> (0 until a.length()).map { a.getString(it) } }.orEmpty()
    private fun PeopleBook.about(n: String) = card(n, facts, today)
    private fun PeopleBook.again() = PeopleBook.fromJson(toJson())
    private fun notes(b: PeopleBook, key: String) = b.records.getJSONObject(key).getJSONArray("notes").let { a -> (0 until a.length()).map { a.getJSONObject(it).getString("text") } }
    private fun copy(records: JSONObject, at: Long, vararg more: Pair<String, JSONObject>) = JSONObject().put("people", JSONObject().put("ready:desk", JSONObject().put("value", "ready")).apply {
        records.keys().forEach { put(it, JSONObject().put("value", "-").put("at", at).put("data", records.getJSONObject(it))) } }).put("relationships", facts.getJSONObject("relationships"))
        .apply { more.forEach { put(it.first, it.second) } }

    @Test fun theSameCardsAsThePc() {
        val cards = shared.getJSONArray("cards"); val b = book().again()
        for (i in 0 until cards.length()) {
            val want = cards.getJSONObject(i); val got = b.about(want.getString("ask"))
            assertEquals(strings(want, "which"), got.which)
            if (got.which.isNotEmpty()) continue
            assertEquals(want.getString("name"), got.name)
            assertEquals(strings(want, "how").sorted(), got.how.sorted()); assertEquals(strings(want, "know").sorted(), got.know.sorted())
            assertEquals(strings(want, "last"), got.last); assertEquals(strings(want, "yours"), got.yours); assertEquals(strings(want, "theirs"), got.theirs)
            assertEquals(strings(want, "dates"), got.dates); assertEquals(strings(want, "gifts"), got.gifts)
        }
        assertTrue(b.about("Zoe").empty)
    }

    @Test fun whatIsComingUp() {
        val b = book()
        val o = b.overview(today)
        assertTrue(o, o.contains("Ayse's birthday") && o.contains("Dev: pay him (4 days late)") && o.contains("Priya, Prof. Mehta") && !o.contains("book the hut"))
        assertEquals(listOf("Ayse's birthday — Fri 25 Dec (tomorrow)", "You promised Dev: pay him (4 days late)"), b.forDay(today, today))
        assertEquals("", PeopleBook().overview(today))
    }

    @Test fun whatTheUserTells() {
        val b = PeopleBook()
        assertEquals("You promised Priya: the tent (tomorrow)", b.promise("Priya", "the tent", today.plusDays(1), true, today))
        b.promise("Priya", "the map", null, false, today)
        assertEquals(2, b.promises("Priya", "").size); assertEquals(1, b.promises("", "tents").size); assertTrue(b.promises("Dev", "").isEmpty())
        b.close(b.promises("Priya", "map")[0].first, true, today)
        assertEquals("Priya's birthday — Sun 14 Mar (in 80 days)", b.date("Priya", "bday", MonthDay.of(3, 14), null, "", today))
        assertEquals("Priya's birthday — Sun 14 Mar (in 80 days, turns 28)", b.date("priya", "", MonthDay.of(3, 14), 1999, "hates coriander", today))
        b.gift("Priya", "a film camera", false, today); assertEquals("a film camera", b.gift("Priya", "the camera", true, today))
        b.talked("Priya", today.minusDays(1), "her exam", today); b.talked("Priya", today.minusDays(3), "", today)
        val c = b.again().about("Priya")
        assertEquals(listOf("the tent (tomorrow)"), c.yours); assertTrue(c.theirs.isEmpty()); assertEquals(1, c.dates.size)
        assertEquals(listOf("already given: a film camera ($today)"), c.gifts); assertEquals("2026-12-23 (yesterday): you caught up: her exam", c.last[0]); assertEquals(1, c.last.size)
        assertEquals("every week", b.keepInTouch("Priya", 7, "from climbing", today)); assertTrue("from climbing" in b.about("Priya").how)
        b.keepInTouch("Priya", 0, "", today); assertEquals(listOf("her exam"), notes(b, "touch:priya"))
    }

    @Test fun changesWaitForAPcAndSurviveItsAnswers() {
        val b = book()
        b.talked("Priya", today, "on the phone", today); b.gift("Priya", "a mug", false, today)
        val sent = b.outbox.length(); assertEquals(2, sent)
        // An answer to something older: the PC hasn't heard, and has a note of its own meanwhile.
        val pc = JSONObject(shared.getJSONObject("records").toString())
        pc.getJSONObject("touch:priya").getJSONArray("notes").put(JSONObject().put("date", "2026-12-22").put("text", "on the PC"))
        val c = b.again(); c.replace(fromPc(pc))
        assertEquals(listOf("moving to Berlin", "nervous about her exam", "on the PC", "on the phone"), notes(c, "touch:priya")); assertTrue("a mug" in c.about("Priya").gifts)
        // Heard. An encrypted copy from before that doesn't take it away again, a newer one counts.
        c.acknowledged(c.nextId - 1); assertEquals(0, c.outbox.length())
        val then = System.currentTimeMillis() / 1000
        c.replaceFromCopy(copy(pc, then - 5000)); assertEquals("on the phone", notes(c, "touch:priya").last()); assertTrue("a mug" in c.about("Priya").gifts)
        val newer = JSONObject(pc.toString()).apply { getJSONObject("touch:priya").put("notes", JSONArray()) }
        c.replaceFromCopy(copy(newer, then + 5000)); assertTrue(notes(c, "touch:priya").isEmpty())
        // Days later nothing is guarded any more.
        c.replaceFromCopy(copy(pc, then - 5000), System.currentTimeMillis() + 3 * 86_400_000L); assertFalse("a mug" in c.about("Priya").gifts)
    }

    @Test fun aRecordRemovedOnThePcStaysRemoved() {
        val b = book(); b.talked("Priya", today, "late news", today)
        val pc = JSONObject(shared.getJSONObject("records").toString()).apply { remove("touch:priya") }
        b.replace(fromPc(pc)); assertFalse(b.records.has("touch:priya"))
    }

    @Test fun aCopyWithoutTheListsTakesNothingAway() {
        val b = book()
        b.replaceFromCopy(copy(JSONObject(), 1)); assertEquals(listOf("lend her the tent (tomorrow)"), b.about("Priya").yours)
    }

    @Test fun onlyTheEncryptedCopy() {
        val b = PeopleBook()
        val day = JSONObject().put("value", "talked").put("day", "2026-12-21").put("device", "desk").put("highlights", JSONArray(listOf("Priya passed her exam", "Buy milk", "how old is Priya?")))
        val task = JSONObject().put("value", "email Priya the photos").put("line", "").put("said", "2026-12-23").put("status", "open")
        b.replaceFromCopy(copy(shared.getJSONObject("records"), 1, "episodes" to JSONObject().put("2026-12-21@desk", day), "followups" to JSONObject().put("a", task).put("b", JSONObject(task.toString()).put("status", "done").put("value", "old Priya thing"))))
        val c = b.about("Priya")
        assertEquals("2026-12-21 (on Monday): you said: Priya passed her exam", c.last[0]); assertEquals(listOf("lend her the tent (tomorrow)", "email Priya the photos (you said so yesterday)"), c.yours)
        assertEquals(1, b.lines.length())
    }

    @Test fun forgettingAPersonTakesEverythingAway() {
        val b = book(); b.promise("Dev", "ask Priya for the map", null, true, today); b.talked("Priya", today, "secret", today); b.talked("Dev", today, "Priya and the hut", today); b.promise("Dev", "call", null, true, today)
        assertTrue(b.mentions("Priya") > 5)
        b.forget("Priya")
        assertEquals("forget", b.outbox.getJSONObject(b.outbox.length() - 1).getString("op"))
        val left = b.toJson().replace("\"name\":\"Priya\"", "").replace("Priyanka", "")
        assertFalse(left, left.contains("Priya", true)); assertEquals(0, b.mentions("Priya")); assertTrue("call" in b.about("Dev").yours && b.about("Dev").last.isNotEmpty())
        // The PC's answer from before it heard, and an old copy, don't bring them back.
        b.replace(fromPc()); assertEquals(0, b.mentions("Priya")); b.acknowledged(b.nextId - 1)
        b.replaceFromCopy(copy(shared.getJSONObject("records"), 1)); assertEquals(0, b.mentions("Priya"))
    }

    @Test fun somethingForgottenOnAPcLeavesThePhoneWithTheNextCopy() {
        val b = book(); assertTrue(b.about("Priya").last.any { "Krabi" in it })
        val stone = JSONObject().put("x", JSONObject().put("value", "1").put("at", System.currentTimeMillis() / 1000 + 5))
        b.replaceFromCopy(copy(shared.getJSONObject("records"), 1, "forgotten" to stone)); assertTrue(b.about("Priya").last.none { "Krabi" in it })
    }
}
