package app.jarvis.assistant

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The phone on its own: what Gemini is told, memory, confirmations, and the rules' way in. */
class SoloTest {
    @Test fun liveSetupMatchesTheModel() {
        val s = JSONObject(Gemini.liveSetup("gemini-3.8-live", "be Jarvis", PhoneTools.declarations, "Charon", null)).getJSONObject("setup")
        assertEquals("models/gemini-3.8-live", s.getString("model"))
        assertEquals("BLOCKING", s.getJSONArray("tools").getJSONObject(0).getJSONArray("functionDeclarations").getJSONObject(0).getString("behavior"))
        assertFalse(s.has("proactivity")); assertFalse(s.getJSONObject("generationConfig").has("thinkingConfig"))
        assertEquals(0, s.getJSONObject("sessionResumption").length())
        val old = JSONObject(Gemini.liveSetup("gemini-3.1-flash-live-preview", "x", PhoneTools.declarations, "Charon", "h1")).getJSONObject("setup")
        assertFalse(old.getJSONArray("tools").getJSONObject(0).getJSONArray("functionDeclarations").getJSONObject(0).has("behavior"))
        assertEquals("h1", old.getJSONObject("sessionResumption").getString("handle"))
        assertFalse(PhoneTools.declarations.getJSONObject(0).has("behavior"))
    }

    @Test fun readsLiveMessages() {
        val l = Gemini.parseLive("""{"serverContent":{"interrupted":true,"inputTranscription":{"text":"hi"},"modelTurn":{"parts":[{"inlineData":{"mimeType":"audio/pcm;rate=24000","data":"AQI="}}]},"turnComplete":true},"sessionResumptionUpdate":{"newHandle":"h","resumable":true}}""")
        assertTrue(l[0] is Gemini.Live.Interrupted)                     // silence first, then the new sound
        assertEquals(Gemini.Live.Heard("hi"), l[1])
        assertEquals(2, (l[2] as Gemini.Live.Audio).pcm.size)
        assertTrue(l[3] is Gemini.Live.TurnDone)
        assertEquals(Gemini.Live.Handle("h"), l[4])
        val c = Gemini.parseLive("""{"toolCall":{"functionCalls":[{"id":"1","name":"timer","args":{"seconds":60}}]}}""")[0] as Gemini.Live.Call
        assertEquals(60, c.args.getInt("seconds"))
        assertTrue(Gemini.parseLive("not json").isEmpty())
    }

    @Test fun turnsAlternateAndStartWithTheUser() {
        val c = Gemini.contents(listOf("jarvis" to "hello", "user" to "a", "user" to "b", "jarvis" to "c", "user" to "d"))
        assertEquals(listOf("user", "model", "user"), (0 until c.length()).map { c.getJSONObject(it).getString("role") })
        assertEquals(2, c.getJSONObject(0).getJSONArray("parts").length())
    }

    @Test fun troubleIsToldApart() {
        assertEquals(Gemini.Trouble.KEY, Gemini.trouble(400, "API key not valid. Please pass a valid API key."))
        assertEquals(Gemini.Trouble.QUOTA, Gemini.trouble(-1, "You exceeded your current quota"))
        assertEquals(Gemini.Trouble.MODEL, Gemini.trouble(-1, "models/x is not found for API version v1beta"))
        assertEquals(Gemini.Trouble.BUSY, Gemini.trouble(503, ""))
        assertEquals(Gemini.Trouble.OFFLINE, Gemini.trouble(0, ""))
    }

    @Test fun everyToolIsWellFormed() {
        val seen = HashSet<String>()
        for (i in 0 until PhoneTools.declarations.length()) {
            val d = PhoneTools.declarations.getJSONObject(i)
            assertTrue(seen.add(d.getString("name")))
            val p = d.optJSONObject("parameters") ?: continue
            val req = p.getJSONArray("required")
            for (k in 0 until req.length()) assertTrue(p.getJSONObject("properties").has(req.getString(k)))
        }
        (Solo.Guard.READS + Solo.Guard.ACTS + Solo.Guard.HANDS).forEach { assertTrue(it, it in PhoneTools.names) }
    }

    @Test fun whoIsMeant() {
        assertEquals("1", (PhoneTools.pick("sam", listOf("Sam" to "1", "Samantha" to "2")) as PhoneTools.Pick.One).number)
        assertEquals(2, (PhoneTools.pick("sa", listOf("Sam" to "1", "Samantha" to "2")) as PhoneTools.Pick.Many).names.size)
        assertTrue(PhoneTools.pick("bob", emptyList()) is PhoneTools.Pick.None)
    }

