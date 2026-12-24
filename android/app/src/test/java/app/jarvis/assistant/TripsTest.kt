package app.jarvis.assistant

import org.json.JSONArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDateTime
import java.time.ZoneId

class TripsTest {
    private val home = ZoneId.of("Asia/Singapore"); private val tokyo = ZoneId.of("Asia/Tokyo")
    private fun at(s: String, z: ZoneId) = LocalDateTime.parse(s).atZone(z).toEpochSecond()
    private fun e(when_: String, z: ZoneId, kind: String, text: String, until: Long = at(when_, z)) =
        """{"day":"${when_.take(10)}","time":"${when_.drop(11)}","kind":"$kind","text":"$text","at":${at(when_, z)},"until":$until}"""

    /** What plugins/trips.py for_phone() sends (plugins/_tests_trips.py checks that side). */
    private val trips = JSONArray("""[{"name":"Tokyo","start":"2027-03-03","end":"2027-03-10","pack":["camera","socks"],"plan":[
        ${e("2027-03-03T23:55", home, "flight", "Flight SQ638, Singapore to Tokyo, from Changi T3 · ref ABC123")},
        ${e("2027-03-04T07:30", tokyo, "arrive", "Arrive in Tokyo (06:30 at home)")},
        ${e("2027-03-04T15:00", tokyo, "stay", "Check in: Granbell Hotel, Shibuya", at("2027-03-10T11:00", tokyo))},
        ${e("2027-03-10T11:00", tokyo, "out", "Check out: Granbell Hotel")},
        ${e("2027-03-10T14:10", tokyo, "flight", "Flight SQ637, Tokyo to Singapore")}]},
        {"name":"Bali","start":"2027-04-20","end":"2027-04-20","pack":[],"plan":[]}]""")

    private fun ask(a: String, now: String, z: ZoneId = home, name: String = "") = Trips.say(trips, a, name, LocalDateTime.parse(now), z)

    @Test fun beforeTheTrip() {
        assertEquals("Today at 23:55: Flight SQ638, Singapore to Tokyo, from Changi T3 · ref ABC123" to true, ask("flight", "2027-03-03T12:00"))
        assertTrue(ask("stay", "2027-03-03T12:00").first.endsWith("at 15:00: Check in: Granbell Hotel, Shibuya"))
        val l = ask("list", "2027-03-01T12:00").first
        assertTrue(l, l.startsWith("Tokyo in 2 days") && "2 still to pack" in l && "\nBali in 50 days" in l)
        assertEquals("Still to pack for Tokyo: camera, socks", ask("pack", "2027-03-01T12:00").first)
    }

    @Test fun onTheTrip() {
        assertEquals("Granbell Hotel, Shibuya" to true, ask("stay", "2027-03-05T23:00", tokyo))
        assertTrue(ask("flight", "2027-03-10T09:00", tokyo).first.startsWith("Today at 14:10: Flight SQ637"))
        assertTrue(ask("next", "2027-03-10T09:00", tokyo).first.startsWith("Today at 11:00: Check out"))
        val p = ask("plan", "2027-03-05T09:00", tokyo).first
        assertTrue(p, p.startsWith("Tokyo, until") && "  07:30 Arrive in Tokyo (06:30 at home)\n  15:00 Check in" in p)
    }

    @Test fun nothingToTellIsSaid() {
        assertFalse(ask("flight", "2027-04-01T09:00").second)
        assertEquals("No trip called Oslo is saved here. There is Tokyo and Bali.", ask("plan", "2027-03-01T09:00", name = "Oslo").first)
        assertFalse(Trips.say(JSONArray(), "flight", "", LocalDateTime.parse("2027-03-01T09:00"), home).second)
        assertTrue(ask("list", "2027-03-20T09:00").first.startsWith("Bali"))
    }

    @Test fun theWordsReachIt() {
        fun shown(t: String) = CommandRules.onPhone(t)?.let { it.tool + " " + it.args.optString("ask") }
        assertEquals("trip flight", shown("When's my flight?"))
        assertEquals("trip stay", shown("where am I staying tonight?"))
        assertEquals("trip list", shown("What trips are coming up?"))
        assertEquals("trip plan", shown("show me my trip plan"))
        assertEquals("trip", PhoneTools.names.first { it == "trip" })
    }
}
