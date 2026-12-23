package app.jarvis.assistant

import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * The home routines as this phone knows them, and what has become of each timed run: the plain-JVM half of
 * [Routines], so it is unit-tested. The computer that runs them sends the timetable (core/home/phone_clock.py).
 *
 * One timed run has one name on both sides, "routine:goodnight@2026-12-24T23:30". It is either [mine] (this phone ran
 * it) or [theirs] (a computer has begun it), never both, whoever wakes up first. Times are epoch milliseconds.
 */
class RoutineBook(text: String? = null) {
    /** One step. [act] is ir, dnd, ringer, alarm, volume or lock; wait and say; or pc for what only the PC can do. */
    class Step(val text: String, val act: String, val args: JSONObject) {
        val here: Boolean get() = act != PC && act != WAIT && act != SAY
        val ac: String get() = if (act == IR && args.optString("device") == "ac") args.optString("button") else ""
        /** What a computer's request for the same thing looks like; [code] finds a saved remote button. */
        fun mark(code: (JSONObject) -> String): String = if (act == IR && ac.isEmpty()) "ir:" + code(args) else mark(act, args.also { if (ac.isNotEmpty()) it.put("ac", ac) })
    }

    class Item(val id: String, val name: String, val at: LocalTime?, val days: Set<Int>, val once: LocalDateTime?, val steps: List<Step>, val phrases: List<String>) {
        val timed: Boolean get() = at != null || once != null
        /** An AC plan or timer rather than a routine. */
        val acOnly: Boolean get() = !id.startsWith("routine:")
        val rule: String get() = "$at|${days.sorted()}|$once"

        /** The latest time this was due in ([from], [to]]. */
        fun last(from: LocalDateTime, to: LocalDateTime): LocalDateTime? = around(to.toLocalDate(), 0 downTo -8).firstOrNull { !it.isAfter(to) }?.takeIf { it.isAfter(from) }
        fun next(after: LocalDateTime): LocalDateTime? = around(after.toLocalDate(), 0..8).firstOrNull { it.isAfter(after) }
        private fun around(d: LocalDate, days: IntProgression): List<LocalDateTime> = once?.let { listOf(it) }
            ?: at?.let { t -> days.map { d.plusDays(it.toLong()) }.filter { it.dayOfWeek.value in this.days }.map { it.atTime(t) } }.orEmpty()
    }

    class Due(val item: Item, val at: LocalDateTime) { val key: String get() = "${item.id}@${at.format(MINUTE)}" }

    private val o: JSONObject = try { JSONObject(text ?: "{}") } catch (e: Exception) { JSONObject() }
    private fun part(name: String): JSONObject = o.optJSONObject(name) ?: JSONObject().also { o.put(name, it) }
    private val table: JSONObject get() = part("table")
    private val since: JSONObject get() = part("since")          // when this phone first knew an item's times
    private val mine: JSONObject get() = part("mine")
    private val theirs: JSONObject get() = part("theirs")
    fun toJson(): String = o.toString()

    var looked: Long
        get() = o.optLong("looked")
        set(v) { o.put("looked", v) }

    /** The PC linked now is the one that runs the routines: it said so with its last message. */
    var ownerLinked: Boolean
        get() = o.optBoolean("owner")
        set(v) { o.put("owner", v) }

    val home: List<String> get() = table.optJSONArray("home").strings()
    /** The home's clock minus UTC, in seconds. */
    val offset: Int get() = table.optInt("offset")

    /** Built from the timetable each time: it is short, and there is nothing to keep in step. */
    val items: List<Item> get() = table.optJSONArray("items").objects().mapNotNull { i ->
        try {
            Item(i.getString("id"), i.optString("name"), i.optString("at").takeIf { it.isNotEmpty() }?.let { LocalTime.parse(it.padStart(5, '0')) },
                i.optJSONArray("days")?.let { d -> (0 until d.length()).map { d.getInt(it) }.toSet() } ?: (1..7).toSet(),
                i.optString("once").takeIf { it.isNotEmpty() }?.let { LocalDateTime.parse(it) },
                i.optJSONArray("steps").objects().map(::step), i.optJSONArray("phrases").strings())
        } catch (e: Exception) { null }
    }

    fun update(fresh: JSONObject, now: Long) {
        o.put("table", fresh)
        val rules = items.filter { it.timed }.associate { it.id to it.rule }
        since.keys().asSequence().toList().forEach { if (it !in rules) since.remove(it) }
        // A time that has just been set counts from now: 23:30 said at 23:32 is about tomorrow.
        rules.forEach { (id, rule) -> if (since.optJSONObject(id)?.optString("rule") != rule) since.put(id, JSONObject().put("rule", rule).put("at", now)) }
    }

    // ── what is due ──────────────────────────────────────────────────────────

    /** Fell due since the last look and nobody has taken it, oldest first. At most a day back. */
    fun due(now: Long, zone: ZoneId): List<Due> = items.filter { it.timed }.mapNotNull { i ->
        val from = maxOf(looked, now - DAY, since.optJSONObject(i.id)?.optLong("at") ?: now)
        i.last(local(from, zone), local(now, zone))?.let { Due(i, it) }
    }.filter { !mine.has(it.key) && !theirs.has(it.key) }.sortedBy { it.at }

