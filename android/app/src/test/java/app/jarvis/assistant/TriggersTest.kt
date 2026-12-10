package app.jarvis.assistant

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDateTime
import java.time.ZoneOffset

class TriggersTest {
    private fun time(s: String) = Triggers.parseWhen(s) as Triggers.When.Time
    private fun place(s: String) = Triggers.parseWhen(s) as Triggers.When.Place

    @Test fun readsTimes() {
        assertEquals(Triggers.When.Time(7, 30, Triggers.EVERY_DAY), time("07:30"))
        assertEquals(Triggers.When.Time(19, 0, Triggers.EVERY_DAY), time("7pm"))
        assertEquals(Triggers.When.Time(0, 15, Triggers.EVERY_DAY), time("12:15 am"))
        assertEquals(Triggers.When.Time(7, 0, Triggers.WEEKDAYS), time("weekdays 7am"))
        assertEquals(Triggers.When.Time(10, 0, Triggers.WEEKENDS), time("weekends at 10"))
        assertEquals(Triggers.When.Time(18, 0, 0b10101), time("mon wed fri 18:00"))
        assertEquals(Triggers.When.Time(22, 30, Triggers.EVERY_DAY), time("daily 22:30"))
        assertEquals(1 shl 1, time("tuesday 9:00").days)
    }

    @Test fun readsPlaces() {
        assertEquals(Triggers.When.Place(true, "home"), place("arrive home"))
        assertEquals(Triggers.When.Place(true, "home"), place("when I get home"))
        assertEquals(Triggers.When.Place(false, "work"), place("leave work"))
        assertEquals(Triggers.When.Place(true, "gym"), place("get to the gym"))
        assertEquals(Triggers.When.Place(false, "home"), place("when I leave my home"))
    }

    @Test fun rejectsNonsense() {
        assertNull(Triggers.parseWhen(""))
        assertNull(Triggers.parseWhen("sometime"))
        assertNull(Triggers.parseWhen("25:00"))
    }

    @Test fun localActions() {
        assertEquals("local:digest", Triggers.parseAction("Digest"))
        assertEquals("local:dnd_on", Triggers.parseAction("dnd on"))
        assertEquals("Turn the AC on", Triggers.parseAction("Turn the AC on"))
    }

    @Test fun nextFireSkipsDaysAndPastTimes() {
        val z = ZoneOffset.UTC
        val r = Triggers.Rule("a", Triggers.TIME, "x", 7, 30, Triggers.WEEKDAYS)
        // Friday 2026-12-11 08:00 → next is Monday 2026-12-14 07:30
        val next = Triggers.nextFire(r, LocalDateTime.of(2026, 12, 11, 8, 0), z)
        assertEquals(LocalDateTime.of(2026, 12, 14, 7, 30).toInstant(z).toEpochMilli(), next)
        // same day, still ahead
        val today = Triggers.nextFire(r, LocalDateTime.of(2026, 12, 10, 6, 0), z)
        assertEquals(LocalDateTime.of(2026, 12, 10, 7, 30).toInstant(z).toEpochMilli(), today)
    }

    @Test fun jsonRoundTrip() {
        val rules = listOf(Triggers.Rule("a", Triggers.TIME, "Show me my day", 7, 30, Triggers.WEEKDAYS),
            Triggers.Rule("b", Triggers.ARRIVE, "Turn the AC on", place = "home", lat = 1.3, lon = 103.8, enabled = false))
        assertEquals(rules, Triggers.fromJson(Triggers.toJson(rules)))
        assertTrue(Triggers.fromJson("not json").isEmpty())
        assertEquals("WEEKDAYS 07:30", Triggers.describe(rules[0]))
        assertEquals("ARRIVE · HOME", Triggers.describe(rules[1]))
    }
}
