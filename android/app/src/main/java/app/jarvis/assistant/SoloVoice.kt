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
 *  - The first sentence after the wake phrase is also heard by the phone itself ([QuickEar]): a clear command runs by
 *    rule and Gemini never gets it ([FirstWords]).
 *  - Whose turn it is comes from [TurnTaking]: a finished sentence is passed on quickly, an unfinished one waited for,
 *    nothing is said while you speak, and speaking over Jarvis silences it at once.
 */
object SoloVoice : LiveTalk.Events {
    private const val FOLLOW_UP_MS = 20_000L
    private const val FOLLOW_UP_LOOKING_MS = 60_000L             // you walk up to the next thing before you ask about it
    private const val LONGEST_WITHOUT_ANSWER_MS = 5 * 60_000L
    private const val LONGEST_SENTENCE_MS = 60_000L
    private const val KEEP_CONVERSATION_MS = 30 * 60_000L

    private val JUDGE = Any()
    private val main = Handler(Looper.getMainLooper())
    private var ctx: Context? = null
    @Volatile private var on = false
    @Volatile private var talk: LiveTalk? = null
    @Volatile private var wake: WakeWord? = null
    @Volatile private var wakeReady = false
    private var turns = TurnTaking()                             // also its own lock; never take this object's inside it
    private var room = SpeechGate.forWakePhrase()

    @Volatile private var activeAt = 0L          // the last time either side said something
    @Volatile private var answeredAt = 0L        // the last time Jarvis did
    @Volatile private var tools = 0
    @Volatile private var dropAudio = false      // cut off by a tap: ignore the rest of that answer
    private var handle: String? = null
    private var handleAt = 0L
    @Volatile private var answering = false      // Gemini is still sending an answer
    @Volatile private var noReply = false        // only "stop" was said: that needs no answer
    private var unsaid = false                   // ...and one came
    private var turnAt = 0L
    private val voice = Utterance()              // this turn's voice, to tell whose it is
    private var voiceTurn = 0
    private val lead = ArrayDeque<ByteArray>()   // the last second before the wake phrase was recognised: the phrase itself
    @Volatile private var bare = false           // this talk began on a locked phone and was told nothing personal
    private var handleBare = false
    private val heard = StringBuilder(); private val spoke = StringBuilder()
    private var heardAt = 0L
    private val cancelled = HashSet<String>()
    @Volatile private var first: FirstWords? = null                     // the first sentence, while it is held back
    private var ear: QuickEar? = null
    private var pendingTrouble: Gemini.Trouble? = null
    private var toldAt = 0L; private var told: Gemini.Trouble? = null
    private var fetchTries = 0
    private val resting = HashMap<String, Long>()                       // voice models that just refused
    private var restingFor = ""                                         // what one key may not use, another may

    /** Swapped by tests. */
    var liveUrl = Gemini.LIVE_URL

    val talking: Boolean get() = talk != null || first != null || Interpreter.active

    // ── the microphone is on or off ──────────────────────────────────────────

    fun begin(c: Context) {
        ctx = c; on = true
        turns = newTurns(c); room = SpeechGate.forWakePhrase()
        if (Prefs(c).wakeWord) loadWake(c) else LiveAudio.onWake(nowAwake = false, available = true)
        if (Interpreter.active) InterpreterVoice.open(c)
    }

    /** The microphone is [InterpreterVoice]'s from here; the conversation so far waits for it to be over. */
    fun interpret(c: Context) {
        setAside()
        if (on) InterpreterVoice.open(c) else LinkService.start(c, listen = true)
    }

    fun end() {
        on = false
        Interpreter.stop()
        dropFirst()
        talk?.close(); talk = null
        val w = wake; wake = null; wakeReady = false
        if (w != null) Solo.background { synchronized(w) { w.close() } }
    }

    private fun newTurns(c: Context) = TurnTaking(always = !Prefs(c).saveData)

    private fun loadWake(c: Context): Unit = Solo.background {
        val w = WakeFiles.open(c)
        when {
            w == null -> {
                LiveAudio.onWake(LiveAudio.awake, available = false)
                WakeFiles.fetch(c) { ok ->
                    if (ok && on && wake == null) loadWake(c)
                    // No signal on first use, say: try again by itself, at longer and longer intervals.
                    else if (!ok && on && !WakeFiles.unusable) main.postDelayed({ if (on && wake == null) loadWake(c) }, 65_000L shl minOf(fetchTries++, 5))
                }
            }
            !on || wake != null -> w.close()
            else -> { wake = w; wakeReady = true; LiveAudio.onWake(LiveAudio.awake, available = true) }
        }
    }

