package app.jarvis.assistant

import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate
import java.time.LocalDateTime

/** Reminders, the calendar, the weather, shopping lists, and what the phone and the PC keep in step. */
class DayTest {
    private val today = LocalDate.parse("2026-12-22")                       // a Tuesday
    private fun at(s: String) = LocalDateTime.parse(s)

    @Test fun datesInWords() {
        assertEquals(today, Days.parse("", today)); assertEquals(today.plusDays(1), Days.parse("Tomorrow", today))
        assertEquals("2026-12-25", Days.parse("friday", today).toString()); assertEquals("2026-12-29", Days.parse("tuesday", today).toString())
        assertNull(Days.parse("soon", today)); assertNull(Days.time("25:00")); assertEquals("09:05", Days.time("9:05").toString())
        assertEquals("tomorrow at 5:00 PM", Days.whole(at("2026-12-23T17:00"), today))
        assertEquals("Saturday 2 January 2027 at 9:30 AM", Days.whole(at("2027-01-02T09:30"), today))
    }

    @Test fun remindersComeRoundAgain() {
        fun next(from: String, repeat: String, now: String = from) = Reminders.next(Reminders.Item(1, "x", at(from), repeat), at(now))?.toString()
        assertNull(next("2026-12-22T09:00", "none"))
        assertEquals("2026-12-23T09:00", next("2026-12-22T09:00", "daily"))
        assertEquals("2026-12-28T09:00", next("2026-12-25T09:00", "weekdays"))
        assertEquals("2027-01-05T09:00", next("2026-12-22T09:00", "weekly", "2026-12-30T10:00"))    // the phone was off for a week
        assertEquals("2028-02-29T09:00", next("2024-02-29T09:00", "yearly", "2027-03-01T00:00"))
        val end = Reminders.Item(1, "rent", at("2027-01-31T09:00"), "monthly")
        val feb = Reminders.next(end, end.at)!!
        assertEquals("2027-02-28T09:00", feb.toString())
        assertEquals("2027-03-31T09:00", Reminders.next(end.copy(at = feb), feb).toString())        // not the 28th from then on
    }

    @Test fun remindersAreKeptAndFound() {
        val l = listOf(Reminders.Item(1, "Call mum", at("2026-12-23T17:00")), Reminders.Item(2, "Take the bins out", at("2026-12-24T20:00"), "weekly"))
        assertEquals(l, Reminders.fromJson(Reminders.toJson(l)))
        assertEquals(emptyList<Reminders.Item>(), Reminders.fromJson("nonsense")); assertEquals(1, Reminders.fromJson(Reminders.toJson(l).replace("2026-12-23T17:00", "broken")).size)
        assertEquals(listOf(2), Reminders.find(l, "the bins reminder").map { it.id }); assertEquals(listOf(1), Reminders.find(l, "1").map { it.id })
        assertTrue(Reminders.find(l, "dentist").isEmpty()); assertTrue(Reminders.find(l, "the reminder").isEmpty())
        assertEquals("Take the bins out, Thursday 24 December at 8:00 PM (weekly)", Reminders.say(l[1], today))
    }

    @Test fun remindersFromThePc() {
        fun take(old: List<Reminders.Item>, json: String, pc: String, now: String) = Reminders.fromPc(old, JSONArray(json), pc, at(now), java.time.ZoneOffset.UTC)
        val both = """[{"what":"Call mum","at":1798016400},{"what":"Bins","at":1798020000},{"what":"","at":5},{"what":"x"}]"""
        val two = take(emptyList(), both, "desktop", "2026-12-23T08:00")
        assertEquals(listOf("Call mum", "Bins"), two.map { it.what }); assertEquals(at("2026-12-23T09:00"), two[0].at)
        assertTrue(two.all { it.id in 9000 until 16000 } && two[0].id != two[1].id)
        assertEquals(two, Reminders.fromJson(Reminders.toJson(two))); assertEquals(two, take(two, both, "desktop", "2026-12-23T08:01"))
        // Another PC with nothing to say leaves them alone.
        assertEquals(two, take(two, "[]", "laptop", "2026-12-23T08:01"))
        // Due now: the PC has dropped it, but the alarm on the phone may be late.
        val later = """[{"what":"Bins","at":1798020000}]"""
        assertEquals(two, take(two, later, "desktop", "2026-12-23T09:01"))
        val shown = two.drop(1)
        assertEquals(shown, take(shown, both, "desktop", "2026-12-23T09:00:30"))                        // shown once, and the number stays
        assertEquals(shown, take(two, later, "desktop", "2026-12-23T09:11")); assertTrue(take(two, "[]", "desktop", "2026-12-23T08:01").isEmpty())
    }

    @Test fun aPlanToConfirmIsNotAConfirmation() {
        for (t in listOf("I'll confirm with her first", "I’ll confirm it later", "let me just confirm the address", "why would you do it")) assertNull(t, Approvals.verdict(t))
        for (t in listOf("confirm", "yes go ahead", "can you send it", "send it please")) assertEquals(t, true, Approvals.verdict(t))
        assertEquals(false, Approvals.verdict("don’t send it"))
    }

