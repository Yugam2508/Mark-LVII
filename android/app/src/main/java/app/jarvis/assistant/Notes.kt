package app.jarvis.assistant

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import java.util.Locale

/**
 * Quick notes said on the move: "take a note: the reviewer wants error bars". They stay on the phone, and each one
 * goes to the PC's notes (plugins/notes.py) with the next message that carries memory and list changes. A note counts
 * as sent only when a PC says it has saved it, so an older PC, or one whose notes can't be written, loses nothing.
 * The words are never looked at for something to do, here or there. No Android types.
 */
class NoteBook(notes: List<Note> = emptyList(), private var nextId: Int = 1, private var offered: Int = 0) {
    data class Note(val id: Int, val text: String, val at: Long, val sent: Boolean)

    private val kept = ArrayList(notes)

    /** Oldest first. */
    val notes: List<Note> get() = kept.toList()
    val waiting: Int get() = kept.count { !it.sent }

    /**
     * Keeps [text] as it was said. A full book lets its oldest sent note go; when all of them still wait for a PC there
     * is no room, and null says so rather than losing one quietly. The same words twice in a minute are one note.
     */
    fun add(text: String, at: Long): Note? {
        val words = cut(text.trim())
        if (words.isEmpty()) return null
        kept.lastOrNull()?.let { if (it.text == words && at - it.at in 0 until 60_000) return it }
        if (kept.size >= MAX) kept.indexOfFirst { it.sent }.let { if (it < 0) return null; kept.removeAt(it) }
        return Note(nextId++, words, at, false).also { kept += it }
    }

    /** The notes that have every word of [query], newest first. */
    fun find(query: String): List<Note> {
        val want = words(query).filter { it !in SMALL }.ifEmpty { words(query) }
        return if (want.isEmpty()) emptyList() else kept.reversed().filter { n -> words(n.text).let { have -> want.all { w -> have.any { it.startsWith(w) } } } }
    }

    fun latest(n: Int = 1): List<Note> = kept.takeLast(n.coerceAtLeast(0)).reversed()

    fun remove(id: Int): Note? = kept.firstOrNull { it.id == id }?.also { kept.remove(it) }

    // ── to the PC ────────────────────────────────────────────────────────────

    /** What no PC has saved yet. */
    fun unsent(): JSONArray = JSONArray().apply { kept.filter { !it.sent }.forEach { put(JSONObject().put("id", it.id).put("at", it.at).put("text", it.text)) } }

    /** Remembers that all of them were put in a message; false when that was known. See [mayBeOnPc]. */
    fun offer(): Boolean { val top = kept.lastOrNull { !it.sent }?.id ?: 0; return (top > offered).also { if (it) offered = top } }

    /** A PC has it, or could have it: it was in a message that hasn't been answered. */
    fun mayBeOnPc(n: Note) = n.sent || n.id <= offered

    /** [saved]: the [key]s a PC has written down. True when that was news. */
    fun acknowledged(saved: JSONArray): Boolean {
        val keys = (0 until saved.length()).map { saved.optString(it) }.toSet()
        var any = false
        kept.indices.forEach { i -> kept[i].let { if (!it.sent && key(it) in keys) { kept[i] = it.copy(sent = true); any = true } } }
        return any
    }

    // ── read aloud ───────────────────────────────────────────────────────────

    /** The latest three with when they were made, newest first, and how many more there are. */
    fun say(now: LocalDateTime, zone: ZoneId, from: List<Note> = latest(MAX), none: String = "There are no notes on this phone."): String {
        if (from.isEmpty()) return none
        val told = from.take(TOLD).map { "${age(it.at, now, zone).replaceFirstChar { c -> c.uppercase() }}: ${line(it, if (from.size == 1) 400 else 140)}" }
        val more = from.size - TOLD
        return told.joinToString(" ") + if (more > 0) " And $more more." else ""
    }

    fun on(day: LocalDate, zone: ZoneId): List<Note> = kept.reversed().filter { Instant.ofEpochMilli(it.at).atZone(zone).toLocalDate() == day }

    fun toJson(): String = JSONObject().put("next", nextId).put("offered", offered)
        .put("notes", JSONArray().apply { kept.forEach { put(JSONObject().put("id", it.id).put("text", it.text).put("at", it.at).put("sent", it.sent)) } }).toString()

