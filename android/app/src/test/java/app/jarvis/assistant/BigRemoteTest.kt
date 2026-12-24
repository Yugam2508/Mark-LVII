package app.jarvis.assistant

import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** The big screen's remote; the PC's half is checked in core/_room_display_tests.py. */
class BigRemoteTest {
    private fun state(s: String) = BigRemote.parse(JSONObject(s))

    @Test fun whatIsUp() {
        val s = state("""{"type":"big_state","up":true,"view":"show","index":1,"count":4,"title":"Next: a meeting","speaking":true}""")
        assertEquals("Next: a meeting  ·  2 of 4", s.words()); assertTrue(s.canTurn); assertTrue(s.canStop)
        val picture = state("""{"up":true,"view":"show","count":1,"title":"From your phone"}""")
        assertEquals("From your phone", picture.words()); assertFalse(picture.canTurn); assertTrue(picture.canStop)
        val room = state("""{"up":true,"view":"room"}"""); assertEquals("Room display", room.words()); assertFalse(room.canStop)
        val shut = state("{}"); assertFalse(shut.up || shut.canTurn || shut.canStop); assertEquals("The big screen is closed.", shut.words())
    }

    @Test fun picturesGetSmallerNeverLarger() {
        assertEquals(2560 to 1920, BigRemote.fit(4000, 3000)); assertEquals(640 to 480, BigRemote.fit(640, 480))
        assertEquals(1 to 2560, BigRemote.fit(1, 90000)); assertEquals(1 to 1, BigRemote.fit(0, 0))
    }

    @Test fun whatThePcSaysAboutAPicture() {
        val pc = MockWebServer()
        for (r in listOf(MockResponse().setBody("{\"ok\":true}"), MockResponse().setResponseCode(409).setBody("{\"error\":\"No screen here\"}"),
            MockResponse().setResponseCode(404), MockResponse().setResponseCode(500).setBody("oops"))) pc.enqueue(r)
        pc.start()
        val base = pc.url("/").toString().trimEnd('/')
        assertEquals(listOf("On the big screen", "No screen here", "Update Jarvis on your PC first", "The PC answered 500"),
            List(4) { BigRemote.post(OkHttpClient(), base, "t", byteArrayOf(1, 2)) })
        val got = pc.takeRequest()
        assertEquals("/api/big-screen", got.path); assertEquals("Bearer t", got.getHeader("Authorization")); assertEquals(2L, got.bodySize)
        pc.shutdown()
    }
}
