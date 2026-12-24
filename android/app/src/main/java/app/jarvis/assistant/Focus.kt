package app.jarvis.assistant

import android.app.AlarmManager
import android.app.AutomaticZenRule
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.service.notification.Condition
import android.service.notification.ZenPolicy
import org.json.JSONArray
import org.json.JSONObject

/** The sentences and choices of focus time. No Android types: unit-tested. */
object FocusRules {
    const val SHORTEST = 5
    const val LONGEST = 480
    const val USUAL = 60

    /** One stretch of focus. [quiet]: ends without a word, because something else (a study session) tells it. */
    data class Session(val id: String, val start: Long, val end: Long, val task: String = "", val people: List<String> = emptyList(),
                       val byPc: Boolean = false, val quiet: Boolean = false) {
        val minutes: Int get() = ((end - start + 30_000) / 60_000).toInt()
        fun toJson(): JSONObject = JSONObject().put("id", id).put("start", start).put("end", end).put("task", task)
            .put("people", JSONArray(people)).put("pc", byPc).put("quiet", quiet)

        companion object {
            fun of(s: String?): Session? = try {
                if (s.isNullOrEmpty()) null else JSONObject(s).let { Session(it.getString("id"), it.getLong("start"), it.getLong("end"), it.optString("task"),
                    names(it.opt("people")), it.optBoolean("pc"), it.optBoolean("quiet")) }
            } catch (e: Exception) { null }
        }
    }

    /** "Mum, Ben and Sarah", or a list of them. */
    fun names(a: Any?): List<String> = when (a) {
        is JSONArray -> (0 until a.length()).map { a.optString(it) }
        null, JSONObject.NULL -> emptyList()
        else -> a.toString().split(Regex("\\s*[,;&]\\s*|\\s+(?:and|or)\\s+", RegexOption.IGNORE_CASE))
    }.map { it.trim().replace(Regex("^(?:my|from) ", RegexOption.IGNORE_CASE), "").take(40) }.filter { it.isNotEmpty() }.distinctBy { it.lowercase() }.take(20)

    fun list(l: List<String>): String = if (l.size < 2) l.firstOrNull().orEmpty() else l.dropLast(1).joinToString(", ") + " and " + l.last()

    fun length(minutes: Int): String {
        val h = minutes / 60; val m = minutes % 60
        return listOf(h to "hour", m to "minute").filter { it.first > 0 }.joinToString(" ") { "${it.first} ${it.second}${if (it.first == 1) "" else "s"}" }.ifEmpty { "less than a minute" }
    }

    /** Rounded up: with 20 seconds to go it is still "1 minute". */
    fun left(s: Session, now: Long): Int = ((s.end - now + 59_999) / 60_000).toInt().coerceAtLeast(0)

    /** 10 minutes after a long stretch, 5 after a short one. */
    fun pause(minutes: Int): Int = if (minutes >= 40) 10 else 5

    /** The message is from somebody who was named: the sender, or the group's name. Adverts and the like never are. */
    fun through(n: Missed.Note, people: List<String>): Boolean =
        n.hidden == null && !n.quiet && (n.canReply || n.category == "msg" || n.category == "email") && people.any { Missed.named(n, it) }

    private const val WHOM = "[\\p{L}'.-]+(?: (?!(?:and|or|through|come|get)\\b)[\\p{L}'.-]+){0,2}"
    private val LET = Regex("(always )?let ($WHOM(?:(?:,| and|, and) $WHOM){0,5}) (?:come |get )?through( (?:when|while|whenever) (?:i'm |i am |i )?focus(?:ing)?| during (?:my )?focus(?: time)?)?", RegexOption.IGNORE_CASE)
    private val LEFT = Regex("how (?:long|much time|much longer|many minutes)(?: (?:is|are|do i have|have i got))?(?: left)?(?: (?:of|in|on|for) (?:my |the |this )?focus(?: time| session)?)?")

