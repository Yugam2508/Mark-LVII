package app.jarvis.assistant

import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.time.Duration
import java.time.LocalDateTime
import java.time.temporal.ChronoUnit
import java.util.Locale
import java.util.concurrent.TimeUnit
import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.roundToInt

/**
 * When to leave for the next event that has a place, from where the phone is and the way the user is moving. The same
 * free services and sums as the PC (plugins/travel_advisor.py): OpenStreetMap's Nominatim finds the place, OSRM the road.
 */
object LeaveBy {
    /** [minutes] is the way itself; [leave] also has the spare minutes in it. [rough]: no road was found, only a distance. */
    class Trip(val event: Agenda.Event, val minutes: Int, val leave: LocalDateTime, val rough: Boolean, val how: GoHow)

    private const val NOMINATIM = "https://nominatim.openstreetmap.org/search"
    private const val OSRM = "https://router.project-osrm.org/route/v1/driving"
    private const val USER_AGENT = "JARVIS-personal-assistant/1.0"
    private const val DETOUR = 1.3
    private const val HERE_M = 200
    /** Longer than this, the map found another town's "Main Library", or it isn't a trip one makes this way. */
    private const val TOO_FAR_MIN = 6 * 60

    // ── which event ──────────────────────────────────────────────────────────

    /** Next timed event with a real place that starts within [hours]. */
    fun next(events: List<Agenda.Event>, now: LocalDateTime, hours: Long = 4): Agenda.Event? =
        events.filter { !it.allDay && it.start.isAfter(now) && !it.start.isAfter(now.plusHours(hours)) && place(it.place) != null }.minByOrNull { it.start }

    private val LINK = Regex("(?:https?://|www\\.)\\S+|\\S+@\\S+\\.\\S+|\\b(?:[\\w-]+\\.)+(?:com|us|net|org|io|me|app|link|sg|uk)\\b(?:/\\S*)?", RegexOption.IGNORE_CASE)
    private val COORDINATES = Regex("(-?\\d{1,2}(?:\\.\\d+)?)\\s*,\\s*(-?\\d{1,3}(?:\\.\\d+)?)")
    /** Words that name no spot on a map, alone or together: "Microsoft Teams Meeting", "Meeting room 3", "Call 6123 4567". */
    private val NOWHERE = ("zoom teams microsoft ms google meet meeting hangout hangouts webex cisco skype facetime whatsapp telegram discord slack online virtual virtually remote remotely video conference " +
        "webinar livestream youtube call phone telephone tel mobile dial in join link url id pin passcode password code see invite description details below here via on over by at the my our your and or to be a an " +
        "tbc tbd tba confirmed decided announced none nil room rm level lvl floor desk boardroom office home work").split(' ').toSet()

    /** The part of a calendar's place that can be looked up on a map, or null: "Zoom / 21 Lower Kent Ridge Road" is the road. */
    fun place(s: String): String? {
        val one = s.replace(LINK, " ").replace(Regex("#\\S*\\d\\S*"), " ").replace(Regex("\\s*\\n\\s*"), ", ").replace(Regex("[\\s\\p{Cntrl}]+"), " ").trim(' ', ',', ';', '-', ':')
        if (COORDINATES.matches(one)) return one
        val parts = one.split(Regex("[,;/|()]| or ")).map { it.trim() }.filter { it.isNotEmpty() }
        fun words(p: String) = p.lowercase().split(Regex("[^\\p{L}\\p{M}\\p{N}]+")).filter { w -> w.any { it.isLetter() } }
        val kept = parts.filter { p -> words(p).let { w -> w.isEmpty() || w.any { it !in NOWHERE } } }
        // A number alone is a phone number or a postcode, and the same postcode is in many countries.
        if (kept.none { p -> words(p).any { w -> w !in NOWHERE && (w.count { it.isLetter() } > 1 || Character.isIdeographic(w.codePointAt(0))) } }) return null
        return if (kept.size == parts.size) one else kept.joinToString(", ")
    }

    // ── how long ─────────────────────────────────────────────────────────────

    /** Minutes for a road of [metres] that a car drives in [seconds]. OSRM's public server only knows cars, so the others go by distance. */
    fun minutes(metres: Double, seconds: Double, how: GoHow): Int {
        val min = when (how) { GoHow.DRIVE -> seconds / 60; GoHow.WALK -> metres / 1000 / 4.8 * 60; GoHow.RUN -> metres / 1000 / 9 * 60; GoHow.CYCLE -> metres / 1000 / 15 * 60 }
        return max(1, ceil(min - 1e-6).toInt())
    }

    /** For when no road can be asked for: streets are not straight lines, and a car in town makes 30 km/h. */
    fun roughly(straight: Double, how: GoHow): Int = (straight * DETOUR).let { minutes(it, it / 1000 / 30 * 3600, how) }

    // ── the sentences ────────────────────────────────────────────────────────

    private fun span(min: Int): String {
        fun n(x: Int, what: String) = "$x $what${if (x == 1) "" else "s"}"
        return if (min < 60) n(min, "minute") else n(min / 60, "hour") + if (min % 60 == 0) "" else " and ${n(min % 60, "minute")}"
    }

