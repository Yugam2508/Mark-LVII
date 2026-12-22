package app.jarvis.assistant

import org.json.JSONArray
import org.json.JSONObject

/**
 * What Jarvis knows about you, in the PC's own shape (memory/memory_manager.py): category → key → {value, updated}.
 *
 * The PC is where memory lives. The phone holds a copy, and what you tell it on its own is applied here at once
 * and kept in [outbox] until a PC says it has it. So taking a fresh copy ([replace]) is always safe: the PC's copy
 * plus everything it hasn't heard yet. The encrypted sync copy can be hours behind the PC, so what the PC already
 * has is kept in [heard] for two days as well, for [replaceFromCopy]. No Android types; [PhoneMemory] does the storing.
 */
class MemoryBook(var facts: JSONObject = JSONObject(), var outbox: JSONArray = JSONArray(), var nextId: Int = 1, var heard: JSONArray = JSONArray()) {

    fun remember(category: String, key: String, value: String, today: String): String {
        val cat = if (category in CATEGORIES) category else "notes"
        val k = key.trim().lowercase().replace(Regex("[^a-z0-9]+"), "_").trim('_').take(60).ifEmpty { "note" }
        change(JSONObject().put("op", "set").put("cat", cat).put("key", k).put("value", value.trim().take(MAX_VALUE)).put("updated", today))
        return k
    }

    /** Removes the entries whose key matches [what] in words; returns their names. */
    fun forget(what: String): List<String> {
        val want = words(what)
        if (want.isEmpty()) return emptyList()
        val hits = all().filter { e -> want.all { it in words(e.key) } }.ifEmpty { all().filter { e -> want.all { it in words(e.key + " " + e.value) } }.takeIf { it.size == 1 }.orEmpty() }
        hits.forEach { change(JSONObject().put("op", "del").put("cat", it.category).put("key", it.key)) }
        return hits.map { it.key.replace('_', ' ') }
    }

    private fun change(c: JSONObject) {
        c.put("id", nextId++).put("at", System.currentTimeMillis() / 1000)
        outbox.put(c)
        apply(c)
    }

    private fun apply(c: JSONObject) {
        val cat = c.getString("cat"); val key = c.getString("key")
        if (c.getString("op") == "del") { facts.optJSONObject(cat)?.remove(key); return }
        val box = facts.optJSONObject(cat) ?: JSONObject().also { facts.put(cat, it) }
        // Fields only the PC knows about stay as they are.
        val entry = box.optJSONObject(key) ?: JSONObject().also { box.put(key, it) }
        entry.put("value", c.getString("value")).put("updated", c.optString("updated")).put("source", "phone")
        if (c.has("at")) entry.put("at", c.getLong("at"))
    }

    /** A fresh copy from the PC, with what the PC hasn't heard yet put back on top. */
    fun replace(fresh: JSONObject) {
        facts = JSONObject(fresh.toString())
        // The PC is right about what it has heard; only what it kept exactly as told still needs guarding.
        heard = keep(heard) { c -> val v = valueIn(fresh, c); if (c.getString("op") == "del") v == null else v == c.optString("value") }
        for (i in 0 until outbox.length()) apply(outbox.getJSONObject(i))
    }

    /** The sync copy, which may be from before the last talk with the PC: told changes go back on top unless it has a newer value. */
    fun replaceFromCopy(copy: JSONObject, now: Long = System.currentTimeMillis()) {
        heard = keep(heard) { now / 1000 - it.optLong("at") < HEARD_S }
        facts = JSONObject(copy.toString())
        for (i in 0 until heard.length()) heard.getJSONObject(i).let { c ->
            val e = copy.optJSONObject(c.getString("cat"))?.optJSONObject(c.getString("key"))
            val newer = e != null && if (e.optLong("at") > 0) e.optLong("at") > c.optLong("at") else e.optString("updated") > day(c)
            if (!newer) apply(c)
        }
        for (i in 0 until outbox.length()) apply(outbox.getJSONObject(i))
    }

    private fun day(c: JSONObject) = c.optString("updated").ifEmpty { java.time.Instant.ofEpochSecond(c.optLong("at")).atZone(java.time.ZoneId.systemDefault()).toLocalDate().toString() }
    private fun valueIn(o: JSONObject, c: JSONObject): String? = o.optJSONObject(c.getString("cat"))?.opt(c.getString("key"))?.let { if (it is JSONObject) it.optString("value") else it.toString() }
    private fun keep(a: JSONArray, test: (JSONObject) -> Boolean) = JSONArray().also { out -> for (i in 0 until a.length()) a.getJSONObject(i).let { if (test(it)) out.put(it) } }

