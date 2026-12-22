package app.jarvis.assistant

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class HomePageTest {
    private val base = "http://100.64.0.1:8000"

    @Test fun theTokenStaysOutOfTheRequest() {
        val u = HomePage.url("$base/", "abc")
        assertEquals("$base/home", u.substringBefore('#'))
        assertTrue(u.endsWith("&t=abc"))
    }

    @Test fun onlyTheHomePageLoadsHere() {
        assertTrue(HomePage.belongs(HomePage.url(base, "abc"), base))
        listOf("$base/", "$base/login?next=home", "$base/homes", "http://100.64.0.1:8000.evil.test/home", "https://evil.test/home")
            .forEach { assertFalse(it, HomePage.belongs(it, base)) }
    }

    @Test fun eventsAreWhatThePcReads() {
        // core/phone_events.py reads these names; "at" is in seconds.
        val ac = JSONObject(HomePage.acSent("temp_24", 1_700_000_000_500))
        assertEquals("phone_event", ac.getString("type"))
        assertEquals("ac_sent", ac.getString("event"))
        assertEquals("temp_24", ac.getString("command"))
        assertEquals(1_700_000_000L, ac.getLong("at"))
        val ir = JSONObject(HomePage.irSaved("tv", "power", "0000 006D"))
        assertEquals("ir_saved", ir.getString("event"))
        assertEquals("tv", ir.getString("device"))
        assertEquals("power", ir.getString("button"))
        assertEquals("0000 006D", ir.getString("code"))
    }
}
