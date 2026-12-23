package app.jarvis.assistant

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import org.json.JSONArray

/**
 * The spoken side of the live interpreter. While [Interpreter] is on, [SoloVoice] hands the microphone here and rests.
 *
 *  - It is a conversation of its own with Gemini: no tools, no memory, nothing about you, so whatever anybody says can
 *    only be translated. The one from before is kept and carries on afterwards.
 *  - Nobody says "Hey Jarvis": every sentence counts, and a pause ends nothing. Only "stop", said and then left at that,
 *    does ([InterpreterRules.ends]), or [IDLE_MS] without a word.
 *  - While a translation is being spoken the microphone's sound is held back unless somebody really speaks over it: a
 *    leftover of Jarvis's own voice would be translated back again, for ever.
 */
object InterpreterVoice : LiveTalk.Events {
    private const val IDLE_MS = 10 * 60_000L
    private const val SETTLE_MS = 900L
    private const val PRE = 10                  // frames from before somebody spoke over it
    private const val ECHO = 3                  // frames still sounding in the room after it

    private val main = Handler(Looper.getMainLooper())
    private val JUDGE = Any()
    private var ctx: Context? = null
    val context: Context? get() = ctx
    @Volatile private var talk: LiveTalk? = null
    private var turns = TurnTaking()            // also its own lock
    private val kept = ArrayDeque<ByteArray>()
    private var tail = 0
    private val said = StringBuilder(); private val spoke = StringBuilder()
    private var over = ""                       // said since the translation began: may be "stop" on its own
    private val late = ArrayList<ByteArray>()   // spoken after what may have been "stop"
    @Volatile private var ending = false
    @Volatile private var dropAudio = false
    @Volatile private var answering = false
    @Volatile private var heardAt = 0L
    private val resting = HashMap<String, Long>()

    @Synchronized fun open(c: Context) {
        LiveAudio.onWake(nowAwake = true, available = LiveAudio.wakeAvailable)
        if (talk != null) return                                    // the microphone was only away for a moment
        ctx = c; heardAt = System.currentTimeMillis()
        turns = TurnTaking(always = !Prefs(c).saveData)
        kept.clear(); tail = 0; said.clear(); spoke.clear(); over = ""; late.clear(); ending = false; dropAudio = false; answering = false
        val a = Interpreter.a; val b = Interpreter.b
        talk = LiveTalk(Hub.client, SecretStore(c).get(SecretStore.GEMINI), Prefs(c).voice, JSONArray(), { InterpreterRules.instructions(a, b) }, null, this, SoloVoice.liveUrl,
            wait = { ms, go -> main.postDelayed({ Solo.background(go) }, ms) }, resting = resting).also { it.open(); it.text(InterpreterRules.opening(a, b)) }
    }

    /** [Interpreter.stop] calls this; on its own it would leave the microphone deaf. */
    fun close() {
        val t = synchronized(this) { talk.also { talk = null; said.clear(); spoke.clear(); late.clear(); ending = false } }
        main.removeCallbacksAndMessages(JUDGE)
        t?.close()
        LiveAudio.hush(); LiveAudio.hold(false)
        LiveAudio.onWake(nowAwake = false, available = LiveAudio.wakeAvailable)
        if (LiveAudio.running) LiveAudio.doneCue()
        LiveAudio.routeCheck()                                      // the PC may have come back meanwhile
    }

    /** On the capture thread, like [SoloVoice.onFrame]. */
    fun onFrame(frame: ByteArray, level: Float, playing: Boolean) {
        val t = talk ?: return; val c = ctx ?: return
        if (Announcer.talking) return
        if (idle()) return
        if (playing && !Prefs(c).duplex) return
        val send = ArrayList<ByteArray>(); val end: Boolean; val hold: Boolean
        synchronized(turns) {
            val s = turns.feed(frame, level, playing, LiveAudio.pending)
            hold = turns.hold; end = s.end
            if (playing && !turns.over) { kept.addLast(frame); while (kept.size > PRE) kept.removeFirst(); tail = ECHO }
            else if (tail > 0 && !turns.over) { tail--; kept.clear() }
            else { if (turns.over) send += kept; kept.clear(); tail = 0; send += s.send }
        }
        LiveAudio.hold(hold)
        send.forEach { t.audio(it) }
        if (end) t.audioEnd()
    }

