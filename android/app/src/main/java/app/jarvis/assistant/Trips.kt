package app.jarvis.assistant

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId

/**
 * The coming trips with their flights, stays and tickets, copied from the PC (plugins/trips.py, for_phone) each time
 * it is linked. Read from the phone itself, so the plan is there on a plane and without roaming. Read only here:
 * bookings are found and changed on the PC. Days and times are what the clock at each place shows, as the PC wrote them.
 */
object Trips {
    private const val NONE = "No trip is saved on this phone. Trips come from the PC: ask Jarvis there to put your trip together."
    private val RIDES = setOf("flight", "train", "bus", "ferry")

    private class Entry(val day: LocalDate, val time: String, val kind: String, val text: String, val at: Long, val until: Long)
    private class Trip(val name: String, val start: LocalDate?, val end: LocalDate?, val pack: List<String>, val plan: List<Entry>)

    private fun date(s: String): LocalDate? = try { LocalDate.parse(s) } catch (e: Exception) { null }

    private fun read(a: JSONArray): List<Trip> = (0 until a.length()).mapNotNull { a.optJSONObject(it) }.map { o ->
        val p = o.optJSONArray("plan") ?: JSONArray(); val k = o.optJSONArray("pack") ?: JSONArray()
        val start = date(o.optString("start"))
        Trip(o.optString("name"), start, date(o.optString("end")) ?: start, (0 until k.length()).map { k.optString(it) },
            (0 until p.length()).mapNotNull { p.optJSONObject(it) }.mapNotNull { e ->
                date(e.optString("day"))?.let { d -> Entry(d, e.optString("time"), e.optString("kind"), e.optString("text"), e.optLong("at"), e.optLong("until")) } })
    }

    private fun count(t: Trip, today: LocalDate): String = t.name + when {
        t.start == null -> ", no date yet"
        t.start.isAfter(today) -> (t.start.toEpochDay() - today.toEpochDay()).let { if (it == 1L) " tomorrow" else " in $it days, ${Days.day(t.start, today)}" }
        t.end == today -> ", last day today"
        else -> ", until ${Days.day(t.end!!, today)}"
    } + if (t.pack.isEmpty()) "" else ", ${t.pack.size} still to pack"

    private fun line(e: Entry, today: LocalDate) =
        Days.day(e.day, today).replaceFirstChar { it.uppercase() } + (if (e.time.isEmpty()) "" else " at ${e.time}") + ": " + e.text

    /**
     * [ask]: "list", "flight" (any ride), "stay", "next" or "pack"; anything else is the whole plan. [name] picks a trip.
     * The second value is false when there is nothing to tell.
     */
    fun say(a: JSONArray, ask: String, name: String, now: LocalDateTime, zone: ZoneId = ZoneId.systemDefault()): Pair<String, Boolean> {
        val today = now.toLocalDate(); val s = now.atZone(zone).toEpochSecond()
        val all = read(a).filter { it.end == null || !it.end.isBefore(today) || it.plan.any { e -> e.until >= s } }
        val w = name.trim().lowercase()
        val trips = all.filter { w.isEmpty() || w in it.name.lowercase() || it.name.lowercase() in w }
        val t = trips.firstOrNull() ?: return (if (all.isEmpty()) NONE else "No trip called $name is saved here. There is ${all.joinToString(" and ") { it.name }}.") to false
        val ahead = trips.flatMap { it.plan }.filter { it.until >= s }
        fun first(what: String, e: Entry?) = if (e == null) "No $what that is still ahead is saved on this phone." to false else line(e, today) to true
        return when (ask) {
            "list" -> trips.joinToString("\n") { count(it, today) } to true
            "flight" -> ahead.filter { it.kind in RIDES && it.at >= s }.let { l -> first("flight or train", l.filter { it.kind == "flight" }.ifEmpty { l }.minByOrNull { it.at }) }
            "stay" -> ahead.filter { it.kind == "stay" }.let { l ->
                l.filter { it.at <= s }.maxByOrNull { it.at }?.let { it.text.removePrefix("Check in: ") to true } ?: first("place to stay", l.minByOrNull { it.at }) }
            "next" -> first("booking", ahead.filter { it.at >= s }.minByOrNull { it.at })
            "pack" -> (if (t.pack.isEmpty()) "Nothing is left on the packing list for ${t.name}." else "Still to pack for ${t.name}: ${t.pack.joinToString(", ")}") to true
            else -> (count(t, today) + "\n" + t.plan.groupBy { it.day }.toSortedMap().entries.joinToString("\n") { (d, l) ->
                Days.day(d, today).replaceFirstChar { it.uppercase() } + "\n" + l.joinToString("\n") { "  ${it.time} ${it.text}".trimEnd() } }).trim() to true
        }
    }

    // ── on the phone ─────────────────────────────────────────────────────────

    private fun sp(c: Context) = c.applicationContext.getSharedPreferences("jarvis_life", Context.MODE_PRIVATE)

    fun fromPc(c: Context, a: JSONArray) { sp(c).edit().putString("trips", a.toString()).commit() }

    fun tool(c: Context, a: JSONObject): Pair<String, Boolean> {
        val saved = try { JSONArray(sp(c).getString("trips", "[]")) } catch (e: Exception) { JSONArray() }
        val zone = ZoneId.systemDefault()
        return say(saved, a.optString("ask"), a.optString("trip"), LocalDateTime.ofInstant(Instant.ofEpochMilli(System.currentTimeMillis()), zone), zone)
    }
}
