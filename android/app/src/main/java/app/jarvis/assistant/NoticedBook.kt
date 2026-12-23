package app.jarvis.assistant

import org.json.JSONArray
import org.json.JSONObject
import java.security.MessageDigest
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.temporal.ChronoUnit

/**
 * What you ask this phone for at the same time again and again: the plain-JVM half of [Noticed], so it is unit-tested.
 * It counts the way the PC does (core/patterns.py); both must give the same answers to core/patterns_cases.json.
 *
 * The day runs from 4 in the morning, so ten past midnight belongs to the evening before. For each step: the 90 minutes
 * of the day that cover the most days. It is a pattern when those days fill at least 70% of a fair set of days (every day,
 * weekdays, weekends, or certain weekdays), it still happens, and the same thing isn't asked for all day long anyway.
 */
class NoticedBook(text: String? = null) {
    /** One request that could be repeated by itself. [args] hold only what [step] keeps. */
    class Step(val text: String, val tool: String, val args: JSONObject) {
        val key: String get() = key(text) + if (tool == "open_app") HERE else ""
    }

    class Ask(val at: LocalDateTime, val step: Step)

    /** One step at one time of day. Minutes count from 4:00; [days] are the weekdays (1 = Monday) the day began on. */
    class Pattern(val step: Step, val days: Set<Int>, val minute: Int, val first: Int, val last: Int, val hits: Set<LocalDate>, val of: Int)

    /** What would become one automation. */
    class Group(val parts: List<Pattern>, val offered: Boolean) {
        private val clock: Int get() = (Math.round(parts[0].minute / 5.0).toInt() * 5 + DAY_STARTS) % 1440
        val at: String get() = "%02d:%02d".format(clock / 60, clock % 60)
        /** The weekdays by the calendar: Friday's ten past midnight is on Saturday. */
        val days: Set<Int> get() = if (clock < DAY_STARTS) parts[0].days.map { it % 7 + 1 }.toSet() else parts[0].days
        val steps: List<Step> get() = parts.map { it.step }
        val what: String get() = steps.joinToString(", ") { it.text }
        fun offer() = Offer(mark(parts[0].step.key) + "@" + parts[0].minute, steps, at, days)
        fun why(): String = parts[0].let { "${it.hits.size} of the last ${it.of} ${daysNoun(it.days)}, between ${time(it.first)} and ${time(it.last)}" }
    }

    /** What a yes does: exactly this, however the pattern moves on after it was shown. */
    class Offer(val id: String, val steps: List<Step>, val at: String, val days: Set<Int>)

    private val o: JSONObject = try { JSONObject(text ?: "{}") } catch (e: Exception) { JSONObject() }

    private var asks: List<Ask> = o.optJSONArray("asks").let { a -> (0 until (a?.length() ?: 0)).mapNotNull { n ->
        try { a!!.getJSONObject(n).let { Ask(LocalDateTime.parse(it.getString("at")), Step(it.getString("text"), it.getString("tool"), it.getJSONObject("args"))) } } catch (e: Exception) { null } } }

    /** What was offered or turned down, here or on another device: {"<hash of the step>@<minute>": "offered" or "forgotten"}. All that is ever shared. */
    val settled: JSONObject = o.optJSONObject("settled") ?: JSONObject()

    var lastOffer: Long
        get() = o.optLong("last_offer")
        set(v) { o.put("last_offer", v) }

    /** The one that was put in front of you last. Gone when you have answered it. */
    var offer: Offer?
        get() = o.optJSONObject("offer")?.let { j -> Offer(j.optString("id"), steps(j.optString("steps")), j.optString("at"), j.optJSONArray("days").let { d -> (0 until (d?.length() ?: 0)).map { d!!.getInt(it) }.toSet() }) }
        set(v) { o.put("offer", v?.let { JSONObject().put("id", it.id).put("steps", action(it.steps)).put("at", it.at).put("days", JSONArray(it.days.toList())) }) }

