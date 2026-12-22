package app.jarvis.assistant

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class FirstWordsTest {
    private val f = FirstWords()
    private var n = 0
    /** Feeds [frames] of one loudness; the first thing it decides, or WAIT. */
    private fun feed(frames: Int, level: Float): FirstWords.Next {
        repeat(frames) { f.feed(byteArrayOf((n++).toByte()), level).let { if (it != FirstWords.Next.WAIT) return it } }
        return FirstWords.Next.WAIT
    }

    @Test fun aShortSentenceEndsAndNothingIsLost() {
        assertEquals(FirstWords.Next.WAIT, feed(20, 0.002f))
        assertEquals(FirstWords.Next.WAIT, feed(30, 0.2f))
        assertEquals(FirstWords.Next.WAIT, feed(10, 0.002f))              // a breath
        assertEquals(FirstWords.Next.WAIT, feed(10, 0.2f))
        assertEquals(FirstWords.Next.SENTENCE_OVER, feed(40, 0.002f))
        assertEquals((0 until n).toList(), f.take().map { it[0].toInt() })
    }

    @Test fun aSlowVerdictOrMoreSpeechGoesToGemini() {
        feed(20, 0.002f); feed(20, 0.2f); feed(40, 0.002f)
        assertEquals(FirstWords.Next.GEMINI, feed(2, 0.2f))
        val g = FirstWords()
        repeat(20) { g.feed(ByteArray(1), 0.002f) }; repeat(20) { g.feed(ByteArray(1), 0.2f) }
        var over = false; var frames = 0
        while (frames++ < 100) { val r = g.feed(ByteArray(1), 0.002f); if (r == FirstWords.Next.SENTENCE_OVER) over = true; if (r == FirstWords.Next.GEMINI) break }
        assertTrue(over); assertTrue(frames < 60)
    }

    @Test fun aLongSentenceIsNotHeldBack() {
        feed(10, 0.002f)
        assertEquals(FirstWords.Next.GEMINI, feed(200, 0.2f))
    }

    @Test fun onceClaimedItOnlyKeeps() {
        feed(20, 0.002f); feed(20, 0.2f); feed(40, 0.002f)
        f.claimed = true
        assertEquals(FirstWords.Next.WAIT, feed(100, 0.2f))
    }

    @Test fun onlyCommandsThatShowForThemselves() {
        assertEquals("flashlight", FirstWords.command("Jarvis turn on the torch")?.tool)
        assertEquals("timer", FirstWords.command("set a timer for ten minutes")?.tool)
        assertNull(FirstWords.command("what time is it")); assertNull(FirstWords.command("how much battery is left"))
        assertNull(FirstWords.command("text mum I'm late")); assertNull(FirstWords.command("turn off the torch and call mum"))
    }

    @Test fun questionsStopWaitingEarly() {
        for (t in listOf("what", "turn on", "set a", "ten minute", "10 minute", "hey jarvis turn off", "ac off")) assertTrue(t, FirstWords.mayBeCommand(t))
        for (t in listOf("what is", "who won", "tell me", "hey jarvis how are")) assertFalse(t, FirstWords.mayBeCommand(t))
        // Every command a rule takes must survive its own first words.
        for (t in listOf("turn on the torch", "torch on", "volume 30", "mute", "pause the music", "next song", "skip this song", "open spotify", "ac to 24", "wake me up at 7am",
            "remind me in 20 minutes to check the oven", "silent mode", "phone on silent", "lock the phone", "take a screenshot", "dnd on", "do not disturb on", "lower the volume", "set the ac to 22")) {
            assertTrue(t, FirstWords.command(t) != null)
            val w = t.split(" "); for (i in 1..w.size) assertTrue(t, FirstWords.mayBeCommand(w.take(i).joinToString(" ")))
        }
    }
}
