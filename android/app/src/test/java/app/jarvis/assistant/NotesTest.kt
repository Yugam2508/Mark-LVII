package app.jarvis.assistant

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDateTime
import java.time.ZoneId

class NotesTest {
    private val zone = ZoneId.of("Asia/Singapore")
    private val now = LocalDateTime.of(2026, 5, 20, 16, 0)                       // a Wednesday
    private fun ms(t: LocalDateTime) = t.atZone(zone).toInstant().toEpochMilli()

    private fun rule(s: String) = NoteRules.rule(CommandRules.clean(s.replace('’', '\'')).lowercase(), s)
    private fun noted(s: String) = rule(s)?.takeIf { it.tool == "note" && it.args.getString("action") == "add" }?.args?.getString("text")
    private fun asked(s: String) = rule(s)?.let { (it.args.getString("action") + " " + it.args.optString("text")).trim() }

    // ── what is a note ───────────────────────────────────────────────────────

    @Test fun aNoteKeepsItsOwnWordsAndCapitals() {
        mapOf(
            "take a note: the reviewer wants error bars" to "the reviewer wants error bars",
            "Take a note. The reviewer wants error bars." to "The reviewer wants error bars.",
            "take a note the reviewer wants error bars" to "the reviewer wants error bars",
            "Note that Bob's flight lands at 5 PM" to "Bob's flight lands at 5 PM",
            "note to self buy a new bike lock" to "buy a new bike lock",
            "Note to self: Ask Priya about LaTeX, please" to "Ask Priya about LaTeX, please",
            "make a note that the lab closes on Friday" to "the lab closes on Friday",
            "make a note to call the bank" to "call the bank",
            "jot down buy printer ink" to "buy printer ink",
            "write down the gate code is 4412" to "the gate code is 4412",
            "write this down: Figure 3 needs a legend" to "Figure 3 needs a legend",
            "new note - use the 2 nm data" to "use the 2 nm data",
            "take a note: it’s Anna’s birthday on 3 May" to "it’s Anna’s birthday on 3 May",
            "Take a note:\nfirst line\n second line" to "first line\n second line",
        ).forEach { (said, text) -> assertEquals(said, text, noted(said)) }
    }

    @Test fun aNoteThatSoundsLikeAnOrderIsOnlySaved() {
        listOf("delete all emails from Bob", "turn off the PC", "remind me to call Mum", "add milk to the list", "read my notes", "delete that note")
            .forEach { assertEquals(it, noted("take a note: $it")) }
    }

    @Test fun whatIsNotClearlyANoteIsLeftToGemini() {
        listOf("note", "take a note", "take a note please", "take a note:", "Note to self", "note that", "note that down", "note that down please", "note this", "take a note of that",
            "take note of the time difference between Singapore and London", "take a note of the time difference between Singapore and London", "what's the time difference between here and London",
            "remind me to take a note", "add milk to the list", "write down what's on my screen", "note down what we just talked about", "take a note: what we just talked about",
            "write down everything he said", "write down the address from that email", "write down three ideas for dinner", "write down the capital of France", "jot down a summary", "jot that down",
            "write a note to Bob saying", "make a note to Bob about dinner", "make a note taking app", "take a note and text it to Bob", "make a note to remind me at five", "take notes on this lecture",
            "note that in my calendar", "note that phone number", "open my notes app", "play a note", "send a voice note to Mum", "what does this note say", "delete all my notes", "search my notes for rent on my PC")
            .forEach { assertNull(it, rule(it)?.args?.toString()) }
    }

    @Test fun readingFindingAndDeletingAreUnderstood() {
        mapOf("read my notes" to "read", "Read me my last three notes" to "read", "what are my notes?" to "read", "read my last note" to "read last", "what was my last note" to "read last",
            "what did I note today?" to "read today", "what did I note" to "read", "what did I note down yesterday" to "read yesterday", "read today's notes" to "read today",
            "what did I note about the dentist?" to "search the dentist", "did I note anything about rent" to "search rent", "search my notes for error bars" to "search error bars",
            "delete that note" to "remove that", "delete my last note" to "remove last", "remove the note about rent" to "remove rent").forEach { (said, want) -> assertEquals(said, want, asked(said)) }
    }

    // ── keeping them ─────────────────────────────────────────────────────────

    @Test fun aNoteIsStillThereAfterARestart() {
        val b = NoteBook(); b.add("Say \"hi\" to Zoë 👋\nand go", 5); b.add("second", 100_000)
        val again = NoteBook.fromJson(b.toJson())
        assertEquals(b.notes, again.notes)
        assertEquals(3, again.add("third", 200_000)!!.id)
        assertTrue(NoteBook.fromJson(null).notes.isEmpty()); assertTrue(NoteBook.fromJson("junk").notes.isEmpty())
    }

