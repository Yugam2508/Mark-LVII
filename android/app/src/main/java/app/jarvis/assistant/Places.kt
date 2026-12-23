package app.jarvis.assistant

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationManager
import android.os.Build
import android.os.Looper
import org.json.JSONObject
import java.time.LocalDateTime
import java.time.ZoneId
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.math.asin
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * The places you have named ("this is home") and reminders tied to them ("remind me to buy milk when I leave work").
 * Places stay in the app's own storage on this phone: they are not part of Jarvis's memory, which reaches the PC, and
 * no position is ever put in what Jarvis says or writes down. This part has no Android types and is unit-tested;
 * [PlaceStore] keeps them, and [TriggerEngine] hands the watching to Android.
 */
object Places {
    class Place(val name: String, val lat: Double, val lon: Double, val at: Long)

    private val ALIAS = mapOf("house" to "home", "place" to "home", "apartment" to "home", "flat" to "home", "office" to "work", "workplace" to "work", "job" to "work")

    /** "my house", "The Office" and "work" as one name each. */
    fun key(name: String): String {
        val k = name.trim().lowercase().replace(Regex("^(?:(?:my|the|our|back)\\s+)+"), "").replace(Regex("[^\\p{L}\\p{N}]+"), "_").trim('_')
        return ALIAS[k] ?: k
    }

    /** The name as it is said back: "home" for "my house", otherwise the user's own words. */
    fun say(name: String): String = key(name).takeIf { it in ALIAS.values } ?: name.trim().replace(Regex("^(?:my|our)\\s+", RegexOption.IGNORE_CASE), "")

    /** Metres between two positions. */
    fun metres(lat1: Double, lon1: Double, lat2: Double, lon2: Double): Double {
        val a = sin(Math.toRadians(lat2 - lat1) / 2).pow(2) + cos(Math.toRadians(lat1)) * cos(Math.toRadians(lat2)) * sin(Math.toRadians(lon2 - lon1) / 2).pow(2)
        return 2 * 6_371_000 * asin(sqrt(a))
    }

    private val WINDS = listOf("north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west")

    /** "About 350 m to the north-east", from where the phone is. */
    fun away(lat: Double, lon: Double, toLat: Double, toLon: Double): String {
        val m = metres(lat, lon, toLat, toLon)
        if (m < 40) return "Right about here"
        val r = Math.toRadians(toLon - lon); val a = Math.toRadians(lat); val b = Math.toRadians(toLat)
        val deg = (Math.toDegrees(atan2(sin(r) * cos(b), cos(a) * sin(b) - sin(a) * cos(b) * cos(r))) + 360) % 360
        val far = if (m < 1000) "${(m / 10).roundToInt() * 10} m" else if (m < 10_000) "%.1f km".format(java.util.Locale.ENGLISH, m / 1000) else "${(m / 1000).roundToInt()} km"
        return "About $far to the ${WINDS[((deg + 22.5) / 45).toInt() % 8]}"
    }

    // ── crossing the circle ──────────────────────────────────────────────────

    /** Within this long after Android starts watching, "entering" means you were there already. */
    const val SETTLE_MS = 3 * 60_000L

    class Crossing(val fires: Boolean, val inside: Boolean)

    /**
     * Whether a crossing counts. Android says "entering" each time it starts watching a place you are in, so what
     * matters is whether you were outside before. [inside] is what was known: null when nothing was.
     */
    fun crossing(arrive: Boolean, entering: Boolean, inside: Boolean?, watchedMs: Long): Crossing = when {
        !entering -> Crossing(!arrive && inside != false, false)
        else -> Crossing(arrive && (inside == false || (inside == null && watchedMs > SETTLE_MS)), true)
    }

    /** Inside, outside, or null when the position is too vague to tell. */
    fun inside(metres: Double, accuracy: Float, radius: Float): Boolean? = when {
        metres > radius + accuracy -> false
        metres <= radius && accuracy <= max(radius, 100f) -> true
        else -> null
    }

    // ── the sentences ────────────────────────────────────────────────────────

