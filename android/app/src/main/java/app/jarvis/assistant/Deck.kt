package app.jarvis.assistant

import android.app.PendingIntent
import android.content.Context
import java.time.LocalDateTime

/**
 * The buttons a Home Screen widget can carry. Which ones, and in which order, is chosen in PROTOCOLS
 * ("Home Screen & tiles"): the first four are always there, the rest appear when the widget is made taller.
 */
object Deck {
    /** [action] is what [Quick.run] gets; empty for those that open something. */
    class Key(val id: String, val label: String, val action: String, val about: String)

    const val TALK = "talk"
    const val TYPE = "type"
    const val LOOK = "look"
    const val SLOTS = 8

    val KEYS = listOf(
        Key(TALK, "Talk", "", "Opens Jarvis, listening"),
        Key(TYPE, "Type", "", "A box to type to Jarvis, over whatever you are doing"),
        Key("focus", "Focus 60", "local:focus", "Starts an hour of focus, or ends it"),
        Key("day", "My day", "Show me my day", "Calendar, weather, reminders"),
        Key(LOOK, "Look", "", "Opens the camera, to look at something with Jarvis"),
        Key("ac", "AC", "local:ac", "AC on or off"),
        Key("torch", "Torch", "local:torch", "Torch on or off"),
        Key("quiet", "Quiet", "local:quiet", "Do Not Disturb on or off"),
        Key("music", "Music", "local:music", "Plays or pauses what is on, here or on the PC"),
        Key("digest", "Digest", "local:digest", "What your notifications come down to"),
        Key("deskmic", "Desk mic", "local:deskmic", "Phone listens, PC speakers answer"),
        Key("night", "Review", "Night review", "Looks back on the day"),
        Key("trips", "Trips", "What trips are coming up?", "Upcoming trips"),
        Key("training", "Training", "How's my training going this week?", "This week's training"),
    )
    val DEFAULT = listOf(TALK, TYPE, "day", "ac", "focus", "torch", "quiet", "digest")

    fun key(id: String): Key? = KEYS.firstOrNull { it.id == id }

    /** [saved] with unknown and double ones dropped, filled up to [SLOTS] from the defaults and the rest. */
    fun layout(saved: List<String>): List<String> =
        (saved.filter { key(it) != null } + DEFAULT + KEYS.map { it.id }).distinct().take(SLOTS)

    /** Puts [id] in [slot]; a key that was elsewhere changes places with the one that was here. */
    fun put(layout: List<String>, slot: Int, id: String): List<String> {
        val l = layout.toMutableList()
        val from = l.indexOf(id)
        if (from >= 0) l[from] = l[slot]
        l[slot] = id
        return l
    }

    /** Whether the thing behind the button is on now, so that it can be drawn lit. */
    fun lit(c: Context, id: String): Boolean = when (id) {
        "ac" -> Prefs(c).acOn
        "deskmic" -> Prefs(c).pcSpeakers
        "torch" -> Quick.torchOn
        "quiet" -> Quick.quiet(c)
        "music" -> NowPlaying.current?.playing == true
        "focus" -> Focus.now(c) != null || Telemetry.pc?.missions.orEmpty().any { it.startsWith("Focus", ignoreCase = true) }
        else -> false
    }

    fun intent(c: Context, id: String, slot: Int): PendingIntent = when (id) {
        TALK -> Quick.talk(c, 13)
        TYPE -> AskActivity.pending(c, 14)
        LOOK -> LookActivity.pending(c)
        else -> key(id)!!.let { Quick.pending(c, 100 + slot, it.action, it.label) }
    }
}

/**
 * What fits in the HUD widget at a given height, as numbers of lines, so that no line is ever cut in half. No Android
 * types: unit-tested. Heights are in dp; [scale] is the phone's own text size setting.
 */
data class Fit(val head: Boolean, val row2: Boolean, val next: Int, val reply: Int, val missions: Int, val pc: Boolean, val music: Boolean = false) {
    companion object {
        /** The heights drawn ahead of time; the launcher picks the tallest that fits. */
        val HEIGHTS = listOf(56, 110, 130, 150, 170, 190, 210, 230, 250, 270, 290, 320, 350, 390, 440)

        fun at(height: Int, scale: Float, next: Int, missions: Int, pc: Boolean, music: Boolean = false): Fit {
            val big = 18.5f * scale; val small = 15.5f * scale
            var left = height - 20f - 50f                                // the frame, and the first row of buttons
            if (left < 38f) return Fit(head = false, row2 = false, next = 0, reply = 0, missions = 0, pc = false)
            left -= 38f
            // Strictly in order: once a line doesn't fit, nothing after it does, so a taller widget never shows less.
            fun take(need: Float): Boolean = (left >= need).also { left = if (it) left - need else 0f }
            val second = left >= 50f + 2 * big + 3.5f && take(50f)
            var n = 0; var r = 0; var m = 0; var p = false; var song = false
            if (next > 0 && take(big + 3.5f)) n++
            repeat(2) { if (take(big)) r++ }
            if (next > 1 && n == 1 && take(big + 2f)) n++
            if (music && take(36f)) song = true
            if (missions > 0 && take(small + 5f)) m++
            if (missions > 1 && m == 1 && take(small)) m++
            if (pc && take(small + 5f)) p = true
            if (next > 2 && n == 2 && take(big + 2f)) n++
            while (r in 1..7 && take(big)) r++
            return Fit(true, second, n, r, m, p, song)
        }
    }
}

/** What comes next today and tomorrow, from the phone's own calendar and Jarvis's reminders. */
object NextUp {
    /** "15:00  Supervisor call", soonest first; tomorrow's are marked. All-day events are left out: they aren't "next". */
    fun lines(events: List<Agenda.Event>, reminders: List<Reminders.Item>, now: LocalDateTime, limit: Int = 3): List<String> {
        val today = now.toLocalDate()
        class At(val start: LocalDateTime, val text: String, val running: Boolean)
        val all = events.filter { !it.allDay && it.end.isAfter(now) }.map { At(it.start, it.title, !it.start.isAfter(now)) } +
            reminders.filter { it.at.isAfter(now) }.map { At(it.at, "Reminder: ${it.what}", false) }
        return all.filter { !it.start.toLocalDate().isAfter(today.plusDays(1)) }.sortedBy { it.start }.take(limit).map {
            val clock = "%02d:%02d".format(it.start.hour, it.start.minute)
            when {
                it.running -> "NOW  ${it.text}"
                it.start.toLocalDate() == today -> "$clock  ${it.text}"
                else -> "TMR $clock  ${it.text}"
            }
        }
    }

    @Volatile private var events: List<Agenda.Event> = emptyList()
    @Volatile private var readAt = 0L
    private const val KEEP_MS = 10 * 60_000L

    /** From the copy of the calendar read last; reads it again in the background when that is old, then calls [changed]. */
    fun current(c: Context, changed: () -> Unit): List<String> {
        val now = System.currentTimeMillis()
        if (now - readAt !in 0 until KEEP_MS && Agenda.allowed(c)) {
            readAt = now
            Solo.background {
                val fresh = try { Agenda.read(c, java.time.LocalDate.now(), 2) } catch (e: Exception) { return@background }
                if (fresh != events) { events = fresh; changed() }
            }
        }
        return lines(events, try { Reminders.all(c) } catch (e: Exception) { emptyList() }, LocalDateTime.now())
    }
}