    val size: Int get() = asks.size

    fun toJson(): String = o.put("settled", settled).put("asks", JSONArray().apply { asks.forEach {
        put(JSONObject().put("at", it.at.truncatedTo(ChronoUnit.MINUTES).toString()).put("text", it.step.text).put("tool", it.step.tool).put("args", it.step.args)) } }).toString()

    /** You asked for [step] and it was done. What you turned down for good isn't noted again. */
    fun asked(step: Step, now: LocalDateTime): Boolean {
        if (settledAs(step, minuteOf(now)) == FORGOTTEN) return false
        val oldest = now.minusDays(KEEP_DAYS)
        asks = (asks.filter { !it.at.isBefore(oldest) } + Ask(now, step)).takeLast(KEEP_LINES)
        return true
    }

    fun clear(): Int = asks.size.also { asks = emptyList(); offer = null }

    /** Takes in what another device settled. True when something was new. */
    fun share(other: JSONObject): Boolean {
        var fresh = false
        for (k in other.keys().asSequence().toList()) {
            val how = other.optString(k)
            if (!SHARED.matches(k) || how !in setOf(OFFERED, FORGOTTEN)) continue
            if (settled.optString(k) == how || settled.optString(k) == FORGOTTEN || (!settled.has(k) && settled.length() >= MAX_SETTLED)) continue
            settled.put(k, how); fresh = true
        }
        return fresh
    }

    /** Never brought up again. [forget] also drops the requests it was seen in, and never learns it again. */
    fun settle(g: Group, forget: Boolean) {
        g.parts.forEach { p ->
            val k = "${mark(p.step.key)}@${p.minute}"
            if (settled.optString(k) != FORGOTTEN) settled.put(k, if (forget) FORGOTTEN else OFFERED)
        }
        if (forget) asks = asks.filter { settledAs(it.step, minuteOf(it.at)) != FORGOTTEN }
    }

    private fun settledAs(s: Step, minute: Int): String {
        val m = mark(s.key)
        val hows = settled.keys().asSequence().filter { it.substringBefore('@') == m && near(it.substringAfter('@').toIntOrNull() ?: 0, minute, SETTLED_MIN) }.map { settled.optString(it) }.toSet()
        return if (FORGOTTEN in hows) FORGOTTEN else if (hows.isEmpty()) "" else OFFERED
    }

    // ── the patterns ─────────────────────────────────────────────────────────

    fun find(now: LocalDateTime): List<Pattern> {
        val points = LinkedHashMap<String, MutableList<Pair<LocalDate, Int>>>(); val steps = HashMap<String, Step>(); val last = HashMap<String, LocalDateTime>()
        for (a in asks.sortedBy { it.at }) {
            if (a.at.isAfter(now)) continue
            val k = a.step.key
            steps[k] = a.step
            // The same thing again within minutes is one request, repeated.
            if (last[k]?.let { ChronoUnit.SECONDS.between(it, a.at) < SAME_ASK_MIN * 60 } == true) continue
            last[k] = a.at
            points.getOrPut(k) { ArrayList() } += a.at.minusMinutes(DAY_STARTS.toLong()).toLocalDate() to minuteOf(a.at)
        }
        val today = now.minusMinutes(DAY_STARTS.toLong()).toLocalDate()
        val out = ArrayList<Pattern>()
        for ((k, total) in points) {
            var left: List<Pair<LocalDate, Int>> = total
            for (round in 0 until 3) {                         // "AC on" in the morning and at night are two patterns
                val inside = window(left)
                if (inside.isEmpty()) break
                left = left.filter { it !in inside }
                val (days, hits, of) = whichDays(inside.map { it.first }.toSet(), today) ?: continue
                val mine = inside.filter { it.first in hits }.map { it.second }.sorted()
                val askedFor = total.count { it.first.dayOfWeek.value in days && !it.first.isBefore(hits.min()) }
                if (mine.size < SHARE * askedFor) continue
                out += Pattern(steps.getValue(k), days, mine[mine.size / 2], mine.first(), mine.last(), hits, of)
            }
        }
        return out.sortedWith(compareBy({ it.minute }, { it.step.text }))
    }