    companion object {
        const val MAX = 300
        const val LONGEST = 4000
        private const val TOLD = 3
        private val SMALL = setOf("the", "a", "an", "my", "of", "to", "for", "in", "on", "and")

        /** The time is part of it, so a phone that starts counting again (a new one, or an old backup) can't pass for one the PC knows. */
        fun key(n: Note) = "${n.id}-${n.at}"

        private fun cut(s: String) = if (s.length <= LONGEST) s else s.take(LONGEST).let { if (it.last().isHighSurrogate()) it.dropLast(1) else it }

        private fun words(s: String) = s.lowercase().replace('’', '\'').split(Regex("[^\\p{L}\\p{N}']+")).map { it.removeSuffix("'s").trim('\'') }.filter { it.isNotEmpty() }

        /** The note's words, short enough to hear and closed with a stop. */
        fun line(n: Note, max: Int = 140): String = Missed.clip(n.text, max).ifEmpty { "a note without words" }.let { if (it.last() in ".!?…") it else "$it." }

        /** "just now", "20 minutes ago", "this morning", "yesterday", "on Monday", "on 3 May". */
        fun age(at: Long, now: LocalDateTime, zone: ZoneId): String {
            val t = LocalDateTime.ofInstant(Instant.ofEpochMilli(at), zone)
            val mins = ChronoUnit.MINUTES.between(t, now); val days = ChronoUnit.DAYS.between(t.toLocalDate(), now.toLocalDate())
            fun date(p: String) = "on " + t.format(DateTimeFormatter.ofPattern(p, Locale.ENGLISH))
            return when {
                mins in 0..1 -> "just now"
                mins in 2..59 -> "$mins minutes ago"
                days == 0L -> when (t.hour) { in 0..4 -> "last night"; in 5..11 -> "this morning"; in 12..17 -> "this afternoon"; else -> "this evening" }
                days == 1L -> "yesterday"
                days in 2..6 -> date("EEEE")
                t.year == now.year -> date("d MMMM")
                else -> date("d MMMM yyyy")
            }
        }

        fun fromJson(s: String?): NoteBook = try {
            val o = JSONObject(s ?: ""); val a = o.getJSONArray("notes")
            val l = (0 until a.length()).mapNotNull { i -> a.optJSONObject(i)?.let { Note(it.getInt("id"), it.getString("text"), it.getLong("at"), it.optBoolean("sent")) } }
            NoteBook(l, maxOf(o.optInt("next", 1), (l.maxOfOrNull { it.id } ?: 0) + 1), o.optInt("offered"))
        } catch (e: Exception) { NoteBook() }
    }
}

object PhoneNotes {
    private fun sp(c: Context) = c.applicationContext.getSharedPreferences("jarvis_life", Context.MODE_PRIVATE)

    /** Fails loudly when a change can't be written: "Noted" must mean that it is kept. */
    @Synchronized fun <T> use(c: Context, change: Boolean = false, body: (NoteBook) -> T): T {
        val b = NoteBook.fromJson(sp(c).getString("notes", null))
        return body(b).also { if (change && !sp(c).edit().putString("notes", b.toJson()).commit()) throw java.io.IOException("the phone couldn't save its notes") }
    }

    /** For [PhoneMemory.message]: the notes no PC has saved yet. */
    fun forPc(c: Context): JSONArray { var news = false; val all = use(c) { b -> news = b.offer(); b.unsent() }; if (news) use(c, change = true) { it.offer() }; return all }

    /** For [PhoneMemory.onPc]: "notes_saved" is what this PC has written down. One that knows nothing about notes doesn't send it. */
    fun onPc(c: Context, o: JSONObject) {
        val saved = o.optJSONArray("notes_saved") ?: return
        if (use(c) { it.waiting } > 0) use(c, change = true) { it.acknowledged(saved) }
    }

    /** The one note that was last made, read or found: "delete that note" means this one for a few minutes. */
    @Volatile private var about: Pair<Int, Long>? = null
    private fun about(n: NoteBook.Note?) { about = n?.let { it.id to System.currentTimeMillis() } }