    fun muted() {
        if (idle()) return
        if (synchronized(turns) { turns.mute() }) talk?.audioEnd()
        LiveAudio.hold(false)
    }

    private fun idle(): Boolean {
        if (talk == null || System.currentTimeMillis() - heardAt <= IDLE_MS) return false
        if (Interpreter.stop()) Solo.said("jarvis", "Nobody spoke for a while, so I stopped interpreting.")
        return true
    }

    /** Typed: translated and spoken like anything said. */
    fun say(text: String) {
        val t = talk ?: return
        heardAt = System.currentTimeMillis(); dropAudio = false
        synchronized(this) { if (said.isNotEmpty()) said.append(' '); said.append(text) }
        show(); t.text(text)
    }

    /** Tapped while a translation was being spoken: drop the rest of it. */
    fun cut() { dropAudio = answering }

    private fun show() { val (s, t) = synchronized(this) { said.toString() to spoke.toString() }; Interpreter.saying(s, t) }

    /** [cut]: spoken over, so the words that did it begin the next line. */
    private fun lineDone(cut: Boolean = false) {
        val (s, t) = synchronized(this) {
            val next = if (cut) over else ""
            (said.toString().removeSuffix(next) to spoke.toString()).also { said.clear(); said.append(next); spoke.clear(); over = "" }
        }
        Interpreter.add(s, t)
    }

    override fun onLive(e: Gemini.Live) {
        if (talk == null) return
        when (e) {
            is Gemini.Live.Audio -> {
                answering = true
                if (!dropAudio) synchronized(this) { if (ending) late.add(e.pcm) else LiveAudio.play(e.pcm) }
            }
            is Gemini.Live.Heard -> {
                heardAt = System.currentTimeMillis()
                val all = synchronized(this) { over = if (spoke.isEmpty()) "" else over + e.text; said.append(e.text).toString() }
                if (synchronized(turns) { turns.heard(e.text).also { if (it) turns.dropped() } }) { LiveAudio.hush(); dropAudio = answering }
                judge(all)
                show()
            }
            is Gemini.Live.Spoke -> { synchronized(this) { spoke.append(e.text) }; if (!ending) show() }
            is Gemini.Live.Interrupted -> { synchronized(turns) { turns.dropped() }; LiveAudio.hush(); synchronized(this) { late.clear() }; dropAudio = false; answering = false; if (!ending) lineDone(cut = true) }
            is Gemini.Live.TurnDone -> { synchronized(turns) { turns.answered() }; dropAudio = false; answering = false; if (!ending) lineDone() }
            // There are no tools here. Should a call ever come, nothing hears it.
            else -> Unit
        }
    }

    /** "Stop" counts once nothing has followed it: until then its translation is kept back, not spoken. */
    private fun judge(all: String) {
        main.removeCallbacksAndMessages(JUDGE)
        if (InterpreterRules.ends(all) || InterpreterRules.ends(over)) {
            ending = true
            main.postAtTime({ if (ending) Interpreter.stop() }, JUDGE, SystemClock.uptimeMillis() + SETTLE_MS)
        } else if (ending) synchronized(this) { late.forEach { LiveAudio.play(it) }; late.clear(); ending = false }
    }

    override fun onHandle(handle: String?) = Unit                   // LiveTalk uses it to reconnect; it is worth nothing afterwards

    override fun onEnd(trouble: Gemini.Trouble?) {
        val c = ctx
        if (trouble == null || c == null || !Interpreter.active) return
        Interpreter.stop()
        val why = "I had to stop interpreting. " + Gemini.say(trouble)
        Solo.said("jarvis", why)
        if (!LiveAudio.muted) Announcer.say(c, why)
    }
}