    /** When to look next: the next time something is due, or a routine that is waiting goes on. */
    fun next(now: Long, zone: ZoneId): Long? = (items.filter { it.timed }.mapNotNull { it.next(local(now, zone)) }.map { millis(it, zone) } +
        open().map { maxOf(it.second.optLong("resume"), now + 1000) }).minOrNull()

    // ── who does it ──────────────────────────────────────────────────────────

    /** This phone takes it. False when it is taken already. */
    fun take(d: Due, now: Long): Boolean {
        if (mine.has(d.key) || theirs.has(d.key)) return false
        begin(d.key, d.item, now)
        return true
    }

    /** Asked for by hand: a run with no time, which no computer is told about. */
    fun byHand(i: Item, now: Long): String = "$HAND${i.id}@$now".also { begin(it, i, now) }

    private fun begin(key: String, i: Item, now: Long) {
        listOf(mine, theirs).forEach { m -> m.keys().asSequence().toList().forEach { k -> if (now - (m.optJSONObject(k)?.optLong("at") ?: m.optLong(k)) > KEEP) m.remove(k) } }
        // The steps go with it, so that a change to the routine during a long wait can't mix two versions.
        val steps = table.optJSONArray("items").objects().first { it.optString("id") == i.id }.getJSONArray("steps")
        mine.put(key, JSONObject().put("at", now).put("name", i.name).put("steps", JSONArray(steps.toString())).put("step", 0).put("resume", now).put("results", JSONArray()))
    }

    /**
     * A computer asks for [mark] as part of the timed run [key]. What to answer instead of doing it, or null to go
     * ahead. Once this phone has taken a run it does all its steps; only one that didn't work is left to the computer.
     */
    fun answer(key: String, mark: String, now: Long, code: (JSONObject) -> String): String? {
        val run = mine.optJSONObject(key)
        if (run == null) { if (!theirs.has(key)) theirs.put(key, now); return null }
        val n = steps(run).indexOfFirst { it.mark(code) == mark }
        if (n < 0) return null
        val r = run.getJSONArray("results").objects().firstOrNull { it.optInt("n") == n }
        return if (r != null && !r.optBoolean("ok")) null else "The phone did this by itself, on time"
    }

    // ── carrying it out ──────────────────────────────────────────────────────

    /** Runs that aren't finished. */
    fun open(): List<Pair<String, JSONObject>> = mine.keys().asSequence().toList().map { it to mine.getJSONObject(it) }.filter { !it.second.optBoolean("finished") }.sortedBy { it.second.optLong("at") }

    /** The next step of the run [key], or null when it waits or is over. It counts as done from here on, so a crash can't repeat it. */
    fun step(key: String, now: Long): Pair<Int, Step>? {
        val run = mine.optJSONObject(key) ?: return null
        val all = steps(run)
        if (!run.optBoolean("finished") && now - run.optLong("resume") > LATE) {       // the phone was off during a wait
            for (n in run.optInt("step") until all.size) if (all[n].act != WAIT) result(key, n, all[n], false, "too late: the phone was off", now)
            run.put("step", all.size).put("resume", now)
        }
        while (!run.optBoolean("finished") && run.optLong("resume") <= now) {
            val n = run.optInt("step")
            if (n >= all.size) { run.put("finished", true); return null }
            run.put("step", n + 1)
            if (all[n].act != WAIT) return n to all[n]
            run.put("resume", now + all[n].args.optLong("seconds") * 1000)
        }
        return null
    }

    fun result(key: String, n: Int, s: Step, ok: Boolean, note: String, now: Long) {
        mine.optJSONObject(key)?.getJSONArray("results")?.put(JSONObject().put("n", n).put("text", s.text).put("ok", ok).put("note", note).put("at", now / 1000)
            .apply { if (ok && s.ac.isNotEmpty()) put("ac", s.ac) })
    }

    fun results(key: String): List<JSONObject> = mine.optJSONObject(key)?.optJSONArray("results").objects()
    fun name(key: String): String = mine.optJSONObject(key)?.optString("name").orEmpty()
    fun finished(key: String): Boolean = mine.optJSONObject(key)?.optBoolean("finished") == true

    /** For the computer: the timed runs of the last days that this phone took. It ignores the ones it knows. */
    fun report(): JSONArray = JSONArray().apply {
        mine.keys().asSequence().filter { !it.startsWith(HAND) }.forEach { k ->
            put(JSONObject().put("due", k).put("finished", finished(k)).put("results", JSONArray(results(k)))) }
    }

    /** By name, by one of its phrases, or by the words in it. */
    fun find(words: String): Item? {
        val said = plain(words); if (said.isEmpty()) return null
        val l = items.filter { !it.acOnly }
        val same = { s: String -> plain(s).replace(" ", "") == said.replace(" ", "") }            // "good night" is "goodnight"
        return l.firstOrNull { same(it.name) } ?: l.firstOrNull { i -> i.phrases.any(same) }
            ?: l.singleOrNull { plain(it.name).let { n -> n.isNotEmpty() && (said in n || n in said) } }
    }

