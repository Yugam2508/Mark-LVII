package app.jarvis.assistant

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class InterpreterTest {
    /** The PC's own cases (Gradle runs these tests in android/app). */
    private val cases = JSONObject(File("../../core/interpreter_cases.json").readText())

    @Test fun startsForTheSameWordsAsThePc() {
        val list = cases.getJSONArray("start")
        val wrong = (0 until list.length()).map { list.getJSONObject(it) }.mapNotNull { c ->
            val want = c.optJSONArray("languages")?.let { it.getString(0) to it.getString(1) }
            val got = InterpreterRules.asks(c.getString("text"))
            if (got == want) null else "“${c.getString("text")}” gave $got"
        }
        assertTrue(list.length() > 10); assertEquals(emptyList<String>(), wrong)
    }

    @Test fun endsForTheSameWordsAsThePc() {
        val list = cases.getJSONArray("end")
        val wrong = (0 until list.length()).map { list.getJSONObject(it) }.filter { InterpreterRules.ends(it.getString("text")) != it.getBoolean("ends") }.map { it.getString("text") }
        assertTrue(list.length() > 10); assertEquals(emptyList<String>(), wrong)
    }

    @Test fun geminiIsToldTheSameAsOnThePc() {
        assertEquals(cases.getString("instructions"), InterpreterRules.INSTRUCTIONS)
        assertEquals(cases.getString("opening").replace("{a}", "English").replace("{b}", "Mandarin"), InterpreterRules.opening("English", "Mandarin"))
        assertFalse(InterpreterRules.instructions("English", "Mandarin").contains("{"))
    }

    @Test fun theRuleRunsTheTool() {
        val hit = CommandRules.onPhone("Hey Jarvis, interpret between me and her in Mandarin")!!
        assertEquals("interpreter", hit.tool); assertEquals("start", hit.args.getString("action")); assertEquals("Mandarin", hit.args.getString("language_b"))
        assertTrue(FirstWords.mayBeCommand("interpret")); assertEquals("interpreter", FirstWords.command("be my interpreter in Spanish")?.tool)
        assertFalse(CommandRules.onPhone("how do I become an interpreter")?.tool == "interpreter")
    }

    @Test fun eachReadsTheirOwnLanguage() {
        assertEquals("How much is it?" to "多少钱？", InterpreterRules.halves("How much is it?", "多少钱？", "English", "Mandarin"))
        assertEquals("Ten dollars." to "十块钱。", InterpreterRules.halves("十块钱。", "Ten dollars.", "English", "Mandarin"))
        assertEquals("" to "十块钱。", InterpreterRules.halves("十块钱。", "", "English", "Mandarin"))              // not translated yet
        assertEquals("你好" to "こんにちは", InterpreterRules.halves("こんにちは", "你好", "Mandarin", "Japanese"))
        val both = "Where is it?\n→ ¿Dónde está?"
        assertEquals(both to both, InterpreterRules.halves("Where is it?", "¿Dónde está?", "English", "Spanish"))       // the letters don't tell
    }

    @Test fun withoutToolsNoneAreOffered() {
        val setup = JSONObject(Gemini.liveSetup("m", "s", org.json.JSONArray(), "Puck", null)).getJSONObject("setup")
        assertFalse(setup.has("tools")); assertNull(setup.optJSONObject("tools"))
    }
}
