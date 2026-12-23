package app.jarvis.assistant

import android.app.Activity
import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.widget.LinearLayout
import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDateTime
import java.time.ZoneId

/**
 * The home routines go on when no computer is on. At its time, each timed routine, AC plan and AC timer wakes this
 * phone. If the computer that runs them answers, it is left to do so. If not, the phone does its own steps (AC,
 * remotes, do not disturb, ringer, alarm, volume), lists what needs the PC in a notification, and tells the computer
 * once it is back. [RoutineBook] holds the rules: never twice, and never the AC on more than 15 minutes late.
 */
object Routines {
    const val RUN = "local:routine:"
    private const val CHANNEL = "routines"
    /** After a restart the link gets this long to come up, so that a computer which had it all in hand can say so. */
    private const val SETTLE_MS = 90_000L

    private val lock = Any()                                // the book
    private val working = Any()                             // one pass at a time; held while asking the PC and sending codes
    private var book: RoutineBook? = null

    private fun sp(c: Context) = c.applicationContext.getSharedPreferences("jarvis_routines", Context.MODE_PRIVATE)

    /** Changes are on disk before anything is done about them, so an app that is killed half way never repeats a step. */
    private fun <T> use(c: Context, change: Boolean = true, body: (RoutineBook) -> T): T = synchronized(lock) {
        val b = book ?: RoutineBook(sp(c).getString("book", "{}")).also { book = it }
        body(b).also { if (change) sp(c).edit().putString("book", b.toJson()).commit() }
    }

    private fun zone(): ZoneId = ZoneId.systemDefault()

    // ── with the PC ──────────────────────────────────────────────────────────

    /** The linked PC's timetable, or null from one that doesn't run the routines (or is too old to say). */
    fun onPc(c: Context, table: JSONObject?) {
        use(c) { b ->
            b.ownerLinked = table != null
            if (table != null) b.update(table, System.currentTimeMillis())
        }
        if (table != null) arm(c)
    }

    fun report(c: Context): JSONArray = use(c, change = false) { it.report() }

    /** A computer's request that is part of a timed run: what to answer when this phone has taken that run itself. */
    fun answer(c: Context, action: String, args: JSONObject): PhoneActions.Result? {
        val due = args.optString("due").ifEmpty { return null }
        return use(c) { b -> b.answer(due, RoutineBook.mark(action, args), System.currentTimeMillis()) { code(c, it) } }
            ?.let { PhoneActions.Result(true, it, JSONObject().put("already", true)) }
    }

    /** The saved code behind a remote's button, to recognise it in a request from the PC. */
    private fun code(c: Context, a: JSONObject): String = PhoneTools.buttonCode(c, a.optString("device"), a.optString("button"))

    // ── the clock ────────────────────────────────────────────────────────────

