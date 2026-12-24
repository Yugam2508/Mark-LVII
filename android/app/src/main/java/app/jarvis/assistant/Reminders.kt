package app.jarvis.assistant

import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import org.json.JSONArray
import org.json.JSONObject
import java.time.DayOfWeek
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/** When things are, in words and out of them. Plain JVM code, shared by reminders, the calendar and the weather. */
object Days {
    /** By the clock the alarms go by, which a test can move. */
    fun now(): LocalDateTime = LocalDateTime.ofInstant(java.time.Instant.ofEpochMilli(System.currentTimeMillis()), ZoneId.systemDefault())

    /** "2026-12-24", "today", "tomorrow", "friday" (the coming one), or null. */
    fun parse(s: String, today: LocalDate): LocalDate? {
        val t = s.trim().lowercase().removePrefix("next ").removePrefix("this ").removePrefix("on ")
        return when (t) {
            "", "today", "tonight" -> today
            "tomorrow" -> today.plusDays(1)
            else -> DayOfWeek.entries.firstOrNull { it.name.lowercase() == t }?.let { d -> (1L..7L).map { today.plusDays(it) }.first { it.dayOfWeek == d } }
                ?: try { LocalDate.parse(t) } catch (e: Exception) { null }
        }
    }

    fun time(s: String): LocalTime? = try { LocalTime.parse(s.trim().padStart(5, '0')) } catch (e: Exception) { null }

    fun clock(t: LocalTime): String = t.format(DateTimeFormatter.ofPattern("h:mm", Locale.ENGLISH)) + if (t.hour < 12) " AM" else " PM"

    fun day(d: LocalDate, today: LocalDate): String = when (d) {
        today -> "today"
        today.plusDays(1) -> "tomorrow"
        else -> d.format(DateTimeFormatter.ofPattern(if (d.year == today.year) "EEEE d MMMM" else "EEEE d MMMM yyyy", Locale.ENGLISH))
    }

    fun whole(t: LocalDateTime, today: LocalDate): String = "${day(t.toLocalDate(), today)} at ${clock(t.toLocalTime())}"
}

/**
 * Reminders the phone keeps by itself, for any date, once or repeating. They show as a notification with a
 * sound, "Done" and "10 more minutes". The list part has no Android types, so it is unit-tested.
 */
object Reminders {
    val REPEATS = listOf("none", "daily", "weekdays", "weekly", "monthly", "yearly")

    /** [first] is the date it was made for: a monthly one on the 31st comes back to the 31st after February. */
    data class Item(val id: Int, val what: String, val at: LocalDateTime, val repeat: String = "none", val first: LocalDate = at.toLocalDate(), val pc: String = "")

    /** The time after [now] when a repeating reminder comes round again; null for one that doesn't. */
    fun next(i: Item, now: LocalDateTime): LocalDateTime? {
        if (i.repeat !in REPEATS || i.repeat == "none") return null
        val time = i.at.toLocalTime()
        for (n in 1L..40_000L) {
            val d = when (i.repeat) {
                "daily" -> i.first.plusDays(n)
                "weekdays" -> i.first.plusDays(n).let { if (it.dayOfWeek >= DayOfWeek.SATURDAY) null else it }
                "weekly" -> i.first.plusWeeks(n)
                "monthly" -> i.first.plusMonths(n)
                else -> i.first.plusYears(n)
            } ?: continue
            if (d.atTime(time).isAfter(now) && d.atTime(time).isAfter(i.at)) return d.atTime(time)
        }
        return null
    }

    fun say(i: Item, today: LocalDate): String = "${i.what}, " + Days.whole(i.at, today) + if (i.repeat == "none") "" else " (${i.repeat})"

    fun toJson(l: List<Item>): String = JSONArray().apply { l.forEach { put(JSONObject().put("id", it.id).put("what", it.what).put("at", it.at.toString())
        .put("repeat", it.repeat).put("first", it.first.toString()).put("pc", it.pc)) } }.toString()

