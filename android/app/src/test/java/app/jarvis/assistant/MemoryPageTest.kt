package app.jarvis.assistant

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.ZoneId

/** The memory page: finding, where a fact came from, and corrections that hold until a PC has them. */
class MemoryPageTest {
    private val pc = """{"identity":{"city":{"value":"Singapore","updated":"2026-12-01","at":1796094000,"source":"auto","was":[{"value":"Delft","until":"2026-12-01"},{"value":"Chennai","until":"2024-01-01"}]}},
        "relationships":{"ayse_likes":{"value":"Pottery and tea","updated":"2026-12-20","source":"phone"}},"notes":{"bin_day":"Friday"},"forgotten":{"x":{"value":"hidden"}}}"""
    private fun book() = MemoryBook().apply { replace(JSONObject(pc)) }
    private fun MemoryBook.city() = all().first { it.key == "city" }

    @Test fun findsByEveryWordAndByOlderValues() {
        val all = book().all()
        assertEquals(listOf("ayse_likes", "city", "bin_day"), MemoryRules.find(all, "").map { it.key })
        assertEquals(listOf("city"), MemoryRules.find(all, "delf").map { it.key })
        assertEquals(listOf("ayse_likes"), MemoryRules.find(all, "Ayse pott").map { it.key })
        assertEquals(listOf("ayse_likes"), MemoryRules.find(all, "people").map { it.key })
        assertTrue(MemoryRules.find(all, "ayse nothing").isEmpty()); assertTrue(MemoryRules.find(all, "hidden").isEmpty())
    }

    @Test fun saysWhereAFactCameFrom() {
        val b = book()
        assertEquals("Picked up from a conversation, 1 Dec 2026 at 11:00", MemoryRules.origin(b.city(), ZoneId.of("Asia/Singapore")))
        assertEquals("You told the phone, 20 Dec 2026", MemoryRules.origin(b.all().first { it.key == "ayse_likes" }))
        assertEquals("You told Jarvis", MemoryRules.origin(b.all().first { it.key == "bin_day" }))
    }

    @Test fun aChangedFactKeepsItsHistoryAndAWrongOneDoesNot() {
        val b = book()
        assertTrue(b.correct(b.city(), " Utrecht ", false, "2026-12-22"))
        assertEquals("Utrecht", b.city().value); assertEquals(listOf("Singapore", "Delft", "Chennai"), b.city().earlier.map { it.value })
        assertTrue(b.city().waiting)
        assertTrue(b.correct(b.city(), "Leiden", true, "2026-12-22"))
        assertEquals(listOf("Singapore", "Delft", "Chennai"), b.city().earlier.map { it.value })
        assertEquals("Utrecht", b.outbox.getJSONObject(1).getString("old")); assertFalse(b.outbox.getJSONObject(0).has("old"))
        assertFalse(b.correct(b.city(), "Leiden", true, "2026-12-22")); assertFalse(b.correct(b.city(), " ", false, "2026-12-22"))
        b.replace(JSONObject(pc))                                       // the PC hasn't heard either yet
        assertEquals("Leiden", b.city().value); assertEquals(listOf("Singapore", "Delft", "Chennai"), b.city().earlier.map { it.value })
        val note = b.all().first { it.key == "bin_day" }                // an old entry that is only a word
        b.correct(note, "Monday", false, "2026-12-22")
        assertEquals("Friday", b.all().first { it.key == "bin_day" }.earlier.single().value)
    }

    @Test fun forgettingHoldsUntilAPcHasIt() {
        val b = book()
        b.forgetEarlier(b.city(), "Delft")
        assertEquals(listOf("Chennai"), b.city().earlier.map { it.value })
        b.replaceFromCopy(JSONObject(pc)); assertEquals(listOf("Chennai"), b.city().earlier.map { it.value })
        b.forget(b.city(), lines = true)
        val c = b.outbox.getJSONObject(1)
        assertEquals("Singapore", c.getString("old")); assertTrue(c.getBoolean("lines"))
        val back = MemoryBook.fromJson(b.toJson())
        back.replace(JSONObject(pc)); assertNull(back.all().firstOrNull { it.key == "city" })
        back.acknowledged(2); assertEquals(0, back.waiting)
        back.replaceFromCopy(JSONObject(pc)); assertNull(back.all().firstOrNull { it.key == "city" })     // the sync copy is hours behind
        back.acknowledged(2, now = System.currentTimeMillis() + 3 * 86_400_000L); assertEquals(0, back.heard.length())
    }
}
