package app.jarvis.assistant

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class VitalsTest {
    private fun s(day: Int, base: Long, last: Long) = VitalsMath.StepState(day, base, last)

    @Test fun firstReadingStartsAtZero() {
        val n = VitalsMath.steps(s(-1, 0, -1), 5000, 100)
        assertEquals(0, n.today); assertEquals(5000, n.base)
    }

    @Test fun countsWithinTheDay() {
        assertEquals(1200, VitalsMath.steps(s(100, 5000, 5800), 6200, 100).today)
    }

    @Test fun newDayStartsFromYesterdaysLastReading() {
        val n = VitalsMath.steps(s(100, 5000, 9000), 9300, 101)
        assertEquals(300, n.today); assertEquals(101, n.day)
    }

    @Test fun rebootKeepsTodaysSteps() {
        // 3000 steps today, then the phone restarted and the counter began again at 0
        val n = VitalsMath.steps(s(100, 5000, 8000), 250, 100)
        assertEquals(3250, n.today)
        assertEquals(3400, VitalsMath.steps(n, 400, 100).today)
    }

    @Test fun rebootOvernight() {
        assertEquals(700, VitalsMath.steps(s(100, 5000, 9000), 700, 101).today)
    }

    @Test fun durations() {
        assertEquals("45 min", VitalsMath.duration(45 * 60000L))
        assertEquals("2 h 5 min", VitalsMath.duration(125 * 60000L))
        assertEquals("3 h", VitalsMath.ago(3 * 3600000L))
    }

    @Test fun photoKinds() {
        assertTrue(VitalsMath.kindMatches("screenshots", "Pictures/Screenshots/", "Screenshot_1.png"))
        assertFalse(VitalsMath.kindMatches("screenshots", "DCIM/Camera/", "IMG_1.jpg"))
        assertTrue(VitalsMath.kindMatches("camera", "DCIM/Camera/", "IMG_1.jpg"))
        assertFalse(VitalsMath.kindMatches("camera", "DCIM/Screenshots/", "Screenshot_1.png"))
        assertTrue(VitalsMath.kindMatches("", "WhatsApp/Media/", "x.jpg"))
    }

    @Test fun health() {
        assertEquals("good", VitalsMath.batteryHealth(2))
        assertEquals("unknown", VitalsMath.batteryHealth(99))
    }
}
