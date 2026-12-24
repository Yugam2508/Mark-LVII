package app.jarvis.assistant

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class FocusRulesTest {
    private fun rule(s: String, on: Boolean = true) = FocusRules.rule(s.lowercase(), s, on)?.args

    @Test fun theSentences() {
        assertEquals("status", rule("how long left")!!.getString("action"))
        assertEquals("status", rule("how much time do I have left in my focus session")!!.getString("action"))
        assertNull(rule("how long left", on = false))
        rule("let Mum, Ben and Aunty Mei through")!!.let { assertEquals(listOf("Mum", "Ben", "Aunty Mei"), FocusRules.names(it.get("people"))); assertEquals(false, it.getBoolean("always")) }
        assertTrue(rule("Always let my sister through", on = false)!!.getBoolean("always"))
        assertNull(rule("let Mum through", on = false)); assertNull(rule("let me through")); assertNull(rule("let everyone through"))
    }

    @Test fun theWords() {
        assertEquals("1 hour 30 minutes", FocusRules.length(90)); assertEquals("1 minute", FocusRules.length(1)); assertEquals("less than a minute", FocusRules.length(0))
        assertEquals("Mum, Ben and Asha", FocusRules.list(FocusRules.names("Mum, Ben and my Asha")))
        assertEquals(10, FocusRules.pause(50)); assertEquals(5, FocusRules.pause(25))
    }

    @Test fun aSessionIsReadBackAsItWasWritten() {
        val s = FocusRules.Session("a", 1000, 3_001_000, "essay", listOf("Mum"), byPc = true, quiet = true)
        assertEquals(s, FocusRules.Session.of(s.toJson().toString())); assertEquals(50, s.minutes)
        assertNull(FocusRules.Session.of("{broken")); assertNull(FocusRules.Session.of(null))
    }

    @Test fun onlyMessagesFromTheOnesNamed() {
        fun note(title: String, category: String = "msg", quiet: Boolean = false, hidden: Private.Kind? = null) = Missed.Note("k", "WhatsApp", title, "x", 0, category, quiet = quiet, hidden = hidden)
        val who = listOf("Mum", "Family")
        assertTrue(FocusRules.through(note("Mum"), who)); assertTrue(FocusRules.through(note("Ravi in Family"), who)); assertTrue(FocusRules.through(note("Mum (3 messages)"), who))
        listOf(note("Mumtaz"), note("Mum", "promo"), note("Mum", quiet = true), note("Mum", hidden = Private.Kind.BANK)).forEach { assertTrue(it.title, !FocusRules.through(it, who)) }
    }
}
