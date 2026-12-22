package app.jarvis.assistant

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class PowerTest {
    @Test fun looksForThePcOftenOnlyWhileYouAreLooking() {
        assertEquals(30_000L, PowerRules.retryCap(watching = true, charging = false, solo = false, saver = true))
        val pocket = PowerRules.retryCap(watching = false, charging = false, solo = false, saver = false)
        assertTrue(pocket >= 5 * 60_000L)
        assertTrue(PowerRules.retryCap(watching = false, charging = true, solo = false, saver = false) < pocket)
        assertTrue(PowerRules.retryCap(watching = false, charging = true, solo = false, saver = true) > pocket)
    }

    @Test fun drawsSlowerWhenNothingHappensAndSlowestOnBatterySaver() {
        val busy = PowerRules.frameGap(busy = true, saver = false)
        val calm = PowerRules.frameGap(busy = false, saver = false)
        assertTrue(busy < calm && calm < PowerRules.frameGap(busy = true, saver = true))
        assertTrue(busy > 8)                            // the ticker takes 8 ms off
    }

    @Test fun aQuietRoomNeverWakesTheWakePhraseListener() {
        val room = SpeechGate.forWakePhrase()
        val r = java.util.Random(1)
        var ran = 0
        repeat(25 * 60 * 5) { ran += room.feed(ByteArray(2), 0.001f + r.nextFloat() * 0.0008f).size }      // five minutes
        assertEquals(0, ran)
    }

    @Test fun aSoftPhraseGetsThroughWithTheSecondBeforeIt() {
        val room = SpeechGate.forWakePhrase()
        repeat(500) { room.feed(byteArrayOf(0), 0.001f) }
        val first = room.feed(byteArrayOf(1), 0.004f)
        assertEquals(26, first.size)
        assertEquals(1, first.last()[0].toInt())
        repeat(20) { assertEquals(1, room.feed(byteArrayOf(1), 0.004f).size) }
    }
}
