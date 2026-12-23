package app.jarvis.assistant

import org.json.JSONObject
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.temporal.ChronoUnit

/**
 * The time somewhere else, and at home while travelling: the phone's copy of core/world_time.py. It says exactly the
 * same sentences, and the shared cases (core/quick_commands_cases.json) hold both to that. Its places are the PC's
 * core/world_places.json, copied below; WorldTimeTest checks the copy line by line. Nothing here needs the internet.
 *
 * [home] is set by [TravelNote] from the app's settings (the time zone the phone was on when this version first ran,
 * until the user says "my home is ...").
 */
object WorldTime {
    data class Place(val name: String, val zone: String) {
        val id: ZoneId get() = ZoneId.of(zone)
    }

    @Volatile var home: Place? = null

    val PLACES: Map<String, String> = mapOf(
        "singapore" to "Asia/Singapore", "sg" to "Asia/Singapore", "sgt" to "Asia/Singapore", "kuala lumpur" to "Asia/Kuala_Lumpur",
        "kl" to "Asia/Kuala_Lumpur", "malaysia" to "Asia/Kuala_Lumpur", "penang" to "Asia/Kuala_Lumpur", "jakarta" to "Asia/Jakarta",
        "bali" to "Asia/Makassar", "bangkok" to "Asia/Bangkok", "thailand" to "Asia/Bangkok", "phuket" to "Asia/Bangkok",
        "ho chi minh city" to "Asia/Ho_Chi_Minh", "saigon" to "Asia/Ho_Chi_Minh", "hanoi" to "Asia/Ho_Chi_Minh", "vietnam" to "Asia/Ho_Chi_Minh",
        "phu quoc" to "Asia/Ho_Chi_Minh", "da nang" to "Asia/Ho_Chi_Minh", "manila" to "Asia/Manila", "philippines" to "Asia/Manila",
        "hong kong" to "Asia/Hong_Kong", "hkt" to "Asia/Hong_Kong", "taipei" to "Asia/Taipei", "taiwan" to "Asia/Taipei",
        "beijing" to "Asia/Shanghai", "shanghai" to "Asia/Shanghai", "shenzhen" to "Asia/Shanghai", "china" to "Asia/Shanghai",
        "tokyo" to "Asia/Tokyo", "osaka" to "Asia/Tokyo", "kyoto" to "Asia/Tokyo", "japan" to "Asia/Tokyo", "jst" to "Asia/Tokyo",
        "seoul" to "Asia/Seoul", "korea" to "Asia/Seoul", "south korea" to "Asia/Seoul", "india" to "Asia/Kolkata", "ist" to "Asia/Kolkata",
        "mumbai" to "Asia/Kolkata", "bombay" to "Asia/Kolkata", "delhi" to "Asia/Kolkata", "new delhi" to "Asia/Kolkata",
        "chennai" to "Asia/Kolkata", "madras" to "Asia/Kolkata", "bangalore" to "Asia/Kolkata", "bengaluru" to "Asia/Kolkata",
        "hyderabad" to "Asia/Kolkata", "kolkata" to "Asia/Kolkata", "calcutta" to "Asia/Kolkata", "ahmedabad" to "Asia/Kolkata",
        "amdavad" to "Asia/Kolkata", "pune" to "Asia/Kolkata", "goa" to "Asia/Kolkata", "jaipur" to "Asia/Kolkata", "surat" to "Asia/Kolkata",
        "vadodara" to "Asia/Kolkata", "baroda" to "Asia/Kolkata", "rajkot" to "Asia/Kolkata", "gujarat" to "Asia/Kolkata",
        "kathmandu" to "Asia/Kathmandu", "nepal" to "Asia/Kathmandu", "colombo" to "Asia/Colombo", "sri lanka" to "Asia/Colombo",
        "dhaka" to "Asia/Dhaka", "bangladesh" to "Asia/Dhaka", "karachi" to "Asia/Karachi", "pakistan" to "Asia/Karachi", "dubai" to "Asia/Dubai",
        "abu dhabi" to "Asia/Dubai", "uae" to "Asia/Dubai", "doha" to "Asia/Qatar", "qatar" to "Asia/Qatar", "riyadh" to "Asia/Riyadh",
        "saudi arabia" to "Asia/Riyadh", "tel aviv" to "Asia/Jerusalem", "israel" to "Asia/Jerusalem", "istanbul" to "Europe/Istanbul",
        "turkey" to "Europe/Istanbul", "cairo" to "Africa/Cairo", "egypt" to "Africa/Cairo", "nairobi" to "Africa/Nairobi",
        "kenya" to "Africa/Nairobi", "lagos" to "Africa/Lagos", "nigeria" to "Africa/Lagos", "johannesburg" to "Africa/Johannesburg",
        "cape town" to "Africa/Johannesburg", "south africa" to "Africa/Johannesburg", "london" to "Europe/London", "uk" to "Europe/London",
        "england" to "Europe/London", "britain" to "Europe/London", "edinburgh" to "Europe/London", "manchester" to "Europe/London",
        "oxford" to "Europe/London", "cambridge" to "Europe/London", "dublin" to "Europe/Dublin", "ireland" to "Europe/Dublin",
        "lisbon" to "Europe/Lisbon", "portugal" to "Europe/Lisbon", "madrid" to "Europe/Madrid", "barcelona" to "Europe/Madrid",
        "spain" to "Europe/Madrid", "paris" to "Europe/Paris", "france" to "Europe/Paris", "brussels" to "Europe/Brussels",
        "amsterdam" to "Europe/Amsterdam", "netherlands" to "Europe/Amsterdam", "berlin" to "Europe/Berlin", "munich" to "Europe/Berlin",
        "frankfurt" to "Europe/Berlin", "germany" to "Europe/Berlin", "zurich" to "Europe/Zurich", "geneva" to "Europe/Zurich",
        "bern" to "Europe/Zurich", "interlaken" to "Europe/Zurich", "lucerne" to "Europe/Zurich", "zermatt" to "Europe/Zurich",
        "switzerland" to "Europe/Zurich", "vienna" to "Europe/Vienna", "austria" to "Europe/Vienna", "rome" to "Europe/Rome",
        "milan" to "Europe/Rome", "venice" to "Europe/Rome", "florence" to "Europe/Rome", "italy" to "Europe/Rome", "prague" to "Europe/Prague",
        "budapest" to "Europe/Budapest", "warsaw" to "Europe/Warsaw", "copenhagen" to "Europe/Copenhagen", "stockholm" to "Europe/Stockholm",
        "oslo" to "Europe/Oslo", "helsinki" to "Europe/Helsinki", "athens" to "Europe/Athens", "santorini" to "Europe/Athens",
        "mykonos" to "Europe/Athens", "crete" to "Europe/Athens", "greece" to "Europe/Athens", "moscow" to "Europe/Moscow", "cet" to "Europe/Paris",
        "cest" to "Europe/Paris", "gmt" to "Etc/UTC", "utc" to "Etc/UTC", "bst" to "Europe/London", "new york" to "America/New_York",
        "nyc" to "America/New_York", "boston" to "America/New_York", "washington" to "America/New_York", "miami" to "America/New_York",
        "toronto" to "America/Toronto", "montreal" to "America/Toronto", "est" to "America/New_York", "edt" to "America/New_York",
        "eastern time" to "America/New_York", "chicago" to "America/Chicago", "houston" to "America/Chicago", "dallas" to "America/Chicago",
        "austin" to "America/Chicago", "central time" to "America/Chicago", "cst" to "America/Chicago", "denver" to "America/Denver",
        "mountain time" to "America/Denver", "phoenix" to "America/Phoenix", "los angeles" to "America/Los_Angeles", "la" to "America/Los_Angeles",
        "san francisco" to "America/Los_Angeles", "sf" to "America/Los_Angeles", "silicon valley" to "America/Los_Angeles",
        "bay area" to "America/Los_Angeles", "seattle" to "America/Los_Angeles", "vancouver" to "America/Vancouver",
        "pacific time" to "America/Los_Angeles", "pst" to "America/Los_Angeles", "pdt" to "America/Los_Angeles", "honolulu" to "Pacific/Honolulu",
        "hawaii" to "Pacific/Honolulu", "mexico city" to "America/Mexico_City", "mexico" to "America/Mexico_City",
        "sao paulo" to "America/Sao_Paulo", "rio" to "America/Sao_Paulo", "brazil" to "America/Sao_Paulo",
        "buenos aires" to "America/Argentina/Buenos_Aires", "argentina" to "America/Argentina/Buenos_Aires", "lima" to "America/Lima",
        "bogota" to "America/Bogota", "sydney" to "Australia/Sydney", "melbourne" to "Australia/Melbourne", "canberra" to "Australia/Sydney",
        "brisbane" to "Australia/Brisbane", "adelaide" to "Australia/Adelaide", "perth" to "Australia/Perth", "darwin" to "Australia/Darwin",
        "aest" to "Australia/Sydney", "aedt" to "Australia/Sydney", "auckland" to "Pacific/Auckland", "wellington" to "Pacific/Auckland",
        "new zealand" to "Pacific/Auckland", "nz" to "Pacific/Auckland"
    )

