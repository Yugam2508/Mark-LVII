package app.jarvis.assistant

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId

/**
 * Places and reminders at a place when the PC asks for them (plugins/_phone_places.py), and moving the places that
 * older versions kept in Jarvis's memory, which is synced, onto this phone alone. Positions come in with
 * place_import only; none ever goes back to the PC.
 */
object PlaceActions {
    val abilities = listOf("place_remind", "place_save", "place_find", "place_reminders", "place_unremind", "place_import")

    fun run(c: Context, action: String, a: JSONObject): PhoneActions.Result = when (action) {
        "place_remind" -> if (a.optString("what").isBlank()) PhoneActions.Result(false, "Remind them of what?")
            else if (c.getSystemService(android.app.NotificationManager::class.java)?.areNotificationsEnabled() == false) PhoneActions.Result(false, "Notifications are off for Jarvis on the phone, so a reminder couldn't show")
            else TriggerEngine.remindAt(c, a.optString("when"), a.optString("what").trim(), a.optBoolean("each"))
        "place_save" -> PlaceStore.remember(c, a.optString("name"))
        "place_find" -> PlaceStore.find(c, a.optString("name"), a.optBoolean("directions"))
        "place_reminders" -> TriggerEngine.reminders(c).map { Places.line(it) }.let { PhoneActions.Result(true, it.joinToString("; ").ifEmpty { "None" }, JSONObject().put("reminders", JSONArray(it))) }
        "place_unremind" -> unremind(c, a)
        else -> import(c, a.optJSONArray("places") ?: JSONArray())
    }

    /** By "id", exactly the one that was just set (undo); otherwise by its words. */
    private fun unremind(c: Context, a: JSONObject): PhoneActions.Result {
        val all = TriggerEngine.reminders(c)
        val hit = a.optString("id").let { id -> if (id.isNotEmpty()) all.filter { it.id == id } else matching(all, a.optString("what")) }
        if (hit.isEmpty()) return PhoneActions.Result(false, "No reminder at a place matches that")
        if (hit.size > 1) return PhoneActions.Result(false, "Several match. Ask which: " + hit.joinToString("; ") { Places.line(it) })
        TriggerEngine.remove(c, hit[0].id)
        return PhoneActions.Result(true, "Removed: ${Places.line(hit[0])}")
    }

    private fun matching(all: List<Triggers.Rule>, words: String): List<Triggers.Rule> =
        Reminders.find(all.mapIndexed { n, r -> Reminders.Item(-1 - n, Places.line(r), LocalDateTime.now()) }, words).map { all[-1 - it.id] }

    /** Takes in places by position. One that was saved here later stays as it is. */
    private fun import(c: Context, places: JSONArray): PhoneActions.Result {
        val names = JSONArray()
        for (n in 0 until minOf(places.length(), 100)) {
            val o = places.optJSONObject(n) ?: continue
            val name = o.optString("name").trim(); val lat = o.optDouble("lat"); val lon = o.optDouble("lon")
            if (Places.key(name).isEmpty() || !(lat in -90.0..90.0) || !(lon in -180.0..180.0)) continue
            take(c, name, lat, lon, o.optLong("at"))
            if (PlaceStore.get(c, name) != null) names.put(name)
        }
        return PhoneActions.Result(true, "${names.length()} place(s) kept on this phone", JSONObject().put("saved", names))
    }

    private fun take(c: Context, name: String, lat: Double, lon: Double, at: Long) {
        val have = PlaceStore.get(c, name)
        if (have != null && have.at >= at) return
        PlaceStore.save(c, Places.say(name), lat, lon, at)
        TriggerEngine.placed(c, name, lat, lon, there = null)
    }

    // ── places in the synced memory ──────────────────────────────────────────

    class Old(val entry: MemoryBook.Entry, val place: Places.Place)

    /** Only what older versions wrote themselves: "car was left at https://maps.google.com/?q=1.29,103.85". */
    fun old(entries: List<MemoryBook.Entry>): List<Old> = entries.mapNotNull { e ->
        val m = Regex("(.{1,60}) was left at https://maps\\.google\\.com/\\?q=-?[\\d.]+,-?[\\d.]+").matchEntire(e.value.trim()) ?: return@mapNotNull null
        val (lat, lon) = Triggers.position(e.value) ?: return@mapNotNull null
        val at = if (e.at > 0) e.at * 1000 else runCatching { LocalDate.parse(e.updated.take(10)).atStartOfDay(ZoneId.systemDefault()).toInstant().toEpochMilli() }.getOrDefault(0)
        Old(e, Places.Place(m.groupValues[1], lat, lon, at))
    }

    /** Puts the question on the screen, once. Returns what to add to the answer that is being given, or "". */
    fun offer(c: Context): String {
        val l = old(PhoneMemory.use(c) { it.all() })
        if (l.isEmpty() || Solo.approvals.waiting() != null || !PlaceStore.firstOffer(c)) return ""
        val names = l.joinToString(", ") { it.place.name }
        Solo.ask("Keep ${if (l.size == 1) "1 place" else "${l.size} places"} on this phone only", "$names: saved by an older version in Jarvis's memory, which is synced. Yes moves ${if (l.size == 1) "it" else "them"} here and forgets ${if (l.size == 1) "it" else "them"} there.") { move(c) }
        return " I've also put a question on the screen: move the places in the synced memory ($names) onto this phone only?"
    }

    fun move(c: Context): PhoneActions.Result {
        val l = old(PhoneMemory.use(c) { it.all() })
        if (l.isEmpty()) return PhoneActions.Result(true, "No places are left in the synced memory")
        l.forEach { take(c, it.place.name, it.place.lat, it.place.lon, it.place.at) }
        // Forgotten only once it is safely here.
        val safe = l.filter { PlaceStore.get(c, it.place.name) != null }
        PhoneMemory.use(c, change = true) { b -> safe.forEach { b.forget(it.entry, lines = true) } }
        Hub.shareMemory()
        return PhoneActions.Result(safe.size == l.size, "${if (safe.size == 1) "1 place is" else "${safe.size} places are"} on this phone only now: ${safe.joinToString(", ") { it.place.name }}. The PC forgets ${if (safe.size == 1) "it" else "them"} when it is next linked; older copies stay in the sync's history.")
    }
}
