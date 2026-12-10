package app.jarvis.assistant

import org.json.JSONArray
import org.json.JSONObject

/**
 * The notification digest: everything that piled up on the phone since the last digest, folded by app
 * ("WhatsApp ×7 · Mum, Ravi +2"), with missed calls and messages that can be answered pulled to the top.
 * Plain JVM (tested); [DigestNote] shows it, and the PC can ask for it (notification_digest).
 */
object Digest {
    class Item(val app: String, val title: String, val text: String, val time: Long, val category: String,
               val count: Int = 1, val canReply: Boolean = false)

    data class Group(val app: String, val count: Int, val people: List<String>, val latest: String, val canReply: Boolean)

    data class Summary(val total: Int, val calls: Int, val groups: List<Group>) {
        val empty: Boolean get() = total == 0
    }

    private val CALL = setOf("call", "missed_call")

    /** The person in a title such as "Mum in Family group" or "Ravi (2 messages)". */
    fun person(title: String): String =
        title.substringBefore(" in ").replace(Regex("\\s*\\(\\d+ (new )?messages?\\)$"), "").replace(Regex(":\\s*$"), "").trim()

    fun build(items: List<Item>, since: Long): Summary {
        val fresh = items.filter { it.time >= since }
        val calls = fresh.filter { it.category in CALL }.sumOf { it.count.coerceAtLeast(1) }
        val groups = fresh.groupBy { it.app }.map { (app, list) ->
            val byNewest = list.sortedByDescending { it.time }
            Group(app, list.sumOf { it.count.coerceAtLeast(1) },
                byNewest.map { person(it.title) }.filter { it.isNotBlank() }.distinct(),
                byNewest.first().let { (if (it.title.isNotBlank()) person(it.title) + ": " else "") + it.text }.take(120),
                list.any { it.canReply })
        }.sortedWith(compareByDescending<Group> { it.canReply }.thenByDescending { it.count })
        return Summary(fresh.sumOf { it.count.coerceAtLeast(1) }, calls, groups)
    }

    /** "12 alerts · 4 apps · 1 missed call". */
    fun headline(s: Summary): String {
        if (s.empty) return "All clear · nothing new"
        val parts = mutableListOf("${s.total} alert${if (s.total == 1) "" else "s"}", "${s.groups.size} app${if (s.groups.size == 1) "" else "s"}")
        if (s.calls > 0) parts += "${s.calls} call${if (s.calls == 1) "" else "s"}"
        return parts.joinToString(" · ")
    }

    /** One line per app, the busiest (and answerable) first. */
    fun lines(s: Summary, max: Int = 6): List<String> {
        val out = s.groups.take(max).map { g ->
            val who = when {
                g.people.isEmpty() -> ""
                g.people.size <= 2 -> " · " + g.people.joinToString(", ")
                else -> " · " + g.people.take(2).joinToString(", ") + " +${g.people.size - 2}"
            }
            "${g.app} ×${g.count}$who"
        }.toMutableList()
        if (s.groups.size > max) out += "+${s.groups.size - max} more apps"
        return out
    }

    fun toJson(s: Summary): JSONObject = JSONObject().put("headline", headline(s)).put("total", s.total).put("calls", s.calls)
        .put("apps", JSONArray().apply {
            s.groups.forEach { g ->
                put(JSONObject().put("app", g.app).put("count", g.count).put("people", JSONArray(g.people.take(6)))
                    .put("latest", g.latest).put("can_reply", g.canReply))
            }
        })
}