    @Test fun calendarInWords() {
        val standup = Agenda.Event("Stand-up", at("2026-12-22T09:00"), at("2026-12-22T09:30"), false, "Room 2")
        val trip = Agenda.Event("Trip", at("2026-12-22T00:00"), at("2026-12-24T00:00"), true)
        val late = Agenda.Event("Night shift", at("2026-12-22T22:00"), at("2026-12-23T06:00"), false)
        assertEquals("Today: all day Trip; 9:00 AM to 9:30 AM Stand-up (Room 2); from 10:00 PM Night shift\nTomorrow: all day Trip; until 6:00 AM Night shift",
            Agenda.say(listOf(late, standup, trip), today, 3, today))                                  // the 24th isn't part of the trip
        assertEquals("Nothing in the calendar tomorrow", Agenda.say(emptyList(), today.plusDays(1), 1, today))
        val call = Agenda.Event("Call", at("2026-12-22T09:15"), at("2026-12-22T09:45"), false)
        assertEquals(listOf(standup), Agenda.clashes(call, listOf(standup, trip, late)))
        assertTrue(Agenda.clashes(call.copy(start = at("2026-12-22T09:30")), listOf(standup)).isEmpty())
    }

    @Test fun weatherInWords() {
        val days = (0..6).map { today.plusDays(it.toLong()).toString() }
        val hours = days.flatMap { d -> (0..23).map { "${d}T%02d:00".format(it) } }
        val wet = hours.map { if (it in "2026-12-22T15:00".."2026-12-22T17:00" || it == "2026-12-22T08:00") 80 else 10 }
        val d = JSONObject().put("current", JSONObject().put("time", "2026-12-22T14:15").put("temperature_2m", 30.6).put("apparent_temperature", 35.2).put("weather_code", 2))
            .put("hourly", JSONObject().put("time", JSONArray(hours)).put("precipitation_probability", JSONArray(wet)))
            .put("daily", JSONObject().put("time", JSONArray(days)).put("weather_code", JSONArray(List(7) { 80 })).put("temperature_2m_max", JSONArray(List(7) { 31.4 }))
                .put("temperature_2m_min", JSONArray(List(7) { 24.6 })).put("precipitation_probability_max", JSONArray(List(7) { if (it == 2) 60 else 20 })))
        MockWebServer().use { s ->
            s.enqueue(MockResponse().setBody("""{"results":[{"name":"Springfield","country":"Nowhere","latitude":1.23456,"longitude":103.98765}]}"""))
            s.enqueue(MockResponse().setBody(d.toString())); s.enqueue(MockResponse().setBody("{}"))
            val keep = Sky.geo to Sky.api
            Sky.geo = s.url("/geo").toString(); Sky.api = s.url("/fc").toString()
            try {
                val p = Sky.find(OkHttpClient(), "Springfield")!!
                val f = Sky.forecast(OkHttpClient(), p)
                s.takeRequest(); val asked = s.takeRequest().requestUrl!!
                assertEquals("1.23", asked.queryParameter("latitude")); assertEquals("103.99", asked.queryParameter("longitude"))
                assertEquals("Now partly cloudy, 31°C, feels like 35°C. Today: light showers, 25 to 31°C, rain likely from 3:00 PM until about 6:00 PM (up to 80%).", Sky.say(f, today))
                assertEquals("Tomorrow: light showers, 25 to 31°C, no rain expected.", Sky.say(f, today.plusDays(1)))
                assertEquals("Thursday 24 December: light showers, 25 to 31°C, rain chance 60%.", Sky.say(f, today.plusDays(2)))
                assertNull(Sky.say(f, today.plusDays(9))); assertNull(Sky.find(OkHttpClient(), "Xyzzy"))
            } finally { Sky.geo = keep.first; Sky.api = keep.second }
        }
    }

    @Test fun shoppingLists() {
        val b = ListBook()
        assertEquals(listOf("milk", "2 loaves of bread", "mac and cheese"), b.add("milk, 2 loaves of bread and mac and cheese", "shopping list"))
        assertEquals(listOf("eggs"), b.add("some milk and eggs", ""))
        b.add("screws", "Hardware list")
        assertEquals("Groceries: milk, 2 loaves of bread, mac and cheese, eggs\nHardware: screws", b.say())
        assertEquals(listOf("2 loaves of bread"), b.off("the bread", "")); assertTrue(b.off("caviar", "").isEmpty())
        val again = ListBook.fromJson(b.toJson())
        assertEquals(b.say(), again.say()); assertEquals(4, again.outbox.length())
        // The PC heard the first two changes, and got rice from someone else meanwhile.
        again.acknowledged(2); again.replace(JSONObject("""{"groceries":["milk","2 loaves of bread","mac and cheese","eggs","rice"]}"""))
        assertEquals("Groceries: milk, mac and cheese, eggs, rice\nHardware: screws", again.say())
        assertEquals(4, again.off("all", "").size); assertEquals("Nothing on the groceries list", again.say("groceries"))
        b.add("oat milk", ""); b.off("oat milk", ""); b.lists["groceries"] = arrayListOf("oat milk", "soy milk")
        assertTrue(b.off("milk", "").isEmpty())                                                        // which one?
    }

