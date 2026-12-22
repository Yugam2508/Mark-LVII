package app.jarvis.assistant

import android.content.Context
import android.os.Handler
import android.os.Looper
import org.json.JSONObject

/**
 * Speech when the phone is on its own. [LiveAudio] hands it the microphone 40 ms at a time and plays what it returns.
 *
 *  - Waiting: with the wake phrase on, the sound goes only to [WakeWord] on the phone. With it off, a talk
 *    opens when somebody speaks.
 *  - Awake: speech goes to Gemini and the answer comes back; no connection is open between talks, so nothing is
 *    streamed or billed. After [FOLLOW_UP_MS] without anything said it goes back to waiting; the next talk
 *    within half an hour carries on the same conversation.
 *  - The moment you speak over Jarvis its voice drops, and it stops as soon as Gemini hears words.
 */
object SoloVoice : LiveTalk.Events {
    private const val FOLLOW_UP_MS = 20_000L
    private const val LONGEST_WITHOUT_ANSWER_MS = 5 * 60_000L
    private const val KEEP_CONVERSATION_MS = 30 * 60_000L

    private val JUDGE = Any()
    private val main = Handler(Looper.getMainLooper())
    private var ctx: Context? = null
    @Volatile private var on = false
    @Volatile private var talk: LiveTalk? = null
    @Volatile private var wake: WakeWord? = null
    @Volatile private var wakeReady = false
    private var gate = SpeechGate()
    private var gateWasOpen = false

    @Volatile private var activeAt = 0L          // the last time either side said something
    @Volatile private var answeredAt = 0L        // the last time Jarvis did
    @Volatile private var tools = 0
    @Volatile private var dropAudio = false      // cut off by a tap: ignore the rest of that answer
    private var handle: String? = null
    private var handleAt = 0L
    private var loud = 0
    private val heard = StringBuilder(); private val spoke = StringBuilder()
    private var heardAt = 0L
    private val cancelled = HashSet<String>()

    val talking: Boolean get() = talk != null

    // ── the microphone is on or off ──────────────────────────────────────────

    fun begin(c: Context) {
        ctx = c; on = true
        gate = SpeechGate(); gateWasOpen = false
        if (Prefs(c).wakeWord) loadWake(c) else LiveAudio.onWake(nowAwake = false, available = true)
    }

    fun end() {
        on = false
        talk?.close(); talk = null
        val w = wake; wake = null; wakeReady = false
        if (w != null) Solo.background { synchronized(w) { w.close() } }
    }

    private fun loadWake(c: Context): Unit = Solo.background {
        val w = WakeFiles.open(c)
        when {
            w == null -> { LiveAudio.onWake(LiveAudio.awake, available = false); WakeFiles.fetch(c) { ok -> if (ok && on && wake == null) loadWake(c) } }
            !on || wake != null -> w.close()
            else -> { wake = w; wakeReady = true; LiveAudio.onWake(LiveAudio.awake, available = true) }
        }
    }

    // ── sound in ─────────────────────────────────────────────────────────────

    /** On the capture thread. [playing]: Jarvis's voice is coming out of the speaker now. */
    fun onFrame(frame: ByteArray, level: Float, playing: Boolean) {
        val c = ctx ?: return
        val prefs = Prefs(c)
        val t = talk
        if (t == null) {
            if (prefs.wakeWord) {
                val w = wake ?: return                            // no phrase to listen for: tap the core to talk
                val hit = try { synchronized(w) { if (on) w.feed(frame).also { if (it) w.reset() } else false } } catch (e: Exception) { false }
                if (hit) wake()
            } else {
                val out = gate.feed(frame, level)
                if (out.isNotEmpty()) { start(); out.forEach { talk?.audio(it) }; gateWasOpen = true }
            }
            return
        }
        val now = System.currentTimeMillis()
        if (playing) {
            activeAt = now; answeredAt = now
            if (!prefs.duplex) return
            // Heard over Jarvis's own voice: turn it down at once, before anyone knows whether it is words.
            loud = if (level > 0.045f) loud + 1 else 0
            if (loud >= 3) LiveAudio.duck()
            gate.hold()
        }
        val out = if (prefs.saveData) gate.feed(frame, level) else listOf(frame)
        out.forEach { t.audio(it) }
        if (prefs.saveData) { if (gateWasOpen && !gate.open) t.audioEnd(); gateWasOpen = gate.open }
        if (tools == 0 && Solo.approvals.waiting() == null &&
            (now - activeAt > FOLLOW_UP_MS || now - answeredAt > LONGEST_WITHOUT_ANSWER_MS)) sleep()
    }

    // ── a talk starts and ends ───────────────────────────────────────────────

