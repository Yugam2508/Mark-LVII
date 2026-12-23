package app.jarvis.assistant

/**
 * Whose turn it is to speak, when the phone talks to Gemini by itself. The same manners as the PC's
 * (core/voice_rules.py, providers/stt_turn.py), from what the phone already has: how loud each 40 ms of sound
 * is, and the words Gemini writes down as you speak. No second recogniser runs, so it costs no battery.
 *
 *  - Your turn ends sooner after a finished sentence and later after "open Spotify and..." ([Words.wait]).
 *    Without words yet it is the plain 1.4 s.
 *  - While you are speaking [hold] is true and Jarvis's voice waits. Speaking over it pauses it within three frames;
 *    a cough or its own echo lets it carry on from the same place a second later.
 *  - Between turns nothing is sent, so the radio can sleep.
 *
 * Plain logic, no Android types. Not thread-safe: [SoloVoice] calls it under one lock.
 */
class TurnTaking(private val patience: Float = PATIENT, private val always: Boolean = false) {
    /** [send] these frames now; with [end], tell Gemini that the turn is over after them. */
    class Step(val send: List<ByteArray>, val end: Boolean = false)

    private val gate = SpeechGate(hangFrames = Int.MAX_VALUE)
    /** Your turn, or a moment kept free for you to begin. */
    var open = false
        private set
    private var voiced = 0                      // frames with a voice in them, this turn
    private var quiet = 0                       // since the last of those
    private var loud = 0
    private var echo = 0.01f                    // how loud Jarvis itself is in the microphone
    private var falseAlarms = 0
    private var heldFrames = 0
    private var gaveUp = false                  // held long enough for what may only be noise
    private val gemini = StringBuilder()
    private var phone = ""                      // words from the phone's own recogniser
    private var sinceWords = 0                  // voiced frames since the last words arrived

    /** This turn began over Jarvis's voice, which is paused and not yet given up. */
    var over = false
        private set
    /** Jarvis must not make a sound now. */
    var hold = false
        private set
    /** Somebody has been speaking long enough that it isn't a knock on the table. */
    val speaking: Boolean get() = open && voiced >= REAL && quiet <= GAP

    /**
     * One 40 ms frame. [playing]: Jarvis's voice is coming out of the speaker, so what is heard may be itself.
     * [ready]: there is an answer to play, or to go on with.
     */
    fun feed(frame: ByteArray, level: Float, playing: Boolean, ready: Boolean = playing): Step {
        if (playing) return overJarvis(frame, level)
        val out = gate.feed(frame, level)
        if (gate.voice) {
            if (!open) begin()
            voiced++; quiet = 0; sinceWords++
        } else quiet++
        if (!open) return Step(if (always) listOf(frame) else emptyList())
        val send = if (always || out.isEmpty()) listOf(frame) else out
        val end = quiet * FRAME_MS >= wait()
        if (end) { if (over) falseAlarms++; close() }
        decideHold(ready)
        return Step(send, end)
    }

    /** Everything is passed on meanwhile; the phone's echo cancellation has taken most of Jarvis out of it. */
    private fun overJarvis(frame: ByteArray, level: Float): Step {
        if (!open) { open = true; voiced = 0; gate.hold() }
        quiet = 0
        val bar = maxOf(LOUD, echo * 2.5f) * (1f + minOf(falseAlarms, 4) * 0.5f)
        if (level > bar) loud++ else { loud = 0; echo = echo * 0.95f + level * 0.05f }
        if (loud >= 3) {
            begin()
            voiced = loud; loud = 0; over = true; hold = true
        }
        return Step(listOf(frame))
    }

    /** Counts the turns, so that others can tell a new one. */
    var turn = 0
        private set

    private fun begin() {
        turn++; open = true; voiced = 0; quiet = 0; sinceWords = 0; over = false; heldFrames = 0; gaveUp = false
        gemini.clear(); phone = ""
        gate.hold()
    }

    private fun close() {
        open = false; over = false; hold = false; voiced = 0; quiet = 0
        gate.shut()
    }

    private fun decideHold(ready: Boolean) {
        if (!open || gaveUp) { hold = false; return }
        if (over && voiced < SAID && quiet > NOISE) { over = false; falseAlarms++ }     // a cough, or an echo
        hold = over || speaking
        if (hold && ready && ++heldFrames > LONGEST_HOLD) { gaveUp = true; hold = false; falseAlarms++ }
    }

    private fun wait(): Int {
        if (voiced == 0) return LISTEN_MS
        val words = if (gemini.isBlank()) phone else gemini.toString()
        if (words.isBlank()) return UNHEARD_MS
        // Words that are behind the voice say nothing about how the sentence ended.
        val ms = if (gemini.isNotBlank() && sinceWords > BEHIND) Words.NORMAL_MS else Words.wait(words)
        return (ms * patience).toInt()
    }