    // ── sound in ─────────────────────────────────────────────────────────────

    /** On the capture thread. [playing]: Jarvis's voice is coming out of the speaker now. */
    fun onFrame(frame: ByteArray, level: Float, playing: Boolean) {
        val c = ctx ?: return
        if (Interpreter.active) { InterpreterVoice.onFrame(frame, level, playing); return }
        val prefs = Prefs(c)
        if (Announcer.talking) { Announcer.heard(level); return }
        first?.let { hold(it, frame, level); return }
        val t = talk
        if (t == null) {
            if (prefs.wakeWord) {
                val w = wake ?: return                            // no phrase to listen for: tap the core to talk
                // The listener runs only while there is something to hear; it gets the sound from just before too.
                val sound = room.feed(frame, level)
                lead.addLast(frame); while (lead.size > 30) lead.removeFirst()
                val hit = try { synchronized(w) { on && sound.any { f -> w.feed(f) }.also { if (it) w.reset() } } } catch (e: Exception) { false }
                if (hit) { voice.clear(); lead.forEach { voice.add(it, Protocol.rms(it)) }; lead.clear(); wake(said = true) }
            } else {
                val s = synchronized(turns) { turns.feed(frame, level, playing = false) }
                if (turns.open) { start(); s.send.forEach { talk?.audio(it) }; newVoice(); s.send.forEach { voice.add(it, Protocol.rms(it)) } }
            }
            return
        }
        val now = System.currentTimeMillis()
        if (playing) {
            activeAt = now; answeredAt = now
            if (!prefs.duplex) return
        }
        val s: TurnTaking.Step; val hold: Boolean; val speaking: Boolean
        synchronized(turns) { s = turns.feed(frame, level, playing, LiveAudio.pending); hold = turns.hold; speaking = turns.speaking }
        LiveAudio.hold(hold)
        val line = if (newVoice() && !bare && VoiceLock.withholds(c)) lockedTalk(t) else t
        if (!playing) voice.add(frame, level)
        if (Looking.on) Looking.follow(speaking) { line.picture(it) }
        s.send.forEach { line.audio(it) }
        if (s.end) line.audioEnd()
        // A long sentence is not silence, even if its words only come at the end. A television is not a long sentence.
        if (!speaking) turnAt = now else if (now - turnAt < LONGEST_SENTENCE_MS) activeAt = now
        expire()
    }

    /** True when a new turn has begun: whoever speaks now is judged by this turn alone. */
    private fun newVoice(): Boolean {
        val n = synchronized(turns) { turns.turn }
        if (n == voiceTurn) return false
        voiceTurn = n; voice.clear()
        return true
    }

    /** The phone locked itself during a talk that knows personal things: go on in a new one that doesn't. */
    @Synchronized private fun lockedTalk(old: LiveTalk): LiveTalk {
        if (talk !== old) return talk ?: old
        talk = null; old.close(); LiveAudio.hush()
        start()
        return talk ?: old
    }

    /** A talk on a locked phone that was told nothing personal, and mustn't be. */
    val inTheDark: Boolean get() = bare && talk != null

    /** The phone was unlocked: a talk that was kept in the dark may now know, and do what it had to refuse. */
    fun unlocked() {
        val c = ctx ?: return
        if (!bare || talk == null || VoiceLock.withholds(c)) return
        bare = false
        tell(Solo.unlockedNote(c, again = VoiceLock.wasRefused()))
    }

    /** The microphone is muted: what was being said is over, and Jarvis needn't wait for it. */
    fun muted() {
        if (Interpreter.active) { InterpreterVoice.muted(); return }
        if (synchronized(turns) { turns.mute() }) talk?.audioEnd()
        LiveAudio.hold(false)
        expire()
    }

    /** Back to waiting once nothing has been said for a while. */
    fun expire() {
        val now = System.currentTimeMillis()
        if ((talk != null || first != null) && tools == 0 && Solo.approvals.byWords() == null &&
            (now - activeAt > (if (Looking.on) FOLLOW_UP_LOOKING_MS else FOLLOW_UP_MS) || now - answeredAt > LONGEST_WITHOUT_ANSWER_MS)) sleep()
    }

    // ── the first sentence, held for the rules ───────────────────────────────

