package app.jarvis.assistant

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class IrBlasterTest {
    @Test fun prontoBecomesMicroseconds() {
        val c = IrBlaster.pronto("0000 006D 0002 0000 0157 00AC 0015 0016")!!
        assertTrue(c.frequency in 38000..38060)
        val want = intArrayOf(9019, 4522, 552, 578)
        assertEquals(4, c.pattern.size)
        want.forEachIndexed { i, v -> assertTrue("pulse $i was ${c.pattern[i]}", kotlin.math.abs(c.pattern[i] - v) <= 3) }
    }

    @Test fun prontoRepeatOnlyUsesTheRepeatPart() {
        val c = IrBlaster.pronto("0000 006D 0000 0001 0157 0056")!!
        assertEquals(2, c.pattern.size)
    }

    @Test fun badCodesAreRefused() {
        assertNull(IrBlaster.pronto("0100 006D 0001 0000 0010 0010"))       // learned/modulated formats aren't raw
        assertNull(IrBlaster.pronto("0000 006D 0004 0000 0157 00AC"))       // fewer pairs than it claims
        assertNull(IrBlaster.parse("hello"))
        assertNull(IrBlaster.raw("1000,500,500"))                            // carrier out of range
        assertNull(IrBlaster.raw("38000,500,-5"))
    }

    @Test fun rawList() {
        val c = IrBlaster.parse("38000, 9000,4500 560 560")!!
        assertEquals(38000, c.frequency)
        assertEquals(listOf(9000, 4500, 560, 560), c.pattern.toList())
    }
}