    val NAMES: Map<String, String> = mapOf(
        "sg" to "Singapore", "sgt" to "Singapore", "kl" to "Kuala Lumpur", "hkt" to "Hong Kong", "jst" to "Japan", "ist" to "India",
        "uae" to "the UAE", "uk" to "the UK", "cet" to "central Europe", "cest" to "central Europe", "gmt" to "GMT", "utc" to "UTC",
        "bst" to "the UK", "nyc" to "New York", "est" to "New York", "edt" to "New York", "eastern time" to "New York", "central time" to "Chicago",
        "cst" to "Chicago", "mountain time" to "Denver", "la" to "Los Angeles", "sf" to "San Francisco", "pacific time" to "Los Angeles",
        "pst" to "Los Angeles", "pdt" to "Los Angeles", "aest" to "Sydney", "aedt" to "Sydney", "nz" to "New Zealand", "rio" to "Rio",
        "netherlands" to "the Netherlands", "philippines" to "the Philippines", "bay area" to "the Bay Area",
        "ho chi minh city" to "Ho Chi Minh City", "sao paulo" to "São Paulo"
    )

    private val IANA: Map<String, String> by lazy {
        val out = LinkedHashMap<String, String>()
        try {
            ZoneId.getAvailableZoneIds().sorted().filter { "/" in it && !Regex("^(Etc|SystemV|US|posix|right)/").containsMatchIn(it) }
                .forEach { z -> out.putIfAbsent(z.substringAfterLast('/').replace('_', ' ').lowercase(), z) }
        } catch (e: Exception) { }
        out
    }