    private const val WHEN = "(when|whenever|every time|each time|next time|the next time|once|as soon as) i"
    /** Not a place: "when I get back from lunch", "when I leave for Paris", "when I leave him", "when I get home tonight". */
    private const val NOT = "(?!(?:a|an|and|or|if|for|from|in|on|at|to|that|about|with|it|him|her|them|you|this|these|those|know|sleep|bed|early|late|later|again|until|after|before|tonight|tomorrow|today|now|soon|time|next|every|please|remind|tell|by|around|when|once|then)\\b)"
    private const val PLACE = "((?:the |my |our )?$NOT[\\p{L}][\\p{L}'&-]*(?: $NOT[\\p{L}'&-]+){0,2})"
    /** With "get" and "come" only home needs no "to": "when I get tired" is no place. */
    private const val GO = "(?: ?(arrive|arrived|arriving) (?:back )?(?:at )?$PLACE| ?(reach) $PLACE| ?(get|come|am|got) (?:back )?(?:to|at) $PLACE| ?(get|come|am|got|back) (?:back )?(home)| ?(leave|left|leaving) $PLACE| ?(leave|leaving)(?: here)?)"
    private const val ME = "(?:please )?(?:remind|tell) me (?:to|that|about) "
    private val AFTER = Regex("(?:remind|tell) me (?:to|that|about) (.+?),? $WHEN$GO", setOf(RegexOption.IGNORE_CASE))
    private val FIRST = Regex("$WHEN$GO,? $ME(.+)", setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL))
    private val MIDDLE = Regex("remind me $WHEN$GO (?:to|that|about) (.+)", setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL))
    private val NAMING = Regex("(?:remember|save) (?:this|the) (?:place|spot|location) as (.{2,40})|this (?:place )?is ((?:my |the |our )?(?:home|house|work|office|workplace|gym|school|flat|apartment)|my place)", RegexOption.IGNORE_CASE)

    fun rule(asWritten: String): CommandRules.Hit? {
        val s = asWritten.trim().trimEnd('.', '!').trim().replace(Regex("(when|time|once|as soon as) i'm ", RegexOption.IGNORE_CASE), "$1 I am ")
        NAMING.matchEntire(s)?.let { return CommandRules.Hit("remember_place", JSONObject().put("name", say(it.groupValues[1] + it.groupValues[2]))) }
        val (m, what, first) = AFTER.matchEntire(s)?.let { Triple(it, it.groupValues[1], 2) }
            ?: FIRST.matchEntire(s)?.let { Triple(it, it.groupValues.last(), 1) }
            ?: MIDDLE.matchEntire(s)?.let { Triple(it, it.groupValues.last(), 1) } ?: return null
        val go = m.groupValues.subList(first + 1, first + 12).filter { it.isNotEmpty() }
        val leaves = go[0].startsWith("lea", true) || go[0].equals("left", true)
        val place = go.getOrNull(1) ?: "here"
        val each = m.groupValues[first].lowercase() in setOf("whenever", "every time", "each time")
        return CommandRules.Hit("reminder_add", JSONObject().put("what", what.trim().replaceFirstChar { it.uppercase() })
            .put("place", (if (leaves) "leave " else "arrive ") + say(place)).apply { if (each) put("repeat", "daily") })
    }

    // ── reminders at a place ─────────────────────────────────────────────────

    fun isReminder(r: Triggers.Rule) = r.isPlace && what(r) != null

    fun what(r: Triggers.Rule): String? = listOf(Triggers.REMIND, Triggers.REMIND_EACH).firstOrNull { r.action.startsWith(it) }?.let { r.action.removePrefix(it) }

    /** "Buy milk, when you leave work". */
    fun line(r: Triggers.Rule): String = "${what(r)}, ${if (r.action.startsWith(Triggers.REMIND_EACH)) "each time" else "when"} you ${if (r.kind == Triggers.ARRIVE) "get to" else "leave"} ${where(r.place)}"
        .replace("get to home", "get home") + if (r.placed) "" else " (I don't know where that is yet)"

    fun where(place: String) = if (place == "here") "this spot" else place

    fun toJson(l: Map<String, Place>): String = JSONObject().apply { l.forEach { (k, p) -> put(k, JSONObject().put("name", p.name).put("lat", p.lat).put("lon", p.lon).put("at", p.at)) } }.toString()

    fun fromJson(s: String?): Map<String, Place> = try {
        val o = JSONObject(s ?: "{}")
        o.keys().asSequence().associateWith { k -> o.getJSONObject(k).let { Place(it.getString("name"), it.getDouble("lat"), it.getDouble("lon"), it.optLong("at")) } }
    } catch (e: Exception) { emptyMap() }
}

/** Named places, and what is known about being in them. In this app's private storage, which Android's backup leaves out too. */
object PlaceStore {
    private fun sp(c: Context) = c.applicationContext.getSharedPreferences("jarvis_places", Context.MODE_PRIVATE)

    fun all(c: Context): Map<String, Places.Place> = Places.fromJson(sp(c).getString("places", "{}"))
    fun get(c: Context, name: String): Places.Place? = all(c)[Places.key(name)]

    @Synchronized fun save(c: Context, name: String, lat: Double, lon: Double, at: Long = System.currentTimeMillis()) {
        sp(c).edit().putString("places", Places.toJson(all(c) + (Places.key(name) to Places.Place(name, lat, lon, at)))).commit()
    }

    /** True the first time only: moving older places is offered once ([PlaceActions.offer]). */
    @Synchronized fun firstOffer(c: Context): Boolean = !sp(c).getBoolean("offered", false).also { sp(c).edit().putBoolean("offered", true).commit() }

