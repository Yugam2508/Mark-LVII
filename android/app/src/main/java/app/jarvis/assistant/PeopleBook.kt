package app.jarvis.assistant

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.math.BigDecimal
import java.time.LocalDate
import java.time.MonthDay
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import java.util.Locale

/**
 * The people in the user's life, on the phone: promises both ways, birthdays, gift ideas, catch-ups and loans, one record
 * each in the PC's own shape (memory/people.py), and what was last said about them. [card] works out the same answer as
 * the PC's card(); both run core/people_cases.json, so change them together.
 *
 * Like [MemoryBook], changes made here wait in [outbox] until a PC that knows about this says it has them, and stay in
 * [heard] for two days, because the encrypted sync copy can be older than the last talk with a PC. No Android types.
 */
class PeopleBook(var records: JSONObject = JSONObject(), var lines: JSONArray = JSONArray(), var open: JSONArray = JSONArray(),
                 var outbox: JSONArray = JSONArray(), var nextId: Int = 1, var heard: JSONArray = JSONArray(), var linesAt: Long = 0) {

    // ── changes ──────────────────────────────────────────────────────────────

    private fun change(c: JSONObject) {
        c.put("id", nextId++).put("at", System.currentTimeMillis() / 1000)
        outbox.put(c)
        apply(c)
    }

    private fun set(key: String, new: JSONObject) {
        val was = records.optJSONObject(key)
        if (was != null && dump(was) == dump(new)) return
        change(JSONObject().put("op", "set").put("key", key).put("was", was?.let { JSONObject(it.toString()) } ?: JSONObject.NULL).put("data", new))
    }

    private fun add(kind: String, rec: JSONObject): JSONObject {
        val id = java.util.UUID.randomUUID().toString().take(8)
        set("$kind:$id", rec.put("id", id))
        return rec
    }

    private fun apply(c: JSONObject) {
        when (c.optString("op")) {
            "del" -> records.remove(c.getString("key"))
            "forget" -> wipe(c.getString("name"))
            "set" -> {
                val key = c.getString("key"); val now = records.optJSONObject(key); val was = c.optJSONObject("was"); val new = c.getJSONObject("data")
                if (now == null) { if (was == null) records.put(key, JSONObject(new.toString())); return }         // removed on a PC meanwhile: it stays so
                patch(now, was ?: JSONObject(), new)
            }
        }
    }

    /** What changed from [was] to [new], done to the record as it is [now]: a note a PC added in between stays. */
    private fun patch(now: JSONObject, was: JSONObject, new: JSONObject) {
        for (f in (was.keys().asSequence() + new.keys().asSequence()).toSet()) {
            if (dump(was.opt(f)) == dump(new.opt(f))) continue
            when {
                f == "notes" && (new.opt(f) is JSONArray || was.opt(f) is JSONArray) -> {
                    val old = was.optJSONArray(f).objects().map(::dump); val mine = new.optJSONArray(f).objects()
                    val all = now.optJSONArray(f).objects().filter { dump(it) !in old || mine.any { m -> dump(m) == dump(it) } } + mine.filter { dump(it) !in old }
                    now.put(f, JSONArray(all.distinctBy(::dump).sortedBy { it.optString("date") }.takeLast(MAX_NOTES)))
                }
                f == "last" -> now.put(f, maxOf(now.optString(f), new.optString(f)))
                new.isNull(f) && !new.has(f) -> now.remove(f)
                else -> now.put(f, new.get(f))
            }
        }
    }

    /** Fresh from a PC, with what it hasn't heard yet put back on top. */
    fun replace(fresh: JSONObject, now: Long = System.currentTimeMillis()) {
        records = JSONObject((fresh.optJSONObject("records") ?: JSONObject()).toString())
        lines = fresh.optJSONArray("lines") ?: JSONArray(); open = fresh.optJSONArray("open") ?: JSONArray(); linesAt = now / 1000
        // What a PC has changed again since needs no guarding against an old copy.
        heard = keep(heard) { c -> val r = records.optJSONObject(c.optString("key"))
            when (c.optString("op")) { "set" -> r != null && c.getJSONObject("data").let { d -> d.keys().asSequence().all { it == "notes" || dump(d.opt(it)) == dump(r.opt(it)) } }
                "del" -> r == null; else -> true } }
        again(outbox)
    }

    /** From the encrypted sync copy ([memory] is all of it), which may be from before the last talk with a PC. */
    fun replaceFromCopy(memory: JSONObject, now: Long = System.currentTimeMillis()) {
        heard = keep(heard) { now / 1000 - it.optLong("at") < HEARD_S }
        val box = memory.optJSONObject("people") ?: JSONObject()
        // While one of the PCs isn't up to date the lists are still files there, and the copy knows nothing about them.
        if (box.keys().asSequence().any { !it.startsWith("ready:") }) {
            records = JSONObject()
            box.keys().asSequence().filter { it.substringBefore(':') in KINDS && !it.endsWith(":_") }.forEach { k -> box.optJSONObject(k)?.optJSONObject("data")?.let { records.put(k, JSONObject(it.toString())) } }
            again(keep(heard) { c -> c.optString("op") == "forget" || (box.optJSONObject(c.optString("key"))?.optLong("at") ?: 0) <= c.optLong("at") })
        }
        // What a PC told the phone goes when something was forgotten since: it could be about that.
        val stones = memory.optJSONObject("forgotten")
        val forgot = stones?.keys()?.asSequence()?.any { (stones.optJSONObject(it)?.optLong("at") ?: 0) >= linesAt } == true
        val names = known() + relations(memory).keys
        val said = memory.optJSONObject("episodes").let { e -> e?.keys()?.asSequence()?.mapNotNull { k -> e.optJSONObject(k)?.let { it.optString("day").ifEmpty { k.take(10) } to it } }?.toList().orEmpty() }
            .flatMap { (day, e) -> e.optJSONArray("highlights").strings().filter { !it.endsWith("?") }.map { JSONObject().put("date", day).put("text", "you said: $it") } }
        lines = JSONArray(((if (forgot) emptyList() else lines.objects()) + said).filter { l -> names.any { has(it, l.optString("text")) } }
            .distinctBy(::dump).sortedByDescending { it.optString("date") }.take(200))
        memory.optJSONObject("followups")?.let { f -> open = JSONArray(f.keys().asSequence().mapNotNull { f.optJSONObject(it) }.filter { it.optString("status") == "open" }.toList()) }
        again(outbox)
    }

    private fun again(a: JSONArray) = a.objects().forEach { apply(it) }

    fun acknowledged(id: Int, now: Long = System.currentTimeMillis()) {
        heard = keep(heard) { now / 1000 - it.optLong("at") < HEARD_S }
        outbox.objects().filter { it.getInt("id") <= id }.forEach { heard.put(it) }
        outbox = keep(outbox) { it.getInt("id") > id }
    }

    // ── who ──────────────────────────────────────────────────────────────────

    private fun rows(kind: String): List<Pair<String, JSONObject>> = records.keys().asSequence().filter { it.startsWith("$kind:") }.toList().sorted().mapNotNull { k -> records.optJSONObject(k)?.let { k to it } }
        .sortedBy { (_, r) -> r.optString("made").ifEmpty { r.optString("added") }.ifEmpty { r.optString("date") } }

    private fun who(key: String, r: JSONObject) = r.optString(KINDS[key.substringBefore(':')] ?: "")

    private fun known(): List<String> = records.keys().asSequence().toList().map { who(it, records.getJSONObject(it)) }.distinct().filter { name(it).isNotEmpty() }
        .sortedWith(compareBy({ -name(it).size }, { it }))

    /** The different people [n] could be: more than one means ask. */
    fun which(n: String): List<String> = ArrayList<String>().apply { known().forEach { k -> if (same(k, n) && none { same(k, it) }) add(k) } }

    // ── one person ───────────────────────────────────────────────────────────

    class Card(var name: String, val which: List<String> = emptyList(), val how: MutableList<String> = ArrayList(), val know: MutableList<String> = ArrayList(),
               val last: MutableList<String> = ArrayList(), val yours: MutableList<String> = ArrayList(), val theirs: MutableList<String> = ArrayList(),
               val dates: MutableList<String> = ArrayList(), val gifts: MutableList<String> = ArrayList()) {
        private val heads get() = listOf("How you know them" to how, "Last talked about" to last, "You promised or owe" to yours, "They promised or owe you" to theirs,
            "Dates" to dates, "Gift ideas" to gifts, "Also known" to know)
        val empty get() = heads.all { it.second.isEmpty() }
        val text get() = heads.filter { it.second.isNotEmpty() }.joinToString("\n") { (h, l) -> "$h:\n" + l.joinToString("\n") { "  $it" } }
    }

    /** Everything known about one person; [facts] is what [MemoryBook] holds. */
    fun card(asked: String, facts: JSONObject, today: LocalDate): Card {
        if (name(asked).isEmpty()) return Card(asked.trim())
        val found = which(asked)
        if (found.size > 1) return Card(asked.trim(), found)
        val out = Card(asked.trim()); val names = aliases(asked, facts).toMutableList()
        if (found.isNotEmpty() && name(found[0]).size >= name(asked).size) { out.name = found[0]; names += found[0] }
        names.removeAll { name(it).isEmpty() }
        fun theirs(label: String) = names.any { same(label, it) }
        val firsts = names.map { name(it)[0] }.toSet()

        for (cat in MemoryBook.CATEGORIES + "relations") {
            if (cat.startsWith("core_")) continue
            val box = facts.optJSONObject(cat) ?: continue
            for (k in box.keys().asSequence().toList().sorted()) {
                val v = value(box.opt(k)); val t = tokens(k); val pretty = k.replace('_', ' ').trim()
                if (v.isEmpty() || Names.isWord(cat, k)) continue                     // how the name is said isn't about them
                if (cat == "relations") { if (names.any { has(it, v) }) out.how += v.replace(" | ", " ") }
                else if (cat == "relationships" && t.isNotEmpty() && t[0] in firsts) (if (t.size == 1 || t.last() in WHO_KEY) out.how else out.know).add(v)
                else if (cat == "relationships" && t.isNotEmpty() && t.last() in WHO_KEY && names.none { !KIN.containsAll(name(it)) && has(it, v) }) continue   // who somebody else is
                else if (names.any { has(it, "$pretty $v") }) out.know += "$pretty: $v"
            }
        }
        val talked = ArrayList<Pair<String, String>>(); val due = ArrayList<String>()
        for ((_, p) in rows("touch")) {
            if (!theirs(p.optString("name"))) continue
            if (p.optString("about").isNotEmpty()) out.how += p.optString("about")
            p.optJSONArray("notes").objects().takeLast(3).forEach { talked += it.optString("date") to "you caught up: ${it.optString("text")}" }
            val last = p.optString("last")
            if (last.isNotEmpty() && talked.none { it.first == last }) talked += last to "you caught up"
            if (overdue(p, today) >= 1) due += "You wanted to keep in touch ${every(p.optInt("every", EVERY))}, and it's time"
        }
        lines.objects().filter { l -> names.any { has(it, l.optString("text")) } }.forEach { talked += it.optString("date") to it.optString("text") }
        talked.sortByDescending { it.first }
        out.last += talked.distinct().take(5).map { (d, t) -> "$d (${ago(d, today)}): $t" } + due

        for ((_, p) in rows("promise")) if (p.optString("closed").isEmpty() && theirs(p.optString("who"))) (if (p.optString("dir") == "mine") out.yours else out.theirs).add(promise(p, today))
        open.objects().filter { f -> names.any { has(it, f.optString("value") + " " + f.optString("line")) } }.forEach { out.yours += "${it.optString("value")} (you said so ${ago(it.optString("said"), today)})" }
        loans(::theirs, today).forEach { (mine, l) -> (if (mine) out.yours else out.theirs).add(l) }
        for ((_, r) in rows("date").filter { theirs(it.second.optString("person")) }.sortedBy { next(it.second, today) }) {
            out.dates += date(r, today)
            if (r.optString("notes").isNotEmpty()) out.know += r.optString("notes")
        }
        for ((_, g) in rows("gift")) if (theirs(g.optString("person")))
            out.gifts += if (g.optString("given").isEmpty()) g.optString("idea") else "already given: ${g.optString("idea")} (${g.optString("given")})"
        listOf(out.how, out.know, out.yours, out.theirs).forEach { l -> val d = l.distinct().take(8); l.clear(); l += d }
        return out
    }

    /** (is it the user who owes, the line) for money and things that are still out. */
    private fun loans(theirs: (String) -> Boolean, today: LocalDate): List<Pair<Boolean, String>> {
        val still = rows("lent").map { it.second }.filter { it.optString("settled").isEmpty() && theirs(it.optString("person")) }
        val money = java.util.TreeMap<String, Triple<String, String, BigDecimal>>()
        still.filter { it.optDouble("amount", 0.0) != 0.0 }.forEach { i ->
            val p = i.optString("person"); val cur = i.optString("currency"); val a = BigDecimal(i.get("amount").toString()).let { if (i.optString("dir") == "out") it else it.negate() }
            money.merge("$p\u0000$cur", Triple(p, cur, a)) { x, y -> Triple(p, cur, x.third + y.third) } }
        return money.values.filter { it.third.signum() != 0 }.map { (p, cur, v) ->
            val n = v.abs().stripTrailingZeros().toPlainString(); val m = if (cur.length == 1) cur + n else if (cur.isEmpty()) n else "$n $cur"
            if (v.signum() > 0) false to "$p owes you $m" else true to "You owe $p $m"
        } + still.filter { it.optString("thing").isNotEmpty() && it.optDouble("amount", 0.0) == 0.0 }.map { i ->
            val days = try { ChronoUnit.DAYS.between(LocalDate.parse(i.optString("date")), today) } catch (e: Exception) { 0 }
            val age = if (days >= 7) ", $days days" else ""
            if (i.optString("dir") == "out") false to "${i.optString("person")} has your ${i.optString("thing")}$age" else true to "You have ${i.optString("person")}'s ${i.optString("thing")}$age"
        }
    }

    /** What is coming up with people: dates within [days], promises still open, and who it's time to call. */
    fun overview(today: LocalDate, days: Long = 30): String {
        val out = ArrayList<String>()
        rows("date").map { it.second }.filter { next(it, today) <= today.plusDays(days) }.sortedBy { next(it, today) }.takeIf { it.isNotEmpty() }?.let { l -> out += "Dates:\n" + l.joinToString("\n") { "  " + date(it, today) } }
        val p = rows("promise").map { it.second }.filter { it.optString("closed").isEmpty() }.sortedBy { it.optString("by").ifEmpty { "9999" } }
        p.filter { it.optString("dir") == "mine" }.takeIf { it.isNotEmpty() }?.let { l -> out += "You promised:\n" + l.joinToString("\n") { "  ${it.optString("who")}: ${promise(it, today)}" } }
        p.filter { it.optString("dir") != "mine" }.takeIf { it.isNotEmpty() }?.let { l -> out += "Promised to you:\n" + l.joinToString("\n") { "  ${it.optString("who")}: ${promise(it, today)}" } }
        loans({ true }, today).takeIf { it.isNotEmpty() }?.let { l -> out += "Lent and owed:\n" + l.joinToString("\n") { "  " + it.second } }
        rows("touch").map { it.second }.filter { overdue(it, today) >= 1 }.sortedByDescending { overdue(it, today) }.take(5).takeIf { it.isNotEmpty() }
            ?.let { l -> out += "Time to catch up with: " + l.joinToString(", ") { it.optString("name") } }
        return out.joinToString("\n")
    }

    /** For "what's my day": birthdays within a week, and promises due by [day]. */
    fun forDay(day: LocalDate, today: LocalDate): List<String> =
        rows("date").map { it.second }.filter { next(it, day).let { n -> n == day || (day == today && n <= today.plusDays(7)) } }.sortedBy { next(it, day) }.map { date(it, today) } +
            rows("promise").map { it.second }.filter { it.optString("closed").isEmpty() && it.optString("dir") == "mine" && it.optString("by").let { b -> b.isNotEmpty() && b <= day.toString() } }
                .map { "You promised ${it.optString("who")}: ${promise(it, today)}" }

    // ── what the user tells ──────────────────────────────────────────────────

    fun promise(who: String, what: String, by: LocalDate?, mine: Boolean, today: LocalDate): String {
        val r = add("promise", JSONObject().put("dir", if (mine) "mine" else "theirs").put("who", who).put("what", what).put("made", today.toString()).apply { if (by != null) put("by", by.toString()) })
        return (if (mine) "You promised $who: " else "$who promised you: ") + promise(r, today)
    }

    /** The open promises this could mean. */
    fun promises(who: String, what: String): List<Pair<String, String>> {
        val want = tokens(what).filter { it.length > 2 }
        val all = rows("promise").filter { (_, p) -> p.optString("closed").isEmpty() && (who.isBlank() || same(p.optString("who"), who)) }
        val best = all.map { it to want.count { w -> w in tokens(it.second.optString("what")) } }
        val top = best.maxOfOrNull { it.second } ?: 0
        return (if (want.isEmpty()) all else if (top == 0) emptyList() else best.filter { it.second == top }.map { it.first }).map { (k, p) -> k to "${p.optString("who")}: ${p.optString("what")}" }
    }

    fun close(key: String, kept: Boolean, today: LocalDate) = set(key, copy(key).put("closed", today.toString()).put("result", if (kept) "kept" else "dropped"))

    fun date(who: String, occasion: String, on: MonthDay, year: Int?, notes: String, today: LocalDate): String {
        val occ = occasion.trim().lowercase().let { if (it.isEmpty() || it == "bday") "birthday" else it.take(60) }
        val old = rows("date").firstOrNull { (_, r) -> r.optString("person").equals(who, true) && r.optString("occasion", "birthday") == occ }
        val r = if (old != null) copy(old.first) else JSONObject().put("person", who).put("occasion", occ)
        r.put("date", "%02d-%02d".format(on.monthValue, on.dayOfMonth))
        if (year != null) r.put("year", year)
        val had = r.optString("notes")
        if (notes.isNotBlank() && !had.contains(notes, true)) r.put("notes", if (had.isEmpty()) notes else "$had; $notes")
        if (old != null) set(old.first, r) else add("date", r)
        return date(r, today)
    }

    /** An idea for a gift, or one that was [given] now. Returns the idea as it is kept. */
    fun gift(who: String, idea: String, given: Boolean, today: LocalDate): String {
        fun long(s: String) = Regex("\\w{3,}").findAll(s.lowercase()).map { it.value }.toSet()
        val theirs = rows("gift").filter { same(it.second.optString("person"), who) }
        val old = theirs.firstOrNull { it.second.optString("idea").equals(idea, true) }
            ?: theirs.firstOrNull { given && it.second.optString("given").isEmpty() && long(it.second.optString("idea")).any { w -> w in long(idea) } }
        if (old == null) add("gift", JSONObject().put("person", who).put("idea", idea).put("made", today.toString()).apply { if (given) put("given", today.toString()) })
        else if (given) set(old.first, copy(old.first).put("given", today.toString()))
        return old?.second?.optString("idea") ?: idea
    }

    private fun touch(who: String) = rows("touch").firstOrNull { it.second.optString("name").equals(who, true) }?.first

    /** They talked or met on [day]. Someone who isn't on the keep-in-touch list is kept with the note, without a rhythm. */
    fun talked(who: String, day: LocalDate, note: String, today: LocalDate) {
        val key = touch(who) ?: "touch:${who.lowercase()}"
        val r = if (records.has(key)) copy(key) else JSONObject().put("name", who).put("added", today.toString()).put("notes", JSONArray()).put("every", 0)
        if (day.toString() > r.optString("last")) r.put("last", day.toString())
        r.remove("snooze_until")
        if (note.isNotBlank()) r.put("notes", JSONArray(r.optJSONArray("notes").objects() + JSONObject().put("date", day.toString()).put("text", note)))
        set(key, r)
    }

    fun keepInTouch(who: String, days: Int, about: String, today: LocalDate): String {
        val key = touch(who) ?: "touch:${who.lowercase()}"
        val r = if (records.has(key)) copy(key) else JSONObject().put("name", who).put("added", today.toString()).put("notes", JSONArray())
        r.put("every", days)
        if (about.isNotBlank()) r.put("about", about)
        set(key, r)
        return every(days)
    }

    private fun copy(key: String) = JSONObject(records.getJSONObject(key).toString())

    // ── forgetting ───────────────────────────────────────────────────────────

    /** How many records are about them or mention them. */
    fun mentions(n: String): Int = records.keys().asSequence().count { about(n, records.getJSONObject(it)) }

    private fun about(n: String, r: JSONObject): Boolean = r.keys().asSequence().any { f -> r.opt(f).let { v -> if (v is JSONArray) v.objects().any { has(n, it.optString("text")) } else v is String && has(n, v) } }

    private fun wipe(n: String) {
        for (k in records.keys().asSequence().toList()) {
            val r = records.getJSONObject(k)
            if (!about(n, r)) continue
            // Somebody else's catch-up in which the name came up: only that note goes.
            val notes = r.optJSONArray("notes")
            if (notes != null && !has(n, who(k, r)) && !has(n, r.optString("about"))) r.put("notes", JSONArray(notes.objects().filter { !has(n, it.optString("text")) }))
            else records.remove(k)
        }
        lines = JSONArray(lines.objects().filter { !has(n, it.optString("text")) })
        open = JSONArray(open.objects().filter { !has(n, it.optString("value") + " " + it.optString("line")) })
    }

    /** Everything about them, here now and on the PCs when one hears of it. Changes about them that still waited go too. */
    fun forget(n: String) {
        fun of(c: JSONObject) = has(n, c.optString("name")) || c.optJSONObject("data")?.let { about(n, it) } == true || c.optJSONObject("was")?.let { about(n, it) } == true
        outbox = keep(outbox) { !of(it) }; heard = keep(heard) { !of(it) }
        change(JSONObject().put("op", "forget").put("name", n))
    }

    fun toJson(): String = JSONObject().put("records", records).put("lines", lines).put("open", open).put("outbox", outbox).put("next", nextId).put("heard", heard).put("lines_at", linesAt).toString()

    companion object {
        /** Kind of record → the field that names the person (FILES in memory/people.py). */
        private val KINDS = mapOf("touch" to "name", "date" to "person", "promise" to "who", "gift" to "person", "lent" to "person")
        private const val EVERY = 30
        private const val MAX_NOTES = 30
        private const val HEARD_S = 2 * 86_400L
        private val WHO_KEY = setOf("relation", "relationship", "who", "is")
        private val TITLES = setOf("prof", "professor", "dr", "doctor", "mr", "mrs", "ms", "miss", "sir", "madam", "uncle", "aunty", "auntie")
        private val KIN = setOf("mother", "father", "sister", "brother", "wife", "husband", "partner", "girlfriend", "boyfriend", "son", "daughter", "cousin", "aunt", "uncle",
            "grandmother", "grandfather", "boss", "supervisor", "roommate", "flatmate", "dog", "cat")
        private val SPELLING = mapOf("mum" to "mother", "mom" to "mother", "dad" to "father")

        fun fromJson(s: String?): PeopleBook = try {
            val o = JSONObject(s ?: "")
            PeopleBook(o.getJSONObject("records"), o.getJSONArray("lines"), o.getJSONArray("open"), o.getJSONArray("outbox"), o.getInt("next"), o.getJSONArray("heard"), o.optLong("lines_at"))
        } catch (e: org.json.JSONException) { PeopleBook() }

        private fun JSONArray?.objects(): List<JSONObject> = if (this == null) emptyList() else (0 until length()).mapNotNull { optJSONObject(it) }
        private fun JSONArray?.strings(): List<String> = if (this == null) emptyList() else (0 until length()).map { optString(it) }
        private fun keep(a: JSONArray, test: (JSONObject) -> Boolean) = JSONArray(a.objects().filter(test))

        /** One text for one content, whatever the order of the fields. */
        private fun dump(v: Any?): String = when (v) {
            null, JSONObject.NULL -> "null"
            is JSONObject -> v.keys().asSequence().toList().sorted().joinToString(",", "{", "}") { "$it:${dump(v.opt(it))}" }
            is JSONArray -> (0 until v.length()).joinToString(",", "[", "]") { dump(v.opt(it)) }
            else -> v.toString()
        }

        private fun value(e: Any?): String = if (e is JSONObject) e.optString("value") else if (e == null || e == JSONObject.NULL) "" else e.toString()

        fun tokens(s: String): List<String> = Regex("[\\p{L}\\p{N}]+").findAll(s.lowercase()).map { m -> SPELLING[m.value] ?: m.value.let { w ->
            val one = if (w.length > 4 && w.endsWith("ies")) w.dropLast(3) + "y" else if (w.length > 3 && w.endsWith("s") && !Regex(".*(ss|us|is)$").matches(w)) w.dropLast(1) else w
            SPELLING[one] ?: one } }.toList()

        private fun name(s: String): List<String> {
            val w = tokens(s.replace(Regex("['’]s\\b"), "")).filter { it !in setOf("my", "the", "our") }
            return w.filter { it !in TITLES }.ifEmpty { w }
        }

        /** "Priya" and "Priya Shah" can be one person, "Priya Shah" and "Priya Nair" can't. */
        fun same(a: String, b: String): Boolean {
            val x = name(a).toSet(); val y = name(b).toSet()
            return x.isNotEmpty() && y.isNotEmpty() && (y.containsAll(x) || x.containsAll(y))
        }

        /** Does [text] name them? */
        fun has(n: String, text: String): Boolean {
            val want = name(n); val have = tokens(text)
            return want.isNotEmpty() && (0..have.size - want.size).any { have.subList(it, it + want.size) == want }
        }

        /** First name → "older sister", from relationships/<name>_relation. */
        private fun relations(facts: JSONObject): Map<String, String> {
            val box = facts.optJSONObject("relationships") ?: return emptyMap()
            val out = LinkedHashMap<String, String>()
            box.keys().asSequence().toList().sorted().forEach { k -> val t = tokens(k); val v = value(box.opt(k))
                if (t.isNotEmpty() && (t.size == 1 || t.last() in WHO_KEY) && v.isNotEmpty()) out.putIfAbsent(t[0], v) }
            return out
        }

        /** "My sister" is Ayse, and Ayse is "my sister". */
        private fun aliases(n: String, facts: JSONObject): List<String> {
            val asked = name(n); val out = arrayListOf(n)
            for ((who, relation) in relations(facts)) {
                val words = tokens(relation).toSet(); val kin = words.filter { it in KIN }
                if (words.size > 4 || kin.size != 1) continue
                if (asked.first() == who) out += kin else if (asked == kin) out += who
            }
            return out
        }

        private fun ago(day: String, today: LocalDate): String {
            val d = try { LocalDate.parse(day) } catch (e: Exception) { return day }
            val n = ChronoUnit.DAYS.between(d, today)
            return when { n <= 0 -> "today"; n == 1L -> "yesterday"; n < 7 -> d.format(DateTimeFormatter.ofPattern("'on' EEEE", Locale.ENGLISH)); else -> d.format(DateTimeFormatter.ofPattern("'on' d MMM", Locale.ENGLISH)) }
        }

        private fun promise(p: JSONObject, today: LocalDate): String {
            val by = try { LocalDate.parse(p.optString("by")) } catch (e: Exception) { return p.optString("what") }
            val n = ChronoUnit.DAYS.between(today, by)
            return p.optString("what") + when { n == 0L -> " (today)"; n == 1L -> " (tomorrow)"; n > 1 -> " (in $n days)"; else -> " (${-n} days late)" }
        }

        private fun next(r: JSONObject, today: LocalDate): LocalDate {
            val (m, d) = r.optString("date").split("-").mapNotNull { it.toIntOrNull() }.takeIf { it.size == 2 && it[0] in 1..12 && it[1] in 1..31 } ?: listOf(1, 1)
            val md = try { MonthDay.of(m, d) } catch (e: Exception) { MonthDay.of(m, 28) }
            return md.atYear(today.year).let { if (it >= today) it else md.atYear(today.year + 1) }
        }

        private fun date(r: JSONObject, today: LocalDate): String {
            val at = next(r, today); val days = ChronoUnit.DAYS.between(today, at); val occ = r.optString("occasion").ifEmpty { "birthday" }; val p = r.optString("person")
            val n = r.optInt("year", 0).let { if (it in 1 until at.year) at.year - it else 0 }
            val years = if (n == 0) "" else when (occ) { "birthday" -> ", turns $n"; "anniversary" -> ", $n${if (n % 100 in 10..20) "th" else when (n % 10) { 1 -> "st"; 2 -> "nd"; 3 -> "rd"; else -> "th" }} anniversary"; else -> "" }
            return "$p${if (p.endsWith("s")) "'" else "'s"} $occ — ${at.format(DateTimeFormatter.ofPattern("EEE dd MMM", Locale.ENGLISH))} (${if (days == 0L) "today" else if (days == 1L) "tomorrow" else "in $days days"}$years)"
        }

        private fun every(days: Int): String {
            if (days == 0) return "no rhythm"
            for ((n, w) in listOf(365 to "year", 30 to "month", 7 to "week")) if (days % n == 0) return if (days == n) "every $w" else "every ${days / n} ${w}s"
            return if (days == 1) "every day" else "every $days days"
        }

        /** 1 is exactly due; someone never called counts as due. */
        private fun overdue(p: JSONObject, today: LocalDate): Double {
            fun day(f: String) = try { LocalDate.parse(p.optString(f)) } catch (e: Exception) { null }
            val every = p.optInt("every", EVERY)
            if (every == 0 || day("snooze_until")?.isAfter(today) == true) return 0.0
            day("last")?.let { return ChronoUnit.DAYS.between(it, today).toDouble() / maxOf(1, every) }
            return maxOf(1.0, ChronoUnit.DAYS.between(day("added") ?: today, today).toDouble() / maxOf(1, every))
        }
    }
}