    /** add: [text] is the note. read: "last", "today" or "yesterday", else the latest. search: words. remove: "that", "last", or words. */
    fun tool(c: Context, a: JSONObject): PhoneActions.Result {
        val text = a.optString("text").trim(); val which = text.lowercase()
        val now = LocalDateTime.now(); val zone = ZoneId.systemDefault()
        fun ok(s: String) = PhoneActions.Result(true, s)
        fun no(s: String) = PhoneActions.Result(false, s)
        return when (a.optString("action")) {
            "add" -> {
                if (text.isEmpty()) return no("What should the note say?")
                val n = use(c, change = true) { it.add(text, System.currentTimeMillis()) }
                    ?: return no("There are ${NoteBook.MAX} notes waiting for the PC, so there is no room for another. Connect the PC, or delete one")
                about(n); Hub.shareMemory()
                ok("Noted: ${NoteBook.line(n, 80)}" + if (text.length > NoteBook.LONGEST) " It was too long, so the end is missing." else "")
            }
            "read" -> use(c) { b ->
                val day = when (which) { "today" -> now.toLocalDate(); "yesterday" -> now.toLocalDate().minusDays(1); else -> null }
                val l = when { which == "last" -> b.latest(1); day != null -> b.on(day, zone); else -> b.latest(NoteBook.MAX) }
                about(l.singleOrNull())
                ok(b.say(now, zone, l, if (day != null) "Nothing noted on this phone $which." else "There are no notes on this phone."))
            }
            "search" -> if (text.isEmpty()) no("What should I look for in the notes?") else use(c) { b ->
                val l = b.find(text); about(l.singleOrNull())
                ok(b.say(now, zone, l, "No note on this phone about $text. Notes made on the PC are kept there."))
            }
            "remove" -> remove(c, which, ::ok, ::no)
            else -> no("A note can be added, read, searched for or removed")
        }
    }

    private fun remove(c: Context, which: String, ok: (String) -> PhoneActions.Result, no: (String) -> PhoneActions.Result): PhoneActions.Result {
        val recent = about?.takeIf { System.currentTimeMillis() - it.second < 5 * 60_000 }?.first
        val found = use(c) { b -> when (which) {
            "", "that", "this", "it" -> (b.notes.firstOrNull { it.id == recent } ?: b.latest().firstOrNull()).let { listOfNotNull(it) }
            "last", "latest" -> b.latest()
            else -> b.find(which)
        } }
        if (found.isEmpty()) return no(if (which in setOf("", "that", "this", "it", "last", "latest")) "There are no notes on this phone" else "No note on this phone about $which")
        if (found.size > 1) return no("${found.size} notes match. Ask which: " + found.take(3).joinToString(" ") { NoteBook.line(it, 60) })
        val n = found[0]
        val maybe = use(c, change = true) { b -> (b.notes.firstOrNull { it.id == n.id } ?: n).let { now -> b.remove(n.id); if (now.sent) 2 else if (b.mayBeOnPc(now)) 1 else 0 } }
        about(null)
        return ok("Deleted ${if (maybe == 0) "the note" else "from this phone"}: ${NoteBook.line(n, 80)}" + when (maybe) {
            2 -> " The copy in your PC's notes is still there."
            1 -> " It may already be in your PC's notes too."
            else -> ""
        })
    }
}

/**
 * Which sentences are notes. Only the words around the note are looked at, plus enough of its beginning to tell a note
 * from a request that needs somebody to think: "write down what's on my screen" is not something to save as it stands.
 */
