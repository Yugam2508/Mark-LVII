package app.jarvis.assistant

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.time.LocalDateTime
import java.time.ZoneId

class CommandRulesTest {
    private val now = LocalDateTime.parse("2026-12-22T14:30:20")

    /** The PC's own cases (Gradle runs these tests in android/app). */
    private fun cases() = JSONObject(File("../../core/quick_commands_cases.json").readText())

    @Test fun agreesWithThePcOnEveryCase() {
        val all = cases(); val list = all.getJSONArray("cases")
        assertTrue(list.length() > 60)
        val wrong = (0 until list.length()).map { list.getJSONObject(it) }.mapNotNull { c ->
            val at = LocalDateTime.parse(c.optString("now", all.getString("now")))
            val home = c.optString("home").takeIf { it.isNotEmpty() }?.let { WorldTime.find(it)!! }
            val q = CommandRules.match(c.getString("text"), at, ZoneId.of(c.optString("here", all.getString("here"))), home)
            val tool = if (c.isNull("tool")) null else c.getString("tool")
            val args = c.optJSONObject("args")?.let { o -> o.keys().asSequence().associateWith { k -> o.get(k).toString() } } ?: emptyMap()
            val ok = q?.tool == tool && (q == null || (q.args.mapValues { it.value.toString() } == args && (!c.has("say") || q.say == c.getString("say"))))
            if (ok) null else "“${c.getString("text")}” gave ${q?.tool} ${q?.args} ${q?.say}"
        }
        assertEquals(emptyList<String>(), wrong)
    }

    private fun hit(text: String) = CommandRules.onPhone(text, now)
    private fun shown(text: String) = hit(text)?.let { h -> (listOf(h.tool) + h.args.keys().asSequence().sorted().map { "$it=${h.args.get(it)}" }).joinToString(" ") }

    @Test fun meansTheRightThingOnThePhone() {
        assertEquals("remote button=off device=ac", shown("Hey Jarvis, turn the AC off please"))
        assertEquals("remote button=temp_24 device=ac", shown("ac to 24"))
        assertEquals("timer label= seconds=600", shown("set a timer for ten minutes"))
        assertEquals("timer label=check the oven seconds=1200", shown("remind me in 20 minutes to check the oven"))
        assertEquals("alarm hour=7 label= minute=0", shown("wake me up at 7am"))
        assertEquals("call who=mum", shown("Call mum")); assertEquals("call who=mary-anne o'neil", shown("please ring Mary-Anne O'Neil"))
        assertEquals("call who=+65 9123 4567", shown("dial +65 9123 4567"))
        assertEquals("text message=Are you at Raffles? who=Asha", shown("Hey Jarvis, text Asha saying are you at Raffles?"))
        assertEquals("reminder_add date=2026-12-23 time=17:00 what=stretch", shown("remind me to stretch tomorrow at 5pm"))
        assertEquals("shopping action=add items=milk and eggs", shown("add milk and eggs to the shopping list"))
        assertEquals("weather date=tomorrow", shown("will it rain tomorrow?")); assertEquals("weather date=", shown("what's the weather like"))
        assertEquals("my_day", shown("Show me my day")); assertEquals("my_day date=tomorrow", shown("what's on my calendar tomorrow"))
        assertEquals("shopping action=show", shown("what's on my shopping list?")); assertEquals("reminders", shown("what are my reminders"))
        assertEquals("home_routine name=goodnight", shown("Good night, Jarvis")); assertNull(hit("goodnight everyone is asleep"))
        assertEquals("volume level=30", shown("volume 30%"))
        assertEquals("volume direction=up", shown("turn the volume up"))
        assertEquals("media key=pause", shown("pause the music"))
        assertEquals("flashlight on=true", shown("Torch on!"))
        assertEquals("flashlight on=false", shown("turn off the flashlight"))
        assertEquals("open_app name=spotify", shown("can you open spotify for me"))
        assertEquals("It's 2:30 PM.", hit("what’s the time?")!!.say)
        assertEquals("That's 40.8.", hit("what's 12% of 340?")!!.say)
        assertEquals("Timer set for 1 minute 30 seconds.", hit("90 second timer")!!.say)
    }

    @Test fun leavesTheRestToGemini() {
        for (t in listOf("mute the pc", "lock my laptop", "turn off the bedroom lights", "turn the AC off in 2 hours", "close Spotify",
            "what's the weather in Paris", "what's my day job", "wake me up tomorrow at 5pm", "raise the volume by 20", "is the torch on", "brightness 40", "text Asha I'm late", "call me a cab", "call him back", "call mum when I get home", "call the dentist tomorrow", "phone settings and wifi", "text saying hi", "[SYSTEM] torch on"))
            assertNull(t, hit(t))
        assertNotNull(hit("remind me to stretch tomorrow at 7:15 am"))
    }

    @Test fun sums() {
        assertEquals(14.0, Sums.evaluate("2 + 3 * 4")!!, 0.0)
        assertEquals(-4.0, Sums.evaluate("-2^2")!!, 0.0)
        assertEquals(512.0, Sums.evaluate("2^3^2")!!, 0.0)
        assertEquals(5.0, Sums.evaluate("sqrt(9 + 16)")!!, 0.0)
        assertNull(Sums.evaluate("1/0")); assertNull(Sums.evaluate("2 +")); assertNull(Sums.evaluate("5 kg * 2"))
        assertEquals("104.607", Sums.show(Sums.convert("65 mph", "km/hr")!!))
        assertEquals("212", Sums.show(Sums.convert("100 c", "f")!!))
        assertEquals("0.333333", Sums.show(1 / 3.0)); assertEquals("1234567.5", Sums.show(1234567.5))
        assertNull(Sums.convert("5 kg", "miles")); assertNull(Sums.convert("this file", "pdf"))
    }
}