    /** What only makes sense on the phone; starting and stopping is in the rules it shares with the PC. [on]: focus time is running. */
    fun rule(t: String, asWritten: String, on: Boolean): CommandRules.Hit? {
        fun hit(vararg p: Pair<String, Any>) = CommandRules.Hit("focus", JSONObject().apply { p.forEach { put(it.first, it.second) } })
        if (on && LEFT.matches(t) || t in setOf("how long left in focus", "focus status")) return hit("action" to "status")
        val m = LET.matchEntire(asWritten.trim().trimEnd('.', '!')) ?: return null
        val always = m.groupValues[1].isNotEmpty() || m.groupValues[3].startsWith(" when")
        if (!on && m.groupValues[1].isEmpty() && m.groupValues[3].isEmpty()) return null
        if (m.groupValues[2].lowercase().let { it in setOf("me", "us", "it", "him", "her", "them", "everyone", "everybody", "that", "this") }) return null
        return hit("action" to "allow", "people" to m.groupValues[2], "always" to always)
    }
}

/**
 * FOCUS TIME: "focus for 50 minutes". The phone goes quiet for everything but calls, alarms, Jarvis's own reminders and the
 * people who were named, a notification counts down, and at the end it says what came in and offers a break. It works on the
 * phone alone; a linked PC is told and runs its own half (plugins/focus_guard.py), and one stop ends both.
 *
 * The quiet is a Do Not Disturb rule of Jarvis's own ([FocusQuiet]), which Android keeps next to the user's. The ringer, the
 * user's Do Not Disturb and its settings are never touched, so there is nothing to put back and nothing to get wrong: when the rule
 * is off everything is as it was, a bedtime that began meanwhile included.
 *
 * The session is written down, with an alarm for its end. After a restart [restore] switches the rule on or off to match.
 */
object Focus {
    /** What runs now, as last read; for the places that have no context. */
    @Volatile var session: FocusRules.Session? = null; private set
    @Volatile private var lastMissed = ""

    private fun sp(c: Context) = c.applicationContext.getSharedPreferences("jarvis_focus", Context.MODE_PRIVATE)
    private fun clock() = System.currentTimeMillis()

    /** Null when nothing runs. One whose time is up counts as over even if its alarm is late. */
    fun now(c: Context): FocusRules.Session? = (session ?: FocusRules.Session.of(sp(c).getString("now", null)).also { session = it })?.takeIf { it.end > clock() }

    fun people(c: Context): List<String> = FocusRules.names(try { JSONArray(sp(c).getString("people", "[]")) } catch (e: Exception) { null })

    // ── on and off ───────────────────────────────────────────────────────────

    /** Starts it, replacing one that runs. False when the phone itself could not be made quiet. */
    @Synchronized fun start(c: Context, ms: Long, task: String = "", people: List<String> = emptyList(), id: String = "", byPc: Boolean = false, quiet: Boolean = false): Boolean {
        val at = clock()
        val s = FocusRules.Session(id.ifEmpty { "phone-$at" }, at, at + ms, task.trim().take(120), people, byPc, quiet)
        breakOver(c)
        c.getSystemService(NotificationManager::class.java)?.cancel(FocusNote.END)
        session = s; lastMissed = ""
        sp(c).edit().putString("now", s.toJson().toString()).commit()          // before the rule: a crash in between leaves a session that ends itself
        val hushed = FocusQuiet.set(c, true)
        arm(c, FocusReceiver.OVER, s.end)
        FocusNote.running(c, s, hushed)
        Telemetry.note("FOCUS", FocusRules.length(s.minutes))
        if (!byPc) tell(c)
        HudWidget.refresh(c)
        return hushed
    }