/** Keeps the [PeopleBook] in the app's private storage, and is what the tools use. */
object People {
    private fun file(c: Context) = File(c.filesDir, "people.json")

    @Synchronized fun <T> use(c: Context, change: Boolean = false, body: (PeopleBook) -> T): T {
        val b = PeopleBook.fromJson(try { file(c).readText() } catch (e: java.io.FileNotFoundException) { null })
        return body(b).also {
            if (!change) return@also
            val tmp = File(c.filesDir, "people.json.tmp")
            tmp.writeText(b.toJson())
            if (!tmp.renameTo(file(c))) throw java.io.IOException("couldn't save what I know about people")
        }
    }

    private fun done(t: String) = PhoneActions.Result(true, t)
    private fun failed(t: String) = PhoneActions.Result(false, t)

    fun about(c: Context, who: String): PhoneActions.Result {
        val today = Days.now().toLocalDate()
        if (who.isBlank()) return done(use(c) { it.overview(today) }.ifEmpty { "Nothing coming up with anyone" })
        val card = PhoneMemory.use(c) { m -> use(c) { it.card(who, m.facts, today) } }
        return if (card.which.isNotEmpty()) failed("There is more than one: ${card.which.joinToString(", ")}. Ask which") else if (card.empty) failed("Nothing is known about $who. Say so; don't guess")
            else done("${card.name}\n${card.text}")
    }