    /** False when the phone can't: then speech goes straight to Gemini. */
    private fun listenFirst(c: Context): Boolean {
        // A yes or no is Gemini's to hear, unless there is no Gemini.
        if (!Prefs(c).quickVoice || (Solo.approvals.byWords() != null && pendingTrouble == null)) return false
        val f = FirstWords()
        val e = QuickEar.open(c, partial = { if (first === f && pendingTrouble == null && !FirstWords.mayBeCommand(it)) release(f, it) }, done = { judged(c, f, it?.let { t -> Names.fix(t, Names.taught(c)) }) }) ?: return false
        ear = e; first = f
        return true
    }

    private fun hold(f: FirstWords, frame: ByteArray, level: Float) {
        val next = synchronized(f) { f.feed(frame, level) }
        voice.add(frame, level)
        ear?.hear(frame)
        when (next) {
            FirstWords.Next.SENTENCE_OVER -> { activeAt = System.currentTimeMillis(); ear?.end() }
            FirstWords.Next.GEMINI -> release(f)
            FirstWords.Next.WAIT -> expire()
        }
    }

    /** Not a command: everything held goes to Gemini, and from here on it listens directly. */
    private fun release(f: FirstWords, words: String = "") {
        val rest: List<ByteArray>
        synchronized(this) {
            if (first !== f || f.claimed) return
            ear?.cancel(); ear = null
            rest = synchronized(f) { f.take() }
            val t = talk
            rest.forEach { t?.audio(it) }                               // before a new frame can overtake them
            synchronized(turns) { turns.carryOn(words, f.quiet); voiceTurn = turns.turn }      // the same turn
            activeAt = System.currentTimeMillis()
            first = null
        }
        pendingTrouble?.let { pendingTrouble = null; ended(it) }
    }

    private fun judged(c: Context, f: FirstWords, text: String?) {
        if (first !== f) return
        // Without Gemini every rule is worth having: its answer is then read out in the phone's own voice.
        val alone = pendingTrouble != null
        val asked = Solo.approvals.byWords()
        if (alone && text != null && asked != null && Approvals.verdict(text) != null) {
            Solo.said("user", text.replaceFirstChar { it.uppercase() })
            synchronized(this) { if (first !== f) return; f.claimed = true; tools++ }
            Solo.background {
                val may = try { Approvals.verdict(text) != true || VoiceLock.mayConfirm(c, voice) } finally { synchronized(this) { tools-- } }
                sleep()
                if (may) Solo.answerByWords(text, asked) { if (on && !LiveAudio.muted) Announcer.say(c, it) }
                else { Solo.said("jarvis", VoiceLock.SAY); if (on && !LiveAudio.muted) Announcer.say(c, VoiceLock.SAY) }
            }
            return
        }
        val hit = text?.let { if (alone) CommandRules.onPhone(it) else FirstWords.command(it) } ?: return release(f, text.orEmpty())
        // Claimed: neither the time limit nor new words may send it to Gemini as well.
        synchronized(this) { if (first !== f) return; f.claimed = true; tools++ }
        Solo.background {
            val r = try { if (hit.tool.isEmpty()) JSONObject().put("status", "done") else VoiceLock.refuse(c, hit.tool, hit.args, voice) ?: Noticed.run(c, hit.tool, hit.args) } finally { synchronized(this) { tools-- } }
            if (r.optString("status") == "failed" && !alone) { f.claimed = false; release(f, text); return@background }     // Gemini may know another way
            Solo.said("user", CommandRules.clean(text).replaceFirstChar { it.uppercase() })
            when (r.optString("status")) {
                "done" -> { val line = hit.say.ifEmpty { r.optString("text") }; Solo.said("jarvis", line)
                    if (alone && hit.tool !in FirstWords.SILENT && on && !LiveAudio.muted) Announcer.say(c, line) else LiveAudio.doneCue() }
                "failed" -> { Solo.said("jarvis", r.optString("text")); if (on && !LiveAudio.muted) Announcer.say(c, r.optString("text")) }
                "locked" -> { Solo.said("jarvis", VoiceLock.SAY); if (on && !LiveAudio.muted) Announcer.say(c, VoiceLock.SAY) }
                "waiting" -> if (on && !LiveAudio.muted) Announcer.say(c, if (Prefs(c).wakeWord) "Say Hey Jarvis, yes. Or confirm it on the screen." else "Say yes, or confirm it on the screen.")
            }
            sleep()
        }
    }

