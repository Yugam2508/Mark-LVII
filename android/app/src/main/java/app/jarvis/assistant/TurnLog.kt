package app.jarvis.assistant

import org.json.JSONArray
import org.json.JSONObject

/**
 * What was said while the phone was on its own: the lines no PC has had yet, and the last lines of the conversation.
 * Kept on the phone, because Android may end the app at any moment and neither must be lost then. No Android types.
 */
class TurnLog {
    class Line(val who: String, val text: String, val at: Long, val private: Boolean = false) {
        /** What the PC gets, which passes conversations on to your other computers. */
        fun toShare() = if (private) INSTEAD else text
    }

    private val lines = ArrayDeque<Line>()
    /** How many of the last [lines] the PC doesn't have. */
    private var unsent = 0

    /** [private]: it quotes your own notes, which stay on this phone. */
    fun add(who: String, text: String, at: Long, private: Boolean = false) {
        lines.addLast(Line(who, text.take(1500), at, private)); unsent++
        while (lines.size > KEEP) lines.removeFirst()
        unsent = minOf(unsent, lines.size)
    }

    fun unsent(): List<Line> = lines.takeLast(unsent)

    /** The PC has the oldest [n] of the lines it was missing. */
    fun sent(n: Int) { unsent = (unsent - n).coerceIn(0, lines.size) }

    /** The conversation so far, when it is recent enough to go on with. */
    fun recent(n: Int, now: Long): List<Pair<String, String>> = if (lines.isEmpty() || now - lines.last().at > FRESH_MS) emptyList() else
        lines.filter { now - it.at < 2 * FRESH_MS }.takeLast(n).map { it.who to it.text }

    fun toJson(): String = JSONObject().put("unsent", unsent).put("lines", JSONArray().apply {
        lines.forEach { put(JSONObject().put("who", it.who).put("text", it.text).put("at", it.at).apply { if (it.private) put("private", true) }) } }).toString()

    companion object {
        const val KEEP = 40
        /** The same words as core/private_talk.py. */
        const val INSTEAD = "(answered from the user's own files; not kept outside that phone)"
        const val FRESH_MS = 30 * 60_000L

        fun fromJson(s: String): TurnLog = TurnLog().apply {
            try {
                val o = JSONObject(s); val a = o.getJSONArray("lines")
                for (i in 0 until a.length()) a.getJSONObject(i).let { lines.addLast(Line(it.getString("who"), it.getString("text"), it.getLong("at"), it.optBoolean("private"))) }
                unsent = o.getInt("unsent").coerceIn(0, lines.size)
            } catch (e: Exception) { lines.clear(); unsent = 0 }
        }
    }
}
