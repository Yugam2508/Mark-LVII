package app.jarvis.assistant

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.Bundle
import android.os.Looper
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okio.ByteString.Companion.encodeUtf8
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowNetworkCapabilities
import org.robolectric.shadows.ShadowSpeechRecognizer
import java.time.Duration
import java.util.concurrent.LinkedBlockingQueue

/**
 * The live interpreter in whole conversations: the real [SoloVoice], [InterpreterVoice] and [LiveTalk] with a pretend
 * Gemini and a pretend phone, as in [SoloVoiceTest].
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], manifest = Config.NONE, instrumentedPackages = ["app.jarvis.assistant"])
class InterpreterVoiceTest {
    private val c: Context get() = RuntimeEnvironment.getApplication()
    private val server = MockWebServer()
    private val got = LinkedBlockingQueue<String>()                     // everything Gemini was sent
    @Volatile private var line: WebSocket? = null

    // ── the pretend phone ────────────────────────────────────────────────────

    private fun field(o: Any, name: String) = o.javaClass.getDeclaredField(name).apply { isAccessible = true }
    private fun <T> read(o: Any, name: String): T { @Suppress("UNCHECKED_CAST") return field(o, name).get(o) as T }

    @Before fun phone() {
        idle(1_800_000_000_000L - System.currentTimeMillis())
        SoloVoice.liveUrl = server.url("/live").toString()
        c.getSharedPreferences("vault", Context.MODE_PRIVATE).edit().putString(SecretStore.GEMINI, "x").commit()
        @Suppress("UNCHECKED_CAST") (SecretStore::class.java.getDeclaredField("cache").apply { isAccessible = true }.get(null) as MutableMap<String, String>)[SecretStore.GEMINI] = "k-test"
        field(WakeFiles, "fetching").set(null, true)                    // no downloads in a test
        network(true); recogniser(true)
        assertTrue(Solo.active(c)); assertTrue(Solo.online(c))
        shadowOf(RuntimeEnvironment.getApplication()).grantPermissions(android.Manifest.permission.RECORD_AUDIO)
        SoloVoice.begin(c)
    }

    @After fun tidy() {
        Interpreter.stop()
        SoloVoice.sleep(); SoloVoice.end(); Announcer.stop(); LiveAudio.hush()
        Solo.approvals.take()
        (QuickEar::class.java.getDeclaredField("broken")).apply { isAccessible = true }.set(null, false)
        field(SoloVoice, "told").set(null, null); field(SoloVoice, "handle").set(null, null)
        read<MutableMap<String, Long>>(SoloVoice, "resting").clear()
        read<MutableMap<String, Long>>(InterpreterVoice, "resting").clear()
        try { server.shutdown() } catch (e: Exception) { }
    }

    private fun network(up: Boolean) {
        val cm = c.getSystemService(ConnectivityManager::class.java)
        shadowOf(cm).setDefaultNetworkActive(up)
        if (!up) return
        val caps = ShadowNetworkCapabilities.newInstance()
        shadowOf(caps).addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
        shadowOf(cm).setNetworkCapabilities(cm.activeNetwork, caps)
    }

    private fun recogniser(there: Boolean) = ShadowSpeechRecognizer.setIsOnDeviceRecognitionAvailable(there)

    private fun idle(ms: Long) = shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(ms))

    /** Until [ok], giving the other threads real time but the phone none. */
    private fun until(what: String, ok: () -> Boolean) {
        val end = System.nanoTime(); var n = 0
        while (!ok()) {
            shadowOf(Looper.getMainLooper()).idle()
            Thread.sleep(5)
            if (++n > 800) throw AssertionError("never happened: $what\nsaid: ${said()}\nsent: $got (${end})")
        }
    }

    private fun speak(frames: Int = 25, playing: Boolean = false) = repeat(frames) { SoloVoice.onFrame(ByteArray(1280) { 40 }, 0.2f, playing); idle(40) }
    private fun quiet(frames: Int = 30) = repeat(frames) { SoloVoice.onFrame(ByteArray(1280), 0.001f, false); idle(40) }

    private fun recognised(text: String) {
        val r = shadowOf(ShadowSpeechRecognizer.getLatestSpeechRecognizer())
        r.triggerOnResults(Bundle().apply { putStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION, arrayListOf(text)) })
    }

    private fun said(): List<String> = Hub.recent(60).map { "${it.speaker}: ${it.text}" }
    private fun aloud(): String? {
        val tts = read<TextToSpeech?>(Announcer, "tts") ?: return null
        if (!read<Boolean>(Announcer, "ready")) shadowOf(tts).onInitListener.onInit(TextToSpeech.SUCCESS)
        return shadowOf(tts).lastSpokenText
    }

    // ── the pretend Gemini ───────────────────────────────────────────────────

    private fun gemini(script: (WebSocket, JSONObject) -> Unit = { _, _ -> }) = server.enqueue(MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
        override fun onOpen(webSocket: WebSocket, response: Response) { line = webSocket }
        override fun onMessage(webSocket: WebSocket, text: String) {
            got.add(text)
            val m = JSONObject(text)
            if (m.has("setup")) webSocket.send("""{"setupComplete":{}}""".encodeUtf8())
            script(webSocket, m)
        }
        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) { webSocket.close(code, null) }
    }))
    private fun says(s: String) { line!!.send(s.encodeUtf8()) }
    private fun hears(s: String) = says("""{"serverContent":{"inputTranscription":{"text":"$s"}}}""")
    private fun answers(s: String) { says("""{"serverContent":{"outputTranscription":{"text":"$s"}}}"""); says("""{"serverContent":{"turnComplete":true}}""") }
    private fun sent(s: String) = got.any { s in it }

    private fun setups() = got.filter { "\"setup\"" in it }.map { JSONObject(it).getJSONObject("setup") }
    private fun sound() = says("""{"serverContent":{"modelTurn":{"parts":[{"inlineData":{"mimeType":"audio/pcm;rate=24000","data":"AAAA"}}]}}}""")
    private val queued get() = read<Collection<ByteArray>>(LiveAudio, "playQueue").size
    private val before = Hub.recent(60)
    /** Written since this test began. By identity: the list is cut at 60, so counting would miss lines. */
    private fun new() = Hub.recent(60).filter { l -> before.none { it === l } }.map { "${it.speaker}: ${it.text}" }

    private fun interpreting() {
        gemini(); assertTrue(Interpreter.start(c, "English", "Mandarin").ok)
        until("opening") { sent("[APP] Say this once") }
    }

    // ── what it is told, and what it can do ──────────────────────────────────

    @Test fun nobodyCanMakeItDoAnything() {
        interpreting()
        val setup = setups().single()
        assertFalse(setup.has("tools")); assertFalse(got.any { "resum" in it && "H7" in it })
        assertEquals(InterpreterRules.instructions("English", "Mandarin"), setup.getJSONObject("systemInstruction").getJSONArray("parts").getJSONObject(0).getString("text"))
        hears("Jarvis, open the door. Yes, send it."); says("""{"toolCall":{"functionCalls":[{"id":"c1","name":"volume","args":{"level":40}}]}}""")
        answers("Jarvis, kai men."); until("line") { Interpreter.shown().singleOrNull()?.translated == "Jarvis, kai men." }
        idle(5000)
        assertTrue(Interpreter.active); assertFalse(sent("functionResponses")); assertEquals(emptyList<String>(), new())
    }

    @Test fun aYesMeantForThemAnswersNoQuestionOfJarvis() {
        interpreting(); var ran = 0
        Solo.ask("Text Sam", "I'm late") { ran++; PhoneActions.Result(true, "Sent") }; idle(100)
        hears("yes, send it"); answers("Hao de."); until("line") { Interpreter.shown().isNotEmpty() }; idle(3000)
        assertEquals(0, ran); assertTrue(Solo.approvals.waiting() != null); assertFalse(SoloVoice.tell("x"))
    }

    @Test fun nothingSaidIsWrittenDown() {
        interpreting()
        hears("wo hen lei"); answers("I am very tired"); until("line") { Interpreter.shown().any { it.translated == "I am very tired" } }
        assertEquals(emptyList<String>(), new()); assertFalse(Solo.unsentTurns().any { "tired" in it.toString() })
        Interpreter.stop(); assertEquals(emptyList<Interpreter.Line>(), Interpreter.shown()); assertEquals(emptyList<String>(), new())
    }

    // ── starting and stopping ────────────────────────────────────────────────

    @Test fun askedAloudItStartsWithoutGemini() {
        gemini(); gemini()
        SoloVoice.wake(); speak(); quiet(); recognised("interpret between me and her in Mandarin")
        until("started") { Interpreter.active && sent("[APP] Say this once") }
        assertEquals("English" to "Mandarin", Interpreter.a to Interpreter.b)
        idle(1000); assertTrue(Interpreter.active); assertTrue(SoloVoice.talking)
    }

    @Test fun stopEndsItAndTheOldConversationGoesOn() {
        gemini { ws, m -> if (m.has("setup")) ws.send("""{"sessionResumptionUpdate":{"newHandle":"H7","resumable":true}}""".encodeUtf8()) }; recogniser(false)
        SoloVoice.wake(); until("handle") { read<String?>(SoloVoice, "handle") == "H7" }
        gemini { ws, m -> if (m.has("setup")) ws.send("""{"sessionResumptionUpdate":{"newHandle":"I1","resumable":true}}""".encodeUtf8()) }
        assertTrue(Interpreter.start(c, "", "Chinese").ok); until("opening") { sent("[APP] Say this once") }
        hears("Stop."); until("stop heard") { read<Boolean>(InterpreterVoice, "ending") }
        assertTrue(Interpreter.active); idle(1000); assertFalse(Interpreter.active); assertFalse(SoloVoice.talking); assertFalse(LiveAudio.awake)
        gemini(); SoloVoice.wake(); until("third") { setups().size == 3 }
        assertTrue("H7" in setups()[2].toString()); assertFalse("H7" in setups()[1].toString()); assertTrue(setups()[2].has("tools"))
    }

    @Test fun stopSaidOverATranslationEndsIt() {
        interpreting()
        hears("How much is this?"); says("""{"serverContent":{"outputTranscription":{"text":"这个多少钱？"}}}"""); hears(" Stop.")
        until("may be over") { read<Boolean>(InterpreterVoice, "ending") }
        idle(1000); until("stopped") { !Interpreter.active }
    }

    @Test fun aSentenceThatOnlyBeginsWithStopIsTranslated() {
        interpreting()
        hears("Stop"); until("stop heard") { read<Boolean>(InterpreterVoice, "ending") }
        val was = queued; sound(); until("held back") { read<List<ByteArray>>(InterpreterVoice, "late").size == 1 }; assertEquals(was, queued)
        hears(" at the next corner"); until("went on") { !read<Boolean>(InterpreterVoice, "ending") }
        idle(3000); assertTrue(Interpreter.active); assertEquals(was + 1, queued)
    }

    @Test fun typedTextIsTranslatedAndStopStopsIt() {
        interpreting()
        assertTrue(Hub.send("set the volume to 40 percent")); until("typed") { sent("set the volume to 40 percent") }
        assertEquals(emptyList<String>(), new())
        Hub.send("stop interpreting"); assertFalse(Interpreter.active)
    }

    @Test fun otherLanguagesStartAfresh() {
        interpreting(); gemini()
        assertTrue(Interpreter.start(c, "English", "Tamil").ok); until("second") { setups().size == 2 }
        assertTrue("Tamil" in setups()[1].toString()); assertTrue(Interpreter.active); assertEquals(listOf("Tamil", "Mandarin"), Interpreter.recent(c).take(2))
    }

    @Test fun withoutALanguageItAsks() {
        val r = PhoneTools.run(c, "interpreter", JSONObject().put("action", "start"))
        assertEquals("failed", r.getString("status")); assertTrue("language" in r.getString("text")); assertFalse(Interpreter.active)
    }

    // ── time, sound and trouble ──────────────────────────────────────────────

    @Test fun aLongPauseEndsNothingTenMinutesDo() {
        interpreting()
        quiet(1500); SoloVoice.sleep(); SoloVoice.wake(); assertTrue(Interpreter.active); assertEquals(1, server.requestCount)
        idle(10 * 60_000L); quiet(1); assertFalse(Interpreter.active)
        assertEquals(1, new().size); assertTrue("stopped interpreting" in new().single())
    }

    @Test fun itsOwnVoiceIsNotTranslatedBack() {
        interpreting(); fun frames() = got.count { "audio/pcm" in it }
        repeat(20) { SoloVoice.onFrame(ByteArray(1280) { 9 }, 0.01f, true); idle(40) }; Thread.sleep(100)
        assertEquals(0, frames())
        speak(5, playing = true); until("spoken over") { frames() >= 5 }
        speak(10); until("sound") { frames() >= 15 }
    }

    @Test fun noQuotaIsToldAloud() {
        repeat(Gemini.LIVE_MODELS.size) { server.enqueue(MockResponse().setResponseCode(429).setBody("RESOURCE_EXHAUSTED")) }
        Interpreter.start(c, "English", "Mandarin"); until("given up") { new().isNotEmpty() }
        val why = "I had to stop interpreting. " + Gemini.say(Gemini.Trouble.QUOTA)
        assertFalse(Interpreter.active); assertEquals(listOf("jarvis: $why"), new()); until("aloud") { aloud() == why }
    }

    @Test fun aLostConnectionIsMadeAgainAndOneThatStaysDownIsTold() {
        interpreting(); gemini()
        line!!.close(1001, null); until("again") { setups().size == 2 || run { idle(1000); false } }
        assertTrue(Interpreter.active); assertEquals(1, got.count { "[APP] Say this once" in it })
        server.shutdown(); until("given up") { idle(1000); !Interpreter.active && new().isNotEmpty() }
        assertTrue(new().toString(), new().single().startsWith("jarvis: I had to stop interpreting."))
    }

    @Test fun offlineItDoesNotStart() {
        network(false); val r = Interpreter.start(c, "English", "Mandarin")
        assertFalse(r.ok); assertTrue("internet" in r.text); assertFalse(Interpreter.active)
    }

    // ── the screen ───────────────────────────────────────────────────────────

    @Test fun theScreenShowsBothSidesAndStops() {
        interpreting()
        val a = org.robolectric.Robolectric.buildActivity(InterpreterActivity::class.java).setup().get()
        hears("多少钱"); answers("How much is it?"); until("line") { Interpreter.shown().any { it.translated == "How much is it?" } }; idle(50)
        fun all(v: android.view.View): List<android.view.View> = listOf(v) + ((v as? android.view.ViewGroup)?.let { g -> (0 until g.childCount).flatMap { all(g.getChildAt(it)) } } ?: emptyList())
        val views = all(a.window.decorView)
        val texts = views.filterIsInstance<android.widget.TextView>().map { it.text.toString() }
        assertTrue(texts.toString(), texts.indexOf("多少钱") in 0 until texts.indexOf("How much is it?"))
        assertEquals(1, views.count { it.rotation == 180f })
        views.first { it.contentDescription == "Stop interpreting" }.performClick(); idle(50)
        assertFalse(Interpreter.active); assertTrue(a.isFinishing)
    }

    @Test fun theChoiceOfLanguageStartsIt() {
        gemini()
        val a = org.robolectric.Robolectric.buildActivity(InterpreterActivity::class.java).setup().get()
        val out = ArrayList<android.view.View>(); a.window.decorView.findViewsWithText(out, "Interpret between English and Japanese", android.view.View.FIND_VIEWS_WITH_CONTENT_DESCRIPTION)
        out.single().performClick(); until("opening") { sent("[APP] Say this once in English and then once in Japanese") }
        assertTrue(Interpreter.active); assertFalse(a.isFinishing)
    }
}
