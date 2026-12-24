package app.jarvis.assistant

import android.app.KeyguardManager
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
import java.util.concurrent.CountDownLatch
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

/**
 * Whole spoken conversations on the phone alone: the real [SoloVoice], [LiveTalk] and tools, with a pretend Gemini, a
 * pretend Android recogniser and a pretend phone around them. Time only passes when a test says so ([quiet], [speak]).
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], manifest = Config.NONE, instrumentedPackages = ["app.jarvis.assistant"])
class SoloVoiceTest {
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
        SoloVoice.begin(c)
    }

    @After fun tidy() {
        SoloVoice.sleep(); SoloVoice.end(); Announcer.stop(); LiveAudio.hush()
        Solo.approvals.take()
        (QuickEar::class.java.getDeclaredField("broken")).apply { isAccessible = true }.set(null, false)
        field(SoloVoice, "told").set(null, null); field(SoloVoice, "handle").set(null, null)
        read<MutableMap<String, Long>>(SoloVoice, "resting").clear()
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

    /** Gemini has answered the setup. Before that, what is said waits in line, and of several pictures only the last. */
    private fun connected() = until("connected") { read<LiveTalk?>(SoloVoice, "talk")?.up == true }

    /** Back to waiting, with everything said about it. */
    private fun over() = !SoloVoice.talking && !LiveAudio.awake

    // ── the pretend Gemini ───────────────────────────────────────────────────

    private fun gemini(ready: CountDownLatch? = null, script: (WebSocket, JSONObject) -> Unit = { _, _ -> }) = server.enqueue(MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
        override fun onOpen(webSocket: WebSocket, response: Response) { line = webSocket }
        override fun onMessage(webSocket: WebSocket, text: String) {
            got.add(text)
            val m = JSONObject(text)
            if (m.has("setup")) ready?.await(10, TimeUnit.SECONDS)          // the line stays "connecting" until the test says so
            if (m.has("setup")) webSocket.send("""{"setupComplete":{}}""".encodeUtf8())
            script(webSocket, m)
        }
        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) { webSocket.close(code, null) }
    }))
    private fun says(s: String) { line!!.send(s.encodeUtf8()) }
    private fun hears(s: String) = says("""{"serverContent":{"inputTranscription":{"text":"$s"}}}""")
    private fun answers(s: String) { says("""{"serverContent":{"outputTranscription":{"text":"$s"}}}"""); says("""{"serverContent":{"turnComplete":true}}""") }
    private fun sent(s: String) = got.any { s in it }
    /** Sound, a picture or words. The setup, which always goes, has a "realtimeInputConfig". */
    private fun sentInput() = sent("\"realtimeInput\":")

    // ── conversations ────────────────────────────────────────────────────────

    @Test fun aQuestionGoesToGeminiAndTheAnswerIsWrittenDown() {
        gemini(); recogniser(false)
        SoloVoice.wake(); connected()
        speak(); quiet(); until("sound") { sentInput() }
        hears("what is a photon"); answers("A quantum of light.")
        until("answer") { "jarvis: A quantum of light." in said() }
        assertTrue("user: what is a photon" in said())
    }

    @Test fun aClearCommandNeverReachesGemini() {
        gemini()
        SoloVoice.wake(); connected(); speak(); quiet(); recognised("set the volume to 40 percent")
        until("done") { over() }
        assertEquals("user: Set the volume to 40 percent", said().dropLast(1).last())
        assertFalse(sentInput()); assertFalse(LiveAudio.awake)
    }

    @Test fun aQuestionAfterTheWakePhraseIsHandedOverWhole() {
        gemini()
        SoloVoice.wake(); speak(); quiet(); recognised("what is a photon")
        until("sound") { got.count { "audio/pcm" in it } >= 25 }
        assertTrue(SoloVoice.talking)
        hears("what is a photon"); answers("A quantum of light."); until("answer") { "jarvis: A quantum of light." in said() }
    }

    @Test fun withoutANetworkACommandStillRuns() {
        network(false)
        SoloVoice.wake(); assertTrue(SoloVoice.talking)
        speak(); quiet(); recognised("set the volume to 40 percent")
        until("done") { over() }
        assertEquals("user: Set the volume to 40 percent", said().dropLast(1).last())
        assertFalse(said().last(), "Gemini" in said().last()); assertEquals(0, server.requestCount); assertFalse(LiveAudio.awake)
    }

    @Test fun withoutANetworkAQuestionIsToldWhyAloud() {
        network(false)
        SoloVoice.wake(); speak(); quiet(); recognised("what is a photon")
        until("why") { over() }
        assertEquals("jarvis: " + Gemini.say(Gemini.Trouble.OFFLINE), said().last())
        assertEquals(Gemini.say(Gemini.Trouble.OFFLINE), aloud()); assertFalse(LiveAudio.awake)
    }

    @Test fun withoutANetworkOrRecogniserItSaysSoAtOnce() {
        network(false); recogniser(false)
        SoloVoice.wake()
        assertEquals("jarvis: " + Gemini.say(Gemini.Trouble.OFFLINE), said().last()); assertFalse(SoloVoice.talking); assertFalse(LiveAudio.awake)
    }

    @Test fun aRefusedKeyIsSaidOnceAndItGoesBackToWaiting() {
        recogniser(false); val before = said().size
        server.enqueue(MockResponse().setResponseCode(400).setBody("API key not valid. Please pass a valid API key."))
        SoloVoice.wake(); until("refused") { over() }
        assertEquals(listOf("jarvis: " + Gemini.say(Gemini.Trouble.KEY)), said().drop(before)); assertFalse(LiveAudio.awake)
    }

    @Test fun aCommandStillRunsWhenTheQuotaIsGone() {
        repeat(Gemini.LIVE_MODELS.size) { server.enqueue(MockResponse().setResponseCode(429).setBody("RESOURCE_EXHAUSTED")) }
        SoloVoice.wake(); until("all refused") { read<Any?>(SoloVoice, "pendingTrouble") != null }
        speak(); quiet(); recognised("set the volume to 40 percent"); until("done") { over() }
        assertFalse(said().last(), "quota" in said().last())
    }

    // ── a question that waits for a yes ──────────────────────────────────────

    private var ran = 0
    private fun asking(title: String = "Text Sam") {
        gemini(); recogniser(false); SoloVoice.wake(); connected()
        Solo.ask(title, "I'm late") { ran++; PhoneActions.Result(true, "Sent to Sam") }
        idle(100)
    }

    @Test fun yesSendsItAndJarvisIsTold() {
        asking(); hears("yes, send it"); until("heard") { "yes, send it" in read<StringBuilder>(SoloVoice, "heard").toString() }
        assertEquals(0, ran); until("ran") { idle(100); ran == 1 && sent("Sent to Sam") }
    }

    @Test fun aChangedMindDoesNotSendIt() {
        asking(); hears("yes send it"); hears(" no wait, to Mum instead")
        until("heard") { "Mum" in read<StringBuilder>(SoloVoice, "heard").toString() }
        until("cancelled") { idle(100); sent("cancelled") }; assertEquals(0, ran)
    }

    @Test fun aQuestionNobodyAnswersIsTakenAwayAndTheTalkEnds() {
        asking()
        quiet(2000)                                                     // 80 s
        assertTrue(SoloVoice.talking)
        quiet(400)
        assertTrue(said().any { "I had no answer, so I didn't do this: Text Sam." in it }); assertEquals(0, ran)
        quiet(600); assertFalse(SoloVoice.talking)
    }

    // ── a talk that is cut off, ends, or is picked up again ──────────────────

    private val handleSent = """{"sessionResumptionUpdate":{"newHandle":"H7","resumable":true}}"""

    @Test fun aDroppedLineIsPickedUpWhereItWas() {
        gemini { ws, m -> if (m.has("setup")) ws.send(handleSent.encodeUtf8()) }; gemini(); recogniser(false)
        SoloVoice.wake(); until("handle") { read<String?>(SoloVoice, "handle") == "H7" }
        line!!.close(1001, null); until("again") { got.count { "\"setup\"" in it } == 2 || run { idle(1000); false } }
        assertTrue(got.last { "\"setup\"" in it }.contains("H7")); assertTrue(SoloVoice.talking)
        answers("Back."); until("answer") { "jarvis: Back." in said() }
    }

    @Test fun aLineThatStaysDownIsToldAndLeavesNothingHanging() {
        gemini(); recogniser(false)
        SoloVoice.wake(); connected()
        hears("what is"); until("heard") { read<StringBuilder>(SoloVoice, "heard").isNotEmpty() }
        server.shutdown()
        until("given up") { idle(1000); over() }
        assertTrue(said().toString(), "user: what is" in said()); assertEquals("jarvis: " + Gemini.say(Gemini.Trouble.OFFLINE), said().last())
        assertFalse(LiveAudio.awake); assertFalse(SoloVoice.tell("x"))
    }

    @Test fun silenceEndsItAndTheNextTalkCarriesOnForHalfAnHour() {
        repeat(3) { gemini { ws, m -> if (m.has("setup")) ws.send(handleSent.encodeUtf8()) } }; recogniser(false)
        SoloVoice.wake(); until("handle") { read<String?>(SoloVoice, "handle") == "H7" }
        quiet(600); assertFalse(SoloVoice.talking)
        SoloVoice.wake(); until("second") { got.count { "\"setup\"" in it } == 2 }; assertTrue(got.last { "\"setup\"" in it }.contains("H7"))
        quiet(600); assertFalse(SoloVoice.talking); idle(31 * 60_000L)
        SoloVoice.wake(); until("third") { got.count { "\"setup\"" in it } == 3 }; assertFalse(got.last { "\"setup\"" in it }.contains("H7"))
    }

    @Test fun aSentenceSpokenWhileTheLineIsComingUpArrives() {
        val ready = CountDownLatch(1)
        gemini(ready); recogniser(false)
        SoloVoice.wake(); speak(20); ready.countDown(); quiet(40)
        until("sound") { got.count { "audio/pcm" in it } >= 20 }; until("end") { sent("audioStreamEnd") || sent("activityEnd") }
    }

    @Test fun aToolThatRunsIsAnsweredAndKeepsTheTalkOpen() {
        gemini(); recogniser(false)
        SoloVoice.wake(); connected()
        says("""{"toolCall":{"functionCalls":[{"id":"c1","name":"volume","args":{"level":40}}]}}""")
        until("result") { sent("functionResponses") && sent("c1") }; assertTrue(SoloVoice.talking)
    }

    @Test fun whatIsAskedAloudIsNoted() {
        val notes = java.io.File(c.filesDir, "noticed.json"); notes.delete()
        noNotes(); gemini(); recogniser(false); SoloVoice.wake(); connected()
        hears("make it forty percent"); says("""{"toolCall":{"functionCalls":[{"id":"n1","name":"volume","args":{"level":40}}]}}""")
        until("noted") { notes.exists() && "phone volume 40" in notes.readText() }
        assertTrue(SoloVoice.tell("[SYSTEM] Something the app says")); val had = notes.readText()
        says("""{"toolCall":{"functionCalls":[{"id":"n2","name":"volume","args":{"level":50}}]}}"""); until("answered") { sent("n2") }
        assertEquals(had, notes.readText())
    }

    private fun noNotes() = Noticed.javaClass.getDeclaredField("book").apply { isAccessible = true }.set(Noticed, null)

    @Test fun anAnswerIsSilentAfterStop() {
        gemini(); recogniser(false)
        SoloVoice.wake(); connected()
        hears("stop"); until("stop") { read<Boolean>(SoloVoice, "noReply") }
        says("""{"serverContent":{"modelTurn":{"parts":[{"inlineData":{"mimeType":"audio/pcm;rate=24000","data":"AAAA"}}]}}}"""); answers("Of course, stopping.")
        until("over") { !read<Boolean>(SoloVoice, "noReply") }; assertFalse(LiveAudio.playing)
    }

    // ── with the camera open ─────────────────────────────────────────────────

    private class Eye : Looking.Eye {
        var taken = 0
        override fun picture(side: Int, got: (ByteArray?) -> Unit) { taken++; got("P$taken".toByteArray()) }
        override fun light(on: Boolean) = false
        override fun close() = Looking.closed(this)
    }
    private fun looking(body: (Eye) -> Unit) { val e = Eye(); Looking.opened(e); try { body(e) } finally { Looking.closed(e) } }
    private fun pictures() = got.filter { "image/jpeg" in it }.map { String(java.util.Base64.getDecoder().decode(JSONObject(it).getJSONObject("realtimeInput").getJSONObject("video").getString("data"))) }

    @Test fun picturesGoAlongOnlyWhileYouSpeak() = looking { eye ->
        gemini(); SoloVoice.wake(); connected()                  // the recogniser is there, but Gemini hears from the first word
        quiet(50); assertEquals(0, eye.taken)
        speak(100); until("pictures") { pictures().size == 2 }                       // 4 s: at once, then every two seconds
        quiet(100); val n = eye.taken; quiet(200); assertEquals(n, eye.taken)
        hears("what is this"); answers("A valve."); until("answer") { "jarvis: A valve." in said() }
        quiet(600); assertTrue(SoloVoice.talking); quiet(1000); assertFalse(SoloVoice.talking)            // a minute, not twenty seconds
    }

    @Test fun onlyTheNewestPictureWaitsForTheLine() = looking { eye ->
        val ready = CountDownLatch(1)
        gemini(ready); SoloVoice.wake()
        speak(60); assertEquals(2, eye.taken); ready.countDown(); quiet(40); until("sound") { got.count { "audio/pcm" in it } >= 60 }
        assertEquals("P2", pictures().single()); assertTrue(got.indexOfFirst { "image/jpeg" in it } < got.indexOfFirst { "audio/pcm" in it })
    }

    @Test fun aButtonDuringATalkBringsItsPicture() = looking {
        gemini(); SoloVoice.wake(); connected()
        assertTrue(SoloVoice.say(LookActivity.READ)); until("asked") { sent("Read out the words") }
        assertEquals(1, pictures().size); assertTrue(got.indexOfFirst { "image/jpeg" in it } < got.indexOfFirst { "Read out the words" in it })
        assertTrue(SoloVoice.tell("[SYSTEM] Something the app says")); until("told") { sent("Something the app says") }; assertEquals(1, pictures().size)
    }

    @Test fun aReminderFromASignWaitsForYourYes() = looking {
        gemini(); SoloVoice.wake(); connected()
        hears("remind me of that"); says("""{"toolCall":{"functionCalls":[{"id":"r1","name":"reminder_add","args":{"what":"Bin day","date":"tomorrow","time":"07:00"}}]}}""")
        until("asked") { sent("functionResponses") }; assertEquals("Remind you: Bin day", Solo.approvals.waiting()?.title); assertTrue(Reminders.all(c).isEmpty())
    }

    // ── awkward moments ──────────────────────────────────────────────────────

    @Test fun aCommandThatFailsHereIsHandedToGemini() {
        gemini()
        SoloVoice.wake(); speak(); quiet(); recognised("open Zzyzx")                 // no such app
        until("sound") { got.count { "audio/pcm" in it } >= 25 }; assertTrue(SoloVoice.talking)
        assertFalse(said().toString(), said().any { "Zzyzx" in it })
    }

    @Test fun aRecogniserThatNeverAnswersLosesNothing() {
        gemini()
        SoloVoice.wake(); speak(); quiet(60)
        until("sound") { got.count { "audio/pcm" in it } >= 25 }
        hears("hello"); answers("Hi."); until("answer") { "jarvis: Hi." in said() }
    }

    @Test fun aRecogniserThatGivesUpLosesNothing() {
        gemini()
        SoloVoice.wake(); speak(10)
        shadowOf(ShadowSpeechRecognizer.getLatestSpeechRecognizer()).triggerOnError(SpeechRecognizer.ERROR_CLIENT)
        speak(15); quiet(); until("sound") { got.count { "audio/pcm" in it } >= 25 }
    }

    @Test fun theWakePhraseTwiceIsOneTalk() {
        gemini()
        SoloVoice.wake(); speak(5); SoloVoice.wake(); speak(); quiet(); recognised("set the volume to 40 percent")
        until("done") { over() }; assertEquals(1, server.requestCount)
        assertEquals(1, said().takeLast(2).count { it.startsWith("user: Set the volume") })
    }

    @Test fun textTypedDuringATalkJoinsIt() {
        gemini()
        SoloVoice.wake(); speak(5)
        // Not the setup: when the connection is slow, that already quotes the line as the last thing said.
        fun typed(m: String) = "\"setup\"" !in m && "and in German please" in m
        Solo.send(c, "and in German please"); until("typed") { got.any(::typed) }
        assertTrue(SoloVoice.talking); assertTrue(got.indexOfFirst { "audio/pcm" in it } < got.indexOfFirst(::typed))
    }

    @Test fun aCallWithoutANetworkCanBeConfirmedBySpeaking() {
        network(false)
        Solo.ask("Call Mum", "") { ran++; PhoneActions.Result(true, "Calling Mum") }; idle(100)
        SoloVoice.wake(); assertTrue(SoloVoice.talking)
        speak(); quiet(); recognised("yes"); until("called") { ran == 1 && over() }
        until("told") { "jarvis: Calling Mum" in said() }
    }

    @Test fun aNoWithoutANetworkCancels() {
        network(false)
        Solo.ask("Call Mum", "") { ran++; PhoneActions.Result(true, "Calling Mum") }; idle(100)
        SoloVoice.wake(); speak(); quiet(); recognised("no, call Dad instead"); until("cancelled") { over() && "jarvis: Cancelled: Call Mum" in said() }
        assertEquals(0, ran)
    }

    // ── a locked phone ───────────────────────────────────────────────────────

    private fun locked(yes: Boolean) = shadowOf(c.getSystemService(KeyguardManager::class.java)).setIsDeviceLocked(yes)
    private fun setups() = got.filter { "\"setup\"" in it }
    private fun lockedTalk() { locked(true); gemini(); recogniser(false); SoloVoice.wake(); connected() }
    private fun tool(id: String, name: String, args: String = "{}") = says("""{"toolCall":{"functionCalls":[{"id":"$id","name":"$name","args":$args}]}}""")

    @Test fun aLockedPhoneTellsGeminiNothingPersonalAndRefusesIt() {
        Solo.said("user", "my locker code is 4417")
        lockedTalk()
        assertTrue("[LOCKED PHONE]" in setups().last()); assertFalse("4417" in setups().last())
        tool("p1", "recall", """{"query":"locker"}"""); until("refused") { got.any { "p1" in it && "NOT done: the phone is locked" in it } }
        tool("h1", "volume", """{"level":40}"""); until("harmless") { got.any { "h1" in it && "functionResponses" in it } }
        assertFalse(got.any { "h1" in it && "phone is locked" in it })
    }

    @Test fun aLockedPhoneSaysNothingAboutPeople() {
        People.use(c, change = true) { it.promise("Priya", "the tent", null, true, java.time.LocalDate.now()) }
        lockedTalk(); assertFalse("the tent" in setups().last())
        tool("p1", "person", """{"who":"Priya"}"""); tool("p2", "person_note", """{"action":"gift","who":"Priya","what":"a mug"}""")
        for (id in listOf("p1", "p2")) until("refused $id") { got.any { id in it && "NOT done: the phone is locked" in it } }
        assertFalse(got.any { "the tent" in it }); assertEquals(1, People.use(c) { it.records.length() })
    }

    @Test fun theUnlockLetsItDoWhatItRefused() {
        lockedTalk(); tool("p1", "recall", """{"query":"locker"}"""); until("refused") { got.any { "p1" in it } }
        SoloVoice.unlocked(); idle(100); assertFalse("still locked", sent("Do now what they asked"))
        locked(false); SoloVoice.unlocked(); until("told") { sent("Do now what they asked") }
        tool("p2", "recall", """{"query":"locker"}"""); until("answered") { got.any { "p2" in it } }
        assertFalse(got.any { "p2" in it && "phone is locked" in it })
    }

    @Test fun aPhoneThatLocksDuringATalkGoesOnInOneThatKnowsNothing() {
        repeat(2) { gemini { ws, m -> if (m.has("setup")) ws.send(handleSent.encodeUtf8()) } }; recogniser(false)
        SoloVoice.wake(); until("handle") { read<String?>(SoloVoice, "handle") == "H7" }; assertFalse("[LOCKED PHONE]" in setups().last())
        speak(); quiet(75); locked(true)                                // longer than a pause inside a sentence
        speak(); quiet(); until("a new talk") { setups().size == 2 }
        assertTrue("[LOCKED PHONE]" in setups().last()); assertFalse("H7" in setups().last())
    }

    @Test fun aYesToALockedPhoneDoesNothingAndANoCancels() {
        locked(true); asking()
        hears("yes, send it"); until("told") { idle(100); sent("Not confirmed: the phone is locked") }; assertEquals(0, ran)
        idle(5000); hears("no, cancel that"); until("cancelled") { idle(100); sent("cancelled") }; assertEquals(0, ran)
    }

    @Test fun aYesToALockedPhoneWithoutANetworkDoesNothing() {
        locked(true); network(false)
        Solo.ask("Call Mum", "") { ran++; PhoneActions.Result(true, "Calling Mum") }; idle(100)
        SoloVoice.wake(); speak(); quiet(); recognised("yes"); until("refused") { over() && said().last() == "jarvis: " + VoiceLock.SAY }
        assertEquals(0, ran); assertTrue(Solo.approvals.waiting() != null)
    }

    @Test fun aPersonalRuleWaitsForTheUnlockAndAHarmlessOneRuns() {
        gemini(); gemini(); locked(true)
        SoloVoice.wake(); speak(); quiet(); recognised("open spotify"); until("refused") { over() && said().last() == "jarvis: " + VoiceLock.SAY }
        SoloVoice.wake(); speak(); quiet(); recognised("set the volume to 40 percent"); until("done") { over() && said().last() != "jarvis: " + VoiceLock.SAY }
    }

    @Test fun anyoneMayAskWhenTheOwnerSaysSo() {
        Prefs(c).lockedVoice = "anyone"; lockedTalk()
        assertFalse("[LOCKED PHONE]" in setups().last())
    }

    @Test fun thePcComingBackWaitsForTheTalkToEnd() {
        gemini(); recogniser(false)
        field(LiveAudio, "ctx").set(null, c); field(LiveAudio, "wanted").set(null, true); field(LiveAudio, "solo").set(null, true)
        try {
            SoloVoice.wake(); connected()
            Prefs(c).baseUrl = server.url("/pc").toString(); Prefs(c).deviceToken = "d-test"
            server.enqueue(MockResponse().setBody("""{"ok":true,"token":"t-test"}""")); gemini()              // the PC lets the phone in
            field(Hub, "connected").set(null, true); LiveAudio.routeCheck(); idle(100)
            assertTrue(SoloVoice.talking); assertTrue(LiveAudio.solo)
            quiet(600); assertFalse(SoloVoice.talking); until("back on the PC") { server.requestCount == 3 }; assertFalse(LiveAudio.solo)
        } finally { field(Hub, "connected").set(null, false); LiveAudio.stop(); idle(100) }
    }

    @Test fun aSecondTalkRightAfterTheFirstStartsClean() {
        gemini(); gemini(); recogniser(false)
        SoloVoice.wake(); connected(); hears("one"); until("heard") { read<StringBuilder>(SoloVoice, "heard").isNotEmpty() }
        SoloVoice.sleep(); SoloVoice.wake(); until("second") { got.count { "\"setup\"" in it } == 2 }
        hears("two"); answers("Two."); until("answer") { "jarvis: Two." in said() }
        assertEquals(listOf("user: one", "user: two", "jarvis: Two."), said().takeLast(3))
    }
}