    @Synchronized private fun dropFirst() { first = null; ear?.cancel(); ear = null; pendingTrouble = null }

    // ── a talk starts and ends ───────────────────────────────────────────────

    /** [held]: the caller deals with there being no network. */
    @Synchronized private fun start(held: Boolean = false) {
        val c = ctx ?: return
        val now = System.currentTimeMillis()
        activeAt = now; answeredAt = now; dropAudio = false; answering = false; noReply = false; unsaid = false; turnAt = now
        if (talk != null) return
        val key = SecretStore(c).get(SecretStore.GEMINI)
        if (key.isEmpty()) { Solo.said("jarvis", "There's no Gemini key on this phone yet. Add it in PROTOCOLS, under Phone brain."); return }
        // Without a network there is nothing to try: waiting for it to fail would only cost ten seconds.
        if (!Solo.online(c)) { if (!held) ended(Gemini.Trouble.OFFLINE); return }
        if (restingFor != key) { synchronized(resting) { resting.clear() }; restingFor = key }
        bare = VoiceLock.withholds(c)
        VoiceLock.prepare(c)
        val h = handle?.takeIf { now - handleAt < KEEP_CONVERSATION_MS && (!bare || handleBare) }
        synchronized(this) { heard.clear(); spoke.clear(); cancelled.clear() }
        Solo.guard.userSpoke()
        PhoneMemory.refreshIfStale(c)
        talk = LiveTalk(Hub.client, key, Prefs(c).voice, PhoneTools.declarations, { Solo.instructions(c, spoken = true, locked = bare) }, h, this, liveUrl,
            wait = { ms, go -> main.postDelayed({ Solo.background(go) }, ms) }, resting = resting,
            listenFor = { if (bare) emptyList() else Names.vocabulary(c) }).also { it.open() }
        if (Prefs(c).wakeWord) LiveAudio.onWake(nowAwake = true, available = LiveAudio.wakeAvailable)
    }

    /** "Hey Jarvis" ([said]), or a tap on the core. */
    fun wake(said: Boolean = false) {
        val c = ctx ?: return
        if (Interpreter.active) return
        if (!said) voice.clear()
        Announcer.stop()
        val fresh = talk == null && first == null
        start(held = fresh)
        synchronized(turns) { turns.listen(); voiceTurn = turns.turn }          // the wake phrase counts as part of it
        LiveAudio.hold(false)
        if (!fresh) return
        // With the camera open nearly everything is about what it sees, and that is Gemini's from the first word.
        if (talk != null) { if (!Looking.on) listenFirst(c); return }
        if (Solo.online(c) || !Prefs(c).hasKey) return
        // The phone still understands and carries out commands by itself.
        pendingTrouble = Gemini.Trouble.OFFLINE
        if (Prefs(c).wakeWord) LiveAudio.onWake(nowAwake = true, available = LiveAudio.wakeAvailable)
        if (!listenFirst(c)) ended(Gemini.Trouble.OFFLINE)
    }

    fun sleep() {
        if (Interpreter.active || (talk == null && first == null && !LiveAudio.awake)) return
        setAside()
        LiveAudio.routeCheck()                                     // the PC may have come back meanwhile
    }

    private fun setAside() {
        val t = talk
        dropFirst()
        talk = null
        t?.close()
        flushWords()
        synchronized(turns) { turns.mute() }
        LiveAudio.hold(false)
        VoiceLock.rest()
        LiveAudio.onWake(nowAwake = false, available = LiveAudio.wakeAvailable)
    }

    /** Tapped while Jarvis was speaking: the speaker is already silent; drop the rest of this answer too. */
    fun cut() { if (Interpreter.active) { InterpreterVoice.cut(); return }; dropAudio = true; activeAt = System.currentTimeMillis() }

    /** Typed while a talk is open: it goes into the same conversation. False when there is none. */
    fun say(text: String, looking: Boolean = true): Boolean {
        val t = talk ?: return false
        first?.let { release(it) }
        activeAt = System.currentTimeMillis(); answeredAt = activeAt; dropAudio = false; noReply = false
        if (looking && Looking.on) Looking.glance({ t.picture(it) }) { t.text(text) } else t.text(text)
        return true
    }

    /** Something Jarvis should know or say. False when no talk is open. */
    fun tell(note: String): Boolean = talk?.up == true && say(note, looking = false).also { if (it) Solo.guard.appSpoke() }

