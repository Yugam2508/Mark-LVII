package app.jarvis.assistant

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SelfCheckTest {
    private val rows = listOf(CheckRow("Microphone", CheckRow.WORKS, "-52 dB in a quiet moment"), CheckRow("Calendar permission", CheckRow.LOOK, "not allowed", "PROTOCOLS, Clearances"),
        CheckRow("Gemini key", CheckRow.BROKEN, "Google can't be reached or refuses the key", "the words Google used"), CheckRow("Photos", CheckRow.SKIPPED, "optional, not allowed"))
    private val beep = CheckQuestion("beep", "Speaker", "Did you hear it?", "nothing heard", "Volume")
    private val ac = CheckQuestion("ac", "AC by infrared", "May I?", permission = true)

    @Test fun oneQuestionAtATime() {
        val l = Checklist(rows, listOf(beep, ac))
        assertEquals("beep", l.question?.key)
        l.answer("no")
        assertEquals("ac", l.question?.key)
        assertEquals(CheckRow.BROKEN, l.rows.last().status)
        l.settle(null, CheckQuestion("ac_seen", "AC by infrared", "Did it?", "no reaction"))
        assertEquals("ac_seen", l.question?.key)
        l.answer("yes")
        assertNull(l.question)
        assertEquals(1, l.rows.count { it.name == "AC by infrared" && it.status == CheckRow.WORKS })
        l.answer("yes")                                             // nothing left to answer
        assertEquals(6, l.rows.size)
    }

    @Test fun aNoToAPermissionIsNotAFault() {
        val l = Checklist(emptyList(), listOf(ac)); l.answer("no")
        assertEquals(CheckRow.SKIPPED, l.rows.single().status)
    }

    @Test fun theReportLeavesTheDetailsOut() {
        val r = Checklist(rows, listOf(beep)).report("Mark CXXX · build 130080", "15")
        assertTrue(r, "- Gemini key (Google can't be reached or refuses the key)" in r && "Works: Microphone (-52 dB in a quiet moment)" in r && "Still to ask: 1" in r)
        assertFalse(r, "the words Google used" in r)
        assertEquals("1 work, 1 needs a look, 1 doesn't work.", Checklist(rows, emptyList()).headline())
        assertEquals("All 1 things I could try work.", Checklist(rows.take(1), emptyList()).headline())
    }

    @Test fun hearsItsOwnBeep() {
        assertTrue(SelfCheck.heardBeep(0.002, 0.05))
        assertFalse(SelfCheck.heardBeep(0.02, 0.03))
        assertFalse(SelfCheck.heardBeep(0.0, 0.0))
        assertEquals(0.5, SelfCheck.loudness(ShortArray(100) { 16384 }), 0.001)
        assertEquals(0.0, SelfCheck.loudness(ShortArray(0)), 0.0)
    }

    @Test fun theAcGetsTheHarmlessButton() {
        assertEquals("off", SelfCheck.acButton(listOf("on", "off", "temp_24")))
        assertEquals("power", SelfCheck.acButton(listOf("power", "temp_24")))
        assertNull(SelfCheck.acButton(emptyList<String>()))
    }

    @Test fun theLockedQuestionFitsTheSetting() {
        assertTrue("Did it ask you to unlock" in SelfCheck.lockedQuestion(VoiceLock.Mode.UNLOCK).text)
        listOf(VoiceLock.Mode.VOICE, VoiceLock.Mode.ANYONE).forEach { assertTrue("without an unlock" in SelfCheck.lockedQuestion(it).text) }
    }

    @Test fun theRuleOpensIt() {
        assertEquals("check_yourself", CommandRules.onPhone("Hey Jarvis, check yourself")?.tool)
        assertNull(CommandRules.onPhone("check yourself in the mirror"))
        assertFalse("not from a locked phone's buttons", LockRules.harmless("check yourself"))
    }
}
