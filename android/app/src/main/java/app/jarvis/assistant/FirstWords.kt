package app.jarvis.assistant

/**
 * The first sentence after "Hey Jarvis", held back for a moment while the phone's own speech recognition ([QuickEar])
 * listens too: a clear command can then run by rule and never reach Gemini. Anything else goes to Gemini
 * with nothing lost, since what was held is handed over in one piece. Plain logic, no Android types.
 *
 * It lets go as soon as it can: when the opening words can't be a command, when the sentence is long, when you
 * go on talking after a pause, or when the recogniser takes more than a second to make up its mind.
 */
class FirstWords {
    enum class Next { WAIT, SENTENCE_OVER, GEMINI }

    private val held = ArrayList<ByteArray>()
    private val gate = SpeechGate(preRollFrames = 0, hangFrames = 22)     // about 0.9 s of quiet ends the sentence
    private var frames = 0
    private var spokenFrames = 0
    private var overFrames = -1                                          // since the sentence ended
    /** Frames since the voice stopped. */
    var quiet = 0
        private set

    /** Set while a rule is carrying the sentence out: nothing more is decided, only kept in case it fails. */
    @Volatile var claimed = false

    fun feed(frame: ByteArray, level: Float): Next {
        held.add(frame); frames++
        if (claimed) return Next.WAIT
        if (frames <= CHIME) return Next.WAIT                            // the wake chime is not a word
        val was = gate.open
        gate.feed(frame, level)
        if (gate.voice) quiet = 0 else quiet++
        if (overFrames >= 0) {
            overFrames++
            return if (gate.open || overFrames > VERDICT) Next.GEMINI else Next.WAIT
        }
        if (gate.open) spokenFrames++
        if (was && !gate.open) { overFrames = 0; return Next.SENTENCE_OVER }
        if (spokenFrames > LONGEST) return Next.GEMINI
        if (spokenFrames == 0) while (held.size > PRE) held.removeAt(0)   // silence before the first word isn't worth keeping
        return Next.WAIT
    }

    /** Everything held, to be sent on. */
    fun take(): List<ByteArray> = ArrayList(held).also { held.clear() }

    companion object {
        const val CHIME = 8            // 40 ms frames
        const val VERDICT = 25
        const val LONGEST = 150
        const val PRE = 50

        /** Commands that show for themselves that they were done. What needs a spoken answer is left to Gemini's voice. */
        val SILENT = setOf("flashlight", "dnd", "ringer", "volume", "media", "remote", "open_app", "lock", "screenshot", "timer", "alarm", "reminder_add", "interpreter", "camera")

        fun command(text: String): CommandRules.Hit? = CommandRules.onPhone(text)?.takeIf { (it.tool in SILENT && !it.args.has("place")) || (it.tool == "note" && it.args.optString("action") == "add") || (it.tool == "on_the_move" && (GoMode.on || it.args.optString("action") != "leave")) || (it.tool == "focus" && it.args.optString("action") in setOf("start", "stop")) || (it.tool == "shopping" && it.args.optString("action") == "add") }

        private val STARTS = ("set add start turn switch put volume sound raise increase lower reduce decrease mute play pause resume next previous last skip go take " +
            "screenshot lock timer alarm a an wake remind open launch torch flashlight flash dnd do ac air aircon the my phone silent vibrate change make note jot read walking running cycling driving hands end interpret interpreter translate be begin look camera focus focusing stop finish cancel quit").split(" ").toSet()

        /** False once the opening words show that no rule can fit, so there is nothing to wait for. */
        fun mayBeCommand(partial: String): Boolean {
            val w = CommandRules.clean(partial).lowercase().split(" ").filter { it.isNotEmpty() }
            return w.size < 2 || w[0] in STARTS || w[0][0].isDigit() || CommandRules.isNumber(w[0])
        }
    }
}