    /** Everything noticed that isn't turned down or already [done] by itself, by time of day. */
    fun groups(now: LocalDateTime, done: (Pattern) -> Boolean = { false }): List<Group> {
        val by = mapOf(false to ArrayList<ArrayList<Pattern>>(), true to ArrayList())
        for (p in find(now)) {
            val how = settledAs(p.step, p.minute)
            if (how == FORGOTTEN || done(p)) continue
            val l = by.getValue(how == OFFERED)
            l.firstOrNull { joins(it, p) }?.add(p) ?: l.add(arrayListOf(p))
        }
        return by.flatMap { (offered, l) -> l.map { Group(it, offered) } }.sortedBy { it.parts[0].minute }
    }

    /** The strongest new pattern, unless something was offered in the last day. */
    fun next(now: LocalDateTime, millis: Long, done: (Pattern) -> Boolean = { false }): Group? =
        if (millis - lastOffer in 0 until OFFER_GAP_MS) null
        else groups(now, done).filter { !it.offered }.maxWithOrNull(compareBy({ it.parts.size }, { it.parts[0].hits.size }))

    companion object {
        const val OFFERED = "offered"
        const val FORGOTTEN = "forgotten"
        /** An automation's action that is a list of steps: "do:[{"tool", "args"}]". */
        const val DO = "do:"
        private const val HERE = " (on the phone)"
        private const val KEEP_DAYS = 35L
        private const val KEEP_LINES = 4000
        private const val MAX_SETTLED = 300
        private const val SAME_ASK_MIN = 20
        private const val DAY_STARTS = 4 * 60
        private const val WIDTH = 90
        private const val USUAL = 0.7
        private const val SHARE = 0.3
        private const val TOGETHER_MIN = 20
        private const val SETTLED_MIN = 120
        const val NEAR_MIN = WIDTH
        private const val OFFER_GAP_MS = 20 * 3_600_000L
        val EVERY = (1..7).toSet()
        val WEEK = (1..5).toSet()
        val WEEKEND = setOf(6, 7)
        private val DAY = listOf("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
        private val SHARED = Regex("[0-9a-f]{12}@\\d{1,4}")
        private val OPENED = Regex("^open (?:google |microsoft |the )?(.+?)(?: app| browser)?$")
        private val AC = setOf("on", "off", "cool", "dry", "fan", "auto", "eco", "sleep", "turbo", "quiet")

        /** "Open Google Chrome" and "open chrome" are the same request. */
        fun key(text: String): String = text.lowercase().split(Regex("\\s+")).filter { it.isNotEmpty() }.joinToString(" ").replace(OPENED, "open $1")

        private fun hash(s: String) = MessageDigest.getInstance("SHA-256").digest(s.toByteArray()).joinToString("") { "%02x".format(it) }
        fun mark(key: String): String = hash(key).take(12)

        private fun args(vararg p: Pair<String, Any>) = JSONObject().apply { p.forEach { put(it.first, it.second) } }

        /**
         * A request as a step, or null when it isn't a kind worth repeating by itself. Also the only things an automation
         * made of steps can ever do: nothing here reaches another person, spends or deletes. The texts are those of the
         * PC's steps where both can do the same thing, so that what one has offered the other doesn't.
         */
        fun step(tool: String, a: JSONObject): Step? = when (tool) {
            "open_app" -> a.optString("name").split(Regex("\\s+")).filter { it.isNotEmpty() }.joinToString(" ")
                .takeIf { it.isNotEmpty() && it.length <= 40 && !Regex("[:/\\\\;]").containsMatchIn(it) }?.let { Step("open $it", tool, args("name" to it)) }
            "remote" -> {
                val device = a.optString("device"); val button = a.optString("button")
                val degrees = Regex("temp_(\\d{2})").matchEntire(button)?.groupValues?.get(1)
                when {
                    device == "ac" && degrees != null -> Step("AC to $degrees", tool, args("device" to device, "button" to button))
                    device == "ac" && button in AC -> Step("AC $button", tool, args("device" to device, "button" to button))
                    device.isNotEmpty() && device != "ac" && device.length <= 40 && button in setOf("on", "off") -> Step("${device.replace('_', ' ')} $button", tool, args("device" to device, "button" to button))
                    else -> null
                }
            }
            "dnd" -> (a.opt("on") as? Boolean)?.let { Step("phone do not disturb ${if (it) "on" else "off"}", tool, args("on" to it)) }
            "ringer" -> a.optString("mode").takeIf { it in setOf("silent", "vibrate", "normal") }?.let { Step("phone $it", tool, args("mode" to it)) }
            "volume" -> a.optInt("level", -1).takeIf { it in 0..100 }?.let { Step("phone volume $it", tool, args("level" to it)) }
            "media" -> a.optString("key").takeIf { it in setOf("play", "pause") }?.let { Step("$it what the phone was playing", tool, args("key" to it)) }
            "home_routine" -> a.optString("name").trim().lowercase().takeIf { it.isNotEmpty() && it.length <= 60 && a.optString("action", "run") == "run" }?.let { Step("run $it", tool, args("action" to "run", "name" to it)) }
            "weather" -> a.optString("city").trim().let { city -> if (a.optString("date") !in setOf("", "today") || city.length > 40) null
                else Step("tell me today's weather" + if (city.isEmpty()) "" else " in $city", tool, if (city.isEmpty()) args() else args("city" to city)) }
            "my_day" -> if (a.optString("date") in setOf("", "today")) Step("show me my day", tool, args()) else null
            "notification_digest" -> if (a.optString("app").isEmpty()) Step("show me what I missed", tool, args()) else null
            else -> null
        }

        fun action(steps: List<Step>): String = DO + JSONArray().apply { steps.forEach { put(JSONObject().put("tool", it.tool).put("args", it.args)) } }

        /** The steps in an automation's [action], each checked again: whatever is written there, nothing else runs. */
        fun steps(action: String): List<Step> = try {
            JSONArray(action.removePrefix(DO)).let { a -> (0 until a.length()).mapNotNull { n -> a.optJSONObject(n)?.let { step(it.optString("tool"), it.optJSONObject("args") ?: JSONObject()) } } }
        } catch (e: Exception) { emptyList() }

        fun minuteOf(at: LocalDateTime): Int = at.minusMinutes(DAY_STARTS.toLong()).let { it.hour * 60 + it.minute }
        fun near(a: Int, b: Int, within: Int): Boolean = minOf(Math.floorMod(a - b, 1440), Math.floorMod(b - a, 1440)) <= within
        private fun time(minute: Int): String = ((minute + DAY_STARTS) % 1440).let { "%02d:%02d".format(it / 60, it % 60) }

        private fun named(days: Set<Int>) = days.sorted().joinToString(" and ") { DAY[it - 1] + "s" }
        private fun daysNoun(days: Set<Int>) = when (days) { EVERY -> "days"; WEEK -> "weekdays"; WEEKEND -> "weekend days"; else -> named(days) }
        fun daysText(days: Set<Int>) = when (days) { EVERY -> "every day"; WEEK -> "on weekdays"; WEEKEND -> "at weekends"; else -> "on " + named(days) }

        /** The points inside the [WIDTH] minutes that cover the most days; the tightest of those. */
        private fun window(points: List<Pair<LocalDate, Int>>): List<Pair<LocalDate, Int>> {
            var best = emptyList<Pair<LocalDate, Int>>(); var days = 0; var tight = 0
            val ordered = points.sortedBy { it.second }
            for (i in ordered.indices) {
                val start = ordered[i].second
                val inside = ordered.drop(i).filter { it.second <= start + WIDTH }
                val d = inside.map { it.first }.toSet().size; val t = start - inside.last().second
                if (best.isEmpty() || d > days || (d == days && t > tight)) { best = inside; days = d; tight = t }
            }
            return best
        }

        /** The weekdays, the dates that count and how many such days there were; or null. */
        private fun whichDays(hits: Set<LocalDate>, today: LocalDate): Triple<Set<Int>, Set<LocalDate>, Int>? {
            for (span in listOf(14L, 28L)) {
                val since = today.minusDays(span - 1)
                val got = hits.filter { !it.isBefore(since) }.toSet()
                val first = got.minOrNull() ?: continue
                val fair = (0..ChronoUnit.DAYS.between(first, today)).map { first.plusDays(it) }.let { if (today in got) it else it.dropLast(1) }      // today isn't over
                fun n(days: Set<Int>) = got.count { it.dayOfWeek.value in days }
                fun of(days: Set<Int>) = fair.count { it.dayOfWeek.value in days }
                fun usual(days: Set<Int>, least: Int) = n(days) >= least && n(days) >= USUAL * of(days) && fair.filter { it.dayOfWeek.value in days }.takeLast(3).any { it in got }
                fun result(days: Set<Int>) = Triple(days, got.filter { it.dayOfWeek.value in days }.toSet(), of(days))
                if (of(WEEKEND) >= 2) {                        // before a weekend has passed, weekdays and every day look alike
                    if (usual(EVERY, 6) && n(WEEKEND) >= of(WEEKEND) / 2.0) return result(EVERY)
                    if (usual(WEEK, 5) && n(WEEKEND) < of(WEEKEND) / 2.0) return result(WEEK)
                }
                if (span == 28L) {
                    if (usual(WEEKEND, 4)) return result(WEEKEND)
                    val some = EVERY.filter { usual(setOf(it), 3) }.toSet()
                    if (some.isNotEmpty()) return result(some)
                }
            }
            return null
        }

        /** One undoes the other: "AC on" and "AC off" are never one automation. */
        private fun against(a: Step, b: Step): Boolean = a.tool == b.tool && when (a.tool) {
            "remote" -> a.args.optString("device") == b.args.optString("device") && "off" in setOf(a.args.optString("button"), b.args.optString("button"))
            "dnd", "ringer", "volume", "media" -> true
            else -> false
        }

        private fun joins(group: List<Pattern>, p: Pattern): Boolean {
            val a = group[0]
            return p.days == a.days && p.minute - a.minute <= TOGETHER_MIN && a.hits.count { it in p.hits } >= USUAL * maxOf(a.hits.size, p.hits.size) &&
                "home_routine" !in setOf(a.step.tool, p.step.tool) && group.none { against(it.step, p.step) }
        }

        private val ASKED = Regex("(?:tell me )?what (?:have|did) you noticed?(?: (?:about me|so far|about my habits))?|(?:show me |what are )?(?:my|the) patterns(?: you(?:'ve| have) noticed)?")
        private val STOP = Regex("stop (?:noticing|looking for)(?: (?:patterns|things(?: about me)?|my (?:habits|patterns)|habits|what i (?:do|ask(?: you)?(?: for)?)))?")
        private val START = Regex("(?:start|carry on) noticing(?: (?:patterns|things(?: about me)?|my (?:habits|patterns)|habits|what i (?:do|ask(?: you)?(?: for)?)))?(?: again)?")
        private val DROP = Regex("forget (?:everything|all|all that|what) you(?:'ve| have)? noticed(?: about me)?")

        /** What to do for the plain sentences, in lower case. */
        fun rule(t: String): String? = when { ASKED.matches(t) -> "list"; STOP.matches(t) -> "off"; START.matches(t) -> "on"; DROP.matches(t) -> "forget_all"; else -> null }
    }
}
