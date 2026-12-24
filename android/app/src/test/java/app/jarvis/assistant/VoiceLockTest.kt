package app.jarvis.assistant

import org.json.JSONObject
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.roundToInt
import kotlin.math.sin

class VoiceLockTest {
    @Test fun aLockedPhoneDoesOnlyHarmlessThingsForAnyVoice() {
        val none = JSONObject()
        for (t in listOf("", "timer", "alarm", "flashlight", "volume", "weather", "web_search", "remote", "reminder_add")) assertTrue(t, LockRules.harmlessTool(t, none))
        assertFalse(LockRules.harmlessTool("reminder_add", JSONObject().put("place", "arrive home")))
        // Every other tool waits, one added later too.
        val open = PhoneTools.names.filter { LockRules.harmlessTool(it, none) }.toSet()
        for (t in listOf("person", "person_note", "call", "text", "whatsapp", "contacts", "texts", "notifications", "notification_digest", "reply_notification", "calendar", "calendar_add", "my_day", "recall", "remember", "forget",
            "reminders", "location", "find_place", "look_at_photo", "screen_read", "tap", "open_app", "leave_for_pc", "pc_conversation", "carry_on_at_pc", "photos_to_pc", "shopping"))
            assertTrue(t, t in PhoneTools.names && t !in open)
        assertTrue(LockRules.harmlessTool("world_clock", JSONObject().put("action", "time").put("place", "Tokyo")))
        assertFalse("changes a setting", LockRules.harmlessTool("world_clock", JSONObject().put("action", "home").put("place", "Tokyo")))
        assertFalse(LockRules.harmlessTool("something_new", none))
        fun go(a: String) = LockRules.harmlessTool("on_the_move", JSONObject().put("action", a))
        assertTrue(go("stop")); listOf("start", "read", "leave", "status").forEach { assertFalse(it, go(it)) }
        assertTrue(LockRules.harmlessTool("note", JSONObject().put("action", "add"))); assertFalse(LockRules.harmlessTool("note", JSONObject().put("action", "read")))
    }

    /** The numbers are from kaldi-native-fbank, which made the model's training features. */
    @Test fun hearsWhatTheModelWasTrainedOn() {
        val x = FloatArray(1600) { ((3000 * sin(2 * PI * 440 * it / 16000) + 1000 * sin(2 * PI * 2500 * it / 16000) + (it % 7) * 20)).roundToInt().toFloat() }
        val f = Fbank.of(x)
        assertEquals(10, f.size)
        fun at(t: Int) = listOf(0, 10, 20, 40, 60, 79).map { f[t][it] }.toFloatArray()
        assertArrayEquals(floatArrayOf(12.876f, 17.487f, 17.313f, 13.67f, 16.267f, 8.186f), at(0), 0.02f)
        assertArrayEquals(floatArrayOf(6.737f, 12.583f, 10.488f, 5.091f, 4.619f, 6.167f), at(4), 0.02f)
        assertArrayEquals(floatArrayOf(13.03f, 17.526f, 17.287f, 14.381f, 16.278f, 12.289f), at(9), 0.02f)
    }

    @Test fun onlyTheVoiceCountsAndOnlyTheNewestOfIt() {
        val u = Utterance(); val frame = ByteArray(1280)
        repeat(100) { u.add(frame, 0.003f) }
        assertEquals(0, u.ms); assertEquals(0, u.sound().size)
        repeat(30) { u.add(frame, 0.2f) }; repeat(100) { u.add(frame, 0.003f) }
        assertEquals(1200, u.ms); assertTrue(u.sound().size / 1280 in 30..40)
        repeat(300) { u.add(frame, 0.2f) }
        assertEquals(5000, u.ms); assertEquals(125, u.sound().size / 1280)
        u.clear(); assertEquals(0, u.ms)
    }

    @Test fun aProfileComesFromOneVoiceOnly() {
        val a = VoicePrint.unit(floatArrayOf(1f, 0.1f, 0f)); val b = VoicePrint.unit(floatArrayOf(1f, 0f, 0.1f)); val c = floatArrayOf(0f, 1f, 0f)
        assertNotNull(VoiceLock.Profile.from(listOf(a, b, a)))
        assertNull(VoiceLock.Profile.from(listOf(a, b, c, a)))
        assertNull(VoiceLock.Profile.from(listOf(a, b)))
    }
}
