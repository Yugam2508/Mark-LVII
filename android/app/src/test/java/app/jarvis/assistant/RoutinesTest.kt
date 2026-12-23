package app.jarvis.assistant

import android.app.AlarmManager
import android.app.NotificationManager
import android.content.Context
import android.media.AudioManager
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.time.LocalDateTime
import java.time.ZoneId

/** The real [Routines] on a pretend phone with no PC: its clock, its steps, its notification and what the PC hears. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], manifest = Config.NONE)
class RoutinesTest {
    private val c: Context get() = RuntimeEnvironment.getApplication()
    private val zone = ZoneId.systemDefault()
    private val now get() = LocalDateTime.now().withSecond(0).withNano(0)
    private val media get() = c.getSystemService(AudioManager::class.java)

    @Before fun fresh() {
        Routines.javaClass.getDeclaredField("book").apply { isAccessible = true }.set(null, null)
        media.setStreamVolume(AudioManager.STREAM_MUSIC, 0, 0)
    }

    private fun volume(level: Int) = JSONObject().put("text", "volume $level").put("do", "volume").put("args", JSONObject().put("level", level))
    private fun table(at: LocalDateTime, vararg steps: JSONObject) = JSONObject().put("offset", zone.rules.getOffset(now).totalSeconds).put("home", JSONArray())
        .put("items", JSONArray().put(JSONObject().put("id", "routine:goodnight").put("name", "goodnight").put("once", at.toString()).put("steps", JSONArray(steps.toList()))))

    /** As if the timetable came [ago] minutes ago and the app last looked then. */
    private fun known(t: JSONObject, ago: Long = 60) {
        val b = RoutineBook().apply { val then = System.currentTimeMillis() - ago * 60_000; update(t, then); looked = then }
        c.getSharedPreferences("jarvis_routines", Context.MODE_PRIVATE).edit().putString("book", b.toJson()).commit()
    }

    private fun notes() = shadowOf(c.getSystemService(NotificationManager::class.java)).allNotifications.map { it.extras.getString("android.title") to it.extras.getString("android.text") }
    private fun loud() = media.getStreamVolume(AudioManager.STREAM_MUSIC) > 0

    @Test fun runsItsPartOnTimeAndTellsBothSides() {
        val at = now
        known(table(at, volume(50), JSONObject().put("text", "lock the pc").put("pc", true)))
        Routines.tick(c)
        assertTrue(loud())
        assertEquals("Goodnight: volume 50. Left out: lock the pc (needs your PC).", notes().single().second)
        val r = Routines.report(c).getJSONObject(0)
        assertEquals("routine:goodnight@$at", r.getString("due")); assertTrue(r.getBoolean("finished"))
        // The PC wakes up and asks for the same thing.
        val due = JSONObject().put("level", 50).put("due", "routine:goodnight@$at")
        assertTrue(Routines.answer(c, "volume", due)!!.data!!.getBoolean("already"))
        assertNull(Routines.answer(c, "volume", JSONObject().put("level", 50)))          // asked for by itself
        media.setStreamVolume(AudioManager.STREAM_MUSIC, 0, 0)
        Routines.tick(c)
        assertFalse(loud()); assertEquals(1, notes().size)
    }

    /** Linked, and the PC's last message had the timetable. [there]: does it still answer? */
    private fun linked(there: Boolean, body: () -> Unit) {
        val pc = MockWebServer().apply { repeat(4) { enqueue(if (there) MockResponse().setBody("""{"ok":true,"token":"t"}""") else MockResponse().setResponseCode(500)) } }
        Prefs(c).baseUrl = pc.url("/").toString().trimEnd('/'); Prefs(c).deviceToken = "d"; connected(true)
        try { body() } finally { connected(false); pc.shutdown() }
    }

    private fun connected(on: Boolean) = Hub::class.java.getDeclaredField("connected").apply { isAccessible = true }.set(null, on)

    @Test fun leavesItToAPcThatIsOn() {
        val at = now
        known(table(at, volume(50))); linked(true) {
            Routines.onPc(c, table(at, volume(50))); Routines.tick(c)
            assertFalse(loud()); assertTrue(notes().isEmpty()); assertEquals(0, Routines.report(c).length())
        }
    }

    @Test fun doesItWhenThePcOnlyLooksConnected() {
        val at = now
        known(table(at, volume(50))); linked(false) { Routines.onPc(c, table(at, volume(50))); Routines.tick(c); assertTrue(loud()) }
    }

    @Test fun doesItWhenOnlyALaptopWithoutTheRoutinesIsOn() {
        known(table(now, volume(50))); linked(true) { Routines.onPc(c, null); Routines.tick(c); assertTrue(loud()) }
    }

    @Test fun leavesAloneWhatAPcHasBegun() {
        val at = now; known(table(at, volume(50)))
        assertNull(Routines.answer(c, "volume", JSONObject().put("level", 50).put("due", "routine:goodnight@$at")))
        Routines.tick(c)
        assertFalse(loud()); assertTrue(notes().isEmpty()); assertEquals(0, Routines.report(c).length())
    }

    @Test fun offersWhatWasMissed() {
        known(table(now.minusMinutes(40), volume(50)))
        Routines.tick(c)
        assertFalse(loud()); assertEquals("Missed: goodnight", notes().single().first)
        Routines.tick(c); assertEquals(1, notes().size)
        assertTrue(Routines.runNow(c, "good night").text.startsWith("Goodnight: volume 50")); assertTrue(loud())
        assertEquals(0, Routines.report(c).length())
    }

    @Test fun nothingWhenSwitchedOffOrAbroad() {
        known(table(now, volume(50)))
        Prefs(c).phoneRoutines = false; Routines.tick(c); assertFalse(loud())
        Prefs(c).phoneRoutines = true; Routines.javaClass.getDeclaredField("book").apply { isAccessible = true }.set(null, null)
        known(table(now, volume(50)).apply { put("offset", getInt("offset") + 3600) }); Routines.tick(c)
        assertFalse(loud()); assertTrue(notes().isEmpty())
    }

    @Test fun acNeedsHomeAndSetsNoFalseState() {
        known(table(now, JSONObject().put("text", "AC to 26").put("do", "ir").put("device", "ac").put("button", "temp_26")).put("home", JSONArray().put("192.168.1.0/24")))
        Routines.tick(c)
        assertTrue(notes().single().second!!.contains("isn't on your home Wi-Fi")); assertEquals(0L, Prefs(c).acAt)
    }

    @Test fun wakesUpForTheNextOne() {
        val at = now.plusHours(3)
        Routines.onPc(c, table(at, volume(50)))
        val alarm = shadowOf(c.getSystemService(AlarmManager::class.java)).nextScheduledAlarm
        assertNotNull(alarm); assertEquals(RoutineBook.millis(at, zone), alarm!!.triggerAtTime)
        Routines.onPc(c, null)                                          // a laptop links: the hub's timetable stays
        assertEquals(1, Routines.items(c).size)
    }
}