    /** "the UK time" -> "uk"; with [suffix] false the trailing "time" stays ("pacific time"). */
    fun key(words: String, suffix: Boolean = true): String {
        var t = words.trim().lowercase().replace(Regex("[’']s\\b"), "").replaceFirst(Regex("^(?:the|in|at)\\s+"), "")
        if (suffix) t = t.replaceFirst(Regex("\\s+(?:time|time zone|timezone|now|right now|currently)$"), "")
        t = t.replace("é", "e").replace("ã", "a").replace(Regex("[^a-z0-9 ]+"), " ")
        return t.replace(Regex("\\s+"), " ").trim()
    }

    private fun title(k: String) = k.split(" ").joinToString(" ") { w -> w.replaceFirstChar { it.uppercase() } }

    /** The place these words name, or null. */
    fun find(words: String): Place? {
        val whole = key(words, false)
        val k = if (whole in PLACES) whole else key(words)
        if (k.isEmpty() || k.length > 40) return null
        val zone = PLACES[k] ?: IANA[k] ?: return null
        return try { ZoneId.of(zone); Place(NAMES[k] ?: title(k), zone) } catch (e: Exception) { null }
    }

    /** A friendly name for a zone: the first place in the table that uses it, else its city part. */
    fun nameFor(zone: String): String =
        PLACES.entries.firstOrNull { it.value == zone && it.key.length > 3 }?.let { NAMES[it.key] ?: title(it.key) }
            ?: zone.substringAfterLast('/').replace('_', ' ')

