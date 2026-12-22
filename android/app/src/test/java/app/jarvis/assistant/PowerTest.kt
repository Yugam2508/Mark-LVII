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

class DeckTest {
    @Test fun theLayoutIsAlwaysFullAndNeverHasAButtonTwice() {
        for (saved in listOf(emptyList(), listOf("ac", "ac", "gone"), Deck.KEYS.map { it.id })) {
            val l = Deck.layout(saved)
            assertEquals(Deck.SLOTS, l.size); assertEquals(l.size, l.toSet().size); assertTrue(l.all { Deck.key(it) != null })
        }
        assertEquals("ac", Deck.layout(listOf("ac")).first())
    }

    @Test fun puttingAButtonSomewhereElseSwapsTheTwo() {
        val l = Deck.layout(emptyList())
        val moved = Deck.put(l, 0, l[3])
        assertEquals(l[3], moved[0]); assertEquals(l[0], moved[3]); assertEquals(l.toSet(), moved.toSet())
        assertEquals("trips", Deck.put(l, 1, "trips")[1])
    }

    @Test fun whatsNextIsSoonestFirstAndSkipsWhatIsOver() {
        val now = java.time.LocalDateTime.of(2026, 12, 22, 14, 30)
        fun e(t: String, day: Int, h: Int, all: Boolean = false) = Agenda.Event(t, java.time.LocalDateTime.of(2026, 12, day, h, 0), java.time.LocalDateTime.of(2026, 12, day, h + 1, 0), all)
        val lines = NextUp.lines(listOf(e("Dinner", 23, 19), e("Over", 22, 12), e("Call", 22, 15), e("Lab", 22, 14), e("Holiday", 22, 0, all = true), e("Later", 25, 9)),
            listOf(Reminders.Item(1, "Water the plants", now.plusHours(3)), Reminders.Item(2, "Old", now.minusHours(1))), now, limit = 9)
        assertEquals(listOf("NOW  Lab", "15:00  Call", "17:30  Reminder: Water the plants", "TMR 19:00  Dinner"), lines)
    }

    @Test fun whatIsPlayingGetsItsRowOnceTheReplyHasRoom() {
        assertTrue(!Fit.at(150, 1f, next = 1, missions = 2, pc = true, music = true).music)
        val tall = Fit.at(390, 1f, next = 2, missions = 2, pc = true, music = true)
        assertTrue(tall.music && tall.reply >= 2 && tall.row2)
        val shown = (50..600).map { Fit.at(it, 1f, 2, 2, true, music = true) }.filter { it.row2 }.map { it.music }
        assertEquals(shown.sorted(), shown)          // once it shows, it stays
    }

    @Test fun aTallerWidgetNeverShowsLess() {
        for (scale in listOf(0.85f, 1f, 1.3f)) {
            val all = (50..600).map { Fit.at(it, scale, next = 3, missions = 2, pc = true) }
            assertEquals(Fit(false, false, 0, 0, 0, false), all.first())
            assertEquals(3, all.last().next); assertEquals(2, all.last().missions); assertTrue(all.last().pc && all.last().row2)
            // apart from what the second row of buttons takes
            all.filter { it.row2 }.zipWithNext { a, b -> assertTrue(b.next >= a.next && b.reply + b.next + b.missions >= a.reply + a.next + a.missions) }
        }
    }
}