    fun fromJson(s: String?): List<Item> = try {
        val a = JSONArray(s ?: "[]")
        (0 until a.length()).mapNotNull { n -> try { a.getJSONObject(n).let { o -> Item(o.getInt("id"), o.getString("what"), LocalDateTime.parse(o.getString("at")), o.optString("repeat", "none"), LocalDate.parse(o.getString("first")), o.optString("pc")) } } catch (e: Exception) { null } }
    } catch (e: Exception) { emptyList() }

    /** The reminders [words] mean: by number, or by the words in them. */
    fun find(l: List<Item>, words: String): List<Item> {
        val w = words.lowercase().split(Regex("[^\\p{L}\\p{N}]+")).filter { it.isNotEmpty() && it !in setOf("the", "a", "my", "to", "about", "reminder", "reminders") }
        if (w.isEmpty()) return emptyList()
        w.singleOrNull()?.toIntOrNull()?.let { n -> l.filter { it.id == n }.takeIf { it.isNotEmpty() }?.let { return it } }
        return l.filter { i -> val have = i.what.lowercase().split(Regex("[^\\p{L}\\p{N}]+")); w.all { it in have } }
    }

    /**
     * The copies to keep after [pc] sent its coming reminders [a], [{"what", "at": epoch seconds}]. Those of other PCs stay.
     * A PC drops a reminder from its list the moment it is due, so one that is due about now stays until its alarm has run.
     * The number comes from the text and the time, in a range of its own: it is the same each time, and the next
     * reminder never takes over a notification that is still unread.
     */
    fun fromPc(old: List<Item>, a: JSONArray, pc: String, now: LocalDateTime, zone: ZoneId = ZoneId.systemDefault()): List<Item> {
        val out = old.filter { it.pc != pc || (it.at.isAfter(now.minusMinutes(10)) && it.at.isBefore(now.plusMinutes(2))) }.toMutableList()
        for (n in 0 until minOf(a.length(), 50)) {
            val o = a.optJSONObject(n) ?: continue
            val what = o.optString("what").trim(); if (what.isEmpty() || o.optLong("at") <= 0) continue
            val at = LocalDateTime.ofInstant(java.time.Instant.ofEpochSecond(o.getLong("at")), zone)
            if (!at.isAfter(now) || out.any { it.what == what && it.at == at }) continue        // shown already, or known
            var id = PC_FIRST + Math.floorMod("$what|$at".hashCode(), PC_COUNT)
            while (out.any { it.id == id }) id = PC_FIRST + (id - PC_FIRST + 1) % PC_COUNT
            out += Item(id, what, at, pc = pc)
        }
        return out.sortedWith(compareBy({ it.at }, { it.id }))
    }

    // ── on the phone ─────────────────────────────────────────────────────────

    private const val CHANNEL = "reminders"
    private const val PC_FIRST = 9000
    private const val PC_COUNT = 7000
    const val FIRE = "app.jarvis.assistant.REMIND"
    const val SNOOZE = "app.jarvis.assistant.SNOOZE"
    const val DONE = "app.jarvis.assistant.REMIND_DONE"
    private const val SNOOZE_MIN = 10L

    private fun sp(c: Context) = c.applicationContext.getSharedPreferences("jarvis_life", Context.MODE_PRIVATE)
    @Synchronized fun all(c: Context): List<Item> = fromJson(sp(c).getString("reminders", "[]")).sortedBy { it.at }
    private fun keep(c: Context, l: List<Item>) { sp(c).edit().putString("reminders", toJson(l)).commit() }

    /** Copies of the PC's reminders, for when you are away from that PC or it is off. */
    fun pc(c: Context): List<Item> = fromJson(sp(c).getString("pc_reminders", "[]"))

    @Synchronized fun fromPc(c: Context, a: JSONArray, name: String) {
        val old = pc(c); val fresh = fromPc(old, a, name, Days.now())
        if (fresh == old) return
        (old - fresh.toSet()).forEach { alarms(c)?.cancel(pending(c, it.id, FIRE)) }
        sp(c).edit().putString("pc_reminders", toJson(fresh)).commit()
        (fresh - old.toSet()).forEach { arm(c, it) }
    }

    @Synchronized fun add(c: Context, what: String, at: LocalDateTime, repeat: String): Item {
        val n = sp(c).getInt("reminder_next", 1)
        sp(c).edit().putInt("reminder_next", n + 1).commit()
        val i = Item(n, what.trim().take(300), at, if (repeat in REPEATS) repeat else "none")
        keep(c, all(c) + i); arm(c, i)
        return i
    }