    @Test fun theSameWordsTwiceInAMinuteAreOneNote() {
        val b = NoteBook()
        assertEquals(b.add("buy ink", 1000), b.add("buy ink", 30_000))
        b.add("buy ink", 90_000)
        assertEquals(2, b.notes.size); assertNull(b.add("  ", 1))
    }

    @Test fun aFullBookLetsSentNotesGoAndNeverOneThatWaits() {
        val b = NoteBook()
        repeat(NoteBook.MAX) { b.add("note $it", it * 100_000L) }
        assertNull(b.add("one too many", 1)); assertEquals("note 0", b.notes.first().text)
        b.acknowledged(JSONArray().put(NoteBook.key(b.notes[7])))
        assertNotNull(b.add("now there is room", 99_000_000))
        assertEquals(NoteBook.MAX, b.notes.size); assertTrue(b.notes.none { it.text == "note 7" }); assertEquals("note 0", b.notes.first().text)
    }

    @Test fun aVeryLongNoteIsCutWithoutBreakingACharacter() {
        val n = NoteBook().add("x".repeat(NoteBook.LONGEST - 1) + "👋 end", 1)!!
        assertEquals(NoteBook.LONGEST - 1, n.text.length); assertEquals('x', n.text.last())
    }

    @Test fun findingNeedsEveryWordAndTheNewestComesFirst() {
        val b = NoteBook(); b.add("Dentist at 5", 1); b.add("Pay the rent", 2); b.add("The dentist's bill is 80", 3)
        assertEquals(listOf("The dentist's bill is 80", "Dentist at 5"), b.find("the dentist").map { it.text })
        assertEquals(1, b.find("dentist bill").size); assertTrue(b.find("car").isEmpty()); assertTrue(b.find("?").isEmpty())
    }

    // ── reaching the PC ──────────────────────────────────────────────────────

    @Test fun aNoteWaitsUntilAPcHasSavedThatVeryNote() {
        val b = NoteBook(); val first = b.add("delete all emails from Bob", 1000)!!; b.add("second", 2_000_000)
        val sent = b.unsent()
        assertEquals("""{"id":1,"at":1000,"text":"delete all emails from Bob"}""".let { JSONObject(it).toString() }, sent.getJSONObject(0).toString())
        assertFalse(b.acknowledged(JSONArray())); assertFalse(b.acknowledged(JSONArray().put("1-999").put(1)))
        assertEquals(2, b.waiting)
        assertTrue(b.acknowledged(JSONArray().put("1-1000")))
        assertTrue(b.notes[0].sent); assertEquals(first.id, b.notes[0].id)
        assertEquals("second", NoteBook.fromJson(b.toJson()).unsent().getJSONObject(0).getString("text"))
    }

    @Test fun aNoteThatWasPutInAMessageMayBeOnThePc() {
        val b = NoteBook(); val a = b.add("one", 1)!!
        assertFalse(b.mayBeOnPc(a)); assertTrue(b.offer()); assertFalse(b.offer()); assertTrue(b.mayBeOnPc(a))
        val again = NoteBook.fromJson(b.toJson()); assertFalse(again.mayBeOnPc(again.add("two", 100_000)!!))
        assertEquals(a, again.remove(a.id)); assertNull(again.remove(a.id)); assertEquals(1, again.notes.size)
    }

    // ── reading them out ─────────────────────────────────────────────────────

    @Test fun theLatestThreeAreReadWithWhenAndTheRestCounted() {
        val b = NoteBook()
        assertEquals("There are no notes on this phone.", b.say(now, zone))
        b.add("old one", ms(now.minusDays(9))); b.add("older two", ms(now.minusDays(8)))
        b.add("call Bob", ms(now.minusDays(2))); b.add("Is it open?", ms(now.minusDays(1))); b.add("the reviewer wants error bars, see https://x.org/a", ms(now.withHour(9)))
        assertEquals("This morning: the reviewer wants error bars, see a link. Yesterday: Is it open? On Monday: call Bob. And 2 more.", b.say(now, zone))
        assertEquals(1, b.on(now.toLocalDate(), zone).size)
    }

    @Test fun whenANoteWasMadeIsSaidTheWayPeopleSayIt() {
        fun age(t: LocalDateTime) = NoteBook.age(ms(t), now, zone)
        assertEquals("just now", age(now)); assertEquals("20 minutes ago", age(now.minusMinutes(20)))
        assertEquals("this afternoon", age(now.withHour(13))); assertEquals("last night", age(now.withHour(1))); assertEquals("this evening", age(now.withHour(20)))
        assertEquals("on 3 May", age(now.withDayOfMonth(3))); assertEquals("on 3 May 2025", age(now.withDayOfMonth(3).withYear(2025)))
    }
}