    // ── what comes back ──────────────────────────────────────────────────────

    override fun onHandle(handle: String?) { this.handle = handle; handleBare = bare; handleAt = System.currentTimeMillis() }

    override fun onLive(e: Gemini.Live) {
        val now = System.currentTimeMillis()
        when (e) {
            is Gemini.Live.Audio -> {
                activeAt = now; answeredAt = now; answering = true
                if (noReply) unsaid = true else if (!dropAudio) LiveAudio.play(e.pcm)
            }
            is Gemini.Live.Heard -> {
                activeAt = now
                if (dropAudio && spoke.isEmpty()) dropAudio = false
                val all = synchronized(this) { if (heard.isEmpty()) { heardAt = now; Solo.guard.userSpoke() }; heard.append(e.text).toString() }
                if (all.any { it.isLetter() }) { noReply = Words.isStop(all); unsaid = false }
                // Words over Jarvis's voice: that answer is over, whether or not Gemini has noticed yet.
                if (synchronized(turns) { turns.heard(e.text).also { if (it) turns.dropped() } }) { LiveAudio.hush(); dropAudio = answering }
                // Judged once you have paused, so "yes… actually, cancel" isn't taken for a yes.
                val p = Solo.approvals.byWords()
                if (p != null && heardAt > p.at && !LiveAudio.playing) {
                    main.removeCallbacksAndMessages(JUDGE)
                    main.postAtTime({ if (Solo.approvals.byWords() === p) confirm(ctx, all, p) }, JUDGE, android.os.SystemClock.uptimeMillis() + 900)
                }
            }
            is Gemini.Live.Spoke -> { showHeard(); synchronized(this) { spoke.append(e.text) } }
            is Gemini.Live.Interrupted -> { synchronized(turns) { turns.dropped() }; LiveAudio.hush(); dropAudio = false; answering = false; flushWords() }
            is Gemini.Live.TurnDone -> {
                synchronized(turns) { turns.answered() }
                dropAudio = false; answering = false
                if (unsaid) { noReply = false; unsaid = false }
                flushWords()
            }
            is Gemini.Live.Call -> work(e)
            is Gemini.Live.Cancelled -> synchronized(cancelled) { cancelled += e.ids }
            else -> Unit
        }
    }

    /** Anyone may say no. On a locked phone a yes needs the unlock, or the owner's voice. */
    private fun confirm(c: Context?, words: String, p: Approvals.Pending) = Solo.background {
        if (c == null || Approvals.verdict(words) != true || VoiceLock.mayConfirm(c, voice)) Solo.answerByWords(words, p)       // telling whose voice it is takes a moment
        else tell("[SYSTEM] Not confirmed: the phone is locked. Say only \"${VoiceLock.SAY}\"")
    }

    private fun showHeard() {
        val t = synchronized(this) { heard.toString().also { heard.clear() } }
        Solo.said("user", ctx?.let { Names.fix(t, Names.taught(it)) } ?: t)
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
                if (synchronized(cancelled) { call.id in cancelled }) null else VoiceLock.refuse(c, call.name, call.args, voice) ?: Noticed.run(c, call.name, call.args)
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
        // The phone may still be working out whether this was a command, which needs no Gemini.
        synchronized(this) { if (first != null) { pendingTrouble = trouble; return } }
        ended(trouble)
    }

    private fun ended(trouble: Gemini.Trouble) {
        pendingTrouble = null
        synchronized(turns) { turns.mute() }
        LiveAudio.hold(false)
        flushWords()
        val now = System.currentTimeMillis()
        // With no wake phrase every sound in the room tries again: say the same thing once a minute at most.
        val c = ctx
        if (c != null && (Prefs(c).wakeWord || trouble != told || now - toldAt > 60_000L)) {
            told = trouble; toldAt = now
            Solo.said("jarvis", Gemini.say(trouble))
            if (on && !LiveAudio.muted) Announcer.say(c, Gemini.say(trouble))
        }
        if (c != null && trouble == Gemini.Trouble.KEY) Solo.background {
            if (PhoneMemory.newerKey(c)) "Your PC has a newer key, so I'm using that now. Ask me again.".let { Solo.said("jarvis", it); if (on && !LiveAudio.muted) Announcer.say(c, it) }
        }
        LiveAudio.onWake(nowAwake = false, available = LiveAudio.wakeAvailable)
        LiveAudio.routeCheck()
    }
}