    @Test fun anOldSyncCopyDoesNotUndoWhatThePcAlreadyHeard() {
        val b = MemoryBook()
        b.replace(JSONObject("""{"notes":{"bin_day":{"value":"Tuesday","updated":"2026-12-01"}},"identity":{"city":{"value":"Oldtown","updated":"2026-12-01"}}}"""))
        b.remember("identity", "city", "Newtown", "2026-12-22"); b.forget("bin day"); b.remember("relationships", "sister", "Asha", "2026-12-22")
        val old = JSONObject(b.facts.toString()).apply { put("notes", JSONObject("""{"bin_day":{"value":"Tuesday","updated":"2026-12-01"}}""")); remove("relationships")
            getJSONObject("identity").put("city", JSONObject("""{"value":"Oldtown","updated":"2026-12-01"}""")) }
        b.acknowledged(3)
        assertEquals(0, b.outbox.length())
        val saved = MemoryBook.fromJson(b.toJson())
        saved.replaceFromCopy(old)
        assertEquals("Newtown", saved.recall("city")[0].value); assertTrue(saved.recall("bin").isEmpty()); assertEquals("Asha", saved.recall("sister")[0].value)
        // Changed on the PC since: that wins.
        old.getJSONObject("identity").put("city", JSONObject().put("value", "Third").put("updated", "2026-12-23"))
        saved.replaceFromCopy(old); assertEquals("Third", saved.recall("city")[0].value)
        // Two days later the copy is believed as it is.
        saved.replaceFromCopy(old, System.currentTimeMillis() + 3 * 86_400_000L); assertEquals(1, saved.recall("bin").size)
    }

    @Test fun thePcIsRightOverTheLink() {
        val b = MemoryBook(); b.remember("identity", "lives_in", "Newtown", "2026-12-22"); b.acknowledged(1)
        val pc = JSONObject("""{"identity":{"city":{"value":"Newtown","updated":"2026-12-22","was":[{"value":"Oldtown"}]}}}""")
        b.replace(pc); b.replaceFromCopy(pc)
        assertEquals(listOf("city"), b.all().map { it.key })                                           // filed under the PC's own name, once
        b.remember("identity", "city", "Third", "2026-12-23")
        assertTrue(b.facts.getJSONObject("identity").getJSONObject("city").has("was"))
    }

    @Test fun conversationsFromThePc() {
        val sealed = """{"v": 1, "kdf": "pbkdf2-sha256-390000", "salt": "CnsbvaXLzT0BdpyykSqVEQ==", "data": "gAAAAABrKl646aam22HWIISvvPyVX2jfx7KqXlTEvUp1ZcocWfnx9ObsTeNzOFwjzASrP667JqET2hej8qcRv889k5-Io1oMBpS-X5OuX-4Ee_byjFov-FK4lBi3Rvclvv-cgM5s2V9C"}"""
        val t = SyncVault.turns("""{"device":"laptop","at":1000.5,"sealed":$sealed}""", "correct horse battery")!!
        assertEquals(listOf("User: hello there", "Jarvis: Evening."), t.lines)
        val other = SyncVault.turns("""{"device":"desktop","at":900,"turns":["User: older"]}""", "")!!
        val mine = SyncVault.turns("""{"device":"phone","at":1100,"turns":["User: mine"]}""", "")!!
        assertEquals("On laptop, 3 minutes ago:\nUser: hello there\nJarvis: Evening.", SyncVault.latest(listOf(other, t, mine), 1200))
        assertNull(SyncVault.latest(listOf(other, t), 1000 + 3600)); assertNull(SyncVault.turns("""{"device":"x"}""", ""))
    }

    @Test fun theConversationOutlivesTheApp() {
        val l = TurnLog(); val t = 1_000_000_000L
        l.add("user", "hi", t); l.add("jarvis", "Evening.", t + 1000); l.sent(1); l.add("user", "bin day?", t + 2000)
        val back = TurnLog.fromJson(l.toJson())
        assertEquals(listOf("jarvis" to t + 1000, "user" to t + 2000), back.unsent().map { it.who to it.at })
        assertEquals(3, back.recent(12, t + 60_000).size); assertEquals(listOf("user" to "bin day?"), back.recent(1, t + 60_000))
        assertTrue(back.recent(12, t + TurnLog.FRESH_MS + 5000).isEmpty())
        back.sent(9); assertTrue(back.unsent().isEmpty())
        repeat(100) { back.add("user", "$it", t) }; assertEquals(TurnLog.KEEP, back.unsent().size)
        assertTrue(TurnLog.fromJson("{broken").unsent().isEmpty())
    }

    @Test fun placesOnAMapLink() {
        assertEquals(1.29 to 103.85, Triggers.position("the car was left at https://maps.google.com/?q=1.29,103.85"))
        assertNull(Triggers.position("the car was left at home")); assertEquals("Reminder: bins", Triggers.describeAction("remind:bins"))
        assertFalse(Triggers.parseAction("Remind:Bins Out") != "Remind:Bins Out")
    }
}
