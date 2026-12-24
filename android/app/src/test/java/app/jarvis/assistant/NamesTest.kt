package app.jarvis.assistant

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.io.File

/** The PC's core/_names_tests.py checks the same file. */
class NamesTest {
    private val cases = JSONObject(File("../../core/names_cases.json").readText())
    private fun list(a: JSONArray) = (0 until a.length()).map { a.getString(it) }
    private val taught = cases.getJSONArray("taught").let { a -> (0 until a.length()).map { a.getJSONObject(it) } }
        .map { it to Names.Taught(it.getString("word"), it.getString("say"), list(it.getJSONArray("heard"))) }

    @Test fun theSameLineAndKeyAsOnThePc() {
        for ((o, t) in taught) {
            assertEquals(o.getString("line"), Names.write(t))
            assertEquals(o.getString("key"), Names.key(t.word))
            val back = Names.read(o.getString("line"))!!
            assertEquals(listOf(t.word, t.say, t.heard), listOf(back.word, back.say, back.heard))
        }
    }

    @Test fun whatWasHeard() {
        val a = cases.getJSONArray("fix")
        for (i in 0 until a.length()) a.getJSONArray(i).let { assertEquals(it.getString(1), Names.fix(it.getString(0), taught.map { t -> t.second })) }
    }

    @Test fun taughtOnceAndOnItsWayToThePc() {
        val b = MemoryBook()
        fun learn(w: String, say: String, heard: List<String>) = Names.merged(Names.of(b), w, say, heard)?.let { b.remember("notes", Names.key(it.word), Names.write(it), "2026-12-23") }
        learn("Siobhan", "shiv-awn", emptyList())
        learn("siobhan", "", listOf("shovel", "me"))
        assertNull(learn("me", "mee", emptyList()))
        val t = Names.of(b).single()
        assertEquals(listOf("Siobhan", "shiv-awn", listOf("shovel")), listOf(t.word, t.say, t.heard))
        assertEquals("word_siobhan", b.outbox.getJSONObject(1).getString("key"))
        assertFalse("not told twice", b.forPrompt().contains("shiv-awn"))
        assertTrue(Names.block(Names.of(b)).contains("Siobhan: say \"shiv-awn\" (may reach you as shovel)"))
    }

    @Test fun theBuiltInVoice() {
        assertEquals("shiv-awn's here, Yoo-gum", Names.spoken("Siobhan's here, Yugam", taught.map { it.second }))
        val all = listOf("de-de-x-deb-local", "en-us-x-iom-local", "en-gb-x-gba-local", "en-gb-x-rjs-local", "en-gb-x-rjs-network")
        assertEquals("en-gb-x-rjs-local", Announcer.nearest(all, woman = false))
        assertEquals("en-gb-x-gba-local", Announcer.nearest(all, woman = true))
        assertEquals("en-us-x-iom-local", Announcer.nearest(all.take(2), woman = false))
        assertNull(Announcer.nearest(listOf("some voice"), woman = false))
    }

    @Test fun onlyTheNewestModelIsGivenNames() {
        fun heard(m: String) = JSONObject(Gemini.liveSetup(m, "x", JSONArray(), "Charon", null, listOf("Siobhan"))).getJSONObject("setup").getJSONObject("inputAudioTranscription")
        assertEquals("Siobhan", heard("gemini-3.8-live").getJSONArray("customVocabulary").getString(0))
        assertEquals(0, heard("gemini-3.1-flash-live-preview").length())
    }
}
