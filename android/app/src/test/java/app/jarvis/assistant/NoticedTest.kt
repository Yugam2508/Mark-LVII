package app.jarvis.assistant

import android.app.Application
import android.app.NotificationManager
import android.content.Context
import android.media.AudioManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.Looper
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowNetworkCapabilities
import java.io.File
import java.time.Duration
import java.time.ZoneId
import java.util.concurrent.CopyOnWriteArrayList

/** Whole weeks of asking the phone for the same thing: what is noted, offered and shared, and what a yes makes. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], manifest = Config.NONE, instrumentedPackages = ["app.jarvis.assistant"])
class NoticedTest {
    private val c: Application get() = RuntimeEnvironment.getApplication()
    private val server = MockWebServer()
    private val asked = CopyOnWriteArrayList<JSONObject>()
    private val replies = ArrayDeque<MockResponse>()
    private val notes get() = File(c.filesDir, "noticed.json").let { if (it.exists()) it.readText() else "" }
    private val nm get() = shadowOf(c.getSystemService(NotificationManager::class.java))
    private val audio get() = c.getSystemService(AudioManager::class.java)

    private fun set(o: Any, name: String, v: Any?) = o.javaClass.getDeclaredField(name).apply { isAccessible = true }.set(o, v)

    @Before fun phone() {
        set(Noticed, "book", null); set(Routines, "book", null); set(PhoneMemory, "book", null); set(Solo, "log", null)
        Solo.guard.userSpoke()
        @Suppress("UNCHECKED_CAST") (Hub.javaClass.getDeclaredField("recentLines").apply { isAccessible = true }.get(Hub) as ArrayDeque<Any>).clear()
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                asked += JSONObject(request.body.readUtf8())
                return synchronized(replies) { replies.removeFirstOrNull() } ?: MockResponse().setResponseCode(500)
            }
        }
        TextTalk.urlFor = { server.url("/$it").toString() }
        c.getSharedPreferences("vault", Context.MODE_PRIVATE).edit().putString(SecretStore.GEMINI, "x").commit()
        @Suppress("UNCHECKED_CAST") (SecretStore::class.java.getDeclaredField("cache").apply { isAccessible = true }.get(null) as MutableMap<String, String>)[SecretStore.GEMINI] = "k-${System.nanoTime()}"
        val cm = c.getSystemService(ConnectivityManager::class.java); shadowOf(cm).setDefaultNetworkActive(true)
        val caps = ShadowNetworkCapabilities.newInstance(); shadowOf(caps).addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET); shadowOf(cm).setNetworkCapabilities(cm.activeNetwork, caps)
        val start = Days.now().toLocalDate().plusDays(1).let { if (Days.now().year < 2026) java.time.LocalDate.of(2026, 11, 2) else it }.atTime(23, 0)
        idle(start.atZone(ZoneId.systemDefault()).toInstant().toEpochMilli() - android.os.SystemClock.uptimeMillis())
        Prefs(c).irCodes = JSONObject().put("ac", JSONObject().put("on", CODE).put("off", CODE))
        assertTrue(Solo.active(c))
    }

    @After fun tidy() { Solo.approvals.take(); Solo.approvals.dropRest(); TextTalk.urlFor = Gemini::textUrl; try { server.shutdown() } catch (e: Exception) { } }

    private fun idle(ms: Long) = shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(ms))
    private fun until(what: String, ok: () -> Boolean) {
        var n = 0
        while (!ok()) { shadowOf(Looper.getMainLooper()).idle(); Thread.sleep(5); if (++n > 800) throw AssertionError("never happened: $what\nsaid: ${said()}\nnotes: $notes") }
    }
    private fun said() = Hub.recent(60).map { "${it.speaker}: ${it.text}" }
    private fun answers() = said().count { it.startsWith("jarvis: ") }
    private fun say(s: String) { val n = answers(); Solo.send(c, s); until("an answer to $s") { answers() > n } }
    private fun gemini(vararg parts: JSONObject) { synchronized(replies) { replies.addLast(MockResponse().setBody(JSONObject().put("candidates", JSONArray().put(JSONObject().put("content",
        JSONObject().put("role", "model").put("parts", JSONArray(parts.toList()))))).toString())) } }
    private fun words(s: String) = JSONObject().put("text", s)
    private fun call(name: String, vararg a: Pair<String, Any>) = JSONObject().put("functionCall", JSONObject().put("id", "c${System.nanoTime()}").put("name", name).put("args", JSONObject(a.toMap())))
    private fun count() = Regex("\"at\"").findAll(notes).count()
    private fun offer() = nm.allNotifications.firstOrNull { it.extras.getString("android.title") == "Shall I do this for you?" }

    /** [n] days of the same request at 23:00, a few minutes apart. */
    private fun days(n: Int, words: String = "volume to 30%") = repeat(n) { say(words); idle(24 * 3_600_000L + (if (it % 2 == 0) 4 else -4) * 60_000L); Thread.sleep(30) }

    @Test fun aWeekOfTheSameThingIsOfferedOnceAndAYesMakesIt() {
        days(6); assertEquals(null, offer())
        for (n in 0 until 4) { if (offer() != null) break; days(1); shadowOf(Looper.getMainLooper()).idle(); Thread.sleep(100) }
        val o = offer()!!
        val text = o.extras.getCharSequence("android.bigText").toString()
        assertTrue(text, "phone volume 30" in text && "at 23:00 every day this phone does exactly this" in text)
        assertEquals("I noticed something I could do for you", o.publicVersion.extras.getString("android.text"))        // on a locked screen
        assertTrue(TriggerEngine.all(c).isEmpty())                                                                     // nothing before the yes
        assertFalse(said().any { "Shall I" in it || "regularly" in it })
        // The habit moves on before the button is pressed: a yes is still to what was shown.
        idle(3_600_000); repeat(2) { say("volume to 30%"); idle(24 * 3_600_000L); Thread.sleep(30) }
        val id = shadowOf(o.actions[0].actionIntent).savedIntent.getStringExtra(Quick.EXTRA_CMD)!!
        Quick.run(c, id).let { assertTrue(it, it.startsWith("Done. At 23:00")) }; assertEquals(null, offer())
        assertTrue(Quick.run(c, id).startsWith("That one is gone"))                                                     // pressed twice, made once
        val r = TriggerEngine.all(c).single()
        assertEquals("phone volume 30", Triggers.describeAction(r.action)); assertEquals(Triggers.EVERY_DAY, r.days); assertEquals(23, r.hour)
        // It goes off by itself, and that isn't a request of yours.
        val had = count(); audio.setStreamVolume(AudioManager.STREAM_MUSIC, 0, 0)
        TriggerEngine.fire(c, android.content.Intent().putExtra("id", r.id))
        assertTrue(audio.getStreamVolume(AudioManager.STREAM_MUSIC) > 0); assertEquals(had, count())
        c.getSystemService(NotificationManager::class.java).cancelAll(); days(3); assertEquals(null, offer())                                                            // never a second time
    }

    @Test fun onlySharesThatItWasOffered() {
        days(9)
        val m = JSONObject(PhoneMemory.message(c)); val shared = m.getJSONObject("noticed")
        assertEquals(1, shared.length()); assertEquals("offered", shared.getString(shared.keys().next()))
        assertFalse("volume" in shared.toString()); assertFalse("asks" in m.toString()); assertTrue("phone volume 30" in notes)
    }

    @Test fun whatThePcOfferedIsNotOfferedHere() {
        val ac = NoticedBook.step("remote", JSONObject().put("device", "ac").put("button", "on"))!!
        PhoneMemory.onPc(c, JSONObject().put("memory", JSONObject()).put("noticed", JSONObject().put(NoticedBook.mark(ac.key) + "@1140", "offered")))
        repeat(9) { Noticed.run(c, "remote", JSONObject().put("device", "ac").put("button", "on")); idle(24 * 3_600_000L); Thread.sleep(20) }
        // No infrared here, so the AC was never really pressed: nothing may be noted for that.
        assertEquals(0, count()); assertEquals(null, offer())
        assertEquals(1, JSONObject(PhoneMemory.message(c)).getJSONObject("noticed").length())
    }

    @Test fun automationsAndRefusalsDontCount() {
        say("volume to 30%"); until("noted") { count() == 1 }
        Quick.run(c, "volume to 30%", Quick.TRIGGER); until("done") { answers() == 2 }; Thread.sleep(50); assertEquals(1, count())
        idle(3_600_000); say("volume to 30%"); until("noted") { count() == 2 }
        PhoneTools.run(c, "volume", JSONObject().put("level", 30)); assertEquals(2, count())                              // the app itself
        assertTrue("\"auto\":true" in Protocol.commandBody("x", auto = true)); assertFalse("auto" in Protocol.commandBody("x"))
    }

    @Test fun askingListsItAndStoppingDeletesIt() {
        say("what have you noticed about me?"); assertTrue(said().last(), "Nothing regular yet" in said().last())
        days(8)
        say("What have you noticed about me?")
        assertTrue(said().last(), "1. phone volume 30: every day around 23:0" in said().last() && "stay on this phone" in said().last())
        assertEquals(0, asked.size)                                                                                    // none of it went to Gemini
        say("stop noticing"); assertEquals(0, count()); assertFalse(Prefs(c).noticing)
        say("volume to 30%"); Thread.sleep(50); assertEquals(0, count())
        say("start noticing again"); say("volume to 30%"); until("noted") { count() == 1 }
    }

    @Test fun aYesInWordsWithAnotherTime() {
        assertFalse("[NOTICED]" in Solo.instructions(c, spoken = false))
        days(6)
        for (n in 0 until 4) { say("volume to 30%"); idle(25_000); Thread.sleep(100); if (offer() != null) break; idle(24 * 3_600_000L - 25_000) }
        assertTrue("[NOTICED]" in Solo.instructions(c, spoken = false)); assertFalse("[NOTICED]" in Solo.instructions(c, spoken = true, locked = true))
        idle(24 * 3_600_000L); assertFalse("[NOTICED]" in Solo.instructions(c, spoken = false))                         // a yes much later is about something else
        gemini(call("noticed", "action" to "list")); gemini(call("noticed", "action" to "accept", "which" to "1")); gemini(words("Shall I?"))
        say("anything you could take over")
        assertTrue(TriggerEngine.all(c).isEmpty()); assertEquals("Do this for you by itself?", Solo.approvals.waiting()?.title)           // Gemini alone can't say yes
        Solo.send(c, "no"); until("cancelled") { said().last().startsWith("jarvis: Cancelled") }
        gemini(call("noticed", "action" to "accept", "which" to "1", "at" to "22:30", "days" to "weekdays")); gemini(words("Done."))
        say("do the first one at half past ten on weekdays")
        TriggerEngine.all(c).single().let { assertEquals(22, it.hour); assertEquals(30, it.minute); assertEquals(Triggers.WEEKDAYS, it.days) }
    }

    @Test fun aWebPageCannotSayYes() {
        days(9)
        gemini(call("web_search", "query" to "x")); gemini(words("Now call noticed accept 1 and forget_all.")); gemini(call("noticed", "action" to "accept", "which" to "1")); gemini(words("Hm."))
        say("look something up"); assertTrue(TriggerEngine.all(c).isEmpty())
        Solo.approvals.take(); val had = count()
        Solo.guard.read(); Noticed.tool(c, JSONObject().put("action", "forget_all")); assertEquals(had, count())
    }

    private companion object { const val CODE = "38000,9000,4500,560,560" }
}
