package app.jarvis.assistant

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneId

class WorldTimeTest {
    private val sg = ZoneId.of("Asia/Singapore")

    /** The PC's places (Gradle runs these tests in android/app). */
    private fun pc() = JSONObject(File("../../core/world_places.json").readText())

    @Test fun hasEveryPlaceThePcHas() {
        val d = pc(); val places = d.getJSONObject("places"); val names = d.getJSONObject("names")
        val pcPlaces = places.keys().asSequence().associateWith { places.getString(it) }
        val pcNames = names.keys().asSequence().associateWith { names.getString(it) }
        assertEquals(pcPlaces, WorldTime.PLACES)
        assertEquals(pcNames, WorldTime.NAMES)
        assertEquals(emptyList<String>(), pcPlaces.filter { (k, z) -> WorldTime.find(k)?.zone != z }.keys.toList())
    }

    @Test fun findsPlaces() {
        assertEquals("the UK", WorldTime.find("the UK time")!!.name)
        assertEquals("Asia/Kolkata", WorldTime.find("Mumbai's")!!.zone)
        assertEquals("America/Los_Angeles", WorldTime.find("pacific time")!!.zone)
        assertEquals("Atlantic/Reykjavik", WorldTime.find("Reykjavik")!!.zone)
        assertEquals("America/Sao_Paulo", WorldTime.find("São Paulo")!!.zone)
        assertNull(WorldTime.find("a mess")); assertNull(WorldTime.find(""))
        assertEquals("India", WorldTime.nameFor("Asia/Kolkata")); assertEquals("Reykjavik", WorldTime.nameFor("Atlantic/Reykjavik"))
    }

    @Test fun saysGapsAndSummerTime() {
        assertEquals(listOf("1 hour", "8 hours", "2 and a half hours", "half an hour", "5 hours 45 minutes", "45 minutes"),
            listOf(60, 480, -150, 30, 345, 45).map { WorldTime.gap(it) })
        val july = LocalDateTime.parse("2026-07-01T14:30")
        assertEquals("It's 7:30 AM in London, 7 hours behind.", WorldTime.timeIn(WorldTime.find("London")!!, july, sg))
        assertEquals("It's 4:30 PM in Sydney, 2 hours ahead.", WorldTime.timeIn(WorldTime.find("Sydney")!!, july, sg))
    }

    @Test fun answersTheToolLikeThePc() {
        val home = WorldTime.find("Singapore")
        val now = LocalDateTime.now()
        fun ask(vararg p: Pair<String, String>) = WorldTime.tool(JSONObject().apply { p.forEach { put(it.first, it.second) } }, now, sg, home)
        assertEquals("1 AM in Singapore is 10:30 PM the day before in Ahmedabad.",
            ask("action" to "convert", "time" to "01:00", "from" to "Singapore", "to" to "Ahmedabad", "date" to "2026-12-25").first)
        assertEquals("9 PM in Singapore is 3 PM in Zurich.", ask("action" to "convert", "time" to "9pm", "from" to "home", "to" to "Zurich", "date" to "2027-06-01").first)
        assertEquals("Home is Singapore (Asia/Singapore).", ask("action" to "home").first)
        val set = ask("action" to "home", "place" to "Ahmedabad")
        assertEquals("Home is Ahmedabad now (Asia/Kolkata)." to WorldTime.Place("Ahmedabad", "Asia/Kolkata"), set)
        assertTrue(ask("action" to "time", "place" to "Narnia").first.contains("don't know the time zone of Narnia"))
        assertTrue(ask("action" to "convert", "time" to "teatime", "to" to "London").first.contains("couldn't read the time"))
        assertEquals(WorldTime.NO_HOME, WorldTime.tool(JSONObject().put("action", "time").put("place", "home"), now, sg, null).first)
    }

    @Test fun phoneRuleSetsHome() {
        val hit = CommandRules.onPhone("my home is Singapore")!!
        assertEquals("world_clock", hit.tool); assertEquals("home", hit.args.getString("action")); assertEquals("Singapore", hit.args.getString("place"))
        assertEquals("Home is Singapore now.", hit.say)
    }

    @Test fun travelNoteOnlyWhenTheZoneChanges() {
        val home = WorldTime.find("Singapore")!!
        val at = Instant.parse("2026-12-24T06:30:00Z"); val india = ZoneId.of("Asia/Kolkata")
        assertEquals("On India time" to "It's 12:00 PM here and 2:30 PM at home in Singapore. Ask \"what time is it at home?\" any time.",
            TravelNote.decide(home, india, "", at))
        assertNull(TravelNote.decide(home, india, "Asia/Kolkata", at))
        assertEquals("Back on Singapore time" to "It's 2:30 PM, and you're on Singapore time.", TravelNote.decide(home, sg, "Asia/Kolkata", at))
        assertNull(TravelNote.decide(home, sg, "", at))
        assertNull(TravelNote.decide(home, ZoneId.of("Asia/Kuala_Lumpur"), "", at))     // same clock as home
        assertNull(TravelNote.decide(null, india, "", at))
    }
}