    companion object {
        const val IR = "ir"; const val WAIT = "wait"; const val SAY = "say"; const val PC = "pc"
        /** Later than this, a run is skipped and offered, as on the PC. */
        const val LATE = 15 * 60_000L
        /** A missed "AC off" is still sent this long. */
        const val LATE_OFF = 12 * 3600_000L
        private const val DAY = 24 * 3600_000L
        private const val KEEP = 3 * DAY
        private const val HAND = "hand:"
        private val MINUTE = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm")

        fun local(ms: Long, zone: ZoneId): LocalDateTime = LocalDateTime.ofInstant(Instant.ofEpochMilli(ms), zone)
        fun millis(t: LocalDateTime, zone: ZoneId): Long = t.atZone(zone).toInstant().toEpochMilli()
        private fun plain(s: String) = s.lowercase().replace(Regex("[’']"), "").replace(Regex("\\b(routine|protocol|the|my|run|start)\\b"), " ").replace(Regex("[^\\p{L}\\p{N}]+"), " ").trim()

        private fun JSONArray?.objects(): List<JSONObject> = if (this == null) emptyList() else (0 until length()).mapNotNull { optJSONObject(it) }
        private fun JSONArray?.strings(): List<String> = if (this == null) emptyList() else (0 until length()).map { optString(it) }.filter { it.isNotEmpty() }
        private fun steps(run: JSONObject) = run.optJSONArray("steps").objects().map(::step)

        private fun step(s: JSONObject): Step {
            val text = s.optString("text")
            return when {
                s.has("wait") -> Step(text, WAIT, JSONObject().put("seconds", s.optLong("wait")))
                s.has("say") -> Step(text, SAY, JSONObject().put("words", s.optString("say")))
                s.optString("do") == IR -> Step(text, IR, JSONObject().put("device", s.optString("device")).put("button", s.optString("button")).put("repeat", s.optInt("repeat", 1)))
                s.optString("do") in setOf("dnd", "ringer", "alarm", "volume", "lock") -> Step(text, s.getString("do"), s.optJSONObject("args") ?: JSONObject())
                else -> Step(text, PC, JSONObject())
            }
        }

        /** Names one request to the phone, so the same one is recognised whoever asks. */
        fun mark(action: String, a: JSONObject): String = when (action) {
            IR, "ir_send" -> if (a.optString("ac").isNotEmpty()) "ac:" + a.optString("ac") else "ir:" + a.optString("code")
            "dnd" -> "dnd:" + a.optBoolean("on", true)
            "ringer" -> "ringer:" + a.optString("mode")
            "alarm" -> "alarm:${a.optInt("hour", -1)}:${a.optInt("minute", 0)}"
            "volume" -> "volume:${a.optInt("level", -1)}${a.optString("direction")}"
            else -> action
        }

        /** What to do about a run that is [late]: [onTime] and [send] do it, [miss] skips and offers it, [drop] forgets it. */
        enum class Verdict { DO, MISS, DROP }

        /**
         * The PC's rule (plugins/aircon.py): up to 15 minutes late is on time; after that only "AC off" is still sent.
         * [acOff] is null when the phone doesn't know, [acChanged] when it last sent the AC something, [toggle] whether
         * off is a single power button (that could turn it on), [newer] whether a later AC time has passed as well.
         */
        fun verdict(i: Item, late: Long, dueAt: Long, acOff: Boolean?, acChanged: Long, toggle: Boolean, newer: Boolean): Verdict {
            if (late <= LATE) return if (i.acOnly && late > 60_000L && (newer || acChanged > dueAt)) Verdict.DROP else Verdict.DO
            if (!i.acOnly) return Verdict.MISS
            if (newer || acChanged > dueAt) return Verdict.DROP
            if (i.steps.firstOrNull()?.ac != "off") return Verdict.MISS
            if (acOff == true) return Verdict.DROP
            return if (!toggle && late <= LATE_OFF) Verdict.DO else Verdict.MISS
        }

        /** Is a Wi-Fi address in one of the home networks ("192.168.1.0/24", or the start of an address)? As core/home/presence.py. */
        fun atHome(ip: String, home: List<String>): Boolean {
            val a = bits(ip) ?: return false
            return home.any { h ->
                val net = bits(h.substringBefore('/')); val n = h.substringAfter('/', "").toIntOrNull()
                if (net != null && n != null && n in 0..32) n == 0 || (a xor net) ushr (32 - n) == 0L else net == null && ip.startsWith(h) || ip == h
            }
        }

        private fun bits(ip: String): Long? = ip.split('.').takeIf { it.size == 4 }?.map { it.toLongOrNull()?.takeIf { n -> n in 0..255 } ?: return null }?.fold(0L) { s, n -> s shl 8 or n }
    }
}
