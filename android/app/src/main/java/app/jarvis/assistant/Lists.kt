package app.jarvis.assistant

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/**
 * Shopping lists on the phone, shared with the PC's shopping_list. What is still to get, by list name, plus the
 * changes made here that no PC has heard yet (sent over the link like memory changes; see [PhoneMemory.message]).
 * No Android types.
 */
class ListBook(var lists: LinkedHashMap<String, ArrayList<String>> = LinkedHashMap(), var outbox: JSONArray = JSONArray(), var nextId: Int = 1) {

    private fun change(op: String, list: String, items: List<String>) {
        if (items.isEmpty()) return
        val c = JSONObject().put("id", nextId++).put("op", op).put("list", list).put("items", JSONArray(items))
        outbox.put(c); apply(c)
    }

    private fun apply(c: JSONObject) {
        val name = c.getString("list"); val a = c.getJSONArray("items"); val items = (0 until a.length()).map { a.getString(it) }
        val l = lists.getOrPut(name) { ArrayList() }
        if (c.getString("op") == "add") items.forEach { i -> if (l.none { key(it) == key(i) }) l += i }
        else l.removeAll { have -> items.any { key(it) == key(have) } }
        if (l.isEmpty()) lists.remove(name)
    }

    /** Adds what isn't there yet; returns what is new. */
    fun add(text: String, list: String): List<String> {
        val name = name(list); val have = lists[name].orEmpty().map { key(it) }
        val fresh = split(text).distinctBy { key(it) }.filter { key(it) !in have }
        change("add", name, fresh)
        return fresh
    }

    /** Takes off what was bought or isn't wanted; "all" empties the list. Returns the items that went. */
    fun off(text: String, list: String): List<String> {
        val name = name(list); val have = lists[name].orEmpty()
        val gone = if (text.trim().lowercase() in setOf("all", "everything", "all of it")) have.toList()
            else split(text).flatMap { w -> match(w, have) }.distinct()
        change("off", name, gone)
        return gone
    }

    private fun match(w: String, have: List<String>): List<String> {
        val k = key(w); if (k.isEmpty()) return emptyList()
        have.filter { key(it) == k }.takeIf { it.isNotEmpty() }?.let { return it }
        val some = have.filter { h -> k.split(" ").all { it in key(h).split(" ") } }
        return if (some.size == 1) some else emptyList()             // "milk" with two kinds of milk is not clear
    }

    fun say(list: String = ""): String {
        if (list.isBlank()) return if (lists.isEmpty()) "The shopping list is empty" else lists.entries.joinToString("\n") { "${title(it.key)}: ${it.value.joinToString(", ")}" }
        return lists[name(list)]?.let { "${title(name(list))}: ${it.joinToString(", ")}" } ?: "Nothing on the ${name(list)} list"
    }

    private fun title(s: String) = s.replaceFirstChar { it.uppercase() }

    /** The PC's lists, with what it hasn't heard yet put back on top. */
    fun replace(fresh: JSONObject) {
        lists = LinkedHashMap()
        fresh.keys().forEach { n -> fresh.optJSONArray(n)?.let { a -> if (a.length() > 0) lists[name(n)] = ArrayList((0 until a.length()).map { a.optString(it) }.filter { it.isNotBlank() }) } }
        for (i in 0 until outbox.length()) apply(outbox.getJSONObject(i))
    }

    fun acknowledged(id: Int) {
        val left = JSONArray()
        for (i in 0 until outbox.length()) outbox.getJSONObject(i).let { if (it.getInt("id") > id) left.put(it) }
        outbox = left
    }

    fun toJson(): String = JSONObject().put("lists", JSONObject().apply { lists.forEach { (k, v) -> put(k, JSONArray(v)) } }).put("outbox", outbox).put("next", nextId).toString()

    companion object {
        /** The PC's name for it (plugins/shopping_list.py). */
        const val DEFAULT = "groceries"

        fun name(s: String): String = s.trim().lowercase().replace(Regex("\\s*(shopping\\s*)?list$"), "").trim()
            .let { if (it in setOf("", "shopping", "grocery", "groceries", "food", "supermarket", "default")) DEFAULT else it }

        private val PAIRS = listOf("mac and cheese", "salt and vinegar", "fish and chips", "salt and pepper")

        fun split(text: String): List<String> {
            var s = text
            PAIRS.forEach { p -> s = s.replace(p, p.replace(" and ", "&&"), ignoreCase = true) }
            return s.split(Regex(",|;|\\n|\\s+&\\s+|\\band\\b|\\bplus\\b", RegexOption.IGNORE_CASE)).map { it.replace("&&", " and ").trim(' ', '.') }.filter { it.isNotEmpty() }.map { it.take(80) }.take(60)
        }

        /** "2 litres of Milk" and "milk" are the same thing to buy. */
        fun key(s: String): String = s.lowercase().replace(Regex("^(?:\\d+(?:\\.\\d+)?|some|more|a|an|the)\\s*(?:(?:kg|g|ml|l|litres?|liters?|packs?|packets?|bottles?|cans?|boxes|box|bags?|loaf|loaves|cartons?|dozen)\\b\\s*)?(?:of\\s+)?"), "")
            .replace(Regex("[^\\p{L}\\p{N}]+"), " ").trim().let { if (it.length > 3 && it.endsWith("s") && !it.endsWith("ss")) it.dropLast(1) else it }

        fun fromJson(s: String?): ListBook = try {
            val o = JSONObject(s ?: ""); val b = ListBook(LinkedHashMap(), o.getJSONArray("outbox"), o.getInt("next"))
            val l = o.getJSONObject("lists")
            l.keys().forEach { n -> b.lists[n] = ArrayList(l.getJSONArray(n).let { a -> (0 until a.length()).map { a.getString(it) } }) }
            b
        } catch (e: Exception) { ListBook() }
    }
}

object PhoneLists {
    private fun sp(c: Context) = c.applicationContext.getSharedPreferences("jarvis_life", Context.MODE_PRIVATE)
    @Synchronized fun <T> use(c: Context, change: Boolean = false, body: (ListBook) -> T): T {
        val b = ListBook.fromJson(sp(c).getString("lists", null))
        return body(b).also { if (change) sp(c).edit().putString("lists", b.toJson()).commit() }
    }
}