    @Synchronized fun remove(c: Context, gone: List<Item>) {
        gone.forEach { alarms(c)?.cancel(pending(c, it.id, FIRE)) }
        keep(c, all(c).filter { i -> gone.none { it.id == i.id } })
    }

    /** After a restart or an update: alarms are set again, and what came due while the phone was off is shown now. */
    @Synchronized fun armAll(c: Context) = (all(c) + pc(c)).forEach { arm(c, it) }

    private fun alarms(c: Context) = c.getSystemService(AlarmManager::class.java)

    private fun pending(c: Context, id: Int, action: String): PendingIntent = PendingIntent.getBroadcast(c, 20_000 + id,
        Intent(c, ReminderReceiver::class.java).setAction(action).putExtra("id", id), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

    private fun arm(c: Context, i: Item) {
        val am = alarms(c) ?: return
        val at = i.at.atZone(ZoneId.systemDefault()).toInstant().toEpochMilli()
        val pi = pending(c, i.id, FIRE)
        try {
            if (TriggerEngine.exactAlarms(c)) am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi) else am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi)
        } catch (e: SecurityException) { am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi) }
    }

    @Synchronized fun onAction(c: Context, id: Int, action: String, what: String) {
        val nm = c.getSystemService(NotificationManager::class.java)
        when (action) {
            FIRE -> {
                val now = Days.now()
                pc(c).firstOrNull { it.id == id }?.let { i ->
                    if (i.at.isAfter(now.plusMinutes(1))) { arm(c, i); return }
                    sp(c).edit().putString("pc_reminders", toJson(pc(c).filter { it.id != id })).commit()
                    // Also while linked: you may be out with the phone while the PC talks to an empty room.
                    show(c, i, late = i.at.isBefore(now.minusMinutes(20)))
                    return
                }
                val i = all(c).firstOrNull { it.id == id } ?: return
                if (i.at.isAfter(now.plusMinutes(1))) { arm(c, i); return }       // the clock was moved back
                val again = next(i, now)
                keep(c, all(c).mapNotNull { if (it.id != id) it else again?.let { t -> it.copy(at = t) } })
                if (again != null) arm(c, i.copy(at = again))
                show(c, i, late = i.at.isBefore(now.minusMinutes(20)))
            }
            SNOOZE -> { nm?.cancel(20_000 + id); if (what.isNotBlank()) add(c, what, Days.now().plusMinutes(SNOOZE_MIN), "none") }
            DONE -> nm?.cancel(20_000 + id)
        }
    }

    fun show(c: Context, i: Item, late: Boolean) {
        val nm = c.getSystemService(NotificationManager::class.java) ?: return
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "Reminders", NotificationManager.IMPORTANCE_HIGH))
        // Asked for at that very time by the user, so focus time doesn't swallow it.
        val channel = (if (Focus.now(c) != null) FocusNote.loud(c) else null) ?: CHANNEL
        fun button(label: String, action: String) = Notification.Action.Builder(null as android.graphics.drawable.Icon?, label, PendingIntent.getBroadcast(c, 20_000 + i.id,
            Intent(c, ReminderReceiver::class.java).setAction(action).putExtra("id", i.id).putExtra("what", i.what), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)).build()
        val n = Notification.Builder(c, channel).setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.AMBER)
            .setCategory(Notification.CATEGORY_REMINDER).setContentTitle(i.what)
            .setContentText(if (late) "This was for ${Days.whole(i.at, Days.now().toLocalDate())}" else "Reminder")
            .setStyle(Notification.BigTextStyle()).setAutoCancel(true)
            .setContentIntent(PendingIntent.getActivity(c, 20_000, Intent(c, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE))
            .addAction(button("Done", DONE)).addAction(button("$SNOOZE_MIN more minutes", SNOOZE)).build()
        try { nm.notify(20_000 + i.id, n) } catch (e: SecurityException) { }
    }
}

class ReminderReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        Reminders.onAction(context.applicationContext, intent.getIntExtra("id", -1), intent.action ?: return, intent.getStringExtra("what").orEmpty())
    }
}
