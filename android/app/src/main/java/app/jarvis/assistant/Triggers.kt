package app.jarvis.assistant

import org.json.JSONArray
import org.json.JSONObject
import java.time.DayOfWeek
import java.time.LocalDateTime
import java.time.ZoneId

/**
 * Automation triggers ("protocols that fire by themselves"): at a time of day, or when the phone arrives at or
 * leaves a place, Jarvis runs a command — anything you could say to it ("Show me my day", "Turn the AC on") or
 * one of the phone's own actions (local:digest, local:dnd_on…).
 *
 * This file is the plain-JVM part (parsing, next time, storage format), so it is unit-tested; the Android
 * side (alarms, proximity alerts, firing) is [TriggerEngine].
 */
object Triggers {
    const val TIME = "time"
    const val ARRIVE = "arrive"
    const val LEAVE = "leave"

    /** Monday = bit 0 … Sunday = bit 6. */
    const val EVERY_DAY = 0x7F
    const val WEEKDAYS = 0x1F
    const val WEEKENDS = 0x60

    data class Rule(
        val id: String,
        val kind: String,
        val action: String,
        val hour: Int = 0,
        val minute: Int = 0,
        val days: Int = EVERY_DAY,
        val place: String = "",
        val lat: Double = 0.0,
        val lon: Double = 0.0,
        val radius: Float = 150f,
        val enabled: Boolean = true,
    ) {
        val isPlace: Boolean get() = kind == ARRIVE || kind == LEAVE
        /** False for a reminder at a place that hasn't been named on the spot yet ("this is work"). */
        val placed: Boolean get() = lat != 0.0 || lon != 0.0
    }

    /** What the "When" box understood. */
    sealed class When {
        data class Time(val hour: Int, val minute: Int, val days: Int) : When()
        data class Place(val arrive: Boolean, val place: String) : When()
    }

    private val TIME_RE = Regex("""\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?(?![\d:])""")
    private val PLACE_RE = Regex("""^(?:when\s+i\s+|on\s+)?(arrive|arriving|get|getting|reach|reaching|come|leave|leaving|exit|exiting|depart)(?:\s+(?:at|to|from|back\s+to|home\s+to))?\s+(.+)$""")
    private val DAY_NAMES = listOf("mon", "tue", "wed", "thu", "fri", "sat", "sun")

    /**
     * "07:30", "7am", "weekdays 7:30", "mon wed fri 18:00", "weekends 10am", "daily 22:00",
     * "arrive home", "when I leave work", "get to the gym".
     */
    fun parseWhen(input: String): When? {
        val t = input.trim().lowercase().replace(Regex("\\s+"), " ")
        if (t.isEmpty()) return null
        PLACE_RE.find(t)?.let { m ->
            val verb = m.groupValues[1]
            val place = m.groupValues[2].removePrefix("the ").removePrefix("my ").trim().trimEnd('.', '!')
            if (place.isNotEmpty() && TIME_RE.find(place)?.let { it.groupValues[2].isNotEmpty() || it.groupValues[3].isNotEmpty() } != true)
                return When.Place(!verb.startsWith("leav") && !verb.startsWith("exit") && verb != "depart", place)
        }
        // the time: needs a colon or am/pm, or a bare hour after "at"
        val m = TIME_RE.findAll(t).firstOrNull { it.groupValues[2].isNotEmpty() || it.groupValues[3].isNotEmpty() }
            ?: Regex("""\bat (\d{1,2})\b""").find(t)?.let { TIME_RE.find(t, it.range.first + 3) }
            ?: Regex("""^(\d{1,2})$""").find(t)?.let { TIME_RE.find(t) }
            ?: return null
        var h = m.groupValues[1].toInt()
        val min = m.groupValues[2].ifEmpty { "0" }.toInt()
        val ampm = m.groupValues[3]
        if (ampm.startsWith("p") && h in 1..11) h += 12
        if (ampm.startsWith("a") && h == 12) h = 0
        if (h !in 0..23 || min !in 0..59) return null
        return When.Time(h, min, parseDays(t))
    }

    fun parseDays(t: String): Int {
        if (Regex("\\bweekdays?\\b|\\bwork ?days?\\b").containsMatchIn(t)) return WEEKDAYS
        if (Regex("\\bweekends?\\b").containsMatchIn(t)) return WEEKENDS
        var mask = 0
        Regex("[a-z]+").findAll(t).forEach { w ->
            val word = w.value
            if (word.length >= 3) {
                val i = DAY_NAMES.indexOf(word.take(3))
                if (i >= 0 && (word.length == 3 || word.startsWith(DAY_NAMES[i]) && word.endsWith("day") || word.endsWith("days") ||
                        word in listOf("tues", "weds", "thur", "thurs"))) mask = mask or (1 shl i)
            }
        }
        return if (mask == 0) EVERY_DAY else mask
    }

    fun daysText(days: Int): String = when (days and EVERY_DAY) {
        EVERY_DAY, 0 -> "DAILY"
        WEEKDAYS -> "WEEKDAYS"
        WEEKENDS -> "WEEKENDS"
        else -> DAY_NAMES.filterIndexed { i, _ -> days and (1 shl i) != 0 }.joinToString(" ") { it.uppercase() }
    }

    /** "WEEKDAYS 07:30" / "ARRIVE · HOME". */
    fun describe(r: Rule): String = when (r.kind) {
        TIME -> "${daysText(r.days)} %02d:%02d".format(r.hour, r.minute)
        ARRIVE -> "ARRIVE · ${r.place.uppercase()}"
        else -> "LEAVE · ${r.place.uppercase()}"
    }

