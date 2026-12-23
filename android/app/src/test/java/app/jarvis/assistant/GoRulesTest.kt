package app.jarvis.assistant

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class GoRulesTest {
    private fun hit(s: String, on: Boolean = false, heard: Boolean = false) = GoRules.rule(s, on, heard)?.let { (it.args.getString("action") + " " + it.args.optString("how")).trim() }

    @Test fun starting() {
        mapOf("driving mode" to "start drive", "start driving mode" to "start drive", "i'm going for a run" to "start run", "i am off for a bike ride" to "start cycle",
            "i'm driving now" to "start drive", "on the move" to "start", "turn on hands-free mode" to "start", "start walking" to "start walk").forEach { (s, w) -> assertEquals(s, w, hit(s)) }
        listOf("i'm going for a run with asha tomorrow", "i ran", "how do i drive to jurong", "run", "driving", "start", "i'm walking the dog").forEach { assertNull(it, hit(it)) }
    }

    @Test fun ending() {
        assertEquals("stop", hit("stop driving mode")); assertEquals("stop", hit("i'm back", on = true)); assertEquals("stop", hit("i've arrived", on = true))
        assertNull(hit("i'm back")); assertNull(hit("stop", on = true)); assertNull(hit("i'm back at work tomorrow", on = true))
    }

    @Test fun messagesAndLeaving() {
        assertEquals("read", hit("read that again", on = true, heard = true)); assertEquals("read", hit("what did she say", on = true, heard = true))
        assertNull(hit("read that again", on = true)); assertNull(hit("what did she say"))
        assertEquals("leave", hit("when should i leave")); assertEquals("leave", hit("when do i have to go")); assertNull(hit("when should i leave my job"))
    }

    @Test fun aNoteIsNoLecture() {
        fun tool(s: String) = CommandRules.onPhone(s)?.tool
        assertEquals("note", tool("Take a note: buy milk")); assertEquals("on_the_move", tool("Driving mode"))
        listOf("Take notes of this lecture", "Take meeting notes", "Stop taking notes").forEach { assertEquals(it, "lecture_notes", tool(it)) }
    }

    @Test fun cars() {
        listOf("My VW", "Toyota Touch", "CAR MULTIMEDIA", "Uconnect 5").forEach { assertTrue(it, GoRules.isCar(it)) }
        listOf("WF-1000XM5", "Galaxy Buds2 Pro", "headphones", "Oscar's speaker").forEach { assertTrue(it, !GoRules.isCar(it)) }
    }

    @Test fun offering() {
        val h = 3_600_000L; val now = 100 * h
        fun o(on: Boolean = false, usable: Boolean = true, wifi: Boolean = false, car: Boolean = false, rule: String = GoRules.ASK, asked: Long = 0) = GoRules.offer(on, usable, wifi, car, rule, asked, now)
        assertEquals(GoRules.Do.OFFER, o()); assertEquals(GoRules.Do.NOTHING, o(wifi = true)); assertEquals(GoRules.Do.OFFER, o(wifi = true, car = true))
        assertEquals(GoRules.Do.NOTHING, o(asked = now - h)); assertEquals(GoRules.Do.OFFER, o(asked = now - 4 * h)); assertEquals(GoRules.Do.OFFER, o(asked = now + h))
        assertEquals(GoRules.Do.START, o(rule = GoRules.ALWAYS, asked = now - h)); assertEquals(GoRules.Do.NOTHING, o(rule = GoRules.NEVER, car = true))
        assertEquals(GoRules.Do.NOTHING, o(on = true, rule = GoRules.ALWAYS)); assertEquals(GoRules.Do.NOTHING, o(usable = false))
    }
}
