package app.jarvis.assistant

import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDateTime

class LeaveByTest {
    private val now = LocalDateTime.of(2026, 12, 22, 14, 0)
    private fun event(place: String, inMin: Long = 60, title: String = "Supervisor call", allDay: Boolean = false) =
        Agenda.Event(title, now.plusMinutes(inMin), now.plusMinutes(inMin + 30), allDay, place)

    @Test fun onlyARealPlaceCounts() {
        listOf("", "Zoom", "Microsoft Teams Meeting", "online", "https://zoom.us/j/123?pwd=a", "Join Zoom Meeting https://us02web.zoom.us/j/1", "meet.google.com/abc-defg-hij", "Google Meet", "+65 6123 4567",
            "(415) 555-0100", "Call 9123 4567", "Phone call", "TBC", "To be confirmed", "n/a", "Meeting Room 3", "Microsoft Teams Meeting; Meeting Room 3", "Home", "My office", "117417", "someone@example.com",
        ).forEach { assertNull(it, LeaveBy.place(it)) }
        mapOf("NUS" to "NUS", "12 Clementi Ave 3, Singapore 129742" to "12 Clementi Ave 3, Singapore 129742", "Zoom / 21 Lower Kent Ridge Road" to "21 Lower Kent Ridge Road",
            "Level 5, Marina Bay Sands" to "Marina Bay Sands", "Changi Airport\nTerminal 3" to "Changi Airport, Terminal 3", "Home Depot" to "Home Depot", "Call Lane, Leeds" to "Call Lane, Leeds",
            "National Library https://www.nlb.gov.sg/x" to "National Library", "1.2966, 103.7764" to "1.2966, 103.7764", "図書館" to "図書館", "30 Raffles Pl #05-01" to "30 Raffles Pl",
        ).forEach { (s, p) -> assertEquals(s, p, LeaveBy.place(s)) }
    }

    @Test fun theNextEventIsTheFirstYouStillHaveToTravelTo() {
        val lab = event("NUS", 90, "Lab"); val dinner = event("Orchard Road", 200, "Dinner")
        assertEquals("Lab", LeaveBy.next(listOf(dinner, event("Zoom", 30), event("NUS", -10), event("NUS", 0), event("NUS", 60, "Holiday", allDay = true), lab), now)?.title)
        assertNull(LeaveBy.next(listOf(event("NUS", 241)), now))
        assertNotNull(LeaveBy.next(listOf(event("NUS", 240)), now))
        assertNull(LeaveBy.next(listOf(dinner), now, 2))
        val late = now.withHour(23)
        assertNotNull(LeaveBy.next(listOf(Agenda.Event("Night bus", late.plusHours(2), late.plusHours(3), false, "Bugis")), late))
    }

    @Test fun eachWayOfMovingHasItsOwnTime() {
        assertEquals(listOf(63, 34, 20, 10), GoHow.entries.map { LeaveBy.minutes(5_000.0, 600.0, it) })
        assertEquals(1, LeaveBy.minutes(10.0, 3.0, GoHow.CYCLE))
        assertEquals(60, LeaveBy.minutes(4_800.0, 0.0, GoHow.WALK))
        assertEquals(26, LeaveBy.roughly(10_000.0, GoHow.DRIVE))
    }

    private fun trip(leaveIn: Long, min: Int = 25, rough: Boolean = false, how: GoHow = GoHow.CYCLE, title: String = "Supervisor call", inMin: Long = 60) =
        LeaveBy.Trip(event("NUS", inMin, title), min, now.plusMinutes(leaveIn), rough, how)

    @Test fun theSentenceFitsTheTimeLeft() {
        assertEquals("Leave in about 10 minutes for Supervisor call. It is about 25 minutes by bike.", LeaveBy.say(trip(10), now))
        assertEquals("Leave in about 10 minutes for Supervisor call. It is about 25 minutes by bike.", LeaveBy.say(trip(10), now.plusSeconds(20)))
        assertEquals("Leave in about 1 minute for Supervisor call. It is about 1 minute on foot.", LeaveBy.say(trip(1, 1, how = GoHow.WALK), now))
        assertEquals("Leave in about 1 hour and 5 minutes for Supervisor call. It is about 2 hours by car.", LeaveBy.say(trip(65, 120, how = GoHow.DRIVE, inMin = 200), now))
        assertEquals("Time to go: Supervisor call. It is about 25 minutes at a run.", LeaveBy.say(trip(0, how = GoHow.RUN), now))
        assertEquals("Time to go: Supervisor call. It is about 25 minutes by bike.", LeaveBy.say(trip(-1), now))
        assertEquals("You should have left 5 minutes ago for Supervisor call. It is about 25 minutes by bike.", LeaveBy.say(trip(-5), now))
        assertEquals("Supervisor call has already started. It is about 25 minutes by bike.", LeaveBy.say(trip(-40, inMin = -5), now))
        assertEquals("Time to go: Lunch. It is roughly 25 minutes by bike; I couldn't check the roads.", LeaveBy.say(trip(0, rough = true, title = "Lunch 🍜!"), now))
        assertEquals("Time to go: your next event. It is about 25 minutes by bike.", LeaveBy.say(trip(0, title = "(no title)"), now))
    }