    /** Ends it at once. [how]: "stopped" or "done". Null when nothing ran, else the session and what came in meanwhile. */
    @Synchronized fun finish(c: Context, how: String, byPc: Boolean = false): Pair<FocusRules.Session, String>? {
        val s = session ?: FocusRules.Session.of(sp(c).getString("now", null))
        FocusQuiet.set(c, false)                                               // also with no session: never leave it on
        if (s == null) return null
        session = null
        sp(c).edit().remove("now").putString("last", s.id).putString("last_how", how).putLong("last_at", clock()).commit()
        alarms(c)?.cancel(pending(c, FocusReceiver.OVER))
        FocusNote.clear(c)
        val missed = if (NotifyService.enabled(c)) Missed.say(NotifyService.notes(), s.start) else ""
        lastMissed = missed
        val spent = ((minOf(clock(), s.end) - s.start) / 60_000).toInt()
        if (!s.quiet) FocusNote.over(c, s, spent, missed, how)
        if (!byPc) tell(c)
        HudWidget.refresh(c)
        return s to missed
    }

    /**
     * After a restart, an update or a clock change, and whenever the app comes up: goes on with what was running, ends what
     * is over, and switches off a rule that was left on with nothing running.
     */
    @Synchronized fun restore(c: Context) {
        session = null
        val s = FocusRules.Session.of(sp(c).getString("now", null))
        val pause = sp(c).getLong("break", 0L)
        when {
            s == null -> FocusQuiet.set(c, false)
            s.end <= clock() -> finish(c, "done")
            else -> { session = s; val hushed = FocusQuiet.set(c, true); arm(c, FocusReceiver.OVER, s.end); FocusNote.running(c, s, hushed) }
        }
        if (pause > clock()) { arm(c, FocusReceiver.BACK, pause); FocusNote.resting(c, pause) } else if (pause > 0) breakOver(c)
    }

    // ── the break ────────────────────────────────────────────────────────────

    fun rest(c: Context): String {
        val m = FocusRules.pause(sp(c).getInt("minutes", FocusRules.USUAL)); val end = clock() + m * 60_000L
        sp(c).edit().putLong("break", end).commit()
        c.getSystemService(NotificationManager::class.java)?.cancel(FocusNote.END)
        arm(c, FocusReceiver.BACK, end); FocusNote.resting(c, end)
        return "Enjoy your $m minutes"
    }

    private fun breakOver(c: Context) {
        sp(c).edit().remove("break").commit()
        alarms(c)?.cancel(pending(c, FocusReceiver.BACK))
        c.getSystemService(NotificationManager::class.java)?.cancel(FocusNote.REST)
    }

    /** The minutes "another round" takes. */
    fun again(c: Context): Int = sp(c).getInt("minutes", FocusRules.USUAL)

    internal fun onAlarm(c: Context, action: String) {
        when (action) {
            FocusReceiver.OVER -> { val s = FocusRules.Session.of(sp(c).getString("now", null)) ?: return
                if (s.end > clock() + 1000) arm(c, FocusReceiver.OVER, s.end) else finish(c, "done") }    // the clock was moved back
            FocusReceiver.BACK -> { if (sp(c).getLong("break", 0L) == 0L) return; breakOver(c); if (now(c) == null) FocusNote.back(c, again(c)) }
        }
    }