    // ── sentences (core/world_time.py says exactly the same) ────────────────

    private fun half(t: LocalDateTime) = if (t.hour < 12) "AM" else "PM"
    /** 6:30 AM, or 3 PM on the hour. */
    fun clock(t: LocalDateTime) = if (t.minute == 0) "${t.hour % 12 + if (t.hour % 12 == 0) 12 else 0} ${half(t)}" else exact(t)
    /** 6:30 AM, 3:00 PM. */
    private fun exact(t: LocalDateTime) = "${if (t.hour % 12 == 0) 12 else t.hour % 12}:${t.minute.toString().padStart(2, '0')} ${half(t)}"

    /** "8 hours", "2 and a half hours", "5 hours 45 minutes", "half an hour". */
    fun gap(minutes: Int): String {
        val m = Math.abs(minutes); val h = m / 60; val r = m % 60
        val hours = "$h hour${if (h != 1) "s" else ""}"
        return when {
            r == 0 -> hours
            r == 30 -> if (h == 0) "half an hour" else "$h and a half hours"
            h == 0 -> "$r minutes"
            else -> "$hours $r minutes"
        }
    }

    private fun offset(at: Instant, z: ZoneId) = z.rules.getOffset(at).totalSeconds / 60

    /** Minutes [there] is ahead of [here] at this instant (negative: behind). */
    fun difference(at: Instant, there: ZoneId, here: ZoneId) = offset(at, there) - offset(at, here)

    private fun ahead(d: Int) = if (d == 0) "the same time as here" else "${gap(d)} ${if (d > 0) "ahead" else "behind"}"
    private fun day(t: LocalDate, base: LocalDate) = when (ChronoUnit.DAYS.between(base, t)) { 1L -> " tomorrow"; -1L -> " yesterday"; else -> "" }
    private fun next(t: LocalDate, base: LocalDate) = when (ChronoUnit.DAYS.between(base, t)) { 1L -> " the next day"; -1L -> " the day before"; else -> "" }
    private fun at(now: LocalDateTime, here: ZoneId) = now.atZone(here).toInstant()
    private fun local(i: Instant, z: ZoneId) = LocalDateTime.ofInstant(i, z)

    fun timeIn(place: Place, now: LocalDateTime, here: ZoneId, atHome: Boolean = false): String {
        val i = at(now, here); val there = local(i, place.id)
        val where = if (atHome) "at home in ${place.name}" else "in ${place.name}"
        return "It's ${exact(there)}${day(there.toLocalDate(), local(i, here).toLocalDate())} $where, ${ahead(difference(i, place.id, here))}."
    }

    fun diffSentence(place: Place, now: LocalDateTime, here: ZoneId): String {
        val d = difference(at(now, here), place.id, here)
        if (d == 0) return "${place.name} is on the same time as here."
        return "${place.name.replaceFirstChar { it.uppercase() }} is ${gap(d)} ${if (d > 0) "ahead" else "behind"}."
    }

    /** [whenHere] is a clock time here. */
    fun hereToThere(whenHere: LocalDateTime, place: Place, here: ZoneId): String {
        val dst = local(at(whenHere, here), place.id)
        return "${clock(whenHere)} here is ${clock(dst)}${next(dst.toLocalDate(), whenHere.toLocalDate())} in ${place.name}."
    }

    /** [whenThere] is a clock time in the place. */
    fun thereToHere(whenThere: LocalDateTime, place: Place, here: ZoneId): String {
        val dst = local(at(whenThere, place.id), here)
        return "${clock(whenThere)} in ${place.name} is ${clock(dst)}${next(dst.toLocalDate(), whenThere.toLocalDate())} here."
    }

