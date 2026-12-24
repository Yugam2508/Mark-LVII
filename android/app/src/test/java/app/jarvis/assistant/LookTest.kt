package app.jarvis.assistant

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate

class LookTest {
    private fun rule(s: String, on: Boolean = false) = LookRules.rule(s, on)?.args?.optString("action")
    private val today = LocalDate.of(2026, 12, 23)

    @Test fun whatOpensTheCamera() {
        listOf("look at this", "have a look at this", "look at that for me", "look through the camera", "look with my camera", "open your eyes", "let me show you something", "i want to show you something", "camera on")
            .forEach { assertEquals(it, "open", rule(it)); assertEquals(it, "open", CommandRules.onPhone(it)?.args?.optString("action")) }
        // Taking photos yourself is Android's own camera; what needs an answer is Gemini's.
        listOf("open the camera", "open camera").forEach { assertEquals(it, "open_app", CommandRules.onPhone(it)?.tool) }
        listOf("what is this", "look at this week", "look at my calendar", "look up photons", "stop", "show me something").forEach { assertNull(it, rule(it)); assertNull(it, rule(it, on = true)) }
    }

    @Test fun closingAndKeepingOnlyWhileItIsOn() {
        listOf("close the camera", "camera off", "turn off the camera", "turn the camera off", "stop looking", "you can stop looking").forEach { assertEquals(it, "close", rule(it, on = true)); assertNull(it, rule(it)) }
        listOf("keep this picture", "save that photo", "take a picture", "take a photo of this").forEach { assertEquals(it, "keep", rule(it, on = true)); assertNull(it, rule(it)) }
    }

    @Test fun theButtonsWordsAreNoCommand() { listOf(LookActivity.WHAT, LookActivity.READ).forEach { assertNull(it, CommandRules.onPhone(it)) } }

    @Test fun aSpokenOpenIsDoneByRuleButNotOnALockedPhone() {
        assertEquals("camera", FirstWords.command("look at this")?.tool); assertTrue(FirstWords.mayBeCommand("look at"))
        assertFalse(LockRules.harmlessTool("camera", JSONObject().put("action", "open"))); assertFalse(LockRules.harmlessTool("contact_add", JSONObject())); assertFalse(LockRules.harmless("look at this"))
    }

    private fun card(tool: String, vararg a: Pair<String, Any>) = LookRules.card(tool, JSONObject(a.toMap()), today)

    @Test fun theQuestionSaysExactlyWhatWouldBeWritten() {
        assertEquals("Remind you: Return the parcel" to "Tomorrow, 9:30 AM", card("reminder_add", "what" to "Return the parcel", "date" to "2026-12-24", "time" to "09:30"))
        assertEquals("Remind you: Milk" to "Place: leave work\nRepeats: daily", card("reminder_add", "what" to "Milk", "place" to "leave work", "repeat" to "daily"))
        assertEquals("Add to your calendar: Jazz night" to "Tomorrow, 8:00 PM, 90 minutes\nPlace: Esplanade", card("calendar_add", "title" to "Jazz night", "date" to "2026-12-24", "start" to "20:00", "minutes" to 90, "place" to "Esplanade"))
        assertEquals("Add to your calendar: Holiday" to "Tomorrow, all day", card("calendar_add", "title" to "Holiday", "date" to "2026-12-24"))
        assertEquals("Keep this note" to "“Wifi: guest”", card("note", "action" to "add", "text" to "Wifi: guest"))
        assertEquals("Add to the list" to "milk, eggs", card("shopping", "action" to "add", "items" to "milk, eggs"))
        assertEquals("Open url" to "url: https://example.com", card("open_url", "url" to "https://example.com"))
        // Something unreadable is shown as it is rather than left out.
        assertEquals("Remind you: X" to "Someday, late", card("reminder_add", "what" to "X", "date" to "someday", "time" to "late"))
    }

    @Test fun thePreviewShowsAllTheCameraSees() {
        assertEquals(1440 to 1080, LookRules.preview(listOf(1920 to 1080, 4000 to 3000, 1440 to 1080, 640 to 480)))
        assertEquals(1280 to 720, LookRules.preview(listOf(1280 to 720, 640 to 360)))
        assertEquals(4000 to 3000, LookRules.preview(listOf(4000 to 3000))); assertNull(LookRules.preview(emptyList()))
    }

    @Test fun aPictureIsTurnedUpright() {
        assertEquals(listOf(0, 0, 90, 180, 270, 0), listOf(0, 44, 90, 180, 271, 350).map { LookRules.turn(it, 180) }); assertEquals(90, LookRules.turn(-1, 90))
    }

    @Test fun aPictureTravelsAsGoogleWantsIt() {
        val v = JSONObject(Gemini.pictureMessage("QUJD")).getJSONObject("realtimeInput").getJSONObject("video")
        assertEquals("image/jpeg", v.getString("mimeType")); assertEquals("QUJD", v.getString("data"))
    }
}
