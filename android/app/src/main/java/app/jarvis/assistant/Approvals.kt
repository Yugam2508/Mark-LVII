package app.jarvis.assistant

/**
 * Calls and messages wait for your OK when the phone is on its own, as they do on the PC (core/confirm.py):
 * press and hold, the notification, or say "confirm". The answer is only ever taken from your finger or from
 * your own words as they were heard after the question, never from the model, so nothing written in a message
 * or a web page can confirm anything.
 */
class Approvals(private val clock: () -> Long = System::currentTimeMillis) {
    /** [auto]: a trigger asked for it, not you just now. */
    class Pending(val title: String, val detail: String, at: Long, val auto: Boolean = false, val run: () -> PhoneActions.Result) {
        /** Since when it has been on screen. */
        @Volatile var at = at
            internal set
        internal var closed = false
        internal var shown = false
        internal var turn = 0
        internal var followed = false
    }

    private var pending: Pending? = null

    private val next = ArrayDeque<Pending>()
    private var turn = 0                         // counts what the user says

    /**
     * Only what is on screen can be confirmed. "Text Asha and Ben" makes two questions out of one request: the second waits
     * for the first, and null comes back. Once the user has said something else, a new question takes the place of the one on
     * screen, or of the one with its name that is still to come. The others stay, so none is dropped without a word.
     *
     * A trigger's question ([auto]) never takes the place of yours: it waits, and steps back when you ask for something.
     */
    @Synchronized fun ask(title: String, detail: String, auto: Boolean = false, run: () -> PhoneActions.Result): Pending? {
        val p = Pending(title, detail, clock(), auto, run).also { it.turn = turn }
        var now = waiting()
        if (auto) {
            if ((next + listOfNotNull(now)).any { it.auto && it.title == title && it.detail == detail }) return null
            if (now != null) { next.addLast(p); return null }
            return put(p)
        }
        if (now?.auto == true) { now.shown = false; next.addFirst(now); pending = null; now = null }
        if (now != null && (next + now).any { !it.auto && it.title == title && it.detail == detail && it.turn == turn }) return null   // the model repeats itself
        val same = next.indexOfFirst { !it.auto && it.title == title && it.turn != turn }
        if (same >= 0 && now != null && now.title != title) { next[same] = p; return null }
        if (now != null && now.turn == turn) { next.addLast(p); return null }
        pending?.closed = true
        return put(p)
    }

    private fun put(p: Pending): Pending { p.shown = true; pending = p; return p }

    @Synchronized fun userSpoke() { turn++ }

    /** The question after the one that was just answered, now on screen; its time starts here. */
    @Synchronized fun following(): Pending? {
        if (pending != null) return null
        val p = next.firstOrNull { !it.auto } ?: next.firstOrNull() ?: return null
        next.remove(p); p.at = clock(); p.turn = turn; p.followed = true
        return put(p)
    }

    /** Did [p] take another question's place only just now? A second "yes" was meant for that one. */
    fun unread(p: Pending): Boolean = p.followed && clock() - p.at < READ_MS

    /** Nobody is there to answer the rest of that request either. A trigger's questions are still to be shown. */
    @Synchronized fun dropRest(): List<Pending> = next.filter { !it.auto }.also { next.removeAll(it.toSet()) }

    /** The question your words answer. Never a trigger's: you may be answering something else when it comes up. */
    fun byWords(): Pending? = waiting()?.takeIf { !it.auto }

    @Synchronized fun waiting(): Pending? {
        pending?.let { if (clock() - it.at > TIMEOUT_MS) pending = null }
        return pending
    }

    /** Takes the pending question so it can be answered exactly once; null if [title] (with [detail], when given) isn't the one waiting. */
    @Synchronized fun take(title: String? = null, detail: String? = null): Pending? {
        val p = waiting() ?: return null
        if ((title != null && p.title != title) || (detail != null && p.detail != detail)) return null
        pending = null; p.closed = true
        return p
    }

    /** Nobody answered [p] in time. True only the first time, and never for one that was answered or replaced. */
    @Synchronized fun expire(p: Pending): Boolean {
        if (p.closed || !p.shown || clock() - p.at <= TIMEOUT_MS) return false
        p.closed = true
        if (pending === p) pending = null
        return true
    }

    companion object {
        const val TIMEOUT_MS = 90_000L
        const val READ_MS = 2_000L
        private val YES = Regex("\\b(confirm(?:ed)?|yes,? (?:send|do|go|confirm|please)|send it|go ahead|do it|approved?|that'?s fine|ship it)\\b", RegexOption.IGNORE_CASE)
        private val NO = Regex("\\b(cancel|don'?t|do not|no,? (?:don'?t|stop|cancel|wait)|stop|abort|wait|never ?mind)\\b", RegexOption.IGNORE_CASE)
        /** "I'll confirm with her first" and "why would you do it" are not a yes. */
        private val NOT_YET = Regex("\\b(?:i'?ll|i will|let me|need to|have to|going to|gonna|did (?:you|i)|should i|why would (?:you|i))\\s+(?:just |also )?(?:confirm|send it|do it|go ahead|approve)\\b", RegexOption.IGNORE_CASE)
        private val SHORT_YES = Regex("^\\W*(yes|yeah|yep|yup|sure|ok(?:ay)?)\\W*(?:please\\W*)?$", RegexOption.IGNORE_CASE)
        private val SHORT_NO = Regex("^\\W*(no|nope|nah)\\W*$", RegexOption.IGNORE_CASE)

        /** "No, send it to Mum instead" */
        private val NO_FIRST = Regex("^\\W*(?:no|nope|nah)\\b(?!\\s*(?:problem|worries|objection|issue))", RegexOption.IGNORE_CASE)
        /** "Send it to Mum instead" or "go ahead, but tomorrow" asks for something other than what is on screen. */
        private val CHANGED = Regex("\\b(?:instead|but|rather|later|tomorrow|tonight|after|before|until|unless|once|when|if|first|change|(?:send|do) it (?:at|in|on))\\b", RegexOption.IGNORE_CASE)

        /** true = confirm, false = cancel, null = not an answer. "No" wins ties. */
        fun verdict(text: String): Boolean? = when {
            text.isBlank() -> null
            NO.containsMatchIn(text.replace('’', '\'')) || SHORT_NO.containsMatchIn(text) || NO_FIRST.containsMatchIn(text) -> false
            CHANGED.containsMatchIn(text) -> null
            NOT_YET.replace(text.replace('’', '\''), " ").let { YES.containsMatchIn(it) || SHORT_YES.containsMatchIn(it) } -> true
            else -> null
        }
    }
}