    /** The action as shown: local actions get a name, commands are quoted. */
    fun describeAction(action: String): String = LOCAL[action] ?: if (action.startsWith(NoticedBook.DO)) NoticedBook.steps(action).joinToString(", ") { it.text } else if (action.startsWith(REMIND)) "Reminder: ${action.removePrefix(REMIND)}"
        else if (action.startsWith(REMIND_EACH)) "Reminder: ${action.removePrefix(REMIND_EACH)}" else "“$action”"

    /** A one-off reminder tied to a place: the words after it are shown, and the rule is gone afterwards. */
    const val REMIND = "remind:"
    /** The same, but it stays and comes each time. */
    const val REMIND_EACH = "remind each:"

    /** The phone's own actions a trigger (or widget, tile, shortcut) can run without the PC. */
    val LOCAL = linkedMapOf(
        "local:digest" to "Notification digest",
        "local:dnd_on" to "Do Not Disturb on",
        "local:dnd_off" to "Do Not Disturb off",
        "local:deskmic_on" to "Desk mic on",
        "local:deskmic_off" to "Desk mic off",
        "local:silent" to "Ringer silent",
        "local:ring" to "Ringer on",
    )

    /** The position in a remembered place's map link ("…?q=1.29,103.85"). */
    fun position(text: String): Pair<Double, Double>? = Regex("(-?\\d{1,2}\\.\\d+),\\s*(-?\\d{1,3}\\.\\d+)").find(text)?.let { it.groupValues[1].toDouble() to it.groupValues[2].toDouble() }

    /** Words typed in the "Do" box that mean a local action. */
    fun parseAction(input: String): String {
        val t = input.trim()
        val l = t.lowercase().trimEnd('.', '!')
        return when {
            l.startsWith("local:") -> l
            l.startsWith(REMIND) || l.startsWith(REMIND_EACH) -> t
            l in listOf("digest", "notification digest", "notifications digest", "show digest", "my digest") -> "local:digest"
            l in listOf("dnd on", "do not disturb on", "do not disturb", "dnd") -> "local:dnd_on"
            l in listOf("dnd off", "do not disturb off") -> "local:dnd_off"
            l in listOf("desk mic on", "desk mic") -> "local:deskmic_on"
            l == "desk mic off" -> "local:deskmic_off"
            l in listOf("silent", "ringer silent", "silence", "phone silent") -> "local:silent"
            l in listOf("ring", "ringer on", "ringer normal", "phone loud") -> "local:ring"
            else -> t
        }
    }

    /** When a time rule next fires, in epoch millis, strictly after [now]. */
    fun nextFire(r: Rule, now: LocalDateTime, zone: ZoneId = ZoneId.systemDefault()): Long {
        val days = if (r.days and EVERY_DAY == 0) EVERY_DAY else r.days
        var d = now.toLocalDate()
        for (i in 0..7) {
            val at = d.atTime(r.hour, r.minute)
            val bit = 1 shl (at.dayOfWeek.value - DayOfWeek.MONDAY.value)
            if (at.isAfter(now) && days and bit != 0) return at.atZone(zone).toInstant().toEpochMilli()
            d = d.plusDays(1)
        }
        return now.plusDays(1).atZone(zone).toInstant().toEpochMilli()
    }

    /** A place rule fires again only after this long (GPS at the edge of a circle flickers in and out). */
    const val PLACE_COOLDOWN_MS = 15 * 60_000L

    fun toJson(rules: List<Rule>): String = JSONArray().apply {
        rules.forEach { r ->
            put(JSONObject().put("id", r.id).put("kind", r.kind).put("action", r.action).put("hour", r.hour)
                .put("minute", r.minute).put("days", r.days).put("place", r.place).put("lat", r.lat).put("lon", r.lon)
                .put("radius", r.radius.toDouble()).put("enabled", r.enabled))
        }
    }.toString()

    fun fromJson(text: String?): List<Rule> = try {
        val a = JSONArray(text ?: "[]")
        (0 until a.length()).mapNotNull { i ->
            val o = a.optJSONObject(i) ?: return@mapNotNull null
            val kind = o.optString("kind")
            val action = o.optString("action")
            if (kind !in listOf(TIME, ARRIVE, LEAVE) || action.isBlank()) null
            else Rule(o.optString("id").ifEmpty { "t$i" }, kind, action, o.optInt("hour"), o.optInt("minute"),
                o.optInt("days", EVERY_DAY), o.optString("place"), o.optDouble("lat", 0.0), o.optDouble("lon", 0.0),
                o.optDouble("radius", 150.0).toFloat(), o.optBoolean("enabled", true))
        }
    } catch (e: Exception) {
        emptyList()
    }

    /** For the PC ("what phone triggers do I have?"). */
    fun listJson(rules: List<Rule>): JSONArray = JSONArray().apply {
        rules.forEach { put(JSONObject().put("id", it.id).put("when", describe(it).lowercase()).put("do", if (it.action.startsWith(NoticedBook.DO)) describeAction(it.action) else it.action).put("enabled", it.enabled)) }
    }

    /** Ready-made triggers offered on the PROTOCOLS screen: label, when, do. */
    val PRESETS = listOf(
        Triple("Morning brief", "weekdays 07:30", "Show me my day"),
        Triple("Midday digest", "13:00", "local:digest"),
        Triple("Night review", "22:30", "Night review"),
        Triple("Home → AC on", "arrive home", "Turn the AC on"),
        Triple("Leave → AC off", "leave home", "Turn the AC off"),
    )
}
