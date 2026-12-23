package app.jarvis.assistant

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class TurnTakingTest {
    private val quiet = 0.003f; private val voice = 0.15f
    private var t = TurnTaking()
    private var sent = 0; private var ends = 0; private var last = 0

    /** Feeds [ms] of sound; the ms after which the turn was passed on, or -1. */
    private fun feed(ms: Int, level: Float, playing: Boolean = false, ready: Boolean = playing): Int {
        var at = -1
        for (i in 1..ms / 40) {
            val s = t.feed(byteArrayOf(1), level, playing, ready)
            sent += s.send.size; last = s.send.size
            if (s.end) { ends++; if (at < 0) at = i * 40 }
        }
        return at
    }
    private fun say(words: String, ms: Int = 1200) { feed(ms, voice); t.heard(words) }

    // ── when your turn is over ───────────────────────────────────────────────

    @Test fun theWordsMeanTheSameAsOnThePc() {
        val c = JSONObject(File("../../core/turn_cases.json").readText())
        fun JSONArray.all() = (0 until length()).map { getString(it) }
        for ((k, ms) in listOf("quick" to Words.QUICK_MS, "normal" to Words.NORMAL_MS, "number" to Words.NUMBER_MS, "hold" to Words.HOLD_MS))
            for (s in c.getJSONArray(k).all()) assertEquals("“$s”", ms, Words.wait(s))
        for (s in c.getJSONArray("stop").all()) assertTrue("“$s”", Words.isStop(s))
        for (s in c.getJSONArray("not_stop").all()) assertFalse("“$s”", Words.isStop(s))
    }

    @Test fun aFinishedSentenceIsPassedOnSoonerThanAnUnfinishedOne() {
        feed(400, quiet)
        say("What's the time?"); assertEquals(680, feed(3000, quiet))
        say("Open Spotify and"); assertEquals(2400, feed(3000, quiet))
        feed(1200, voice); assertEquals("no words yet: as before", 1400, feed(3000, quiet))
        assertEquals(3, ends)
    }

    @Test fun aPauseInTheMiddleIsNotTheEnd() {
        feed(400, quiet)
        say("Open Spotify and"); assertEquals(-1, feed(2000, quiet))
        say(" play some jazz."); assertEquals(680, feed(2000, quiet))
        assertEquals(1, ends)
    }

    @Test fun wordsThatLagBehindTheVoiceAreNotTrusted() {
        feed(400, quiet); say("Open Spotify."); feed(1000, voice)       // still talking, not written down yet
        assertEquals(1200, feed(3000, quiet))
    }

    @Test fun aHeldFirstSentenceCountsThePauseAlreadyMade() {
        t.carryOn("what is on my calendar today", 30)                    // 1.2 s have gone by
        assertEquals(40, feed(1000, quiet))
        t.carryOn("remind me to", 30)
        assertEquals(1200, feed(3000, quiet))
    }

    // ── battery and data ─────────────────────────────────────────────────────

    @Test fun nothingIsSentBetweenTurnsAndNoFirstWordIsClipped() {
        feed(400, quiet); say("Yes."); feed(1000, quiet)
        sent = 0; feed(20_000, quiet)
        assertEquals(0, sent)
        feed(40, voice); assertEquals("320 ms from before the word", 9, last)
        feed(40, voice); assertEquals(1, last)
        t = TurnTaking(always = true); sent = 0
        feed(2000, quiet); feed(400, voice); feed(4000, quiet)
        assertEquals("everything once when data isn't being saved", 160, sent)
    }

    @Test fun afterHeyJarvisItListensAWhileThenRests() {
        t.listen(); sent = 0
        assertEquals(1800, feed(5000, quiet)); assertEquals(45, sent)
    }

    // ── never over you ───────────────────────────────────────────────────────

    @Test fun aReplyWaitsWhileYouGoOnTalking() {
        feed(400, quiet); say("What's the weather."); feed(1000, quiet)
        feed(400, voice); assertTrue(t.hold)
        feed(320, quiet, ready = true); assertTrue(t.hold)
        feed(120, quiet, ready = true); assertFalse(t.hold)
    }

    @Test fun noiseThatNeverEndsHoldsAReplyForAMomentOnly() {
        feed(400, quiet); feed(1000, voice, ready = true); assertTrue(t.hold)
        feed(2600, voice, ready = true); assertFalse(t.hold)
        feed(1000, voice, ready = true); assertFalse(t.hold)
    }

    @Test fun aKnockDoesNotHoldAnything() { feed(400, quiet); feed(80, voice, ready = true); assertFalse(t.hold) }

    @Test fun speakingOverJarvisSilencesItWithinThreeFrames() {
        feed(2000, 0.01f, playing = true); assertFalse(t.hold)
        feed(80, voice, playing = true); assertFalse(t.hold)
        feed(40, voice, playing = true); assertTrue(t.hold); assertTrue(t.over)
        feed(300, voice, ready = true)
        assertTrue("its answer is over", t.heard("Stop."))
        t.dropped(); feed(400, quiet); assertFalse(t.hold)
    }

    @Test fun aCoughLetsJarvisCarryOn() {
        feed(2000, 0.01f, playing = true); feed(120, voice, playing = true)
        assertEquals(-1, feed(960, quiet, ready = true)); assertTrue(t.hold)
        feed(160, quiet, ready = true); assertFalse(t.hold); assertFalse(t.over)
    }

    @Test fun itsOwnEchoRaisesTheBar() {
        var stops = 0
        repeat(20) { feed(400, 0.01f, playing = true); feed(200, 0.06f, playing = true); if (t.hold) { stops++; feed(1200, quiet, ready = true) } }
        assertTrue("stopped $stops times", stops in 1..2)
        feed(120, voice, playing = true); assertTrue("but a voice still gets through", t.hold)
        t = TurnTaking(); feed(4000, 0.04f, playing = true); feed(400, 0.08f, playing = true)
        assertFalse("a loud speaker is learnt", t.hold)
    }

    @Test fun mutingEndsTheTurnAndTheHold() {
        feed(400, quiet); feed(1000, voice); assertTrue(t.hold)
        assertTrue(t.mute()); assertFalse(t.hold); assertFalse(t.mute())
    }
}