    private fun alarms(c: Context) = c.getSystemService(AlarmManager::class.java)
    private fun pending(c: Context, action: String): PendingIntent = PendingIntent.getBroadcast(c, if (action == FocusReceiver.OVER) 5340 else 5341,
        Intent(c, FocusReceiver::class.java).setAction(action), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

    private fun arm(c: Context, action: String, at: Long) {
        val am = alarms(c) ?: return; val pi = pending(c, action)
        try { if (TriggerEngine.exactAlarms(c)) am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi) else am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi) }
        catch (e: SecurityException) { am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi) }
    }

    // ── what is let through ──────────────────────────────────────────────────

    private val shown = HashMap<String, String>()

    /** From [NotifyService], for each new notification: a named person's message sounds, through a channel that Do Not Disturb lets pass. */
    fun onNote(c: Context, n: Missed.Note, pkg: String) {
        val s = now(c) ?: return
        if (!FocusRules.through(n, s.people + people(c))) return
        synchronized(shown) { if (shown.put(n.key, n.title + n.text) == n.title + n.text) return; if (shown.size > 60) shown.clear() }
        FocusNote.message(c, n, pkg)
    }

    // ── with the PC ──────────────────────────────────────────────────────────

    /** The PC hears how things stand: on every change here, and when the link comes up. An older PC ignores it. */
    private fun tell(c: Context) { Hub.sendRaw(state(c).toString()) }
    fun linked(c: Context, send: (String) -> Unit) = send(state(c).toString())

    private fun state(c: Context): JSONObject {
        val o = JSONObject().put("type", "phone_event").put("event", "focus")
        now(c)?.let { return o.put("state", "on").put("id", it.id).put("left", (it.end - clock()) / 1000).put("minutes", it.minutes).put("task", it.task).put("by_pc", it.byPc).put("people", JSONArray(it.people)) }
        val last = sp(c).getString("last", null)
        if (last == null || clock() - sp(c).getLong("last_at", 0L) !in 0 until 12 * 3_600_000L) return o.put("state", "off").put("id", "")
        return o.put("state", "off").put("id", last).put("how", sp(c).getString("last_how", "stopped")).put("missed", lastMissed)
    }

    // ── asked for ────────────────────────────────────────────────────────────

    /** From the phone's Gemini and rules, and from the PC (with "from": "pc", its own id and the seconds that are left). */
    fun tool(c: Context, a: JSONObject): PhoneActions.Result {
        val pc = a.optString("from") == "pc"
        val names = FocusRules.names(a.opt("people"))
        return when (a.optString("action").trim().lowercase()) {
            "start" -> {
                val minutes = a.optInt("minutes", 0).let { if (it <= 0) FocusRules.USUAL else it.coerceIn(if (pc) 1 else FocusRules.SHORTEST, FocusRules.LONGEST) }
                val ms = if (pc && a.optLong("seconds") > 0) a.optLong("seconds").coerceAtMost(FocusRules.LONGEST * 60L) * 1000 else minutes * 60_000L
                sp(c).edit().putInt("minutes", minutes).apply()
                val hushed = start(c, ms, a.optString("task"), names, a.optString("id").take(60), pc, a.optBoolean("quiet"))
                val on = session!!
                val who = FocusRules.list((names + people(c)).distinctBy { it.lowercase() })
                val until = "Focus for ${FocusRules.length(on.minutes)}, until ${clockAt(on.end)}."
                PhoneActions.Result(true, if (hushed) "$until Calls and alarms still come through${if (who.isEmpty()) "" else ", and so does what $who write${if (who.contains(" and ")) "" else "s"}"}."
                    else "$until But I couldn't quieten the phone: ${FocusQuiet.why(c)}.", JSONObject().put("quiet", hushed).put("until", clockAt(on.end)))
            }
            "stop", "end" -> {
                if (pc && a.optString("id").let { it.isNotEmpty() && it != (now(c)?.id ?: sp(c).getString("last", "")) }) return PhoneActions.Result(true, "Another focus time is running", JSONObject().put("ended", false))
                val done = finish(c, if (a.optString("action") == "end") "done" else "stopped", pc)
                val data = JSONObject().put("ended", done != null).put("missed", done?.second ?: lastMissed)
                if (done == null) return PhoneActions.Result(true, "Focus time wasn't on.", data)
                val (s, missed) = done
                val spent = ((minOf(clock(), s.end) - s.start) / 60_000).toInt()
                PhoneActions.Result(true, "Focus is over after ${FocusRules.length(spent)}. Your phone is as it was." + if (missed.isEmpty() || missed.startsWith("Nothing new")) "" else " Some things came in meanwhile; ask me what you missed.", data)
            }
            "allow", "disallow" -> {
                if (names.isEmpty()) return PhoneActions.Result(false, "Who should get through?")
                val on = now(c); val add = a.optString("action") == "allow"; val keep = !add || a.optBoolean("always") || on == null
                fun List<String>.with() = filter { have -> names.none { it.equals(have, true) } } + if (add) names else emptyList()
                if (keep) sp(c).edit().putString("people", JSONArray(people(c).with()).toString()).commit()
                if (on != null) { synchronized(this) { session = on.copy(people = on.people.with()); sp(c).edit().putString("now", session!!.toJson().toString()).commit() }; FocusNote.running(c, session!!, FocusQuiet.on(c)) }
                val who = FocusRules.list(names)
                PhoneActions.Result(true, if (!add) "$who won't get through any more." else "$who can get through" + (if (keep) " whenever you focus." else " this time.") +
                    if (NotifyService.enabled(c)) "" else " For that I need notification access, in PROTOCOLS.")
            }
            "status", "" -> {
                val s = now(c); val always = people(c)
                PhoneActions.Result(true, if (s == null) "Focus time is off." + (if (always.isEmpty()) "" else " When it's on, ${FocusRules.list(always)} can get through.")
                    else "${FocusRules.length(FocusRules.left(s, clock()))} of focus left, until ${clockAt(s.end)}.")
            }
            else -> PhoneActions.Result(false, "Focus time can be started or stopped, say how long is left, or let someone through")
        }
    }

    /** The buttons, tiles and notifications ([Quick]). */
    fun button(c: Context, action: String): String = when (action) {
        "local:focus" -> if (now(c) != null) tool(c, JSONObject().put("action", "stop")).text else tool(c, JSONObject().put("action", "start").put("minutes", FocusRules.USUAL)).text
        "local:focus_stop" -> tool(c, JSONObject().put("action", "stop")).text
        "local:focus_break" -> rest(c)
        else -> tool(c, JSONObject().put("action", "start").put("minutes", again(c))).text
    }
    val BUTTONS = setOf("local:focus", "local:focus_stop", "local:focus_break", "local:focus_again")

    /** For the widget: "Focus · essay · 23 min left". */
    fun line(c: Context): String = now(c)?.let { s -> listOf("Focus", s.task, "until ${clockAt(s.end)}").filter { it.isNotEmpty() }.joinToString(" · ") }.orEmpty()

    fun clockAt(ms: Long): String = java.time.LocalDateTime.ofInstant(java.time.Instant.ofEpochMilli(ms), java.time.ZoneId.systemDefault()).let { "%02d:%02d".format(it.hour, it.minute) }
}