    /** Sets the alarm for whatever comes next. Something overdue is looked at a little later: see [SETTLE_MS]. */
    fun arm(c: Context) {
        val am = c.getSystemService(AlarmManager::class.java) ?: return
        val now = System.currentTimeMillis()
        val at = use(c, change = false) { b -> listOfNotNull(b.next(now, zone()), if (b.due(now, zone()).isEmpty()) null else now + SETTLE_MS).minOrNull() }
        val pi = PendingIntent.getBroadcast(c, 7300, Intent(c, RoutineReceiver::class.java), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        if (at == null) { am.cancel(pi); return }
        try {
            if (TriggerEngine.exactAlarms(c)) am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi) else am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi)
        } catch (e: SecurityException) { am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi) }
    }

    /** In another time zone the home's times mean nothing here. */
    private fun abroad(b: RoutineBook, now: Long) = zone().rules.getOffset(java.time.Instant.ofEpochMilli(now)).totalSeconds != b.offset

    /** Something may be due. Takes seconds: not on the main thread. */
    fun tick(c: Context) {
        synchronized(working) {
            val now = System.currentTimeMillis(); val z = zone(); val p = Prefs(c)
            val dues = use(c, change = false) { it.due(now, z) }
            val off = !p.phoneRoutines || use(c, change = false) { abroad(it, now) }
            val pcHasIt by lazy { use(c, change = false) { it.ownerLinked } && Hub.answers(c) }
            val missed = ArrayList<RoutineBook.Due>()
            if (!off) for (d in dues) {
                val at = RoutineBook.millis(d.at, z)
                val newer = d.item.acOnly && dues.any { it.item.acOnly && it.at.isAfter(d.at) }
                when (RoutineBook.verdict(d.item, now - at, at, if (p.acAt == 0L) null else !p.acOn, p.acAt, PhoneTools.toggles(c, "off"), newer)) {
                    RoutineBook.Companion.Verdict.DO -> if (!pcHasIt) use(c) { it.take(d, now) }
                    RoutineBook.Companion.Verdict.MISS -> if (p.pcHeardAt < at && !pcHasIt) missed += d       // else the PC has dealt with it
                    RoutineBook.Companion.Verdict.DROP -> Unit
                }
            }
            use(c) { it.looked = now }
            carryOn(c)
            missed.forEach { offer(c, it) }
        }
        arm(c)
    }

    /** Runs asked for or begun: every step that isn't waiting. */
    private fun carryOn(c: Context) {
        var ran = false
        for ((key, _) in use(c, change = false) { it.open() }) {
            while (true) {
                val (n, s) = use(c) { it.step(key, System.currentTimeMillis()) } ?: break
                val (ok, note) = try { perform(c, s, byHand = key.startsWith("hand:")) } catch (e: Exception) { false to "it failed: ${e.message}" }
                use(c) { it.result(key, n, s, ok, note, System.currentTimeMillis()) }
            }
            if (use(c, change = false) { it.finished(key) }) { ran = true; tell(c, key) }
        }
        if (ran && Hub.connected) Hub.shareMemory()
    }

    private fun perform(c: Context, s: RoutineBook.Step, byHand: Boolean): Pair<Boolean, String> = when (s.act) {
        RoutineBook.SAY -> true to ""
        RoutineBook.PC -> false to "needs your PC"
        RoutineBook.IR -> {
            val home = use(c, change = false) { it.home }
            if (!byHand && home.isNotEmpty() && !RoutineBook.atHome(HomeWatch.address(c), home)) false to "this phone isn't on your home Wi-Fi"
            else PhoneTools.run(c, "remote", s.args).let { r -> (r.optString("status") == "done").let { ok -> ok to if (ok) "" else r.optString("text") } }
        }
        else -> PhoneActions.run(c, s.act, s.args).let { it.ok to if (it.ok) "" else it.text }
    }

    // ── by hand ──────────────────────────────────────────────────────────────

    /** Runs one now, by name, phrase or id. The PC does the whole of it when it is there. Not on the main thread. */
    fun runNow(c: Context, words: String): PhoneActions.Result {
        val item = use(c, change = false) { b -> b.items.firstOrNull { it.id == words } ?: b.find(words) }
            ?: return PhoneActions.Result(false, use(c, change = false) { b -> b.items.filter { !it.acOnly }.joinToString(", ") { it.name } }
                .let { if (it.isEmpty()) "This phone doesn't have your home routines yet. They come over when it links to your PC" else "There is no routine like that. There are: $it" })
        if (!item.acOnly && Hub.answers(c)) { Hub.leaveForPc(c, "Run the home routine ${item.name}"); return PhoneActions.Result(true, "Your PC is running ${item.name}") }
        val key = use(c) { it.byHand(item, System.currentTimeMillis()) }
        synchronized(working) { carryOn(c) }
        arm(c)
        val (results, over) = use(c, change = false) { it.results(key) to it.finished(key) }
        return PhoneActions.Result(results.isEmpty() || results.any { it.optBoolean("ok") }, summary(item.name, results) + if (over) "" else " The rest follows after a wait.")
    }

    /** "Do it now" on a missed one: buttons are pressed on the main thread, so the result comes as a notification. */
    fun fromButton(c: Context, id: String): String {
        Thread {
            val r = try { runNow(c, id).text } catch (e: Exception) { "It failed: ${e.message}" }
            note(c, 7700 + (id.hashCode() and 0xFF), "Home routine", r)
        }.start()
        return "On it"
    }

    fun list(c: Context): String = use(c, change = false) { b -> b.items.sortedBy { it.id.substringBefore(':') != "routine" }.joinToString("\n") { line(it) } }
        .ifEmpty { "None yet. They come over when this phone links to your PC" }

    /** The one these words mean. */
    fun find(c: Context, words: String): RoutineBook.Item? = use(c, change = false) { b -> b.items.firstOrNull { it.id == words } ?: b.find(words) }

    /** For infrared by the clock: true when this phone is on the home Wi-Fi, or doesn't know which that is. */
    fun atHome(c: Context): Boolean = use(c, change = false) { it.home }.let { it.isEmpty() || RoutineBook.atHome(HomeWatch.address(c), it) }

    fun items(c: Context) = use(c, change = false) { it.items }

    /** "goodnight, daily 23:30: AC to 26, phone on do not disturb. Needs the PC: lock the pc". */
    private fun line(i: RoutineBook.Item): String = i.name + (if (i.timed) ", " + times(i) else "") + ": " + i.steps.filter { it.here }.joinToString(", ") { it.text } +
        i.steps.filter { it.act == RoutineBook.PC }.joinToString(", ") { it.text }.let { if (it.isEmpty()) "" else ". Needs the PC: $it" }

    fun times(i: RoutineBook.Item): String = i.once?.let { Days.whole(it, java.time.LocalDate.now()) }
        ?: i.at?.let { "${Triggers.daysText(i.days.sumOf { d -> 1 shl (d - 1) }).lowercase()} $it" }.orEmpty()

    // ── telling ──────────────────────────────────────────────────────────────

    /** "Goodnight: AC to 26, phone on do not disturb. Left out: lock the pc (needs your PC)." */
    fun summary(name: String, results: List<JSONObject>): String {
        val (ok, bad) = results.partition { it.optBoolean("ok") }
        return name.replaceFirstChar { it.uppercase() } + ": " + ok.joinToString(", ") { it.optString("text") }.ifEmpty { "nothing done" } + "." +
            bad.groupBy { it.optString("note") }.entries.joinToString("") { (why, l) -> " Left out: ${l.joinToString(", ") { it.optString("text") }} ($why)." }
    }

    private fun note(c: Context, id: Int, title: String, text: String, button: Notification.Action? = null) {
        val nm = c.getSystemService(NotificationManager::class.java) ?: return
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "Home routines on this phone", NotificationManager.IMPORTANCE_LOW))
        val n = Notification.Builder(c, CHANNEL).setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.AMBER).setContentTitle(title).setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text)).setAutoCancel(true)
            .setContentIntent(PendingIntent.getActivity(c, 20_000, Intent(c, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE))
            .apply { if (button != null) addAction(button) }.build()
        try { nm.notify(id, n) } catch (e: SecurityException) { }
    }

    private fun tell(c: Context, key: String) {
        if (key.startsWith("hand:")) return                  // whoever asked gets the answer there
        val (name, results) = use(c, change = false) { it.name(key) to it.results(key) }
        note(c, 7400 + (name.hashCode() and 0xFF), "Your PC is off, so this phone did its part", summary(name, results))
    }

    private fun offer(c: Context, d: RoutineBook.Due) {
        val code = 7700 + (d.item.id.hashCode() and 0xFF)
        note(c, code, "Missed: ${d.item.name}", "It was due ${Days.whole(d.at, LocalDateTime.now().toLocalDate())}, while this phone was off.",
            Notification.Action.Builder(null, "Do it now", Quick.pending(c, code, RUN + d.item.id, d.item.name, unlocks = true)).locked(c).build())
    }
}

class RoutineReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val done = goAsync()
        Thread {
            try { Routines.tick(context.applicationContext) } catch (e: Exception) { } finally { done.finish() }
        }.start()
    }
}

/** PROTOCOLS > Home routines: what this phone does by itself while the PC is off, and the switch for it. */
class RoutinesPanel(private val activity: Activity) : HudPanel(activity, Hud.AMBER) {
    private val list = LinearLayout(activity).apply { orientation = VERTICAL }

    init {
        addView(Hud.label(activity, "Home routines", Hud.AMBER))
        val words = LinearLayout(activity).apply {
            orientation = VERTICAL
            addView(Hud.text(activity, "Run them here when the PC is off", 14f, Hud.TEXT))
            addView(Hud.label(activity, "This phone's own steps, at their times", Hud.FAINT, 7f).apply { setPadding(0, Hud.dpi(activity, 3), 0, 0) })
        }
        val sw = HudToggle(activity, Prefs(activity).phoneRoutines) { Prefs(activity).phoneRoutines = it }
        val row = hrow(activity, words, sw)
        words.layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)
        row.setPadding(0, Hud.dpi(activity, 8), 0, Hud.dpi(activity, 4))
        Access.switchRow(row, sw)
        addView(row, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
        addView(list, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
    }

    fun refresh() {
        list.removeAllViews()
        val timed = Routines.items(activity).filter { it.timed }
        if (timed.isEmpty()) list.addView(Hud.label(activity, "None has a time yet. Say “run goodnight at 23:30” on your PC.", Hud.AMBER_DIM, 8f).apply { setLineSpacing(0f, 1.4f) })
        timed.take(12).forEach { i ->
            list.addView(LinearLayout(activity).apply {
                orientation = VERTICAL
                setPadding(0, Hud.dpi(activity, 8), 0, 0)
                addView(Hud.label(activity, "${i.name} · ${Routines.times(i)}", Hud.AMBER, 9f))
                addView(Hud.text(activity, i.steps.filter { it.here }.joinToString(", ") { it.text }, 13f, Hud.TEXT))
                i.steps.filter { it.act == RoutineBook.PC }.takeIf { it.isNotEmpty() }?.let { l -> addView(Hud.text(activity, "Only with the PC: " + l.joinToString(", ") { it.text }, 12f, Hud.FAINT)) }
            })
        }
    }
}