    /** The PC has everything up to change number [id]. */
    fun acknowledged(id: Int) {
        for (i in 0 until outbox.length()) outbox.getJSONObject(i).let { if (it.getInt("id") <= id) heard.put(it) }
        outbox = keep(outbox) { it.getInt("id") > id }
    }

    class Entry(val category: String, val key: String, val value: String, val updated: String)

    fun all(): List<Entry> = CATEGORIES.flatMap { cat ->
        val box = facts.optJSONObject(cat) ?: return@flatMap emptyList<Entry>()
        box.keys().asSequence().toList().mapNotNull { k ->
            val e = box.opt(k)
            val v = if (e is JSONObject) e.optString("value") else e?.toString().orEmpty()
            if (v.isBlank()) null else Entry(cat, k, v, (e as? JSONObject)?.optString("updated").orEmpty())
        }
    }

    fun recall(query: String, limit: Int = 8): List<Entry> {
        val want = words(query)
        if (want.isEmpty()) return all().sortedByDescending { it.updated }.take(limit)
        return all().map { e -> e to want.count { w -> words(e.key + " " + e.value + " " + e.category).any { it == w || (w.length > 3 && it.startsWith(w)) } } }
            .filter { it.second > 0 }.sortedWith(compareByDescending<Pair<Entry, Int>> { it.second }.thenByDescending { it.first.updated }).take(limit).map { it.first }
    }

    val userName: String get() = facts.optJSONObject("identity")?.opt("name").let { if (it is JSONObject) it.optString("value") else it?.toString().orEmpty() }.trim()

    /** The memory part of the instructions: the two core boxes and identity in full, then the newest facts, then a list of the rest. */
    fun forPrompt(budget: Int = 2500): String {
        val e = all()
        if (e.isEmpty()) return ""
        fun line(x: Entry) = "- ${x.key.replace('_', ' ')}: ${x.value}"
        val out = StringBuilder()
        fun box(cat: String, head: String) = e.filter { it.category == cat }.sortedBy { it.updated }.takeIf { it.isNotEmpty() }?.let { l ->
            out.append("[$head]\n").append(l.joinToString("\n") { line(it) }.take(1500)).append("\n\n") }
        box("core_self", "WHO YOU ARE: your standing character and rules")
        box("core_user", "THE ESSENTIALS ABOUT THIS PERSON: always keep these in mind")
        out.append("[WHAT YOU KNOW ABOUT THIS PERSON: use naturally, never recite]\n")
        e.filter { it.category == "identity" }.forEach { out.append(line(it)).append('\n') }
        var used = 0; val rest = ArrayList<String>()
        e.filter { it.category !in setOf("core_self", "core_user", "identity") }.sortedByDescending { it.updated }.forEach {
            val l = line(it)
            if (used + l.length <= budget) { out.append(l).append('\n'); used += l.length } else rest += it.key.replace('_', ' ') }
        if (rest.isNotEmpty()) out.append("You also know about these; look them up with recall: ").append(rest.joinToString(", ").take(700)).append('\n')
        return out.toString()
    }

    fun toJson(): String = JSONObject().put("facts", facts).put("outbox", outbox).put("next", nextId).put("heard", heard).toString()

    companion object {
        const val MAX_VALUE = 380
        private const val HEARD_S = 2 * 86_400L
        /** What may be shown or changed; the PC's bookkeeping (episodes, forgotten…) isn't among them. */
        val CATEGORIES = listOf("core_self", "core_user", "identity", "preferences", "projects", "relationships", "wishes", "notes")
        private val FILLER = setOf("the", "a", "an", "my", "is", "about", "what", "that", "of", "to", "and", "do", "you", "know", "me", "i")

        private fun words(s: String) = s.lowercase().split(Regex("[^\\p{L}\\p{N}]+")).filter { it.isNotEmpty() && it !in FILLER }.toSet()

        fun fromJson(s: String): MemoryBook = try {
            val o = JSONObject(s); MemoryBook(o.getJSONObject("facts"), o.getJSONArray("outbox"), o.getInt("next"), o.optJSONArray("heard") ?: JSONArray())
        } catch (e: Exception) { MemoryBook() }
    }
}
