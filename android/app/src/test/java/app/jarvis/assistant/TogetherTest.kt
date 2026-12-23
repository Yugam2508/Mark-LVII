package app.jarvis.assistant

import android.app.AlarmManager
import android.app.Application
import android.app.NotificationManager
import android.content.Context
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
import java.time.Duration
import java.util.concurrent.CopyOnWriteArrayList

/**
 * The phone's features at the same time, as they are on a real day: a trigger that goes off while a question waits, two
 * questions on the lock screen, the PC's question beside the phone's. With the rig of [SoloPhoneTest].
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], manifest = Config.NONE, instrumentedPackages = ["app.jarvis.assistant"])
class TogetherTest {
    private val c: Application get() = RuntimeEnvironment.getApplication()
    private val server = MockWebServer()
    private val asked = CopyOnWriteArrayList<JSONObject>()
    private val replies = ArrayDeque<MockResponse>()

    private fun set(o: Any, name: String, v: Any?) = o.javaClass.getDeclaredField(name).apply { isAccessible = true }.set(o, v)

    @Before fun phone() {
        idle(java.time.Instant.now().toEpochMilli() - android.os.SystemClock.uptimeMillis())     // java.time goes by the real clock
        fresh(); set(Hub, "appContext", c)             // each test has an application of its own, the app only one
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                asked += JSONObject(request.body.readUtf8())
                return synchronized(replies) { replies.removeFirstOrNull() } ?: MockResponse().setResponseCode(500)
            }
        }
        TextTalk.urlFor = { server.url("/$it").toString() }
        c.getSharedPreferences("vault", Context.MODE_PRIVATE).edit().putString(SecretStore.GEMINI, "x").commit()
        @Suppress("UNCHECKED_CAST") (SecretStore::class.java.getDeclaredField("cache").apply { isAccessible = true }.get(null) as MutableMap<String, String>)[SecretStore.GEMINI] = "k-${System.nanoTime()}"
        // There is no manifest here, so the alarm's receiver is put in place by hand.
        org.robolectric.shadows.ShadowAlarmManager.setAutoSchedule(true)
        c.registerReceiver(ReminderReceiver(), android.content.IntentFilter(Reminders.FIRE), Context.RECEIVER_NOT_EXPORTED)
        network(true); assertTrue(Solo.active(c))
    }

    @After fun tidy() { c.getSystemService(NotificationManager::class.java).cancelAll(); Solo.approvals.take(); Solo.approvals.dropRest(); TextTalk.urlFor = Gemini::textUrl; try { server.shutdown() } catch (e: Exception) { } }

    /** As after Android ended the app: only what is on disk is left. */
    private fun fresh() {
        set(PhoneMemory, "book", null); set(Solo, "log", null)
        @Suppress("UNCHECKED_CAST") (Hub.javaClass.getDeclaredField("recentLines").apply { isAccessible = true }.get(Hub) as ArrayDeque<Any>).clear()
    }

    private fun network(up: Boolean) {
        val cm = c.getSystemService(ConnectivityManager::class.java)
        shadowOf(cm).setDefaultNetworkActive(up)
        if (!up) return
        val caps = ShadowNetworkCapabilities.newInstance(); shadowOf(caps).addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
        shadowOf(cm).setNetworkCapabilities(cm.activeNetwork, caps)
    }

    private fun idle(ms: Long) = shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(ms))
    private fun until(what: String, ok: () -> Boolean) {
        var n = 0
        while (!ok()) { shadowOf(Looper.getMainLooper()).idle(); Thread.sleep(5); if (++n > 800) throw AssertionError("never happened: $what\nsaid: ${said()}") }
    }
    private fun said() = Hub.recent(60).map { "${it.speaker}: ${it.text}" }
    private fun heard(s: String) = until(s) { said().any { it.startsWith("jarvis: ") && s in it } }

    private fun words(s: String) = JSONObject().put("text", s)
    private fun call(name: String, vararg a: Pair<String, Any>) = JSONObject().put("functionCall", JSONObject().put("id", "c${System.nanoTime()}").put("name", name).put("args", JSONObject(a.toMap())))
    private fun gemini(vararg parts: JSONObject) { synchronized(replies) { replies.addLast(MockResponse().setBody(JSONObject().put("candidates", JSONArray().put(JSONObject().put("content",
        JSONObject().put("role", "model").put("parts", JSONArray(parts.toList()))))).toString())) } }

    private fun text(who: String, what: String) = call("text", "who" to who, "message" to what)
    private val nm get() = shadowOf(c.getSystemService(NotificationManager::class.java))
    private fun question() = nm.allNotifications.firstOrNull { it.extras.getCharSequence("android.title").toString() == "Jarvis needs your OK" }?.extras?.getCharSequence("android.text")?.toString()
    /** The time comes for a rule made with "Do this at". */
    private fun goesOff(command: String) {
        val r = Triggers.Rule("t${System.nanoTime()}", Triggers.TIME, command, 7, 0, 127)
        Prefs(c).triggers = listOf(r); TriggerEngine.fire(c, android.content.Intent().putExtra("id", r.id)); Prefs(c).triggers = emptyList()
    }
    private fun press(ok: Boolean) {
        val a = nm.allNotifications.first { it.extras.getCharSequence("android.title").toString() == "Jarvis needs your OK" }.actions[if (ok) 1 else 0]
        ConfirmReceiver().onReceive(c, shadowOf(a.actionIntent).savedIntent)
        shadowOf(Looper.getMainLooper()).idle()
    }
    private fun ask(who: String, what: String) { gemini(text(who, what)); gemini(words("Send “$what”?")); Solo.send(c, "text $who $what"); heard("Send “$what”?") }

    // ── a trigger and a question of yours ────────────────────────────────────

    @Test fun aTriggerNeverTakesTheYesMeantForYourQuestion() {
        ask("91234567", "see you at eight")
        gemini(text("98765432", "I'm leaving now")); gemini(words("Waiting for your OK."))
        goesOff("Text 98765432 I'm leaving now"); heard("Waiting for your OK.")
        assertEquals("Text 91234567", Solo.approvals.waiting()?.title); assertEquals("Text 91234567", question())
        Solo.send(c, "cancel"); heard("Cancelled: Text 91234567")
        // The trigger's comes next. Words can't confirm it: they may be meant for something else.
        assertEquals("Text 98765432", Solo.approvals.waiting()?.title); assertEquals("Text 98765432", question())
        idle(3000); gemini(words("Hold the button for that one.")); Solo.send(c, "yes"); heard("Hold the button")
        assertEquals("Text 98765432", Solo.approvals.waiting()?.title)
        press(false); heard("Cancelled: Text 98765432"); assertEquals(null, Solo.approvals.waiting()); assertEquals(null, question())
    }

    @Test fun yourQuestionGoesAheadOfATriggers() {
        gemini(text("98765432", "I'm leaving now")); gemini(words("Waiting for your OK."))
        goesOff("Text 98765432 I'm leaving now"); heard("Waiting for your OK."); idle(60_000)
        ask("91234567", "see you at eight")
        assertEquals("Text 91234567", question()); idle(40_000)                 // longer than the trigger's own time was
        assertEquals("Text 91234567", Solo.approvals.waiting()?.title); assertFalse(said().any { "no answer" in it })
        Solo.send(c, "cancel"); heard("Cancelled: Text 91234567")
        assertEquals("Text 98765432", question()); idle(91_000); heard("I had no answer, so I didn't do this: Text 98765432"); assertEquals(null, question())
    }

    @Test fun aTriggersWordsAreNoAnswer() {
        ask("91234567", "see you at eight")
        gemini(words("Nothing was playing.")); goesOff("Stop the music and cancel the timer"); heard("Nothing was playing.")
        assertEquals("Text 91234567", Solo.approvals.waiting()?.title)
    }

    @Test fun aTriggerDoesNotVouchForWhatWasRead() {
        Solo.guard.read(); assertTrue(Solo.guard.asks("remember"))
        gemini(words("It is dry.")); goesOff("Tell me if it rains on the way there and back"); heard("It is dry.")
        assertTrue(Solo.guard.asks("remember"))
    }

    @Test fun aTriggerIsNotTakenForWhatYouTyped() {
        // Yours is still being answered when the trigger goes off: each is answered once, from its own words.
        gemini(words("Paris.")); gemini(words("Good evening."))
        Solo.send(c, "what is the capital of france"); goesOff("Say something nice about the evening"); heard("Paris."); heard("Good evening.")
        fun last(o: JSONObject) = o.getJSONArray("contents").let { it.getJSONObject(it.length() - 1) }.toString()
        assertEquals(1, asked.count { "capital" in last(it) }); assertEquals(1, asked.count { "evening" in last(it) }); assertEquals(2, asked.size)
    }

    // ── the lock screen ──────────────────────────────────────────────────────

    @Test fun theSecondQuestionStaysOnTheLockScreen() {
        gemini(text("91234567", "late"), text("98765432", "late")); gemini(words("Send both?"))
        Solo.send(c, "text both that I'm late"); heard("Send both?"); assertEquals("Text 91234567", question())
        press(false); heard("Cancelled: Text 91234567"); assertEquals("Text 98765432", question())
        press(true); assertEquals("Text 98765432", Solo.approvals.waiting()?.title); assertEquals("Text 98765432", question())     // a double tap
        idle(2500); press(false); heard("Cancelled: Text 98765432"); assertEquals(null, question())
    }

    @Test fun anOldButtonDoesNotConfirmTheNewWords() {
        ask("91234567", "seven")
        val old = shadowOf(nm.allNotifications.first { it.extras.getCharSequence("android.text").toString() == "Text 91234567" }.actions[1].actionIntent).savedIntent.let { android.content.Intent(it) }
        ask("91234567", "eight"); ConfirmReceiver().onReceive(c, old)
        assertTrue(Solo.approvals.waiting()!!.detail.contains("eight"))
    }

    @Test fun aYesThatTookAMomentToCheckIsForTheQuestionItWasSaidTo() {
        ask("91234567", "seven"); val first = Solo.approvals.waiting()!!
        ask("91234567", "eight")
        assertFalse(Solo.answerByWords("yes", first)); assertTrue(Solo.approvals.waiting()!!.detail.contains("eight"))
        assertTrue(Solo.answerByWords("cancel", Solo.approvals.waiting())); heard("Cancelled: Text 91234567")
    }

    @Test fun aCommandWhileAQuestionWaitsIsDoneAndNotTakenForANo() {
        ask("91234567", "see you at eight")
        assertEquals(false, Approvals.verdict("turn on do not disturb"))
        assertEquals("dnd", CommandRules.onPhone("turn on do not disturb")?.tool)
        gemini(words("It isn't allowed to.")); Solo.send(c, "turn on do not disturb"); until("tried") { said().last().startsWith("jarvis: ") }
        assertEquals("Text 91234567", Solo.approvals.waiting()?.title)
        listOf("cancel", "stop", "no", "don't", "wait", "never mind", "cancel that").forEach { assertTrue(it, CommandRules.onPhone(it)?.tool.isNullOrEmpty()) }
    }

    // ── the PC's question beside the phone's ─────────────────────────────────

    @Test fun thePcsQuestionHasItsOwnNotification() {
        ask("91234567", "see you at eight")
        ConfirmNote.update(c, Protocol.Event.Card("Send the email", "To: Asha", "confirm"))
        assertEquals(setOf("Text 91234567", "Send the email"), nm.allNotifications.map { it.extras.getCharSequence("android.text").toString() }.toSet())
        Solo.send(c, "cancel"); heard("Cancelled: Text 91234567")
        assertEquals("Send the email", question())
    }

    @Test fun aTriggerTellsThePcItIsOne() {
        val sent = CopyOnWriteArrayList<JSONObject>()
        val pc = object : okhttp3.WebSocket {
            override fun request() = okhttp3.Request.Builder().url("http://pc.test/").build()
            override fun queueSize() = 0L
            override fun send(text: String) = sent.add(JSONObject(text))
            override fun send(bytes: okio.ByteString) = true
            override fun close(code: Int, reason: String?) = true
            override fun cancel() { }
        }
        Hub.leaveForPc(c, "print the ticket", Hub.By.TRIGGER)
        assertEquals("trigger", Prefs(c).pcQueue.optJSONObject(0)?.optString("by"))
        set(Hub, "socket", pc); set(Hub, "connected", true)
        try {
            goesOff("Text Mum"); Hub.send("Text Asha")
            assertEquals(listOf("Text Mum" to "trigger", "Text Asha" to ""), sent.filter { it.optString("type") == "command" }.map { it.optString("text") to it.optString("by") })
            Hub.confirm(Protocol.Event.Card("Send a message", "To Asha", "confirm"), true)
            assertEquals("To Asha", sent.last { it.optString("type") == "confirm_answer" }.optString("detail"))
        } finally { set(Hub, "socket", null); set(Hub, "connected", false); Prefs(c).pcQueue = JSONArray() }
    }

    // ── reminders at a place ─────────────────────────────────────────────────

    @Test fun leavingIsNoticedOnce() {
        val r = Triggers.Rule("p1", Triggers.LEAVE, Triggers.REMIND_EACH + "Buy milk", place = "work", lat = 1.3, lon = 103.8)
        Prefs(c).triggers = listOf(r); PlaceStore.drop(c, r.id)
        fun shown() = nm.allNotifications.count { it.extras.getCharSequence("android.title").toString() == "Buy milk" }
        TriggerEngine.seen(c, r, false); assertEquals(0, shown())                 // the first look only tells where you are
        TriggerEngine.seen(c, r, true); TriggerEngine.seen(c, r, false); assertEquals(1, shown())
        c.getSystemService(NotificationManager::class.java).cancelAll()
        TriggerEngine.fire(c, android.content.Intent().putExtra("id", "p1").putExtra(android.location.LocationManager.KEY_PROXIMITY_ENTERING, false))
        assertEquals(0, shown()); Prefs(c).triggers = emptyList()                 // Android's own word for it, half an hour later
    }

    @Test fun placesAreLookedForOnlyWhenItCanMatter() {
        assertEquals(PlaceWatch.EVERY_MS, PlaceWatch.rest(100.0)); assertEquals(10 * 60_000L, PlaceWatch.rest(18_000.0)); assertEquals(30 * 60_000L, PlaceWatch.rest(500_000.0))
        assertTrue(PlaceWatch.still("192.168.1.5", "192.168.1.5")); assertFalse(PlaceWatch.still("", "")); assertFalse(PlaceWatch.still("192.168.1.5", "10.0.0.3"))
    }
}
