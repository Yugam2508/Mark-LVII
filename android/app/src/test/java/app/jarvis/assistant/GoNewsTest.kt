package app.jarvis.assistant

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class GoNewsTest {
    private val t0 = 1_800_000_000_000L
    private fun note(title: String, text: String, at: Long = t0, app: String = "WhatsApp", cat: String = "msg", reply: Boolean = true, quiet: Boolean = false, hidden: Private.Kind? = null) =
        Missed.Note("$app|${Missed.chat(title)}", app, title, text, at, cat, 1, reply, quiet, hidden)

    private fun GoNews.say(n: Missed.Note, private: Boolean = true, how: GoHow = GoHow.WALK) = hear(n, n.time, private, how)?.say
    private fun once(title: String, text: String, app: String = "WhatsApp", cat: String = "msg", reply: Boolean = true) = GoNews().say(note(title, text, app = app, cat = cat, reply = reply))

    @Test fun whatAPersonWroteIsReadOut() {
        assertEquals("Asha on WhatsApp: running ten minutes late.", once("Asha", "running ten minutes late"))
        assertEquals("Asha on Telegram: Are you there?", once("Asha (3 messages)", "Are you there??", "Telegram"))
        assertEquals("Mum by text: dinner at 7.", once("Mum", "dinner at 7", "Messages", reply = false))
        assertEquals("An unknown number by text: it's Ben, new phone.", once("+65 9123 4567", "it's Ben, new phone", "Messages"))
    }

    @Test fun whatIsNotFromAPersonStaysSilent() {
        listOf(note("Shop", "50% off", cat = "promo"), note("Asha", "hi", quiet = true), note("Uni", "Term dates", app = "Gmail", cat = "email"), note("Boss", "urgent", app = "Outlook"),
            note("", "", hidden = Private.Kind.CODE), note("", "", hidden = Private.Kind.BANK), note("Mum", "Incoming call", app = "Phone", cat = "call"), note("Mum", "Ringing", app = "Phone", cat = "call", reply = false),
            note("WhatsApp", "3 new messages"), note("Asha", "2 new messages"), note("Asha", "This message was deleted"), note("Asha", "Reacted 👍 to \"see you\""), note("Weather", "Rain soon", cat = "", reply = false),
            note("72525", "Your parcel is here", app = "Messages"), note("Gym", "<ADV> Join now! T&Cs apply", app = "Messages"), note("Stand-up", "in 10 minutes", cat = "event", reply = false), note("You", "hello"),
        ).forEach { assertNull("${it.title}: ${it.text}", GoNews().say(it)) }
    }

    @Test fun aGroupIsOnlyHeardWhenItIsUrgent() {
        val g = GoNews()
        assertNull(g.say(note("Ravi in Squad", "who is coming?")))
        assertEquals("Ravi in Squad on WhatsApp: Mei is in hospital, call me!", g.say(note("Ravi in Squad", "Mei is in hospital, call me!!")))
        assertNull(GoNews().say(note("Ravi in Squad", "urgent", quiet = true)))
    }

    @Test fun missedCallsNameTheCaller() {
        fun call(title: String, text: String, app: String = "Phone", cat: String = "missed_call") = once(title, text, app, cat, reply = false)
        assertEquals("You missed a call from Mum.", call("Missed call", "Mum"))
        assertEquals("You missed a call from Mum.", call("Mum", "Missed call"))
        assertEquals("You missed a call from Mum.", call("Missed call from Mum", ""))
        assertEquals("You missed 2 calls from Mum.", call("Mum", "2 missed calls"))
        assertEquals("You missed a call from an unknown number.", call("Missed call", "+65 6123 4567"))
        assertEquals("You missed a call.", call("Missed call", ""))
        assertEquals("You missed a call from Asha on WhatsApp.", call("Asha", "Missed voice call", "WhatsApp", "msg"))
        assertEquals("You missed a call from Asha on WhatsApp.", call("Asha", "📞 Missed video call", "WhatsApp", "call"))
    }

    @Test fun aSecondCallIsNewsButAnUpdatedNoteIsNot() {
        val g = GoNews()
        fun call(at: Long) = note("Missed call", "Mum", at, "Phone", "missed_call", false)
        assertNotNull(g.say(call(t0)))
        assertNull(g.hear(call(t0), t0 + 60_000, true, GoHow.WALK))
        assertNull(g.say(call(t0 + 2_000)))
        assertNotNull(g.say(call(t0 + 600_000)))
    }

    @Test fun theSameMessageIsNeverSaidTwice() {
        val g = GoNews()
        assertNotNull(g.say(note("Asha", "hello")))
        assertNull(g.say(note("Asha", "hello", t0 + 1_000)))
        assertNull(g.say(note("Asha (2 messages)", "hello", t0 + 3_600_000)))
        assertNotNull(g.say(note("Ben", "hello", t0 + 1_000)))
    }

    @Test fun anOldConversationThatIsPostedAgainIsNoNews() {
        assertNull(GoNews().hear(note("Asha", "from this morning"), t0 + 3_600_000, true, GoHow.WALK))
    }

    @Test fun quickMessagesFromOnePersonAreShortened() {
        val g = GoNews()
        assertEquals("Asha on WhatsApp: wait.", g.say(note("Asha", "wait")))
        assertEquals("Asha again: I found it.", g.say(note("Asha", "I found it", t0 + 5_000)))
        assertEquals("Asha also sent a photo.", g.say(note("Asha", "📷 Photo", t0 + 10_000)))
        assertEquals("Another message from Asha.", g.say(note("Asha", "nice?", t0 + 15_000), private = false))
        assertEquals("Asha on WhatsApp: see you.", g.say(note("Asha", "see you", t0 + 200_000)))
    }

    @Test fun aFloodIsSaidOnceThenQuietExceptWhenUrgent() {
        val g = GoNews()
        val said = (0..9).map { g.say(note("Asha", "message $it", t0 + it * 15_000L)) }
        assertEquals("Asha on WhatsApp: message 3.", said[3])
        assertEquals("Asha is still writing.", said[4])
        assertTrue(said.drop(5).all { it == null })
        assertEquals("Ben on WhatsApp: hi.", g.say(note("Ben", "hi", t0 + 150_000)))
        assertEquals("Asha on WhatsApp: please call me.", g.say(note("Asha", "please call me", t0 + 160_000)))
        assertNull(g.say(note("Asha", "message 5", t0 + 170_000)))
        assertEquals("Asha on WhatsApp: all done.", g.say(note("Asha", "all done", t0 + 420_000)))
    }

    @Test fun fourSpreadOutMessagesAreNoFlood() {
        val g = GoNews()
        (0..20).forEach { assertEquals("Asha on WhatsApp: message $it.", g.say(note("Asha", "message $it", t0 + it * 40_000L))) }
    }

    @Test fun othersInTheRoomHearOnlyTheName() {
        assertEquals("A message from Asha on WhatsApp.", GoNews().say(note("Asha", "the test was positive"), private = false))
        assertEquals("A message from Ravi in Squad on WhatsApp.", GoNews().say(note("Ravi in Squad", "urgent: the money"), private = false))
    }

    @Test fun longMessagesAreCutAtAWord() {
        val long = "word ".repeat(100)
        GoHow.entries.forEach { how ->
            val s = GoNews().say(note("Asha", long), how = how)!!
            assertTrue(s, s.length <= (if (how == GoHow.WALK) 160 else 110) && s.endsWith("word, and more."))
        }
        val s = GoNews().say(note("小明", "我".repeat(400)))!!
        assertTrue(s, s.length in 120..160 && s.endsWith("我, and more."))
    }

    @Test fun picturesAndLinksCanBeSpoken() {
        fun asha(text: String) = once("Asha", text)
        assertEquals("Asha sent an emoji on WhatsApp.", asha("😂😂👍🏽"))
        assertEquals("Asha sent an emoji on WhatsApp.", asha("❤️"))
        assertEquals("Asha sent an emoji on WhatsApp.", asha("👨‍👩‍👧 🇸🇬"))
        assertEquals("Asha on WhatsApp: great!", asha("great 🎉!!!"))
        assertEquals("Asha sent a link on WhatsApp.", asha("https://example.com/a?b=1"))
        assertEquals("Asha on WhatsApp: look a link now.", asha("look https://example.com/a *now*"))
        assertEquals("Asha sent a question mark on WhatsApp.", asha("??"))
        assertEquals("Asha 2 on WhatsApp: hi.", once("Asha 💕 2", "hi"))
        assertEquals("Someone on WhatsApp: hi.", once("💕", "hi"))
        // Joined letters stay joined, and a degree sign is no picture.
        assertEquals("Asha on WhatsApp: क्‍ष 31°C.", asha("क्‍ष 31°C"))
    }

    @Test fun photosAndVoiceMessagesSoundNatural() {
        fun asha(text: String) = once("Asha", text)
        assertEquals("Asha sent a photo on WhatsApp.", asha("📷 Photo"))
        assertEquals("Asha sent 3 photos on WhatsApp.", asha("📷 3 photos"))
        assertEquals("Asha sent a photo on WhatsApp: the new sofa.", asha("📷 the new sofa"))
        assertEquals("Asha sent a photo on WhatsApp.", asha("Asha sent you a photo."))
        assertEquals("Asha sent a voice message on WhatsApp.", asha("🎤 Voice message (0:12)"))
        assertEquals("Asha sent a video on WhatsApp.", asha("🎥 Video (1:02)"))
        assertEquals("Asha sent a file on WhatsApp.", asha("📄 IMG_2931 final (2).pdf"))
        assertEquals("Asha sent a location on WhatsApp.", asha("📍 Live location"))
        assertEquals("Asha sent a poll on WhatsApp: Friday or Saturday?", asha("📊 Poll: Friday or Saturday?"))
        assertEquals("Asha on WhatsApp: at the gate.", asha("📍 at the gate"))
        assertEquals("Asha on WhatsApp: Location?", asha("Location?"))
        assertEquals("Asha on WhatsApp: photo of the dog tomorrow.", asha("photo of the dog tomorrow"))
        assertEquals("Asha on WhatsApp: sent you the notes.", asha("sent you the notes"))
    }

    private fun lines(vararg n: Missed.Note) = GoNews().let { g -> n.mapNotNull { g.hear(it, it.time, true, GoHow.WALK) } }
    private fun joined(vararg n: Missed.Note, private: Boolean = true) = GoNews().together(lines(*n), private)

    @Test fun severalAtOnceBecomeASentenceOrTwo() {
        val a1 = note("Asha", "one"); val a2 = note("Asha", "two", t0 + 1); val a3 = note("Asha", "three", t0 + 2)
        val ben = note("Ben", "lunch?", t0 + 3); val mum = note("Mum", "📷 Photo", t0 + 4)
        assertEquals("", GoNews().together(emptyList(), true))
        assertEquals("Asha on WhatsApp: one.", joined(a1))
        assertEquals("Asha on WhatsApp: one. Ben on WhatsApp: lunch?", joined(a1, ben))
        assertEquals("3 messages from Asha. The last one: three.", joined(a1, a2, a3))
        assertEquals("3 messages, 2 from Asha and one from Ben. The last one, from Ben: lunch?", joined(a1, a2, ben))
        assertEquals("3 messages, from Asha, Ben and Mum. The last one, from Mum, was a photo.", joined(a1, ben, mum))
        val call = note("Missed call", "Dad", app = "Phone", cat = "missed_call", reply = false)
        assertEquals("You missed a call from Dad. 3 messages, 2 from Asha and one from Ben.", joined(a1, call, a2, ben))
        assertEquals("3 messages, 2 from Asha and one from Ben. The urgent one, from Asha: call me.", joined(a1, note("Asha", "call me", t0 + 1), ben))
    }

    @Test fun severalAtOnceKeepTheirWordsFromOthers() {
        val a = note("Asha", "secret one"); val b = note("Asha", "urgent secret", t0 + 1); val c = note("Ben", "secret", t0 + 2)
        assertEquals("A message from Asha on WhatsApp.", joined(a, private = false))
        assertEquals("2 messages from Asha.", joined(a, b, private = false))
        assertFalse(joined(a, b, c, private = false).contains("secret"))
    }

    @Test fun whatWasSaidDoesNotPileUp() {
        val g = GoNews()
        (0 until 5_000).forEach { g.say(note("Person $it", "hello", t0 + it)) }
        listOf("heard", "talks").forEach { f ->
            val m = GoNews::class.java.getDeclaredField(f).apply { isAccessible = true }.get(g) as Map<*, *>
            assertTrue(f, m.size in 1..300)
        }
    }
}
