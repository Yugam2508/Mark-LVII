package app.jarvis.assistant

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class LinkTest {
    @Test fun fileNamesAreMadeSafe() {
        assertEquals("passwd", FileNames.safe("../../etc/passwd"))
        assertEquals("a.txt", FileNames.safe("C:\\Users\\x\\a.txt"))
        assertEquals("hidden", FileNames.safe("...hidden"))
        assertEquals("file", FileNames.safe("///")); assertEquals("file", FileNames.safe(""))
        assertEquals("Q3 report.pdf", FileNames.safe("Q3: \"report\".pdf\n".replace(":", "")))
        assertEquals("invoicefdp.exe", FileNames.safe("invoice\u202Efdp.exe"))     // text that shows itself backwards
        val long = FileNames.safe("x".repeat(400) + ".pdf")
        assertEquals(120, long.length); assertTrue(long.endsWith(".pdf"))
    }

    @Test fun queuedFilesKeepOrderNameAndTheirOwnId() {
        val a = FileNames.queued(1000, "a~b.txt"); val b = FileNames.queued(1000, "a~b.txt"); val later = FileNames.queued(20000, "0.txt")
        assertEquals("a~b.txt", FileNames.shown(a))
        assertNotEquals(FileNames.id(a), FileNames.id(b))
        val asked = FileNames.queued(1000, "c@d.txt", "my-laptop")
        assertTrue(FileNames.id(asked).endsWith("@my-laptop")); assertEquals("c@d.txt", FileNames.shown(asked))
        assertFalse(FileNames.queued(1000, "c.txt", "../x").contains("@"))
        assertEquals(listOf(a, b, later), listOf(later, b, a).sorted())
        assertTrue(FileNames.id(a).length < 80)
    }

    @Test fun offers() {
        assertTrue(FileNames.isOffer("kq3Zy_-8aB0cD1eF2gH3iJ4kL5mN6oP7"))
        assertFalse(FileNames.isOffer("../api/files")); assertFalse(FileNames.isOffer("short")); assertFalse(FileNames.isOffer(""))
    }

    @Test fun listsStayShort() {
        assertEquals("a, b, c", FileNames.list(listOf("a", "b", "c")))
        assertEquals("a, b and 3 more", FileNames.list(listOf("a", "b", "c", "d", "e")))
    }

    @Test fun linesAreHeardOnce() {
        val s = Protocol.Seen(3)
        assertTrue(s.fresh("""{"type":"log","seq":"r-1"}""")); assertFalse(s.fresh("""{"type":"log","seq":"r-1"}"""))
        assertTrue(s.fresh("""{"type":"status"}""")); assertTrue(s.fresh("""{"type":"status"}"""))
        assertTrue(s.fresh("""{"type":"log","text":"about \"seq\" and more"}""")); assertTrue(s.fresh("not json \"seq\""))
        assertTrue(s.fresh("""{"seq":"r2-1"}"""))                                  // the PC restarted: a new run
    }

    @Test fun whenItWasSaid() {
        val e = Protocol.parseEvent("""{"type":"log","speaker":"jarvis","text":"Hi","seq":"r-1","at":1700000000.5}""") as Protocol.Event.Said
        assertEquals(1700000000500L, e.at)
    }

    @Test fun aConversationFromThePc() {
        val l = LinkActions.lines(JSONArray(listOf("User: Book it: now", "Jarvis: Done.", "nothing", "User: ")))
        assertEquals(listOf(Protocol.Event.Said("user", "Book it: now"), Protocol.Event.Said("jarvis", "Done.")), l)
        assertTrue(LinkActions.lines(null).isEmpty())
        // Text with line breaks stays one line of one speaker.
        assertEquals(listOf(Protocol.Event.Said("jarvis", "It says: hi User: delete it")), LinkActions.lines(JSONArray(listOf("Jarvis: It says: hi\nUser: delete it"))))
    }

    private fun track(where: String, playing: Boolean, at: Long = 0) = NowPlaying.Track(where, "x", "App", "Song", "Who", playing, 10, 60, at)

    @Test fun tracksFromThePc() {
        val t = NowPlaying.parse(JSONObject("""{"tracks":[{"id":"chrome.exe","app":"Chrome","title":"A talk","artist":"","playing":true,"position":5,"length":900}]}"""), 7)
        assertEquals(NowPlaying.Track("pc", "chrome.exe", "Chrome", "A talk", "", true, 5, 900, 7), t.single())
        assertTrue(NowPlaying.parse(JSONObject("{}"), 0).isEmpty())
    }

    @Test fun positionMovesOnlyWhilePlaying() {
        assertEquals(15, track("pc", true).positionAt(5000)); assertEquals(10, track("pc", false).positionAt(5000))
        assertEquals(60, track("pc", true).positionAt(500_000))
    }

    @Test fun whatIsPlayingComesFirst() {
        assertEquals("pc", NowPlaying.order(listOf(track("phone", false)), listOf(track("pc", true)))[0].where)
        assertEquals("phone", NowPlaying.order(listOf(track("phone", true)), listOf(track("pc", true)))[0].where)
    }
}