    /** One thing the user tells about a person. */
    fun note(c: Context, a: JSONObject): PhoneActions.Result {
        val today = Days.now().toLocalDate(); val what = a.optString("what").trim().take(300); val given = a.optString("who").trim().replace(Regex("\\s+"), " ").take(80)
        val action = a.optString("action")
        val closing = action == "promise_done" || action == "promise_drop"
        if (given.isEmpty() && !closing) return failed("Who is it about?")
        val found = if (given.isEmpty()) emptyList() else use(c) { it.which(given) }
        if (found.size > 1) return failed("There is more than one: ${found.joinToString(", ")}. Ask which")
        val who = found.firstOrNull()?.takeIf { it.length >= given.length } ?: given
        val day = if (a.optString("date").isBlank()) null else Days.parse(a.optString("date"), today)
        val r = when (action) {
            "promise" -> if (what.isEmpty()) failed("What was promised?") else if (a.optString("date").isNotBlank() && day == null) failed("By when? Give the date as yyyy-MM-dd")
                else done("Noted. " + use(c, true) { it.promise(who, what, day, a.optString("direction") != "theirs", today) })
            "promise_done", "promise_drop" -> use(c, true) { b -> val l = b.promises(who, what)
                if (l.isEmpty()) failed("No open promise matches") else if (l.size > 1) failed("Which one: ${l.take(5).joinToString("; ") { it.second }}?")
                else { b.close(l[0].first, action == "promise_done", today); done((if (action == "promise_done") "Kept: " else "Dropped: ") + l[0].second) } }
            "date" -> { val m = Regex("(?:(\\d{4})-|--)?(\\d{1,2})-(\\d{1,2})").matchEntire(a.optString("date").trim())
                val on = m?.let { try { MonthDay.of(it.groupValues[2].toInt(), it.groupValues[3].toInt()) } catch (e: Exception) { null } }
                val year = m?.groupValues?.get(1)?.toIntOrNull()
                if (on == null || (year != null && year !in 1900..today.year + 1)) failed("Which day? Give it as MM-dd, or yyyy-MM-dd if the year is known")
                else done("Saved: " + use(c, true) { it.date(who, a.optString("occasion"), on, year, what, today) }) }
            "gift", "gave" -> if (what.isEmpty()) failed("What is it?") else done((if (action == "gave") "Noted as given to $who: " else "Gift idea for $who: ") + use(c, true) { it.gift(who, what, action == "gave", today) })
            "talked" -> { val on = if (a.optString("date").trim().lowercase() == "yesterday") today.minusDays(1) else day ?: if (a.optString("date").isBlank()) today else null
                if (on == null || on.isAfter(today)) failed("Which day was that? Give it as yyyy-MM-dd") else { use(c, true) { it.talked(who, on, what, today) }; done("Noted that you caught up with $who") } }
            "keep_in_touch" -> { val n = a.optInt("every_days", 30)
                if (n !in 0..3650) failed("How often, in days?") else done(use(c, true) { it.keepInTouch(who, n, what, today) }.let { if (n == 0) "No more reminders to call $who; what you know about them stays" else "Keeping in touch with $who, $it" }) }
            else -> failed("There is no action called $action")
        }
        if (r.ok) Hub.shareMemory()
        return r
    }

    /** Everything about one person, here and on the PCs. Null when nobody by that name is known. */
    fun toForget(c: Context, who: String): Pair<String, Int>? {
        val found = use(c) { it.which(who) }
        val name = found.singleOrNull() ?: return null
        val n = use(c) { it.mentions(name) } + facts(c, name).size
        return name to n
    }

    private fun facts(c: Context, name: String) = PhoneMemory.use(c) { m -> m.all().filter { PeopleBook.has(name, it.key.replace('_', ' ') + " " + it.value) } }

    fun forget(c: Context, name: String): PhoneActions.Result {
        val l = facts(c, name)
        use(c, true) { it.forget(name) }
        if (l.isNotEmpty()) PhoneMemory.use(c, change = true) { m -> l.forEach { m.forget(it, lines = true) } }
        Hub.shareMemory()
        return done("Everything about $name is gone from this phone" + if (Hub.pc) " and your PC" else ". Your PCs do the same when this phone next links up with one")
    }
}
