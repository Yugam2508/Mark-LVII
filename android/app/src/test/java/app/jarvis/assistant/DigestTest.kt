package app.jarvis.assistant

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class DigestTest {
    private fun item(app: String, title: String, t: Long, cat: String = "msg", count: Int = 1, reply: Boolean = false) =
        Digest.Item(app, title, "hi", t, cat, count, reply)

    @Test fun foldsByAppAnswerableFirst() {
        val s = Digest.build(listOf(
            item("Gmail", "Bank", 10), item("Gmail", "Uni", 11), item("Gmail", "Shop", 12),
            item("WhatsApp", "Mum", 13, count = 2, reply = true), item("WhatsApp", "Ravi in Squad", 14, reply = true),
            item("Phone", "Missed call", 15, cat = "missed_call"),
            item("Old", "x", 1),
        ), since = 5)
        assertEquals(7, s.total)
        assertEquals(1, s.calls)
        assertEquals("WhatsApp", s.groups[0].app)
        assertEquals(listOf("Ravi", "Mum"), s.groups[0].people)
        assertEquals("7 alerts · 3 apps · 1 call", Digest.headline(s))
        assertEquals("WhatsApp ×3 · Ravi, Mum", Digest.lines(s)[0])
        assertEquals("Gmail ×3 · Shop, Uni +1", Digest.lines(s)[1])
    }

    @Test fun emptyIsAllClear() {
        val s = Digest.build(emptyList(), 0)
        assertTrue(s.empty)
        assertEquals("All clear · nothing new", Digest.headline(s))
    }

    @Test fun person() {
        assertEquals("Mum", Digest.person("Mum (2 messages)"))
        assertEquals("Ravi", Digest.person("Ravi in Squad"))
    }
}
