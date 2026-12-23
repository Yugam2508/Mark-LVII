package app.jarvis.assistant

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PowerStatsTest {
    private fun rest(hours: Int, drop: Double, listening: Boolean?, at: Long = 0, tries: Int = 0) = PowerLog.Rest(at, hours * 60, drop, listening, tries)

    @Test fun saysNothingUntilThereIsEnough() {
        assertNull(PowerStats.rate(listOf(rest(2, 4.0, true))))
        assertTrue(PowerStats.words(emptyList()).contains("isn't known yet"))
    }

    @Test fun comparesListeningWithNot() {
        val w = PowerStats.words(listOf(rest(8, 9.6, true, tries = 12), rest(10, 4.0, false), rest(2, 1.4, null)))
        assertTrue(w, w.contains("0.8% an hour") && w.contains("1.2% while Jarvis listens and 0.4% while it doesn't") && w.contains("12 times"))
    }

    @Test fun doesNotCompareWhenItCannot() {
        val w = PowerStats.words(listOf(rest(8, 8.0, true)))
        assertTrue(w, w.contains("nothing to compare"))
    }

    @Test fun oldNightsDropOut() {
        val day = 86_400_000L
        assertEquals(1, PowerStats.keep(listOf(rest(8, 5.0, true, at = 1 * day), rest(8, 5.0, true, at = 9 * day)), now = 10 * day).size)
    }

    @Test fun theChargeCounterIsOnlyTrustedNearTheLevel() {
        assertEquals(79.6, PowerStats.level(80, 4_776_000, 6_000_000.0), 0.001)
        assertEquals(80.0, PowerStats.level(80, 1_000_000, 6_000_000.0), 0.001)
        assertEquals(80.0, PowerStats.level(80, 0, null), 0.001)
    }
}