    @Test fun oneAlertEarlyAndOneWhenItIsTime() {
        val n = LeaveBy.Nudge(); val t = trip(30)
        assertEquals(listOf(20L, 30L), (0L..59L).filter { n.due(t, now.plusMinutes(it)) })
        assertFalse(n.due(t, now.plusMinutes(60)))
    }

    @Test fun aNewEstimateDoesNotRepeatAnAlertButAChangedEventDoes() {
        val n = LeaveBy.Nudge()
        assertTrue(n.due(trip(9), now))
        assertFalse(n.due(trip(15), now)); assertFalse(n.due(trip(8), now))
        assertTrue(n.due(trip(9, inMin = 75), now))
        assertFalse(n.due(trip(9), now))
        assertTrue(n.due(trip(0), now))
    }

    @Test fun seenAtTheLastMomentThereIsOnlyOneAlert() {
        val n = LeaveBy.Nudge()
        assertTrue(n.due(trip(1), now))
        assertFalse(n.due(trip(1), now.plusMinutes(1)))
    }

    // ── the map ──────────────────────────────────────────────────────────────

    private val here = 1.29661 to 103.77642
    private fun spot(lat: Double, lon: Double) = MockResponse().setBody("""[{"lat":"$lat","lon":"$lon","display_name":"Somewhere, Singapore"}]""")
    private fun road(metres: Double, seconds: Double) = MockResponse().setBody("""{"code":"Ok","routes":[{"distance":$metres,"duration":$seconds}]}""")
    private fun MockWebServer.plan(e: Agenda.Event, how: GoHow = GoHow.CYCLE) = LeaveBy.plan(OkHttpClient(), e, here, how, 5, url("/search").toString(), url("/route/v1/driving").toString())

    @Test fun aTripIsWorkedOutFromTheRoadAndThePlaceIsAskedOnce() = MockWebServer().use { s ->
        s.enqueue(spot(1.3048, 103.8318)); s.enqueue(road(7_400.0, 780.0)); s.enqueue(road(7_400.0, 780.0))
        val t = s.plan(event("Test Orchard Road"))!!
        assertEquals(30, t.minutes); assertFalse(t.rough)
        assertEquals(now.plusMinutes(25), t.leave)
        assertEquals(13, s.plan(event("test  orchard road"), GoHow.DRIVE)!!.minutes)
        val asked = s.takeRequest()
        assertEquals("Test Orchard Road", asked.requestUrl!!.queryParameter("q")); assertEquals("json", asked.requestUrl!!.queryParameter("format")); assertEquals("1", asked.requestUrl!!.queryParameter("limit"))
        assertEquals("JARVIS-personal-assistant/1.0", asked.getHeader("User-Agent"))
        // Where the phone is goes out rounded.
        assertEquals("/route/v1/driving/103.776,1.297;103.831800,1.304800?overview=false", s.takeRequest().path)
        assertEquals(3, s.requestCount)
    }

    @Test fun withoutARoadTheDistanceGivesARoughTime() = MockWebServer().use { s ->
        s.enqueue(spot(1.3048, 103.8318)); s.enqueue(MockResponse().setResponseCode(503))
        val t = s.plan(event("Test No Route"))!!
        assertTrue(t.rough); assertEquals(33, t.minutes)
        s.enqueue(MockResponse().setBody("""{"code":"NoRoute"}"""))
        assertTrue(s.plan(event("Test No Route"))!!.rough)
    }

    @Test fun anUnknownPlaceIsNotAskedForAgainButAFailureIs() = MockWebServer().use { s ->
        s.enqueue(MockResponse().setBody("[]"))
        assertNull(s.plan(event("Test Nowhere"))); assertNull(s.plan(event("Test Nowhere")))
        assertEquals(1, s.requestCount)
        s.enqueue(MockResponse().setResponseCode(429)); assertNull(s.plan(event("Test Busy")))
        s.enqueue(spot(1.3048, 103.8318)); s.enqueue(road(1_000.0, 100.0)); assertNotNull(s.plan(event("Test Busy")))
    }

    @Test fun thereAlreadyOrOnAnotherContinentSaysNothing() = MockWebServer().use { s ->
        s.enqueue(spot(1.2976, 103.7770)); assertNull(s.plan(event("Test Next Door")))
        s.enqueue(spot(40.7, -74.0)); assertNull(s.plan(event("Test Main Library")))
        assertNull(s.plan(event("Zoom"))); assertNull(s.plan(event("Test Holiday", allDay = true)))
        assertEquals(2, s.requestCount)
    }

    @Test fun coordinatesNeedNoLookup() = MockWebServer().use { s ->
        s.enqueue(road(3_000.0, 300.0))
        assertEquals(12, s.plan(event("1.3048, 103.7818"))!!.minutes)
        assertEquals(1, s.requestCount)
    }
}