/**
 * Jarvis's own Do Not Disturb rule. Android adds up all the rules that are on, so this one can only make the phone quieter
 * than the user's own, and switching it off leaves theirs as they are. If the user ends Do Not Disturb by hand during focus time, Android
 * keeps this rule asleep until the next one, and Jarvis doesn't fight that. Allowed by notification access.
 */
object FocusQuiet {
    private val ID: Uri = Uri.parse("condition://app.jarvis.assistant/focus")

    private fun nm(c: Context) = c.getSystemService(NotificationManager::class.java)?.takeIf { it.isNotificationPolicyAccessGranted }
    /** Found by its address and not by a saved number: that way a rule from before the app's data was cleared is still ours to switch off. */
    private fun mine(m: NotificationManager): Map.Entry<String, AutomaticZenRule>? = m.automaticZenRules.entries.firstOrNull { it.value.conditionId == ID }

    private fun policy(): ZenPolicy = ZenPolicy.Builder().allowCalls(ZenPolicy.PEOPLE_TYPE_ANYONE).allowRepeatCallers(true).allowAlarms(true).allowMedia(true)
        .allowMessages(ZenPolicy.PEOPLE_TYPE_NONE).allowReminders(false).allowEvents(false).allowSystem(false)
        .apply { if (Build.VERSION.SDK_INT >= 30) allowConversations(ZenPolicy.CONVERSATION_SENDERS_NONE) }
        // Silent and dark, but in the list as always.
        .showFullScreenIntent(false).showLights(false).showPeeking(false).showInAmbientDisplay(false).showInNotificationList(true).showStatusBarIcons(true).showBadges(true).build()