    /** Between two places, neither of them here. */
    fun between(whenThere: LocalDateTime, from: Place, to: Place): String {
        val dst = ZonedDateTime.of(whenThere, from.id).withZoneSameInstant(to.id).toLocalDateTime()
        return "${clock(whenThere)} in ${from.name} is ${clock(dst)}${next(dst.toLocalDate(), whenThere.toLocalDate())} in ${to.name}."
    }

    /** The answer to "what time is it?": with the time at home when the phone is on another time zone. */
    fun nowWithHome(now: LocalDateTime, here: ZoneId, home: Place?): String {
        val i = at(now, here)
        if (home == null || difference(i, home.id, here) == 0) return "It's ${exact(now)}."
        val h = local(i, home.id)
        return "It's ${exact(now)} here and ${exact(h)}${day(h.toLocalDate(), now.toLocalDate())} at home in ${home.name}."
    }

    const val NO_HOME = "I don't know where home is yet. Say \"my home is\" and the city."

    fun atHome(now: LocalDateTime, here: ZoneId, home: Place?): String {
        if (home == null) return NO_HOME
        if (difference(at(now, here), home.id, here) == 0) return "It's ${exact(now)}, and you're on ${home.name} time."
        return timeIn(home, now, here, atHome = true)
    }

    // ── the phone's world_clock tool (plugins/world_clock.py on the PC) ──────

    private fun named(words: String, home: Place?): Pair<Place?, String?> {
        val w = words.trim().lowercase()
        if (w.isEmpty() || w in setOf("here", "local", "my time", "local time")) return null to null
        if (w in setOf("home", "at home", "back home")) return if (home != null) home to null else null to NO_HOME
        return find(words)?.let { it to null } ?: (null to "I don't know the time zone of ${words.trim()}. Try the nearest big city.")
    }

    /**
     * Answers the tool; for action "home" with a place, the place to save comes back as the second value and the
     * caller saves it. [now] is the phone's clock time and [here] its zone.
     */
    fun tool(a: JSONObject, now: LocalDateTime, here: ZoneId, home: Place?): Pair<String, Place?> {
        val action = a.optString("action", "time").lowercase()
        val words = a.optString("place").trim()
        if (action == "home") {
            if (words.isEmpty()) return (home?.let { "Home is ${it.name} (${it.zone})." } ?: NO_HOME) to null
            val p = find(words) ?: return "I don't know the time zone of $words. Try the nearest big city." to null
            return "Home is ${p.name} now (${p.zone})." to p
        }
        if (action == "convert") {
            val (src, e1) = named(a.optString("from"), home); if (e1 != null) return e1 to null
            val (dst, e2) = named(a.optString("to"), home); if (e2 != null) return e2 to null
            if (src == null && dst == null) return "Tell me which place to convert the time to." to null
            val nowThere = if (src == null) now else local(at(now, here), src.id)
            val raw = a.optString("time").trim()
            val exact24 = Regex("([01]?\\d|2[0-3]):([0-5]\\d)").matchEntire(raw)
            var w = if (exact24 != null) nowThere.withHour(exact24.groupValues[1].toInt()).withMinute(exact24.groupValues[2].toInt()).withSecond(0).withNano(0)
                else CommandRules.clockAt(raw, nowThere) ?: return "I couldn't read the time \"$raw\"." to null
            a.optString("date").takeIf { it.isNotBlank() }?.let { d ->
                w = try { LocalDate.parse(d.take(10)).atTime(w.toLocalTime()) } catch (e: Exception) { return "I couldn't read the date \"$d\"." to null } }
            return when {
                dst == null -> thereToHere(w, src!!, here)
                src == null -> hereToThere(w, dst, here)
                else -> between(w, src, dst)
            } to null
        }
        if (words.lowercase() in setOf("home", "at home", "back home"))
            return (if (action == "time") atHome(now, here, home) else home?.let { diffSentence(it, now, here) } ?: NO_HOME) to null
        val (p, e) = named(words, home); if (e != null) return e to null
        if (p == null) return nowWithHome(now, here, home) to null
        return (if (action == "difference") diffSentence(p, now, here) else timeIn(p, now, here)) to null
    }
}
