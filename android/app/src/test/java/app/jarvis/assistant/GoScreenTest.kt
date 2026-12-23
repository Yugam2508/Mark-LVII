package app.jarvis.assistant

import app.jarvis.assistant.GoScreen.Act
import app.jarvis.assistant.GoScreen.Page
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The page for on the move: what is on it in which state, and the words. */
class GoScreenTest {
    @Test fun aQuestionGoesBeforeEverything() {
        assertEquals(Page.MAIN, GoScreen.page(on = true, choosing = false, asked = false))
        assertEquals(Page.CHOOSE, GoScreen.page(on = true, choosing = true, asked = false))
        assertEquals(Page.CHOOSE, GoScreen.page(on = false, choosing = false, asked = false))
        assertEquals(Page.ASK, GoScreen.page(on = true, choosing = true, asked = true))
        assertEquals(Page.ASK, GoScreen.page(on = false, choosing = false, asked = true))
    }

    @Test fun aDriverGetsNothingToRead() {
        for ((w, h) in listOf(412 to 915, 915 to 412, 360 to 640, 640 to 360, 1280 to 800)) {
            val l = GoScreen.look(GoHow.DRIVE, w, h)
            assertFalse(l.said); assertFalse(l.song); assertFalse(l.hints); assertTrue(l.clock)
            val walk = GoScreen.look(GoHow.WALK, w, h)
            assertTrue(walk.said); assertTrue(walk.song); assertTrue(l.music > walk.music)
        }
    }

    @Test fun aSmallWindowLeavesThingsOutInsteadOfShrinkingButtons() {
        assertTrue(GoScreen.look(GoHow.WALK, 915, 412).wide); assertFalse(GoScreen.look(GoHow.WALK, 412, 915).wide)
        assertFalse("half a phone is not wide", GoScreen.look(GoHow.WALK, 412, 380).wide)
        for (how in GoHow.entries) for (w in 200..1000 step 40) for (h in 160..1000 step 20) {
            val l = GoScreen.look(how, w, h)
            assertTrue(l.music == 0 || l.music >= 72)
            // The top row, the music, TALK and the space around them always fit.
            val need = if (l.wide) l.music + 100 + 30 else 76 + l.music + 72 + 50
            if (h >= 220) assertTrue("$how $w x $h", need <= h)
        }
    }

    private fun talk(may: Boolean = true, running: Boolean = true, muted: Boolean = false, state: LiveAudio.State = LiveAudio.State.LISTENING, waiting: Boolean = false, word: Boolean = true, hints: Boolean = true) =
        GoScreen.talk(may, running, muted, state, waiting, word, hints)

    @Test fun theBigButtonSaysWhatATapDoes() {
        assertEquals("LISTENING", talk().label)
        assertEquals(Act.WAKE, talk(waiting = true).act); assertEquals("Or say “Hey Jarvis”", talk(waiting = true).line)
        assertEquals("Tap to talk", talk(waiting = true, word = false).line)
        assertEquals("STOP", talk(state = LiveAudio.State.SPEAKING).label); assertEquals(Act.CUT, talk(state = LiveAudio.State.SPEAKING, muted = true).act)
        assertEquals(Act.START, talk(running = false, state = LiveAudio.State.OFF).act)
        assertTrue(talk(muted = true).warn); assertEquals("TALK", talk(muted = true).label)
    }

    @Test fun whatIsInTheWayIsSaidAlsoWhileDriving() {
        val t = talk(may = false, running = false, hints = false)
        assertEquals(Act.ALLOW, t.act); assertTrue(t.warn); assertTrue("microphone" in t.line)
        assertTrue(talk(muted = true, hints = false).line.isNotEmpty())
        assertEquals("", talk(hints = false).line); assertEquals("", talk(waiting = true, hints = false).line)
    }

    @Test fun questionsFollowEachOther() {
        val a = GoScreen.asked(null, "confirm", "Text Asha", "Hi", 1000)!!
        assertEquals("shown again, its time doesn't start again", a, GoScreen.asked(a, "confirm", "Text Asha", "Hi", 5000))
        assertEquals(a, GoScreen.asked(a, "notice", "Weather", "Rain", 2000))
        assertEquals("another one was settled", a, GoScreen.asked(a, "confirm_done", "Text Ben", "", 2000))
        assertNull(GoScreen.asked(a, "confirm_done", "Text Asha", "", 2000))
        assertNull("the PC names none", GoScreen.asked(a, "confirm_done", "", "", 2000))
        val b = GoScreen.asked(null, "confirm", "Text Ben", "Hi", 3000)!!
        assertEquals("Text Ben", b.title)
        assertEquals("changed text is a new question", 4000L, GoScreen.asked(b, "confirm", "Text Ben", "Hello", 4000)!!.at)
    }

    @Test fun aQuestionLapsesAndIsNotAnsweredByAccident() {
        val q = GoScreen.Question("Call Mum", "", 10_000)
        assertFalse(GoScreen.lapsed(q, 10_000)); assertFalse(GoScreen.lapsed(q, 99_000)); assertTrue(GoScreen.lapsed(q, 102_000))
        assertTrue("the clock was set back", GoScreen.lapsed(q, 5_000))
        assertTrue(GoScreen.tooSoon(1000, 1300)); assertFalse(GoScreen.tooSoon(1000, 1700))
    }

    @Test fun wordsAreShortAndWhole() {
        assertEquals("Rain at five.", GoScreen.brief("  Rain\n at five. "))
        val long = GoScreen.brief("The train at ten is late, ".repeat(20))
        assertTrue(long.length <= 161); assertTrue(long.endsWith("…")); assertFalse(long.contains(",…"))
        assertEquals("a".repeat(160) + "…", GoScreen.brief("a".repeat(300)))
        assertEquals("one two…", GoScreen.brief("one two three", 7))
    }

    @Test fun whereToBeNext() {
        assertEquals("Leave by 14:20 · Supervisor call", GoScreen.next("Leave by 14:20 · Supervisor call", listOf("15:00  Gym")))
        assertEquals("15:00 Gym", GoScreen.next(" ", listOf("15:00  Gym", "16:00  Tea"))); assertEquals("", GoScreen.next("", emptyList()))
        assertEquals("Tomorrow 09:00 Gym", GoScreen.aloud("TMR 09:00 Gym")); assertEquals("Leave by 14:20, Call", GoScreen.aloud("Leave by 14:20 · Call"))
    }
}