object NoteRules {
    private val FLAGS = setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL)
    private fun rx(p: String) = Regex(p, FLAGS)

    /** What a pause becomes in writing: a colon, a comma, a full stop, a dash or a new line. */
    private const val PAUSE = "(?:\\s*[:;,.…]+\\s+|\\s*:\\s*|\\s+-+\\s+|\\s*[–—]+\\s*|\\s*\\n\\s*)"
    private const val DO = "(?:take|make|write|add|create|save|keep|record|jot down|write down)"
    private const val NOTE = "(?:(?:a|an|another|this|one|my) )?(?:(?:quick|short|new|little|voice) )*note"
    private const val SELF = "(?: to (?:my ?)?self)?"

    // From the clearest to the least clear. The words of the note are the only group.
    private val PAUSED = listOf(rx("(?:$DO (?:me )?)?$NOTE$SELF(?: down)?(?:,? please)?$PAUSE(.+)"),
        rx("(?:(?:note|jot|write) (?:(?:this|that|it) )?down|note (?:this|that|it))(?:,? please)?$PAUSE(.+)"))
    private val THAT = listOf(rx("(?:$DO (?:me )?)?$NOTE$SELF(?: down)? (?:that says|saying that|saying|to say that|to say|that) (.+)"), rx("(?:jot|write) down that (.+)"))
    private val TO_SELF = rx("(?:$DO )?$NOTE to (?:my ?)?self (?:to )?(.+)")
    private val TO_DO = rx("(?:take|make) (?:me )?$NOTE to (?!(?:my|the|his|her|their|our|a|an|this|that|it|remind)\\b)(.+)")
    private val PLAIN = rx("(?:take|make) (?:me )?(?:a|another) (?:(?:quick|short|new|little|voice) )*note (.+)")
    private val DOWN = rx("(?:note|jot|write) down (.+)")

    // ── what is not a note ───────────────────────────────────────────────────

    private const val SPOKE = "(?:we|you|i|he|she|they)(?:'ve| have|'d| had)?(?: just| all)? (?:gave|sent|say|said|tell|told|mention\\w*|show\\w*|talk\\w*|discuss\\w*|spoke|agreed|read)"
    private const val SEEN = "(?:on|in|from|off) (?:my|the|this|that) (?:\\w+ )?(?:screen|page|photo|picture|image|screenshot|e?mail|message|text|chat|conversation|clipboard|notification|website|article|video|call)"
    /** "What we just talked about", "that": it stands for words that aren't here. */
    private val POINTS = rx("(?:what(?:ever|'s)?|everything|all|the (?:things?|stuff|points?|gist|summary)|a summary)\\b.*\\b(?:$SPOKE|$SEEN)\\b.*|(?:this|that|it|these|those|them|please)(?: down| please)?\\W*")
    /** "Note that down", "note that in Notion". */
    private val THAT_ONE = rx("(?:down|one|too|as well|somewhere|for (?:me|later|now)|(?:in|on|to) (?:my|the) (?:notes?|notebook|pc|computer|laptop|phone|google doc|calendar|\\w+ list))\\b.*|.* down\\W*")
    /** After "take a note" without a pause: more about the request than a note. */
    private val ABOUT = rx("(?:of|for|in|on|about|from|with|at|to|and|or|when|if|every|down|by|please|later|now|again|here|too|remind|app|taking|pad|book|card|file|doc|document|page|template|widget|shortcut)\\b.*")
    /** After "write down": a question, or something to be thought up or looked up. */
    private val ASKS = rx("(?:what|where|who|how|why|when|which|whatever|everything|all|it|this|that|these|those|them|for|in|on|to|of|from|some|something)\\b.*|.*\\b(?:$SPOKE|$SEEN)\\b.*")
    private val MADE_UP = rx("(?:[\\w']+ ){0,3}(?:ideas?|directions|summary|steps|list|recipe|translation|lyrics|reasons|options|questions|differences?|definition|instructions|address|location|ingredients)\\b.*")
    private val A_THING = rx("(?:the|my|a|an|our|his|her|their|your)\\b.*")
    /** A sentence of its own, or a number worth keeping. */
    private val SAYS = rx(".*(?:\\b(?:is|are|was|were|am|has|have|had|wants?|needs?|says?|said|should|must|will|would|can|can't|could|does|did|don't|doesn't|likes?|starts?|ends?|closes?|opens?|costs?|goes|got|means|asked|called|comes?|came|works?|moved|changed)\\b|\\b(?:it|that|he|she|there|i|we|they|you)'(?:s|re|ll|ve|m|d)\\b|\\d).*")

    private fun size(s: String) = s.split(Regex("\\s+")).count { it.isNotEmpty() }

    /** The words to keep, exactly as they were said, or null when [asWritten] isn't clearly a note. */
    private fun words(asWritten: String): String? {
        val s = asWritten.trim(); val plain = s.replace('’', '\'')         // one character for one, so the places still fit
        fun rest(r: Regex): String? = r.matchEntire(plain)?.groups?.get(1)?.let { s.substring(it.range.first).trim() }?.takeIf { t -> t.any { it.isLetterOrDigit() } }
        fun use(w: String, fits: Boolean): String? = w.takeIf { fits && !POINTS.matches(it.replace('’', '\'')) }
        PAUSED.firstNotNullOfOrNull { rest(it) }?.let { return use(it, true) }
        THAT.firstNotNullOfOrNull { rest(it) }?.let { return use(it, size(it) >= 3 && !THAT_ONE.matches(it)) }
        rest(TO_SELF)?.let { return use(it, size(it) >= 2) }
        rest(TO_DO)?.let { return use(it, size(it) >= 2 && !it[0].isUpperCase()) }                // "a note to Bob …" is a message
        rest(PLAIN)?.let { return use(it, size(it) >= 2 && !ABOUT.matches(it)) }
        rest(DOWN)?.let { return use(it, !ASKS.matches(it.replace('’', '\'')) && (SAYS.matches(it.replace('’', '\'')) || !(A_THING.matches(it) || MADE_UP.matches(it)))) }
        return null
    }

    // ── reading and deleting: matched whole, in lower case ───────────────────

    private val LAST = Regex("(?:(?:read|show|tell|give)(?: me)?(?: back| out)? |what(?:'s| is| was) )?(?:my|the) (?:last|latest|newest|most recent) note(?: (?:back|out|aloud|to me|back to me))?")
    private val ALL = Regex("(?:(?:read|show|check|list|tell)(?: me)?(?: back| out)?|what are|what(?:'s| is) in)(?: all)? (?:of )?(?:my |the )(?:(?:last|latest|recent|newest) )?(?:(?:few|two|three|voice) )?notes(?: (?:back|out|aloud|to me|back to me))?(?: (?:from |of |for )?(today|yesterday))?|(?:read|show me) (today|yesterday)'s notes")
    private val DID = Regex("what (?:did i note|have i noted)(?: down)?(?: (today|yesterday))?|what notes (?:did i|have i) (?:take|taken|make|made|write|written)(?: down)?(?: (today|yesterday))?")
    private val SEARCH = listOf(Regex("(?:search|look (?:in|through)|check) (?:my |the )notes (?:for|about) (.+)"), Regex("(?:find|read|show)(?: me)? (?:my |the |any )notes? (?:about|on|that mentions?) (.+)"),
        Regex("what did i note(?: down)? about (.+)"), Regex("(?:did i note(?: down)?|have i noted(?: down)?) (?:anything|something) (?:about|on) (.+)"), Regex("(?:do i have|have i got|is there) (?:a|any) notes? (?:about|on) (.+)"))
    private const val DROP = "(?:delete|remove|erase|scrap|scratch|discard|throw away|get rid of)"
    private val DROP_THIS = Regex("$DROP (?:that|this)(?: last)? note|$DROP (?:the|my) (last|latest|newest|most recent) note|$DROP the note")
    private val DROP_ABOUT = Regex("$DROP (?:the |my |that )note about (.+)")
    /** "…on my PC": those notes aren't here. */
    private val ELSEWHERE = Regex(".*\\b(?:on|in|from) (?:my |the )?(?:pc|computer|laptop|notion|google docs?)")

    /** [t]: the request in lower case without the politeness. [asWritten]: with its capitals, still with every word of the note. */
    fun rule(t: String, asWritten: String): CommandRules.Hit? {
        if (LAST.matches(t)) return hit("read", "last")
        (ALL.matchEntire(t) ?: DID.matchEntire(t))?.let { m -> return hit("read", m.groupValues.drop(1).firstOrNull { it.isNotEmpty() }.orEmpty()) }
        DROP_THIS.matchEntire(t)?.let { return hit("remove", if (it.groupValues[1].isEmpty()) "that" else "last") }
        DROP_ABOUT.matchEntire(t)?.let { return if (ELSEWHERE.matches(t)) null else hit("remove", it.groupValues[1]) }
        SEARCH.firstNotNullOfOrNull { it.matchEntire(t) }?.let { return if (ELSEWHERE.matches(t)) null else hit("search", it.groupValues[1]) }
        return words(asWritten)?.let { hit("add", it) }
    }

    private fun hit(action: String, text: String) = CommandRules.Hit("note", JSONObject().put("action", action).apply { if (text.isNotEmpty()) put("text", text) })
}