    @Test fun riskyButtonsAsk() {
        assertTrue(PhoneTools.risky("Send")); assertTrue(PhoneTools.risky("Book now")); assertFalse(PhoneTools.risky("Search"))
    }

    @Test fun otherPeoplesTextCantAct() {
        val g = Solo.Guard()
        assertFalse(g.asks("open_url"))
        g.read()
        assertTrue(g.asks("open_url")); assertTrue(g.asks("tap")); assertFalse(g.asks("status"))
        g.allowHands(); assertFalse(g.asks("tap")); assertTrue(g.asks("open_url"))
        g.userSpoke(); assertFalse(g.asks("open_url"))
    }

    @Test fun confirmationsAreAnsweredOnceAndExpire() {
        var now = 0L
        val a = Approvals { now }
        a.ask("Call Sam", "") { PhoneActions.Result(true, "") }
        a.userSpoke(); a.ask("Text Sam", "") { PhoneActions.Result(true, "") }
        assertNull(a.take("Call Sam"))                                 // replaced: no longer on screen
        assertEquals("Text Sam", a.take("Text Sam")?.title)
        assertNull(a.take("Text Sam"))
        a.ask("Call Sam", "") { PhoneActions.Result(true, "") }
        now = Approvals.TIMEOUT_MS + 1
        assertNull(a.take())
        assertEquals(true, Approvals.verdict("Yes, send it")); assertEquals(true, Approvals.verdict("yes."))
        assertEquals(false, Approvals.verdict("yes… no, cancel that")); assertNull(Approvals.verdict("what does it say?"))
    }

    @Test fun aChangedMindIsNotAYes() {
        assertEquals(false, Approvals.verdict("No, send it to Mum instead")); assertEquals(false, Approvals.verdict("wait, send it to Bob"))
        assertEquals(true, Approvals.verdict("No problem, go ahead"))
        for (s in listOf("send it to Mum instead", "go ahead but say eight", "send it at five", "do it tomorrow", "yes but change the time to four")) assertNull(s, Approvals.verdict(s))
        assertEquals(true, Approvals.verdict("yes, send it to her"))
    }

    @Test fun aQuestionLapsesOnceAndOnlyIfNobodyAnswered() {
        var now = 0L
        val a = Approvals { now }
        val first = a.ask("Call Sam", "") { PhoneActions.Result(true, "") }!!; a.userSpoke()
        assertFalse(a.expire(first))                                   // still time
        val second = a.ask("Text Sam", "") { PhoneActions.Result(true, "") }!!
        now = Approvals.TIMEOUT_MS + 1
        assertFalse(a.expire(first)); assertNull(a.waiting())
        assertTrue(a.expire(second)); assertFalse(a.expire(second))
        val third = a.ask("Call Asha", "") { PhoneActions.Result(true, "") }!!; a.take("Call Asha")
        now *= 3; assertFalse(a.expire(third))
    }

    @Test fun memoryKeepsWhatThePcHasNotHeard() {
        val m = MemoryBook()
        m.replace(JSONObject("""{"identity":{"name":{"value":"Sam"}},"notes":{"bin_day":{"value":"Bins go out on Tuesday","updated":"2026-01-01"}},"episodes":{"x":{"value":"hidden"}}}"""))
        m.remember("relationships", "Sister Name", "Sister is called Asha", "2026-12-22")
        assertEquals(listOf("bin day"), m.forget("bin day"))
        m.replace(JSONObject("""{"identity":{"name":{"value":"Sam"}},"notes":{"bin_day":{"value":"Bins go out on Tuesday"}}}"""))
        assertEquals("Sister is called Asha", m.recall("sister")[0].value)
        assertTrue(m.recall("bin").isEmpty())
        val back = MemoryBook.fromJson(m.toJson())
        back.acknowledged(1); assertEquals(1, back.outbox.length())
        back.acknowledged(2); assertEquals(0, back.outbox.length())
        assertEquals("Sam", back.userName)
        assertTrue(back.forPrompt().contains("Asha")); assertFalse(back.forPrompt().contains("hidden"))
    }

    @Test fun promptSaysWhoAndWhen() {
        val p = Solo.prompt("Sam", "Tuesday", "Asia/Singapore", "", "User: hi", spoken = true)
        assertTrue(p.contains("The user is Sam")); assertTrue(p.contains("CONVERSATION SO FAR")); assertTrue(p.contains("LISTENING"))
        assertFalse(Solo.prompt("", "Tuesday", "UTC", "", "", spoken = false).contains("LISTENING"))
    }
}
