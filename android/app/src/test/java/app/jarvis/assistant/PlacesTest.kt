package app.jarvis.assistant

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PlacesTest {
    private fun rule(s: String) = CommandRules.onPhone(s)?.let { h -> h.tool + "|" + listOf("place", "what", "name", "repeat").map { h.args.optString(it) }.filter { it.isNotEmpty() }.joinToString("|") }

    @Test fun remindersAtAPlace() {
        mapOf(
            "Remind me to buy milk when I leave work" to "leave work|Buy milk",
            "When I get home, tell me to call Mum" to "arrive home|Call Mum",
            "Hey Jarvis, when I get home remind me to call Mum please" to "arrive home|Call Mum please",
            "remind me when I get to the office to print the form" to "arrive work|Print the form",
            "Remind me to stretch when I'm at the gym" to "arrive the gym|Stretch",
            "Remind me to lock up every time I leave the house" to "leave home|Lock up|daily",
            "remind me to take my umbrella when I leave" to "leave here|Take my umbrella",
            "Remind me to ask Sam when we can meet when I arrive at school" to "arrive school|Ask Sam when we can meet",
            "Tell me to water the plants as soon as I'm home" to "arrive home|Water the plants",
        ).forEach { (said, want) -> assertEquals(said, "reminder_add|$want", rule(said)) }
        mapOf("This is home" to "home", "This is my office" to "work", "Remember this place as Grandma's house" to "Grandma's house").forEach { (said, want) -> assertEquals("remember_place|$want", rule(said)) }
    }

    @Test fun notAPlace() {
        listOf("Remind me to buy milk when I get tired", "Remind me to pay when I get paid", "Remind me to call when I leave for Paris", "Remind me to rest when I get back from lunch",
            "Remind me to call Mum when I get home tonight", "Remind me to laugh when I leave him", "Remind me to eat when I get up", "This is my friend Sam", "This is home made",
            "Tell me about when I left").forEach { assertNull(it, CommandRules.onPhone(it)) }
    }

    @Test fun onePlaceManyNames() {
        assertEquals("home", Places.key("my house")); assertEquals("work", Places.key("The Office")); assertEquals("grandma_s_house", Places.key("Grandma's house"))
        assertEquals("外婆家", Places.key("外婆家"))
    }

    @Test fun crossings() {
        fun fires(arrive: Boolean, entering: Boolean, inside: Boolean?, ms: Long = 1000) = Places.crossing(arrive, entering, inside, ms).fires
        assertTrue(fires(true, true, false))
        assertFalse(fires(true, true, true))                              // told again because the watching was started anew
        assertFalse(fires(true, true, null)); assertTrue(fires(true, true, null, 10 * 60_000L))
        assertFalse(fires(true, false, true)); assertTrue(fires(false, false, true)); assertTrue(fires(false, false, null))
        assertFalse(fires(false, true, false)); assertFalse(fires(false, false, false))
        assertTrue(Places.crossing(false, true, null, 0).inside)
        assertEquals(false, Places.inside(400.0, 50f, 150f)); assertEquals(true, Places.inside(80.0, 20f, 150f)); assertNull(Places.inside(170.0, 40f, 150f)); assertNull(Places.inside(80.0, 900f, 150f))
    }

    @Test fun distanceInWords() {
        assertEquals("Right about here", Places.away(1.3, 103.8, 1.3001, 103.8))
        assertEquals("About 330 m to the north", Places.away(1.3, 103.8, 1.303, 103.8))
        assertEquals("About 1.6 km to the south-east", Places.away(1.3, 103.8, 1.29, 103.81))
        assertFalse(Places.away(1.3, 103.8, 1.29, 103.81).contains("103"))
    }

    @Test fun keptAndListed() {
        val p = Places.fromJson(Places.toJson(mapOf("home" to Places.Place("home", 1.3, 103.8, 5))))
        assertEquals(103.8, p["home"]!!.lon, 0.0); assertTrue(Places.fromJson("nonsense").isEmpty())
        val r = Triggers.Rule("a", Triggers.LEAVE, Triggers.REMIND + "Buy milk", place = "work", lat = 1.0, lon = 1.0)
        assertEquals("Buy milk, when you leave work", Places.line(r))
        assertEquals("Buy milk, each time you get home (I don't know where that is yet)", Places.line(r.copy(kind = Triggers.ARRIVE, place = "home", action = Triggers.REMIND_EACH + "Buy milk", lat = 0.0, lon = 0.0)))
        assertFalse(Places.isReminder(r.copy(action = "Turn the AC on")))
    }

    @Test fun lockedAndSpoken() {
        assertFalse(LockRules.harmless("This is home"))
        assertNull(FirstWords.command("Remind me to buy milk when I leave work"))      // its answer has to be heard
    }
}
