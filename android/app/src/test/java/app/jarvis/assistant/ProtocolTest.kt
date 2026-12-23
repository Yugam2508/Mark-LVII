package app.jarvis.assistant

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ProtocolTest {
    @Test fun qrLinkGivesAddressAndKey() {
        val p = Protocol.parseAddress("http://100.64.0.1:8000/auto-login?key=abcd1234")!!
        assertEquals("http://100.64.0.1:8000", p.baseUrl)
        assertEquals("ABCD1234", p.key)
    }

    @Test fun bareAddressesGetSchemeAndPort() {
        assertEquals("http://100.64.0.1:8000", Protocol.parseAddress("100.64.0.1")!!.baseUrl)
        assertEquals("http://my-pc.example.ts.net:8000", Protocol.parseAddress(" my-pc.example.ts.net ")!!.baseUrl)
        assertEquals("http://10.0.0.5:9000", Protocol.parseAddress("10.0.0.5:9000/")!!.baseUrl)
        assertEquals("https://my-pc.example.ts.net:8000", Protocol.parseAddress("https://my-pc.example.ts.net")!!.baseUrl)
        assertNull(Protocol.parseAddress("   "))
        assertNull(Protocol.parseAddress("not an address"))
    }

    @Test fun keyShape() {
        assertTrue(Protocol.isKey("ABCD1234")); assertTrue(Protocol.isKey(" abcd1234 "))
        assertFalse(Protocol.isKey("ABC")); assertFalse(Protocol.isKey("ABCD-123"))
    }

    @Test fun socketAddress() {
        assertEquals("ws://100.64.0.1:8000/ws?token=T", Protocol.wsUrl("http://100.64.0.1:8000", "T"))
        assertEquals("wss://x.ts.net:8000/ws?token=T", Protocol.wsUrl("https://x.ts.net:8000", "T"))
    }

    @Test fun eventsFromThePc() {
        assertEquals(Protocol.Event.Said("jarvis", "Three things today."),
            Protocol.parseEvent("""{"type":"log","speaker":"jarvis","text":" Three things today. ","ts":"x"}"""))
        assertEquals(Protocol.Event.Said("user", "hello"), Protocol.parseEvent("""{"type":"log","speaker":"user","text":"hello"}"""))
        assertEquals(Protocol.Event.System("Paired: phone."), Protocol.parseEvent("""{"type":"sys","text":"Paired: phone."}"""))
        assertEquals(Protocol.Event.Status("sleeping"), Protocol.parseEvent("""{"type":"status","state":"sleeping"}"""))
        assertNull(Protocol.parseEvent("""{"type":"log","speaker":"jarvis","text":"  "}"""))
        assertNull(Protocol.parseEvent("""{"type":"mystery"}"""))
        assertNull(Protocol.parseEvent("not json"))
    }

    @Test fun authReplies() {
        val ok = Protocol.parseAuth("""{"ok":true,"token":"t","device_token":"d"}""")
        assertTrue(ok.ok); assertEquals("t", ok.token); assertEquals("d", ok.deviceToken)
        val bad = Protocol.parseAuth("""{"ok":false,"error":"Invalid or expired key"}""")
        assertFalse(bad.ok); assertEquals("Invalid or expired key", bad.error)
        assertFalse(Protocol.parseAuth("<html>").ok)
    }

    @Test fun pairingWithoutAKeyOnTailscale() {
        assertEquals("""{"pin":"","name":"OnePlus 13"}""", Protocol.pairBody("", "OnePlus 13"))
        assertEquals("""{"pin":"","name":"OnePlus 13"}""", Protocol.pairBody("  ", "OnePlus 13"))
    }

    @Test fun bodiesAreValidJson() {
        // org.json doesn't promise key order, so compare what the bodies say, not how they're spelled
        assertJson("""{"pin":"ABCD1234","name":"OnePlus 13"}""", Protocol.pairBody(" abcd1234", "OnePlus 13"))
        assertJson("""{"type":"command","text":"what's \"up\""}""", Protocol.commandBody("what's \"up\""))
        assertJson("""{"type":"command","text":"text Mum","by":"trigger"}""", Protocol.commandBody("text Mum", trigger = true))
        assertJson("""{"type":"confirm_answer","title":"Send a message","detail":"To Asha","accepted":true}""", Protocol.confirmBody("Send a message", "To Asha", true))
    }

    @Test fun phoneActionsFromThePc() {
        val e = Protocol.parseEvent("""{"type":"phone_action","id":"ab12","action":"call","args":{"number":"+447700900111"}}""")
            as Protocol.Event.PhoneAction
        assertEquals("ab12", e.id); assertEquals("call", e.action); assertEquals("+447700900111", e.args.getString("number"))
        val noArgs = Protocol.parseEvent("""{"type":"phone_action","id":"c","action":"status"}""") as Protocol.Event.PhoneAction
        assertEquals(0, noArgs.args.length())
        assertNull(Protocol.parseEvent("""{"type":"phone_action","action":"call"}"""))     // no id: nothing to answer
    }

    @Test fun helloAndResultBodies() {
        assertJson("""{"type":"hello","name":"OnePlus 13","abilities":["call","text"]}""",
            Protocol.helloBody("OnePlus 13", listOf("call", "text")))
        val r = org.json.JSONObject(Protocol.resultBody("ab12", true, "Calling", org.json.JSONObject().put("n", 1)))
        assertEquals("result", r.getString("type")); assertEquals("ab12", r.getString("id"))
        assertTrue(r.getBoolean("ok")); assertEquals(1, r.getJSONObject("data").getInt("n"))
        assertFalse(org.json.JSONObject(Protocol.resultBody("x", false, "no")).has("data"))
    }

    @Test fun audioSocketAndLoudness() {
        assertEquals("ws://100.64.0.1:8000/ws/phone-audio?token=T&out=1&duplex=1", Protocol.audioUrl("http://100.64.0.1:8000", "T", true))
        assertEquals("wss://x.ts.net:8000/ws/phone-audio?token=T&out=1&duplex=0", Protocol.audioUrl("https://x.ts.net:8000", "T", false))
        assertEquals("ws://h:8000/ws/phone-audio?token=T&out=1&duplex=1&wake=1", Protocol.audioUrl("http://h:8000", "T", true, wake = true))
        assertEquals("ws://h:8000/ws/phone-audio?token=T&out=0&duplex=0&wake=1",
            Protocol.audioUrl("http://h:8000", "T", true, wake = true, pcSpeakers = true))
        assertEquals(Protocol.Event.Wake(true, true), Protocol.parseEvent("""{"type":"phone_wake","awake":true,"available":true}"""))
        assertEquals(Protocol.Event.Wake(false, false), Protocol.parseEvent("""{"type":"phone_wake","awake":false,"available":false}"""))
        assertEquals(Protocol.Event.PcStatus("MARK LXI", 23, 61, 84, true),
            Protocol.parseEvent("""{"type":"pc_status","mark":"MARK LXI","cpu":23,"mem":61,"battery":84,"charging":true}"""))
        assertEquals(-1, (Protocol.parseEvent("""{"type":"pc_status","cpu":5,"mem":9}""") as Protocol.Event.PcStatus).battery)
        assertEquals(emptyList<String>(), (Protocol.parseEvent("""{"type":"pc_status","cpu":5,"mem":9}""") as Protocol.Event.PcStatus).missions)
        val m = Protocol.parseEvent("""{"type":"pc_status","cpu":5,"mem":9,"missions":["Focus · physics · 20 min left"," ","a","b","c","d"]}""") as Protocol.Event.PcStatus
        assertEquals(listOf("Focus · physics · 20 min left", "a", "b", "c"), m.missions)
        assertEquals(0f, Protocol.rms(ByteArray(640)), 0f)
        val loud = ByteArray(640) { if (it % 2 == 1) 0x40 else 0 }        // samples of 0x4000 = half scale
        assertEquals(0.5f, Protocol.rms(loud), 0.01f)
        assertEquals(0f, Protocol.rms(ByteArray(0)), 0f)
    }

    @Test fun cardsFromThePc() {
        assertEquals(Protocol.Event.Card("WEATHER — London", "12°C, rain", "panel"),
            Protocol.parseEvent("""{"type":"card","title":"WEATHER — London","text":"12°C, rain","kind":"panel"}"""))
        assertEquals(Protocol.Event.Card("New email", "", "email"), Protocol.parseEvent("""{"type":"card","title":"New email","text":"","kind":"email"}"""))
        assertNull(Protocol.parseEvent("""{"type":"card","title":"","text":""}"""))
    }

    private fun assertJson(expected: String, actual: String) =
        assertEquals(org.json.JSONObject(expected).toMap(), org.json.JSONObject(actual).toMap())
}
