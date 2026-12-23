package app.jarvis.assistant

/** How the user is moving. It decides how long a sentence may be ([GoNews]) and how long a trip takes ([LeaveBy]). */
enum class GoHow(val word: String) { WALK("walking"), RUN("running"), CYCLE("cycling"), DRIVE("driving") }

/**
 * Which arriving notifications are worth saying to someone who is moving, and the words for them. Only what a person
 * wrote to the user, missed calls, and urgent words from a group: a voice in the ear that isn't worth it gets switched
 * off. One of these lives as long as the "on the move" mode; it remembers what it said, and no more than that.
 * No Android types (tested by GoNewsTest). What people wrote is read out here and never looked at for something to do.
 */
class GoNews {
    class Line(val note: Missed.Note, val say: String)

    /** One conversation: when its messages came, who was last heard, and until when it is quiet. */
    private class Talk { val came = ArrayDeque<Long>(); var who = ""; var said = 0L; var quietUntil = 0L }

    private class Recent<V>(private val max: Int) : LinkedHashMap<String, V>(16, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, V>) = size > max
    }

    private val heard = Recent<Long>(300)
    private val talks = Recent<Talk>(50)

    /** null = stay silent. [private]: only the user can hear it (headphones or the car), otherwise only the name is said. */
    @Synchronized fun hear(n: Missed.Note, now: Long, private: Boolean, how: GoHow): Line? {
        if (!worth(n)) return null
        // Chat apps post old conversations again when a new message comes; those keep the time they had.
        if (n.time > 0 && now - n.time > OLD_MS) return null
        val call = isMissedCall(n)
        val id = "${n.key}\n${who(n)}\n${n.text}"
        val before = heard.put(id, n.time)
        // The same words twice are the same message. A second call looks just like the first, so there the time counts.
        if (before != null && (!call || n.time - before < SAME_CALL_MS)) return null
        if (call) return Line(n, missed(n))

        val talk = talks.getOrPut("${n.app}\n${Missed.chat(n.title).lowercase()}") { Talk() }
        val urgent = urgent(n)
        if (now < talk.quietUntil && !urgent) return null
        talk.came.addLast(now)
        while (talk.came.size > FLOOD + 1 || now - talk.came.first() > FLOOD_MS) talk.came.removeFirst()
        val who = who(n)
        if (talk.came.size > FLOOD && !urgent) {
            talk.came.clear(); talk.quietUntil = now + QUIET_MS; talk.said = 0
            return Line(n, "${upper(who)} is still writing.")
        }
        val again = talk.said > 0 && talk.who == who && now - talk.said <= AGAIN_MS
        talk.who = who; talk.said = now
        return Line(n, if (private) open(n, again, if (how == GoHow.WALK) LONG else SHORT) else closed(n, again))
    }

    /**
     * Several that arrived while something else was being said, as one sentence or two. Worked out from the messages
     * themselves when others can hear: the headphones may have come out since the lines were made.
     */
    fun together(lines: List<Line>, private: Boolean): String {
        if (lines.isEmpty()) return ""
        val (calls, texts) = lines.partition { isMissedCall(it.note) }
        if (lines.size == 1) return if (private || calls.isNotEmpty()) lines[0].say else closed(lines[0].note, false)
        val each = lines.joinToString(" ") { it.say }
        if (private && lines.size == 2 && each.length <= LONG) return each

        val out = ArrayList<String>()
        if (calls.size == 1) out += missed(calls[0].note)
        else if (calls.isNotEmpty()) out += "You missed calls from ${list(calls.map { caller(it.note) ?: "an unknown number" }.distinct())}."
        if (texts.size == 1) out += if (private) texts[0].say else closed(texts[0].note, false)
        else if (texts.isNotEmpty()) {
            val by = texts.groupingBy { who(it.note) }.eachCount().entries.sortedByDescending { it.value }
            out += "${texts.size} messages" + when {
                by.size == 1 -> " from ${by[0].key}."
                by.all { it.value == 1 } || by.size > 3 -> ", from ${list(by.map { it.key })}."
                else -> ", ${list(by.map { "${if (it.value == 1) "one" else it.value} from ${it.key}" })}."
            }
            // One of them in full: the urgent one, or the last if there is time for it.
            val pressing = texts.lastOrNull { urgent(it.note) }
            val one = (pressing ?: texts.last().takeIf { calls.isEmpty() })?.note
            if (private && one != null) {
                val w = words(one)
                val lead = (if (pressing != null) "The urgent one" else "The last one") + if (by.size == 1) "" else ", from ${who(one)}"
                out += if (w.sent == null) "$lead: ${cut(w.text, SHORT)}" else "$lead, was ${w.sent}" + if (w.text.isEmpty()) "." else ": ${cut(w.text, SHORT)}"
            }
        }
        return out.joinToString(" ")
    }

    companion object {
        private const val LONG = 160
        private const val SHORT = 110
        private const val AGAIN_MS = 12_000L
        private const val FLOOD = 4
        private const val FLOOD_MS = 2 * 60_000L
        private const val QUIET_MS = 5 * 60_000L
        private const val OLD_MS = 3 * 60_000L
        private const val SAME_CALL_MS = 30_000L

        // ── worth it? ────────────────────────────────────────────────────────

        private const val CALLS = "(?:(\\d+) )?missed (?:(?:voice|video|audio|phone|whatsapp|group) )*calls?"
        private val MISSED_CALL = Regex("\\W*$CALLS(?: (?:from|\\() ?.{1,60})?\\W*", RegexOption.IGNORE_CASE)
        /** The app's own words where a message would be: nobody wrote those. */
        private val NOT_WRITTEN = Regex("\\W*(?:(?:you have )?(?:\\d+ |a )?(?:new |unread )*messages?(?: (?:from|in) \\d+ (?:chats?|conversations?))?|(?:you )?(?:may )?have new messages|checking for (?:new )?messages|" +
            "(?:this|a) message was deleted|waiting for this message.*|reacted\\b.{0,30}\\bto\\b.*|(?:liked|loved|laughed at|emphasi[sz]ed|disliked) [\"“].*)\\W*", setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL))
        /** Advertising that comes as a text, by the words the law makes it carry. Nothing a friend would write. */
        private val ADVERT = Regex("<adv>|\\bunsub(?:scribe)?\\b|\\bopt[- ]?out\\b|\\b(?:reply|text|send|sms) stop\\b|\\bt&cs?\\b", RegexOption.IGNORE_CASE)
        private val SHORT_CODE = Regex("\\d{3,6}")
        private val PHONE_NUMBER = Regex("[+(]?\\d[\\d\\s()./-]{5,}|unknown(?: (?:number|caller))?|private number|no caller id", RegexOption.IGNORE_CASE)

        private fun isGroup(n: Missed.Note) = " in " in n.title
        private fun isMissedCall(n: Missed.Note) = n.category == "missed_call" || MISSED_CALL.matches(n.title) || MISSED_CALL.matches(n.text)

        /** What [Missed] takes for urgent, asked as if the words had been written to the user alone. */
        private fun urgent(n: Missed.Note) = Missed.rank(Missed.Note("", "", "", n.text, 0, canReply = true)) == 1

        private fun worth(n: Missed.Note): Boolean {
            if (n.hidden != null || n.quiet) return false
            if (isMissedCall(n)) return true
            if (n.category == "call" || Missed.rank(n) !in setOf(1, 2, 4)) return false
            val name = Missed.chat(n.title)
            if (name.isEmpty() || name.equals(n.app, true) || name.equals("You", true) || SHORT_CODE.matches(name)) return false
            if (NOT_WRITTEN.matches(n.text) || ADVERT.containsMatchIn(n.text)) return false
            return !isGroup(n) || urgent(n)
        }

        // ── who ──────────────────────────────────────────────────────────────

        private fun name(s: String): String = Missed.clip(speakable(s), 40).trimEnd('…', ' ').let { if (PHONE_NUMBER.matches(it)) "an unknown number" else if (it.none(Char::isLetterOrDigit)) "someone" else it }

        /** The one who wrote it: "Ravi" for "Ravi in Squad". */
        private fun who(n: Missed.Note) = name(if (isGroup(n)) n.title.substringBefore(" in ") else Missed.chat(n.title))
        private fun from(n: Missed.Note) = who(n) + if (isGroup(n)) " in ${name(Missed.chat(n.title))}" else ""

        private fun on(n: Missed.Note): String = if (Regex("(?:google |samsung )?(?:messages|messaging|sms)", RegexOption.IGNORE_CASE).matches(n.app.trim())) "by text"
            else "on " + Missed.clip(speakable(n.app), 30).ifEmpty { "the phone" }

        /** Dialers write the name in the title or in the text, or "Missed call from Mum" in one piece. */
        private fun caller(n: Missed.Note): String? = listOf(Missed.chat(n.title), Missed.chat(n.text))
            .map { it.replace(Regex("^\\W*$CALLS(?: from)?\\s*", RegexOption.IGNORE_CASE), "") }
            .firstOrNull { it.isNotBlank() && !Regex("\\bcalls?\\b", RegexOption.IGNORE_CASE).containsMatchIn(it) }?.let { name(it) }

        // ── what ─────────────────────────────────────────────────────────────

        private fun missed(n: Missed.Note): String {
            val count = Regex(CALLS, RegexOption.IGNORE_CASE).find("${n.title}\n${n.text}")?.groupValues?.get(1)?.toIntOrNull() ?: 1
            val phone = n.app.isBlank() || Regex("phone|call|dialer|contacts", RegexOption.IGNORE_CASE).containsMatchIn(n.app)
            return "You missed ${if (count > 1) "$count calls" else "a call"}${caller(n)?.let { " from $it" }.orEmpty()}${if (phone) "" else " ${on(n)}"}."
        }

        private fun open(n: Missed.Note, again: Boolean, max: Int): String {
            val w = words(n)
            val head = upper(if (again) who(n) else from(n)) + when {
                w.sent == null -> if (again) " again" else " ${on(n)}"
                again -> " also sent ${w.sent}"
                else -> " sent ${w.sent} ${on(n)}"
            }
            return if (w.text.isEmpty()) "$head." else "$head: ${cut(w.text, (max - head.length - 2).coerceAtLeast(40))}"
        }

        private fun closed(n: Missed.Note, again: Boolean) = if (again) "Another message from ${who(n)}." else "A message from ${from(n)} ${on(n)}."

        /** [sent]: "a photo", when it isn't words or not only words. [text]: the words, or "". */
        private class Words(val sent: String?, val text: String)

        private const val TIME = "(?:\\s*\\(?\\d{1,2}(?::\\d{2}){1,2}\\)?)?"
        /** The icon a chat app puts in front, the word it uses, and how one says it. */
        private val THINGS = listOf(
            Triple("📷📸🖼🏞", "photo|image|picture", "a photo"), Triple("🎥📹🎬", "video", "a video"),
            Triple("🎤🎙", "voice (?:message|note)|audio", "a voice message"), Triple("🎵🎧", "audio(?: file)?", "an audio file"),
            Triple("💟🏷", "sticker", "a sticker"), Triple("👾", "gif", "a GIF"), Triple("📄📎", "document|file|attachment", "a file"),
            Triple("📍📌", "(?:live )?location", "a location"), Triple("👤", "contact(?: card)?", "a contact"), Triple("📊", "poll", "a poll"))
        /** Without the icon these could be a person's own word. */
        private val OWN_WORD = setOf("a location", "a contact", "a file", "a poll")
        /** After these icons, other words are what was written under it; after the rest they are just a message. */
        private val CAPTION = setOf("a photo", "a video", "a poll")

        private fun words(n: Missed.Note): Words {
            // "Asha: hello" and "Asha sent a photo" under the title Asha: the name is said already.
            val sender = if (isGroup(n)) n.title.substringBefore(" in ") else Missed.chat(n.title)
            val raw = n.text.trim().let { t -> if (sender.isNotEmpty() && Regex(Regex.escape(sender) + "(?::| sent )", RegexOption.IGNORE_CASE).matchesAt(t, 0)) t.drop(sender.length).trimStart(':', ' ') else t }
            val t = speakable(raw)
            val told = Regex("sent (?:you )?(?:an? )?", RegexOption.IGNORE_CASE).matchAt(raw, 0)
            val bare = if (told != null) t.replaceFirst(Regex("^sent (?:you )?(?:an? )?", RegexOption.IGNORE_CASE), "") else t
            for ((icons, word, sent) in THINGS) {
                val icon = raw.isNotEmpty() && raw.codePointAt(0).let { c -> icons.codePoints().anyMatch { it == c } }
                if (!icon && told == null && sent in OWN_WORD) continue
                Regex("(?:(\\d+) )?(?:$word)(s)?$TIME[.!]?", RegexOption.IGNORE_CASE).matchEntire(bare)?.let { m ->
                    val many = m.groupValues[1].toIntOrNull() ?: 1
                    return Words(if (many > 1) "$many ${sent.substringAfter(' ')}s" else sent, "")
                }
                if (!icon) continue
                if (sent == "a file") return Words(sent, "")   // "IMG_2931 final (2).pdf" is nothing to listen to
                if (sent in CAPTION) return Words(sent, t.replaceFirst(Regex("^(?:$word)?$TIME\\s*:?\\s*", RegexOption.IGNORE_CASE), "").takeIf { it.any(Char::isLetterOrDigit) }.orEmpty())
            }
            return when {
                t == "a link" -> Words("a link", "")
                t.any { it.isLetterOrDigit() } -> Words(null, t)
                raw.isEmpty() -> Words("a message", "")
                EMOJI.containsMatchIn(raw) -> Words("an emoji", "")
                '?' in raw -> Words("a question mark", "")
                else -> Words("a very short message", "")
            }
        }

        // ── speakable ────────────────────────────────────────────────────────

        private const val PICTURE = """[\x{2190}-\x{21FF}\x{2300}-\x{23FF}\x{25A0}-\x{27BF}\x{2B00}-\x{2BFF}\x{3030}\x{303D}\x{1F000}-\x{1FAFF}]"""
        /** With what joins and colours it. A joiner between letters stays: Hindi and Persian are spelled with it. */
        private val EMOJI = Regex("""$PICTURE(?:$PICTURE|[\x{200D}\x{FE0E}\x{FE0F}\x{E0020}-\x{E007F}])*""")

        /** One line without pictures, web addresses or *stars*, for a voice to read. */
        fun speakable(s: String): String = Missed.clip(s, Int.MAX_VALUE)
            .replace(EMOJI, " ").replace(Regex("""[\x{FE0E}\x{FE0F}\x{20E3}]"""), "")
            .replace(Regex("(?<![\\p{L}\\p{N}])([*_~])(\\S(?:[^*_~]*\\S)?)\\1(?![\\p{L}\\p{N}])"), "$2")
            .replace(Regex("([!?])[!?]+"), "$1").replace(Regex("\\s+"), " ").replace(Regex(" (?=[.,!?])"), "").trim()

        /** Ends the sentence; a long one stops at a word and says so. */
        private fun cut(s: String, max: Int): String {
            if (s.length <= max) return if (s.last() in ".!?…。！？؟") s else "$s."
            val room = s.take(max - 11).let { if (it.last().isHighSurrogate()) it.dropLast(1) else it }
            // Not every language puts spaces between words.
            val end = if (s[room.length].isWhitespace()) room.length else room.lastIndexOf(' ').takeIf { it > room.length / 2 } ?: room.length
            return room.take(end).trimEnd { !it.isLetterOrDigit() && Character.getType(it) != Character.NON_SPACING_MARK.toInt() && Character.getType(it) != Character.COMBINING_SPACING_MARK.toInt() } + ", and more."
        }

        private fun upper(s: String) = if (s.startsWith("an unknown") || s == "someone") s.replaceFirstChar { it.uppercase() } else s

        private fun list(l: List<String>): String = when {
            l.size <= 1 -> l.firstOrNull().orEmpty()
            l.size <= 3 -> l.dropLast(1).joinToString(", ") + " and " + l.last()
            else -> l.take(2).joinToString(", ") + " and ${l.size - 2} others"
        }
    }
}