    @Synchronized private fun start() {
        val c = ctx ?: return
        val now = System.currentTimeMillis()
        activeAt = now; answeredAt = now; dropAudio = false; loud = 0
        if (talk != null) return
        val key = SecretStore(c).get(SecretStore.GEMINI)
        if (key.isEmpty()) { Solo.said("jarvis", "There's no Gemini key on this phone yet. Add it in PROTOCOLS, under Phone brain."); return }
        val h = handle?.takeIf { now - handleAt < KEEP_CONVERSATION_MS }
        synchronized(this) { heard.clear(); spoke.clear(); cancelled.clear() }
        Solo.guard.userSpoke()
        PhoneMemory.refreshIfStale(c)
        talk = LiveTalk(Hub.client, key, Prefs(c).voice, PhoneTools.declarations, { Solo.instructions(c, spoken = true) }, h, this,
            wait = { ms, go -> main.postDelayed({ Solo.background(go) }, ms) }).also { it.open() }
        if (Prefs(c).wakeWord) LiveAudio.onWake(nowAwake = true, available = LiveAudio.wakeAvailable)
    }

    /** "Hey Jarvis", or a tap on the core. */
    fun wake() { gate = SpeechGate(); gateWasOpen = false; start(); gate.hold(); gateWasOpen = true }

    fun sleep() {
        val t = talk ?: return
        talk = null
        t.close()
        flushWords()
        ctx?.let { if (!Prefs(it).wakeWord) { gate = SpeechGate(); gateWasOpen = false } }
        LiveAudio.onWake(nowAwake = false, available = LiveAudio.wakeAvailable)
        LiveAudio.routeCheck()                                     // the PC may have come back meanwhile
    }

    /** Tapped while Jarvis was speaking: the speaker is already silent; drop the rest of this answer too. */
    fun cut() { dropAudio = true; activeAt = System.currentTimeMillis() }

    /** Typed while a talk is open: it goes into the same conversation. False when there is none. */
    fun say(text: String): Boolean {
        val t = talk ?: return false
        activeAt = System.currentTimeMillis(); answeredAt = activeAt; dropAudio = false
        t.text(text)
        return true
    }

    /** Something Jarvis should know or say. False when no talk is open. */
    fun tell(note: String): Boolean = say(note)

    // ── what comes back ──────────────────────────────────────────────────────

    override fun onHandle(handle: String?) { this.handle = handle; handleAt = System.currentTimeMillis() }

    override fun onLive(e: Gemini.Live) {
        val now = System.currentTimeMillis()
        when (e) {
            is Gemini.Live.Audio -> { activeAt = now; answeredAt = now; if (!dropAudio) LiveAudio.play(e.pcm) }
            is Gemini.Live.Heard -> {
                activeAt = now
                if (dropAudio && spoke.isEmpty()) dropAudio = false
                val all = synchronized(this) { if (heard.isEmpty()) { heardAt = now; Solo.guard.userSpoke() }; heard.append(e.text).toString() }
                // Judged once you have paused, so "yes… actually, cancel" isn't taken for a yes.
                val p = Solo.approvals.waiting()
                if (p != null && heardAt > p.at && !LiveAudio.playing) {
                    main.removeCallbacksAndMessages(JUDGE)
                    main.postAtTime({ if (Solo.approvals.waiting() === p) Solo.answerByWords(all) }, JUDGE, android.os.SystemClock.uptimeMillis() + 900)
                }
            }
            is Gemini.Live.Spoke -> { showHeard(); synchronized(this) { spoke.append(e.text) } }
            is Gemini.Live.Interrupted -> { LiveAudio.hush(); dropAudio = false; flushWords() }
            is Gemini.Live.TurnDone -> { dropAudio = false; flushWords() }
            is Gemini.Live.Call -> work(e)
            is Gemini.Live.Cancelled -> synchronized(cancelled) { cancelled += e.ids }
            else -> Unit
        }
    }

    private fun showHeard() {
        val t = synchronized(this) { heard.toString().also { heard.clear() } }
        Solo.said("user", t)
    }

    private fun flushWords() {
        showHeard()
        val t = synchronized(this) { spoke.toString().also { spoke.clear() } }
        Solo.said("jarvis", t)
    }

    private fun work(call: Gemini.Live.Call) {
        val c = ctx ?: return
        val t = talk ?: return
        showHeard()
        synchronized(this) { tools++ }
        Solo.background {
            val r = try {
                if (synchronized(cancelled) { call.id in cancelled }) null else PhoneTools.run(c, call.name, call.args)
            } finally {
                synchronized(this) { tools-- }
                activeAt = System.currentTimeMillis(); answeredAt = activeAt
            }
            if (r != null && synchronized(cancelled) { call.id !in cancelled }) t.result(call.id, call.name, r)
        }
    }

    override fun onEnd(trouble: Gemini.Trouble?) {
        if (trouble == null) return                                // we closed it
        talk = null
        flushWords()
        Solo.said("jarvis", Gemini.say(trouble))
        LiveAudio.onWake(nowAwake = false, available = LiveAudio.wakeAvailable)
        LiveAudio.routeCheck()
    }
}