    /** Words of yours, a piece at a time. True when they were said over Jarvis: its answer is then over too. */
    fun heard(text: String): Boolean {
        gemini.append(text); sinceWords = 0
        return over && voiced > KNOCK && gemini.isNotBlank()
    }

    /** The answer you spoke over is gone. */
    fun dropped() { over = false; falseAlarms = 0; hold = speaking }

    /** The microphone is off: nobody can be speaking. True when that cut a turn short. */
    fun mute(): Boolean = (open && voiced > 0).also { close() }

    /** Jarvis finished speaking: a new answer is judged afresh. */
    fun answered() { falseAlarms /= 2 }

    /** Pass everything on for a moment, however quiet: after "Hey Jarvis", and when Jarvis has just finished. */
    fun listen() { begin(); hold = false }

    /** A sentence that was held back is now with Gemini: [words] as the phone heard them, [quietFrames] since the voice stopped. */
    fun carryOn(words: String, quietFrames: Int) { begin(); voiced = SAID; quiet = quietFrames; phone = words; hold = speaking }

    companion object {
        const val FRAME_MS = 40
        /** The PC's "patient" setting. */
        const val PATIENT = 1.5f
        const val UNHEARD_MS = 1400
        const val LISTEN_MS = 1800
        /** Gemini's own wait, behind this one in case it never comes: the longest here and a bit. */
        const val SERVER_MS = 2800
        private const val LOUD = 0.045f
        private const val REAL = 4                 // frames
        private const val KNOCK = 5
        private const val GAP = 9
        private const val SAID = 10
        private const val NOISE = 25
        private const val BEHIND = 12
        private const val LONGEST_HOLD = 75
    }
}

/** What the words say about the pause after them. Checked against the PC by core/turn_cases.json: change both together. */
object Words {
    const val QUICK_MS = 450
    const val NORMAL_MS = 800
    const val NUMBER_MS = 1300
    const val HOLD_MS = 1600

    private fun set(s: String) = s.trim().split(Regex("\\s+")).toSet()
    private val TRAILING = set("""um uh uhm er erm ah hmm mm like so and but or because cause since if then
        the a an to of for with in on at from by about into as that which who my your his her their our this these
        those is are was be can could would should will please also plus than when while although though however""")
    private val NUMBERS = set("""zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen
        sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand point""")
    private val HANGING = set("um uh uhm er erm hmm and or but because cause the a an my your his their our could saying called named whether")
    private val ANSWERS = set("yes yeah yep yup no nope nah sure okay ok thanks correct right exactly please")
    private val THINKING = Regex("\\b(?:let me (?:think|see)|give me a (?:second|moment)|hold on|hang on|" +
        "what i (?:want|need|mean)(?: you to do)? is|the thing is)\\W*$", RegexOption.IGNORE_CASE)
    private val WORD = Regex("[\\p{L}\\p{N}_']+")

    /** How many ms of quiet should end a turn that sounded like [text] (stt_turn.silence_needed). */
    fun wait(text: String): Int {
        val t = text.trim()
        if (t.isEmpty()) return NORMAL_MS
        val end = t.last()
        val words = WORD.findAll(t.lowercase()).map { it.value }.toList()
        val last = words.lastOrNull().orEmpty()
        return when {
            THINKING.containsMatchIn(t) -> HOLD_MS
            words.size == 1 && last in ANSWERS && end !in ",;:-–—…" && !t.endsWith("...") -> QUICK_MS
            t.endsWith("...") || (end == '.' && last in HANGING) -> HOLD_MS
            end in ".?!。？！" -> QUICK_MS
            end in ",;:-–—…" || last in TRAILING -> HOLD_MS
            last in NUMBERS || (last.isNotEmpty() && last.all { it.isDigit() }) -> NUMBER_MS
            else -> NORMAL_MS
        }
    }

    private val STOP = setOf("stop", "wait", "hold on", "hang on", "pause", "quiet", "silence", "enough", "shut up", "cancel",
        "never mind", "nevermind", "one second", "one moment", "just a second", "just a moment", "hold up", "okay stop",
        "stop talking", "that's enough", "thats enough", "be quiet", "stop it", "wait wait", "stop stop", "hold on a second",
        "hold on a minute", "give me a second", "give me a moment", "let me speak", "let me talk", "hang on a second",
        "ruko", "ruk jao", "bas", "bas karo", "chup", "ek minute", "ek second")
    private val FILLER = set("please jarvis hey ok okay um uh yeah sorry sir just now yugam")

    /** The whole of [text] only asks for silence (stop_words.is_stop_phrase): it needs no answer. */
    fun isStop(text: String): Boolean {
        val t = text.lowercase().replace('’', '\'').replace(Regex("[^a-z0-9' \\u0900-\\u097F]+"), " ").replace(Regex("\\s+"), " ").trim()
        if (t in STOP) return true
        val w = t.split(" ").filter { it.isNotEmpty() && it !in FILLER }
        return w.size in 1..4 && w.joinToString(" ") in STOP
    }
}
