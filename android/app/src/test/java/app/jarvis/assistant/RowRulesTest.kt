package app.jarvis.assistant

import app.jarvis.assistant.RowRules.Item
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** How a row folds when large text no longer fits side by side. */
class RowRulesTest {
    private fun fixed(w: Int) = Item(w, w)
    private fun words(natural: Int, least: Int, weight: Float = 1f) = Item(natural, least, weight)
    private val spring = Item(0, 0, 1f, spacer = true)

    @Test fun `a row that fits stays a row`() {
        assertTrue(RowRules.fits(listOf(fixed(100), spring, fixed(100)), 200))
        assertFalse(RowRules.fits(listOf(fixed(100), spring, fixed(101)), 200))
    }

    @Test fun `a column of words must keep its longest word whole`() {
        assertTrue(RowRules.fits(listOf(words(500, 120), fixed(80)), 200))
        assertFalse(RowRules.fits(listOf(words(500, 121), fixed(80)), 200))
    }

    @Test fun `equal shares are checked one by one`() {
        assertTrue(RowRules.fits(listOf(words(60, 60), words(100, 100)), 200))
        assertFalse(RowRules.fits(listOf(words(60, 60), words(101, 101)), 200))      // 100 each, one needs more
    }

    @Test fun `the button that no longer fits goes below`() {
        assertEquals(listOf(listOf(0, 1), listOf(2)), RowRules.fold(listOf(fixed(20), words(300, 100), fixed(150)), 200, 8))
    }

    @Test fun `the gap between things counts`() {
        assertEquals(1, RowRules.fold(listOf(fixed(96), fixed(96)), 200, 8).size)
        assertEquals(2, RowRules.fold(listOf(fixed(97), fixed(96)), 200, 8).size)
    }

    @Test fun `a spacer never gets a line of its own`() {
        assertEquals(listOf(listOf(0, 1), listOf(2)), RowRules.fold(listOf(fixed(150), spring, fixed(150)), 200, 8))
        assertEquals(listOf(listOf(1)), RowRules.fold(listOf(spring, fixed(50)), 200, 8))
    }

    @Test fun `something wider than the screen gets a line and the full width`() {
        assertEquals(listOf(listOf(0), listOf(1)), RowRules.fold(listOf(fixed(900), fixed(50)), 200, 8))
    }

    @Test fun `four equal buttons become two and two`() {
        val keys = listOf(words(60, 60), words(60, 60), words(60, 60), words(90, 90))
        assertEquals(listOf(listOf(0, 1), listOf(2, 3)), RowRules.even(keys, 210, 8))
        assertEquals(listOf(listOf(0, 1), listOf(2, 3)), RowRules.even(keys, 310, 8))          // in one line the widest would be cut
        assertEquals(4, RowRules.even(keys, 100, 8).size)
    }
}
