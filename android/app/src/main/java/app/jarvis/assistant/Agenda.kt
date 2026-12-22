package app.jarvis.assistant

import android.Manifest
import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.content.pm.PackageManager
import android.provider.CalendarContract
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.ZoneOffset

/** The calendars already on this phone (Google, Outlook, Samsung…), read and added to through Android itself. */
object Agenda {
    /** [endDay] is the last day it touches. All-day events have no clock time. */
    data class Event(val title: String, val start: LocalDateTime, val end: LocalDateTime, val allDay: Boolean, val place: String = "")

    /** "9:00 AM to 9:30 AM Stand-up (Room 2)", grouped by day. */
    fun say(events: List<Event>, from: LocalDate, days: Int, today: LocalDate): String {
        val last = from.plusDays(days - 1L)
        if (events.isEmpty()) return "Nothing in the calendar " + if (days == 1) Days.day(from, today) else "from ${Days.day(from, today)} to ${Days.day(last, today)}"
        return (0 until days).map { from.plusDays(it.toLong()) }.mapNotNull { d ->
            val on = events.filter { covers(it, d) }.sortedWith(compareBy({ !it.allDay }, { it.start }))
            if (on.isEmpty()) null else Days.day(d, today).replaceFirstChar { it.uppercase() } + ": " + on.joinToString("; ") { line(it, d) }
        }.joinToString("\n")
    }

    fun covers(e: Event, d: LocalDate) = !e.start.toLocalDate().isAfter(d) &&
        (if (e.end.isAfter(e.start)) e.end.minusNanos(1) else e.end).toLocalDate().let { !it.isBefore(d) }

    private fun line(e: Event, d: LocalDate): String {
        val whole = e.allDay || (e.start.toLocalDate() < d && e.end.toLocalDate() > d)
        val time = when {
            whole -> "all day"
            e.start.toLocalDate() < d -> "until ${Days.clock(e.end.toLocalTime())}"
            e.end.toLocalDate() > d || !e.end.isAfter(e.start) -> "from ${Days.clock(e.start.toLocalTime())}"
            else -> "${Days.clock(e.start.toLocalTime())} to ${Days.clock(e.end.toLocalTime())}"
        }
        return "$time ${e.title}" + if (e.place.isBlank()) "" else " (${e.place.replace(Regex("\\s+"), " ").take(80)})"
    }

    /** What [e] runs into: timed events only, and touching ends don't count. */
    fun clashes(e: Event, others: List<Event>) = if (e.allDay) emptyList() else others.filter { !it.allDay && it.start < e.end && e.start < it.end }

    // ── on the phone ─────────────────────────────────────────────────────────

    const val ASK = "Allow Calendar for Jarvis first: app menu, PROTOCOLS, \"Calendar\""
    fun allowed(c: Context) = listOf(Manifest.permission.READ_CALENDAR, Manifest.permission.WRITE_CALENDAR).all { c.checkSelfPermission(it) == PackageManager.PERMISSION_GRANTED }

    fun read(c: Context, from: LocalDate, days: Int): List<Event> {
        val zone = ZoneId.systemDefault()
        // All-day events are stored in UTC, so the window is a day wider on each side and trimmed below.
        val a = from.minusDays(1).atStartOfDay(zone).toInstant().toEpochMilli(); val b = from.plusDays(days + 1L).atStartOfDay(zone).toInstant().toEpochMilli()
        val uri = CalendarContract.Instances.CONTENT_URI.buildUpon().also { ContentUris.appendId(it, a); ContentUris.appendId(it, b) }.build()
        val cols = arrayOf(CalendarContract.Instances.TITLE, CalendarContract.Instances.BEGIN, CalendarContract.Instances.END, CalendarContract.Instances.ALL_DAY,
            CalendarContract.Instances.EVENT_LOCATION, CalendarContract.Instances.SELF_ATTENDEE_STATUS, CalendarContract.Instances.STATUS)
        val out = ArrayList<Event>()
        c.contentResolver.query(uri, cols, "${CalendarContract.Instances.VISIBLE} = 1", null, CalendarContract.Instances.BEGIN)?.use { q ->
            while (q.moveToNext() && out.size < 200) {
                if (q.getInt(5) == CalendarContract.Attendees.ATTENDEE_STATUS_DECLINED || (!q.isNull(6) && q.getInt(6) == CalendarContract.Instances.STATUS_CANCELED)) continue
                val all = q.getInt(3) == 1; val z = if (all) ZoneOffset.UTC else zone
                out += Event(q.getString(0)?.ifBlank { null } ?: "(no title)", LocalDateTime.ofInstant(Instant.ofEpochMilli(q.getLong(1)), z),
                    LocalDateTime.ofInstant(Instant.ofEpochMilli(q.getLong(2)), z), all, q.getString(4).orEmpty())
            }
        }
        // The same event shown in two calendars is one event.
        return out.distinct().filter { e -> (0 until days).any { covers(e, from.plusDays(it.toLong())) } }
    }

    /** Adds to the main calendar the user can write to; returns its name, or null when there is none. */
    fun add(c: Context, e: Event): String? {
        val cols = arrayOf(CalendarContract.Calendars._ID, CalendarContract.Calendars.CALENDAR_DISPLAY_NAME, CalendarContract.Calendars.IS_PRIMARY, CalendarContract.Calendars.ACCOUNT_TYPE)
        val (id, name) = c.contentResolver.query(CalendarContract.Calendars.CONTENT_URI, cols,
            "${CalendarContract.Calendars.CALENDAR_ACCESS_LEVEL} >= ${CalendarContract.Calendars.CAL_ACCESS_CONTRIBUTOR} AND ${CalendarContract.Calendars.VISIBLE} = 1", null, null)?.use { q ->
            val l = ArrayList<Triple<Long, String, Int>>()
            while (q.moveToNext()) l += Triple(q.getLong(0), q.getString(1).orEmpty(), (if (q.getInt(2) == 1) 2 else 0) + (if (q.getString(3) == "com.google") 1 else 0))
            l.maxByOrNull { it.third }?.let { it.first to it.second }
        } ?: return null
        val z = if (e.allDay) ZoneOffset.UTC else ZoneId.systemDefault()
        val v = ContentValues().apply {
            put(CalendarContract.Events.CALENDAR_ID, id); put(CalendarContract.Events.TITLE, e.title)
            put(CalendarContract.Events.DTSTART, e.start.atZone(z).toInstant().toEpochMilli()); put(CalendarContract.Events.DTEND, e.end.atZone(z).toInstant().toEpochMilli())
            put(CalendarContract.Events.EVENT_TIMEZONE, if (e.allDay) "UTC" else z.id); put(CalendarContract.Events.ALL_DAY, if (e.allDay) 1 else 0)
            if (e.place.isNotBlank()) put(CalendarContract.Events.EVENT_LOCATION, e.place)
        }
        return if (c.contentResolver.insert(CalendarContract.Events.CONTENT_URI, v) == null) null else name.ifBlank { "your calendar" }
    }
}