    /** False when the phone couldn't be made quiet (or, for off, when there was nothing to do). */
    fun set(c: Context, on: Boolean): Boolean = try {
        val m = nm(c); val rule = m?.let { mine(it) }
        if (m == null || rule == null && !on) false
        else if (on && rule != null && !rule.value.isEnabled) false                              // switched off in Android's settings: respected
        else {
            val id = rule?.key ?: m.addAutomaticZenRule(AutomaticZenRule("Jarvis focus time", null, ComponentName(c, MainActivity::class.java), ID, policy(), NotificationManager.INTERRUPTION_FILTER_PRIORITY, true))
            m.setAutomaticZenRuleState(id, Condition(ID, if (on) "Focus time" else "", if (on) Condition.STATE_TRUE else Condition.STATE_FALSE))
            true
        }
    } catch (e: Exception) { false }

    /** Whether focus time could make this phone quiet, for the self-check. */
    fun ready(c: Context): Boolean = try { nm(c)?.let { mine(it)?.value?.isEnabled != false } == true } catch (e: Exception) { false }

    fun on(c: Context): Boolean = try { nm(c)?.let { m -> Focus.now(c) != null && mine(m)?.value?.isEnabled == true } == true } catch (e: Exception) { false }

    fun why(c: Context): String = if (nm(c) == null) "allow notification access for Jarvis in PROTOCOLS first" else "\"Jarvis focus time\" is switched off in Android's Do Not Disturb settings"
}

object FocusNote {
    private const val CHANNEL = "focus"                     // the countdown: no sound
    private const val DONE = "focus_done"
    private const val THROUGH = "focus_people"
    const val ON = 5342; const val END = 5343; const val REST = 5344; private const val TALK = "focus_message"

