package app.jarvis.assistant

import android.content.Context
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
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
import org.robolectric.annotation.Config

/** The home moves from the desktop to a Raspberry Pi (core/home/move.py): the phone follows, and answers by itself there. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], manifest = Config.NONE)
class HubMoveTest {
    private val c: Context get() = RuntimeEnvironment.getApplication()
    private val p get() = Prefs(c)
    private val pi = MockWebServer()
    private val movedAt = 1_780_000_000L
    private val old = "http://192.168.1.5:8000"

    @Before fun linkedToTheDesktop() { pi.start(); p.baseUrl = old; p.deviceToken = "mine" }
    @After fun off() { connected(false); pi.shutdown() }

    private val new get() = pi.url("/").toString().trimEnd('/')
    private fun moved(url: String = new) = JSONObject().put("type", "hub_moved").put("url", url).put("name", "pi hub").put("at", movedAt)
    private fun knows(ok: Boolean) = pi.enqueue(if (ok) MockResponse().setBody("""{"ok":true,"token":"t"}""") else MockResponse().setResponseCode(401).setBody("""{"ok":false}"""))
    private fun connected(on: Boolean) = Hub::class.java.getDeclaredField("connected").apply { isAccessible = true }.set(null, on)

    @Test fun followsWithItsOwnKey() {
        knows(true)
        assertTrue(Hub.followHome(c, moved()))
        assertEquals(new, p.baseUrl)
        assertEquals("mine", p.deviceToken)
        val asked = pi.takeRequest()
        assertEquals("/api/device-login", asked.path)
        assertTrue(asked.body.readUtf8().contains("mine"))
        assertTrue(Hub.recent(1).last().text.contains("pi hub"))
        assertFalse("told again, nothing happens", Hub.followHome(c, moved()))
    }

    @Test fun staysWhenTheNewHubDoesNotKnowIt() {
        knows(false)
        assertFalse(Hub.followHome(c, moved())); assertEquals(old, p.baseUrl)
    }

    @Test fun staysWhenTheNewHubIsOutOfReach() {
        val url = new; pi.shutdown()
        assertFalse(Hub.followHome(c, moved(url))); assertEquals(old, p.baseUrl)
    }

    @Test fun staysWhenLinkedByHandSince() {
        p.pairedAt = movedAt * 1000 + 60_000
        assertFalse(Hub.followHome(c, moved())); assertEquals(old, p.baseUrl); assertEquals(0, pi.requestCount)
    }

    @Test fun goesBackWhenTheHomeDoes() {
        knows(true); assertTrue(Hub.followHome(c, moved()))
        val desktop = MockWebServer().apply { start(); enqueue(MockResponse().setBody("""{"ok":true,"token":"t"}""")) }
        try {
            val url = desktop.url("/").toString().trimEnd('/')
            assertTrue(Hub.followHome(c, moved(url).put("at", movedAt + 3600))); assertEquals(url, p.baseUrl)
        } finally { desktop.shutdown() }
    }

    @Test fun nonsenseIsIgnored() {
        assertFalse(Hub.followHome(c, moved(""))); assertFalse(Hub.followHome(c, moved().put("at", 0)))
        assertEquals(old, p.baseUrl)
    }

    @Test fun filesGoThroughAHubThatPassesThemOn() {
        connected(true); p.baseUrl = new
        Hub::class.java.getDeclaredField("prefs").apply { isAccessible = true }.set(null, p)
        Hub.onPc(c, JSONObject().put("talks", false))
        assertFalse("an older hub keeps them on the phone", Hub.files)
        FileDrop.send(c, listOf(FileDrop.Opened("trip.jpg", "photo".byteInputStream())), "laptop")
        waitFor { FileDrop.waiting(c).size == 1 }
        Thread.sleep(300); assertEquals(0, pi.requestCount)
        knows(true); pi.enqueue(MockResponse().setBody("""{"ok":true,"passed":"waiting"}"""))
        Hub.onPc(c, JSONObject().put("talks", false).put("files", true))
        assertTrue(Hub.files); assertFalse(Hub.pc)
        waitFor { FileDrop.waiting(c).isEmpty() }
        val up = generateSequence { pi.takeRequest(2, java.util.concurrent.TimeUnit.SECONDS) }.first { it.path == "/api/upload" }
        assertTrue(up.getHeader("X-File-Id").orEmpty().endsWith("@laptop"))
        assertTrue(up.body.readUtf8().contains("trip.jpg"))
        val said = org.robolectric.Shadows.shadowOf(c.getSystemService(android.app.NotificationManager::class.java))
        waitFor { said.allNotifications.any { it.extras.getString("android.title") == "At the hub, waiting for your PC" } }
    }

    private fun waitFor(what: () -> Boolean) {
        for (i in 0 until 100) { if (what()) return; Thread.sleep(50) }
        assertTrue(what())
    }

    @Test fun answersByItselfWhileLinkedToAHubWithoutAVoice() {
        c.getSharedPreferences("vault", Context.MODE_PRIVATE).edit().putString(SecretStore.GEMINI, "x").commit()
        @Suppress("UNCHECKED_CAST") (SecretStore::class.java.getDeclaredField("cache").apply { isAccessible = true }.get(null) as MutableMap<String, String>)[SecretStore.GEMINI] = "k-test"
        connected(true)
        assertFalse(Solo.active(c))
        Hub.onPc(c, JSONObject().put("talks", false))
        assertTrue(Solo.active(c))
        Hub.adopt(listOf(Protocol.Event.Said("user", "and the pump?"), Protocol.Event.Said("jarvis", "808 nm")))
        val back = LinkActions.run(c, "hand_back", JSONObject())
        val said = back.data!!.getJSONArray("turns"); val n = said.length()
        assertEquals("User: and the pump?", said.getString(n - 2)); assertEquals("Jarvis: 808 nm", said.getString(n - 1))
        val r = PhoneTools.run(c, "leave_for_pc", JSONObject().put("command", "lock the PC"))
        assertEquals("failed", r.optString("status")); assertEquals(0, p.pcQueue.length())
        Hub.onPc(c, JSONObject())                       // a PC says nothing about it
        assertFalse(Solo.active(c))
        assertFalse("a PC that talks knows it already", LinkActions.run(c, "hand_back", JSONObject()).data!!.has("turns"))
    }
}