    fun say(t: Trip, now: LocalDateTime): String {
        val what = GoNews.speakable(t.event.title).let { Missed.clip(it, 60) }.trimEnd('.', '!', ' ').let { if (it.none(Char::isLetterOrDigit) || it == "(no title)") "your next event" else it }
        val way = "${span(t.minutes)} " + when (t.how) { GoHow.WALK -> "on foot"; GoHow.RUN -> "at a run"; GoHow.CYCLE -> "by bike"; GoHow.DRIVE -> "by car" }
        val left = (Duration.between(now, t.leave).seconds / 60.0).roundToInt()
        return when {
            !now.isBefore(t.event.start) -> "${what.replaceFirstChar { it.uppercase() }} has already started."
            left > 0 -> "Leave in about ${span(left)} for $what."
            left > -2 -> "Time to go: $what."
            else -> "You should have left ${span(-left)} ago for $what."
        } + if (t.rough) " It is roughly $way; I couldn't check the roads." else " It is about $way."
    }

    /** Speak an alert now? Once when 10 minutes remain, once when it is time; a changed event starts over. */
    class Nudge {
        /** 1: the early one was said, 2: both. A new estimate on the way doesn't bring one back. */
        private val told = object : LinkedHashMap<Agenda.Event, Int>() {
            override fun removeEldestEntry(eldest: MutableMap.MutableEntry<Agenda.Event, Int>) = size > 20
        }

        @Synchronized fun due(t: Trip, now: LocalDateTime): Boolean {
            if (!now.isBefore(t.event.start)) return false
            val before = told[t.event] ?: 0
            val left = Duration.between(now, t.leave)
            val stage = when {
                left <= Duration.ZERO -> 2
                before == 0 && left <= Duration.ofMinutes(2) -> 2   // seen late: one alert, not two in a row
                left <= Duration.ofMinutes(10) -> 1
                else -> 0
            }
            if (stage <= before) return false
            told[t.event] = stage
            return true
        }
    }

    // ── the map ──────────────────────────────────────────────────────────────

    /** null: the map doesn't know it. Kept too, so that it isn't asked again every few minutes. */
    private val found = object : LinkedHashMap<String, Pair<Double, Double>?>(16, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, Pair<Double, Double>?>) = size > 100
    }
    private val asking = Any()

    private fun get(http: OkHttpClient, url: okhttp3.HttpUrl): String =
        http.newCall(Request.Builder().url(url).header("User-Agent", USER_AGENT).header("Accept", "application/json").build()).execute().use { r ->
            if (!r.isSuccessful) throw IOException("the map service answered ${r.code}")
            r.body?.string().orEmpty()
        }

    /** One request at a time, as Nominatim's rules ask. No answer isn't remembered, "not found" is. */
    private fun geocode(http: OkHttpClient, base: String, address: String): Pair<Double, Double>? = synchronized(asking) {
        COORDINATES.matchEntire(address)?.let { return it.groupValues[1].toDouble() to it.groupValues[2].toDouble() }
        val key = address.lowercase()
        if (key in found) return found[key]
        val url = base.toHttpUrl().newBuilder().addQueryParameter("q", address).addQueryParameter("format", "json").addQueryParameter("limit", "1").build()
        try {
            JSONArray(get(http, url)).optJSONObject(0)?.let { it.getDouble("lat") to it.getDouble("lon") }.also { found[key] = it }
        } catch (e: Exception) { null }
    }

    /** Metres and driving seconds. Where the phone is goes out rounded to about 100 m: enough for the minutes, and not a front door. */
    private fun road(http: OkHttpClient, base: String, a: Pair<Double, Double>, b: Pair<Double, Double>): Pair<Double, Double>? = try {
        val way = String.format(Locale.ROOT, "%.3f,%.3f;%.6f,%.6f", a.second, a.first, b.second, b.first)
        val o = JSONObject(get(http, base.toHttpUrl().newBuilder().addPathSegment(way).addQueryParameter("overview", "false").build()))
        if (o.optString("code") != "Ok") null else o.getJSONArray("routes").getJSONObject(0).let { it.getDouble("distance") to it.getDouble("duration") }
    } catch (e: Exception) { null }

    /**
     * Blocking, off the main thread. [from] is latitude and longitude. null when the place can't be found, when the user
     * is there already, or when it is so far that the map must have meant somewhere else.
     */
    fun plan(http: OkHttpClient, event: Agenda.Event, from: Pair<Double, Double>, how: GoHow, bufferMin: Int = 5, geocodeUrl: String = NOMINATIM, routeUrl: String = OSRM): Trip? {
        if (event.allDay) return null
        val where = place(event.place) ?: return null
        val quick = http.newBuilder().callTimeout(8, TimeUnit.SECONDS).build()
        val to = geocode(quick, geocodeUrl, where) ?: return null
        val straight = Places.metres(from.first, from.second, to.first, to.second)
        if (straight < HERE_M || roughly(straight, how) > TOO_FAR_MIN) return null
        val road = road(quick, routeUrl, from, to)
        val min = road?.let { minutes(it.first, it.second, how) } ?: roughly(straight, how)
        return Trip(event, min, event.start.minusMinutes(min.toLong() + bufferMin).truncatedTo(ChronoUnit.MINUTES), road == null, how)
    }
}