    private fun nm(c: Context) = c.getSystemService(NotificationManager::class.java)
    private fun action(c: Context, label: String, code: Int, what: String) = Notification.Action.Builder(null, label, Quick.pending(c, code, what, "Focus")).build()
    private fun post(c: Context, id: Int, b: Notification.Builder) { try { nm(c)?.notify(id, b.build()) } catch (e: SecurityException) { } }
    private fun builder(c: Context, channel: String) = Notification.Builder(c, channel).setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.CYAN)
        .setContentIntent(PendingIntent.getActivity(c, 5345, Intent(c, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE))
    private fun calm(c: Context) = nm(c)?.createNotificationChannel(NotificationChannel(CHANNEL, "Focus time", NotificationManager.IMPORTANCE_LOW))

    /** The clock in it is Android's own, so nothing here has to wake up to count. */
    private fun counting(c: Context, end: Long) = builder(c, CHANNEL).setOngoing(true).setOnlyAlertOnce(true).setShowWhen(true).setWhen(end).setUsesChronometer(true).setChronometerCountDown(true)

    fun running(c: Context, s: FocusRules.Session, hushed: Boolean) {
        calm(c)
        val who = (s.people + Focus.people(c)).distinctBy { it.lowercase() }
        fun base() = counting(c, s.end).addAction(action(c, "Stop", 60, "local:focus_stop"))
        post(c, ON, base().setContentTitle(if (s.task.isEmpty()) "Focus time" else "Focus · ${s.task}").setVisibility(Notification.VISIBILITY_PRIVATE)
            .setContentText("Until ${Focus.clockAt(s.end)}. " + if (hushed) "Only calls and alarms${if (who.isEmpty()) "" else ", and ${FocusRules.list(who)}"}" else "The phone isn't quiet: ${FocusQuiet.why(c)}")
            .setPublicVersion(base().setContentTitle("Focus time").setContentText("Until ${Focus.clockAt(s.end)}").build()))
    }

    fun over(c: Context, s: FocusRules.Session, spent: Int, missed: String, how: String) {
        val done = how == "done"
        if (done) nm(c)?.createNotificationChannel(NotificationChannel(DONE, "Focus time is over", NotificationManager.IMPORTANCE_DEFAULT)) else calm(c)
        val title = if (done) "Focus done · ${FocusRules.length(s.minutes)}" else "Focus stopped after ${FocusRules.length(spent)}"
        fun base() = builder(c, if (done) DONE else CHANNEL).setContentTitle(title).setAutoCancel(true)
        val text = when { missed.isEmpty() -> "Time for a break?"; missed.startsWith("Nothing new.") -> "You missed nothing.${missed.removePrefix("Nothing new.")}"; else -> missed }
        post(c, END, base().setContentText(text).setStyle(Notification.BigTextStyle().bigText(text)).setVisibility(Notification.VISIBILITY_PRIVATE)
            .setPublicVersion(base().setContentText("Unlock to see what you missed").build())
            .addAction(action(c, "${FocusRules.pause(s.minutes)} min break", 61, "local:focus_break")).addAction(action(c, "Focus again", 62, "local:focus_again")))
    }

    fun resting(c: Context, end: Long) { calm(c); post(c, REST, counting(c, end).setContentTitle("Break").setContentText("Until ${Focus.clockAt(end)}").addAction(action(c, "Focus now", 63, "local:focus_again"))) }

    fun back(c: Context, minutes: Int) {
        nm(c)?.createNotificationChannel(NotificationChannel(DONE, "Focus time is over", NotificationManager.IMPORTANCE_DEFAULT))
        post(c, END, builder(c, DONE).setContentTitle("The break is over").setContentText("Another ${FocusRules.length(minutes)}?").setAutoCancel(true).addAction(action(c, "Focus again", 62, "local:focus_again")))
    }

    /**
     * A channel that sounds through Do Not Disturb. Android only grants that when the channel is first made and the app has
     * access by then, so it isn't made before.
     */
    fun loud(c: Context): String? {
        val m = nm(c) ?: return null
        if (!m.isNotificationPolicyAccessGranted) return null
        m.createNotificationChannel(NotificationChannel(THROUGH, "Let through during focus time", NotificationManager.IMPORTANCE_HIGH).apply { setBypassDnd(true); lockscreenVisibility = Notification.VISIBILITY_PRIVATE })
        return THROUGH
    }

    fun message(c: Context, n: Missed.Note, pkg: String) {
        val channel = loud(c) ?: return
        val b = builder(c, channel).setContentTitle("${n.title} · ${n.app}").setContentText(n.text).setStyle(Notification.BigTextStyle().bigText(n.text)).setAutoCancel(true)
            .setCategory(Notification.CATEGORY_MESSAGE).setVisibility(Notification.VISIBILITY_PRIVATE)
            .setPublicVersion(builder(c, channel).setContentTitle("Someone you let through").setContentText("A message on ${n.app}").build())
        c.packageManager.getLaunchIntentForPackage(pkg)?.let { b.setContentIntent(PendingIntent.getActivity(c, 5346 + (n.key.hashCode() and 0xff) * 100, it, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)) }
        try { nm(c)?.notify(TALK, n.key.hashCode(), b.build()) } catch (e: SecurityException) { }
    }

    /** The countdown and the copies of messages; the messages themselves are where they always are. */
    fun clear(c: Context) {
        val m = nm(c) ?: return
        m.cancel(ON)
        try { m.activeNotifications.filter { it.tag == TALK }.forEach { m.cancel(TALK, it.id) } } catch (e: Exception) { }
    }
}

class FocusReceiver : BroadcastReceiver() {
    override fun onReceive(c: Context, i: Intent) { Focus.onAlarm(c.applicationContext, i.action ?: return) }

    companion object {
        const val OVER = "app.jarvis.assistant.FOCUS_OVER"
        const val BACK = "app.jarvis.assistant.FOCUS_BACK"
    }
}