    fun inside(c: Context, id: String): Boolean? = when (sp(c).getInt("in_$id", -1)) { 1 -> true; 0 -> false; else -> null }
    fun watchedSince(c: Context, id: String): Long = sp(c).getLong("since_$id", 0L)
    fun setInside(c: Context, id: String, inside: Boolean?) = sp(c).edit().putInt("in_$id", if (inside == null) -1 else if (inside) 1 else 0).commit()
    fun watching(c: Context, id: String) = sp(c).edit().putLong("since_$id", System.currentTimeMillis()).commit()
    fun drop(c: Context, id: String) = sp(c).edit().remove("in_$id").remove("since_$id").commit()

    // ── where the phone is ───────────────────────────────────────────────────

    fun precise(c: Context) = c.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED

    /** Good enough to pin a place to. */
    fun good(l: Location) = l.accuracy <= 150f && System.currentTimeMillis() - l.time < 2 * 60_000L

    /** Where the phone is now. Waits up to [wait] ms for a new position, except on the main thread; then the last known one. */
    fun now(c: Context, wait: Long = 10_000L): Location? {
        if (!precise(c)) return null
        val lm = c.getSystemService(LocationManager::class.java) ?: return null
        val last = try { lm.getProviders(true).mapNotNull { lm.getLastKnownLocation(it) }.maxByOrNull { it.time } } catch (e: SecurityException) { return null }
        if ((last != null && good(last)) || Looper.myLooper() == Looper.getMainLooper()) return last
        val providers = listOf("fused", LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER).filter { try { lm.isProviderEnabled(it) } catch (e: Exception) { false } }
        if (providers.isEmpty()) return last
        val got = java.util.Collections.synchronizedList(ArrayList<Location>())
        val done = CountDownLatch(1)
        val stop = android.os.CancellationSignal()
        val left = java.util.concurrent.atomic.AtomicInteger(providers.size)
        fun take(l: Location?) { if (l != null) got += l; if ((l != null && good(l)) || left.decrementAndGet() == 0) done.countDown() }
        val old = ArrayList<android.location.LocationListener>()
        try {
            providers.forEach { p ->
                if (Build.VERSION.SDK_INT >= 30) lm.getCurrentLocation(p, stop, { it.run() }) { take(it) }
                else android.location.LocationListener { take(it) }.let { old += it; @Suppress("DEPRECATION") lm.requestSingleUpdate(p, it, Looper.getMainLooper()) }
            }
            done.await(wait, TimeUnit.MILLISECONDS)
        } catch (e: SecurityException) { } finally { stop.cancel(); old.forEach { lm.removeUpdates(it) } }
        return synchronized(got) { got.minByOrNull { it.accuracy } } ?: last
    }

    // ── what the tools do ────────────────────────────────────────────────────

    /** "This is home": pins the name to this spot, and sets the reminders that were waiting for it. */
    fun remember(c: Context, name: String): PhoneActions.Result {
        val say = Places.say(name)
        if (Places.key(say).isEmpty() || Places.key(say) == "here") return PhoneActions.Result(false, "What should I call it?")
        if (!precise(c)) return PhoneActions.Result(false, "I need the precise location for that. ${PlaceAccess.ask(c)} Then say it again.")
        val l = now(c) ?: return PhoneActions.Result(false, "The phone has no position right now. Is Location switched on?")
        if (!good(l)) return PhoneActions.Result(false, "The position isn't exact enough here. Try again by a window or outside.")
        save(c, say, l.latitude, l.longitude)
        val waiting = TriggerEngine.placed(c, say, l.latitude, l.longitude, there = true)
        return PhoneActions.Result(true, "Saved this spot as $say, on this phone only." + when (waiting) { 0 -> ""; 1 -> " The reminder that was waiting for it is set."; else -> " The $waiting reminders that were waiting for it are set." })
    }

    /** Says how far and which way, or opens the directions; the position itself is never put into words. */
    fun find(c: Context, name: String, directions: Boolean): PhoneActions.Result {
        val p = get(c, name)
        val at = p?.let { it.lat to it.lon } ?: TriggerEngine.spot(c, name) ?: return PhoneActions.Result(false, "No place saved by that name")
        if (directions) return PhoneActions.run(c, "navigate", JSONObject().put("where", "${at.first},${at.second}")).let { if (it.ok) PhoneActions.Result(true, "Directions to $name are open") else it }
        val saved = p?.takeIf { it.at > 0 }?.let { ", saved " + Days.whole(LocalDateTime.ofInstant(java.time.Instant.ofEpochMilli(it.at), ZoneId.systemDefault()), java.time.LocalDate.now()) }.orEmpty()
        val here = now(c) ?: return PhoneActions.Result(true, "I know where it is$saved, but not where the phone is now. I can open the directions.")
        return PhoneActions.Result(true, Places.away(here.latitude, here.longitude, at.first, at.second) + saved + ". I can open the directions.")
    }
}
