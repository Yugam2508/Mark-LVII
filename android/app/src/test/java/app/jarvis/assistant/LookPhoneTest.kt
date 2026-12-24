package app.jarvis.assistant

import android.app.Application
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.Looper
import android.provider.ContactsContract
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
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

/** Looking through the camera, typed and by button: a pretend camera and a pretend Gemini around the real tools. Speech is in [SoloVoiceTest]. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], manifest = Config.NONE, instrumentedPackages = ["app.jarvis.assistant"])
class LookPhoneTest {
    private val c: Application get() = RuntimeEnvironment.getApplication()
    private val server = MockWebServer()
    private val asked = CopyOnWriteArrayList<JSONObject>()
    private val replies = ArrayDeque<MockResponse>()
    private val eye = object : Looking.Eye {
        var taken = 0; var closed = false; var lamp = false
        override fun picture(side: Int, got: (ByteArray?) -> Unit) { taken++; got("JPEG$side".toByteArray()) }
        override fun light(on: Boolean): Boolean { lamp = on; return true }
        override fun close() { closed = true; Looking.closed(this) }
    }

    private fun set(o: Any, name: String, v: Any?) = o.javaClass.getDeclaredField(name).apply { isAccessible = true }.set(o, v)

    @Before fun phone() {
        idle(java.time.Instant.now().toEpochMilli() - android.os.SystemClock.uptimeMillis())
        set(PhoneMemory, "book", null); set(Solo, "log", null); set(Hub, "appContext", c)
        @Suppress("UNCHECKED_CAST") (Hub.javaClass.getDeclaredField("recentLines").apply { isAccessible = true }.get(Hub) as ArrayDeque<Any>).clear()
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse { asked += JSONObject(request.body.readUtf8()); return synchronized(replies) { replies.removeFirstOrNull() } ?: MockResponse().setResponseCode(500) }
        }
        TextTalk.urlFor = { server.url("/$it").toString() }
        c.getSharedPreferences("vault", Context.MODE_PRIVATE).edit().putString(SecretStore.GEMINI, "x").commit()
        @Suppress("UNCHECKED_CAST") (SecretStore::class.java.getDeclaredField("cache").apply { isAccessible = true }.get(null) as MutableMap<String, String>)[SecretStore.GEMINI] = "k-${System.nanoTime()}"
        val cm = c.getSystemService(ConnectivityManager::class.java)
        shadowOf(cm).setDefaultNetworkActive(true)
        shadowOf(cm).setNetworkCapabilities(cm.activeNetwork, ShadowNetworkCapabilities.newInstance().also { shadowOf(it).addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) })
        assertTrue(Solo.active(c)); Solo.guard.userSpoke()
    }

    @After fun tidy() {
        Looking.closed(eye); MainActivity.visible = false
        Solo.approvals.take(); Solo.approvals.dropRest(); Solo.guard.userSpoke()
        TextTalk.urlFor = Gemini::textUrl; try { server.shutdown() } catch (e: Exception) { }
    }

    private fun idle(ms: Long) = shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(ms))
    private fun until(what: String, ok: () -> Boolean) { var n = 0; while (!ok()) { shadowOf(Looper.getMainLooper()).idle(); Thread.sleep(5); if (++n > 800) throw AssertionError("never happened: $what\nsaid: ${said()}") } }
    private fun said() = Hub.recent(60).map { "${it.speaker}: ${it.text}" }
    private fun heard(s: String) = until(s) { said().any { it.startsWith("jarvis: ") && s in it } }
    private fun words(s: String) = JSONObject().put("text", s)
    private fun call(name: String, vararg a: Pair<String, Any>) = JSONObject().put("functionCall", JSONObject().put("id", "c${System.nanoTime()}").put("name", name).put("args", JSONObject(a.toMap())))
    private fun gemini(vararg parts: JSONObject) { synchronized(replies) { replies.addLast(MockResponse().setBody(JSONObject().put("candidates", JSONArray().put(JSONObject().put("content",
        JSONObject().put("role", "model").put("parts", JSONArray(parts.toList()))))).toString())) } }
    private fun run(name: String, vararg a: Pair<String, Any>) = PhoneTools.run(c, name, JSONObject(a.toMap()))
    private fun waiting() = Solo.approvals.waiting()?.title

    @Test fun aButtonGetsAnAnswerFromOnePicture() {
        Looking.opened(eye)
        gemini(call("camera", "action" to "look", "question" to "what is it")); gemini(words("A fuse box, second switch down.")); gemini(words("A fuse box. The second switch is down."))
        Solo.send(c, LookActivity.WHAT); heard("The second switch is down")
        assertEquals(1, eye.taken)
        assertTrue("[CAMERA]" in asked[0].toString()); assertTrue(java.util.Base64.getEncoder().encodeToString("JPEG1600".toByteArray()) in asked[1].toString())
        // Nothing was written to the phone.
        assertEquals(0, shadowOf(c.contentResolver).insertStatements.size)
    }

    @Test fun whatItSeesIsOnlyWrittenDownAfterAYes() {
        Looking.opened(eye)
        listOf("reminder_add" to arrayOf("what" to "Bin day", "date" to "tomorrow", "time" to "07:00"), "note" to arrayOf("action" to "add", "text" to "Gate code"), "shopping" to arrayOf("action" to "add", "items" to "milk"),
            "calendar_add" to arrayOf("title" to "Gig", "date" to "tomorrow"), "remember" to arrayOf("category" to "notes", "key" to "x", "value" to "y"), "open_url" to arrayOf("url" to "https://example.com")).forEach { (tool, a) ->
            Solo.guard.userSpoke()                                 // speaking again clears nothing while it still looks
            assertEquals(tool, "waiting", run(tool, *a).optString("status")); Solo.approvals.take()
        }
        run("reminder_add", "what" to "Bin day", "date" to "tomorrow", "time" to "07:00"); assertEquals("Remind you: Bin day", waiting())
        assertTrue(Reminders.all(c).isEmpty())
        Solo.send(c, "yes"); if (Reminders.all(c).isEmpty()) { idle(3000); Solo.send(c, "yes") }
        until("set") { Reminders.all(c).any { it.what == "Bin day" } }
    }

    @Test fun lookingThingsUpAndTheTorchNeedNoYes() {
        Looking.opened(eye)
        assertEquals("done", run("flashlight", "on" to true).optString("status")); assertTrue(eye.lamp)
        run("note", "action" to "read", "text" to "last"); run("shopping", "action" to "show"); assertNull(waiting())
    }

    @Test fun afterwardsYourNextWordsCountAgain() {
        Looking.opened(eye); Looking.closed(eye)
        assertTrue(Solo.guard.asks("note")); Solo.guard.userSpoke(); assertFalse(Solo.guard.asks("note")); assertFalse(Solo.guard.asks("reminder_add"))
    }

    @Test fun openingNeedsThePageAndTheUser() {
        assertEquals("failed", run("camera", "action" to "look").optString("status"))                 // no picture, so nothing from outside was read
        MainActivity.visible = true
        assertEquals("The camera is opening. Point it at something and ask.", run("camera", "action" to "open").optString("text"))
        assertEquals(LookActivity::class.java.name, shadowOf(c).nextStartedActivity.component?.className)
        // Something Jarvis read asked for it: then you are asked.
        Solo.guard.read(); assertEquals("waiting", run("camera", "action" to "open").optString("status")); assertNull(shadowOf(c).nextStartedActivity)
        Solo.approvals.take(); Solo.guard.userSpoke()
        gemini(call("camera", "action" to "open")); gemini(words("Only you can do that.")); Solo.automatic(c, "show me what the camera sees at night"); heard("Only you can do that")
        assertNull(shadowOf(c).nextStartedActivity); assertTrue("not an automation" in asked.last().toString())
    }

    @Test fun closingByWords() { Looking.opened(eye); Solo.send(c, "close the camera"); heard("The camera is off"); assertTrue(eye.closed); assertFalse(Looking.on) }

    @Test fun aContactIsFilledInAndNotSaved() {
        MainActivity.visible = true; Looking.opened(eye)
        val r = run("contact_add", "name" to "Ana Lim", "phone" to "+65 6123 4567", "company" to "Lim Tiles")
        assertEquals("waiting", r.optString("status")); assertTrue("NOT saved" in r.optString("text")); assertNull(waiting())
        val i = shadowOf(c).nextStartedActivity
        assertEquals(Intent.ACTION_INSERT, i.action); assertEquals("Ana Lim", i.getStringExtra(ContactsContract.Intents.Insert.NAME)); assertEquals("+65 6123 4567", i.getStringExtra(ContactsContract.Intents.Insert.PHONE))
        assertFalse(i.hasExtra(ContactsContract.Intents.Insert.EMAIL)); assertEquals("failed", run("contact_add").optString("status"))
    }

    // ── the page itself, without a camera ────────────────────────────────────

    @Test fun thePageAsksForTheCameraAndIsOffUntilThen() {
        val a = org.robolectric.Robolectric.buildActivity(LookActivity::class.java).setup()
        assertFalse(Looking.on); assertTrue(MainActivity.visible)
        assertTrue(android.Manifest.permission.CAMERA in shadowOf(a.get()).lastRequestedPermission.requestedPermissions)
        a.pause().stop().destroy(); assertFalse(MainActivity.visible)
    }

    @Test fun theCameraGoesOffWithThePage() {
        shadowOf(c).grantPermissions(android.Manifest.permission.CAMERA)
        val a = org.robolectric.Robolectric.buildActivity(LookActivity::class.java).setup()
        assertTrue(Looking.on); assertTrue(Solo.active(c))
        a.pause(); assertTrue(Looking.on)                          // only covered, by a question of Android's for instance
        a.stop(); assertFalse(Looking.on)
        a.start().resume(); assertTrue(Looking.on)
        idle(LookRules.IDLE_MS + 30_000); assertFalse(Looking.on)       // nobody said or touched anything
        a.pause().stop().destroy()
    }
}
