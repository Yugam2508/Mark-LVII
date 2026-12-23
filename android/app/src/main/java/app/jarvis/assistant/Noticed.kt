package app.jarvis.assistant

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import org.json.JSONObject
import java.io.File

/**
 * Jarvis on the phone notices what you ask it for regularly and offers, once, to do it by itself. [NoticedBook] does
 * the counting. Only requests that you made to Jarvis here and that worked are noted ([asked]); not what an automation
 * does, and nothing about how you use the phone.
 *
 * The notes are a file in the app's own storage. They go to no PC, no sync copy and no backup. The one thing shared is
 * that something was offered or turned down ([settled]), so that no other device of yours offers it again: over the link,
 * and by the PC in the encrypted sync copy.
 *
 * The offer is a silent notification that lists exactly what would be done. A yes makes an ordinary automation
 * ([Triggers]), which PROTOCOLS shows and can switch off or delete.
 */
object Noticed {
    const val YES = "local:noticed_yes:"
    const val NO = "local:noticed_no"
    private const val CHANNEL = "noticed"
    private const val NOTE_ID = 7312
    /** After you asked for something: long enough not to talk into the answer, short enough that you still have the phone in hand. */
    const val OFFER_AFTER_MS = 20_000L
    private const val OFFER_COUNTS_MS = 30 * 60_000L

    private val lock = Any()
    private var book: NoticedBook? = null
    private val main by lazy { Handler(Looper.getMainLooper()) }
    /** The user's last turn when an offer or the list was put in front of them: a yes has to come after it. */
    @Volatile private var shown = 0
    private val soon = Any()
    private fun file(c: Context) = File(c.filesDir, "noticed.json")

    private fun <T> use(c: Context, change: Boolean = false, body: (NoticedBook) -> T): T = synchronized(lock) {
        val b = book ?: NoticedBook(try { file(c).readText() } catch (e: java.io.IOException) { null }).also { book = it }
        body(b).also {
            if (change) {
                val tmp = File(c.filesDir, "noticed.json.tmp")
                tmp.writeText(b.toJson())
                if (!tmp.renameTo(file(c))) throw java.io.IOException("couldn't save the notes")
            }
        }
    }

    // ── what you asked for ───────────────────────────────────────────────────

    /** Runs a tool for a request made in a conversation, and notes it when it was yours. */
    fun run(c: Context, tool: String, a: JSONObject): JSONObject {
        val yours = Solo.guard.yours
        val r = PhoneTools.run(c, tool, a)
        if (yours && r.optString("status") == "done") asked(c, tool, a)
        return r
    }

    private fun asked(c: Context, tool: String, a: JSONObject) {
        try {
            if (!Prefs(c).noticing) return
            val step = step(c, tool, a) ?: return
            // Under the lock "stop noticing" takes too: nothing is written after it deleted the notes.
            if (!synchronized(lock) { Prefs(c).noticing && use(c, change = true) { it.asked(step, Days.now()) } }) return
            main.removeCallbacksAndMessages(soon)
            main.postAtTime({ Solo.background { offer(c) } }, soon, android.os.SystemClock.uptimeMillis() + OFFER_AFTER_MS)
        } catch (e: Exception) { }                               // never in the way of the request itself
    }

    private fun step(c: Context, tool: String, a: JSONObject): NoticedBook.Step? = when (tool) {
        "remote" -> PhoneTools.pressed(c, a)?.let { NoticedBook.step(tool, it) }
        "home_routine" -> Routines.find(c, a.optString("name"))?.let { NoticedBook.step(tool, JSONObject().put("action", a.optString("action", "run")).put("name", it.name)) }
        "weather", "my_day" -> NoticedBook.step(tool, JSONObject(a.toString()).apply { if (optString("date") == Days.now().toLocalDate().toString()) put("date", "today") })
        else -> NoticedBook.step(tool, a)
    }

    /** An automation here, or a home routine with a time, does this by itself around then. */
    private fun already(c: Context): (NoticedBook.Pattern) -> Boolean {
        val timed = TriggerEngine.all(c).filter { it.enabled && it.kind == Triggers.TIME }.map { r -> r.hour * 60 + r.minute to stepsOf(c, r.action).map { it.key } } +
            Routines.items(c).filter { it.at != null }.map { i -> i.at!!.hour * 60 + i.at.minute to
                i.steps.filter { it.here }.mapNotNull { s -> NoticedBook.step(if (s.act == RoutineBook.IR) "remote" else s.act, s.args)?.key } + NoticedBook.key("run ${i.name}") }
        return { p -> timed.any { (at, keys) -> p.step.key in keys && NoticedBook.near(at - 240, p.minute, NoticedBook.NEAR_MIN) } }
    }

    private fun stepsOf(c: Context, action: String): List<NoticedBook.Step> =
        if (action.startsWith(NoticedBook.DO)) NoticedBook.steps(action)
        else (when (action) {
            "local:dnd_on", "local:dnd_off" -> "dnd" to JSONObject().put("on", action == "local:dnd_on")
            "local:silent" -> "ringer" to JSONObject().put("mode", "silent")
            "local:ring" -> "ringer" to JSONObject().put("mode", "normal")
            "local:digest" -> "notification_digest" to JSONObject()
            else -> CommandRules.onPhone(action)?.let { it.tool to it.args }
        })?.let { (tool, a) -> step(c, tool, a) }.let { listOfNotNull(it) }

    private fun groups(c: Context) = already(c).let { done -> use(c) { it.groups(Days.now(), done) } }

    // ── offering ─────────────────────────────────────────────────────────────

    private fun plan(steps: List<NoticedBook.Step>, at: String, days: Set<Int>) =
        "At $at ${NoticedBook.daysText(days)} this phone does exactly this:\n" + steps.mapIndexed { n, s -> "  ${n + 1}. ${s.text}" }.joinToString("\n")

    /** Brings up the strongest new pattern, if there is one. Off the main thread. */
    fun offer(c: Context) {
        if (!Prefs(c).noticing) return
        val now = System.currentTimeMillis()
        val done = already(c)
        synchronized(lock) {                                     // "stop noticing" comes before all of this or after it
            if (!Prefs(c).noticing) return
            val g = use(c) { it.next(Days.now(), now, done) } ?: return
            if (!show(c, g)) return                              // nobody could see it: not offered
            use(c, change = true) { it.settle(g, forget = false); it.lastOffer = now; it.offer = g.offer() }
            shown = Solo.guard.turn
        }
        Hub.shareMemory()
    }

    private fun show(c: Context, g: NoticedBook.Group): Boolean {
        val nm = c.getSystemService(NotificationManager::class.java) ?: return false
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "Things I noticed you ask for", NotificationManager.IMPORTANCE_LOW))
        if (!nm.areNotificationsEnabled() || nm.getNotificationChannel(CHANNEL)?.importance == NotificationManager.IMPORTANCE_NONE) return false
        val text = "You ask me for this ${NoticedBook.daysText(g.days)} around ${g.at}: ${g.what}\n(${g.why()})\n\nIf you say yes: ${plan(g.steps, g.at, g.days).replaceFirstChar { it.lowercase() }}"
        fun base(title: String, body: String) = Notification.Builder(c, CHANNEL).setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.CYAN).setContentTitle(title).setContentText(body)
        val n = base("Shall I do this for you?", "${g.what}, ${NoticedBook.daysText(g.days)} at ${g.at}").setStyle(Notification.BigTextStyle().bigText(text))
            .setAutoCancel(true).setContentIntent(Quick.talk(c, 13))
            .setVisibility(Notification.VISIBILITY_PRIVATE).setPublicVersion(base("Jarvis", "I noticed something I could do for you").build())
            .addAction(Notification.Action.Builder(null, "Yes, do it", Quick.pending(c, 73, YES + g.offer().id, "yes", unlocks = true)).locked(c).build())
            .addAction(Notification.Action.Builder(null, "No thanks", Quick.pending(c, 74, NO, "no", unlocks = true)).locked(c).build())
            .build()
        return try { nm.notify(NOTE_ID, n); true } catch (e: SecurityException) { false }
    }

    private fun unshow(c: Context) = c.getSystemService(NotificationManager::class.java)?.cancel(NOTE_ID)

    /** The offer a bare "yes" would be about. */
    private fun fresh(c: Context): NoticedBook.Offer? = use(c) { b -> b.offer.takeIf { System.currentTimeMillis() - b.lastOffer in 0 until OFFER_COUNTS_MS } }

    /** Answered, or withdrawn. */
    private fun close(c: Context) { unshow(c); use(c, change = true) { it.offer = null } }

    /** For the instructions: what a "yes" would be about. */
    fun forPrompt(c: Context): String = fresh(c)?.let { "\n[NOTICED] A notification from you just offered to do something the user asks for regularly by itself. Don't bring it up. If they say yes to it, call noticed with action accept, which ${it.id}, and at, days or skip if they change something.\n" }.orEmpty()

    /** The notification's buttons. */
    fun button(c: Context, action: String): String {
        val o = use(c) { it.offer }?.takeIf { it.id == action.removePrefix(YES) }
        close(c)
        if (action == NO) return "All right, I won't ask again"
        return if (o == null) "That one is gone. Ask me “what have you noticed about me?”" else make(c, o.steps, o.at, o.days).text
    }

    // ── answers ──────────────────────────────────────────────────────────────

    private fun make(c: Context, steps: List<NoticedBook.Step>, at: String, days: Set<Int>): PhoneActions.Result {
        val time = Days.time(at) ?: return PhoneActions.Result(false, "What time? Give it as HH:mm")
        val rule = Triggers.Rule("t" + System.currentTimeMillis().toString(36), Triggers.TIME, NoticedBook.action(steps), time.hour, time.minute, days.sumOf { 1 shl (it - 1) })
        TriggerEngine.save(c, TriggerEngine.all(c) + rule)
        close(c)
        val open = if (steps.any { it.tool == "open_app" } && !Settings.canDrawOverlays(c)) " Opening apps by itself needs “Open apps and sites” in PROTOCOLS." else ""
        val late = if (TriggerEngine.exactAlarms(c)) "" else " It can be a few minutes late until you allow “Alarms on the minute” in PROTOCOLS."
        return PhoneActions.Result(true, "Done. ${plan(steps, at, days)}\nIt is with your automations in PROTOCOLS, where you can switch it off or delete it.$open$late", JSONObject().put("id", rule.id))
    }

    private fun pick(which: String, have: List<NoticedBook.Group>): List<NoticedBook.Group> {
        val w = which.trim().lowercase()
        if (w.isEmpty()) return if (have.size == 1) have else emptyList()
        w.toIntOrNull()?.let { n -> return listOfNotNull(have.getOrNull(n - 1)) }
        fun words(s: String) = s.lowercase().split(Regex("[^\\p{L}\\p{N}]+")).filter { it.isNotEmpty() }.toSet()
        val want = words(w) - setOf("the", "one", "about", "a", "my", "pattern", "open", "on", "off")
        return have.filter { g -> words(g.what).any { it in want } }
    }

    private fun failed(text: String) = JSONObject().put("status", "failed").put("text", text)
    private fun done(text: String) = JSONObject().put("status", "done").put("text", text)
    private fun which(have: List<NoticedBook.Group>) = failed(if (have.isEmpty()) "There is nothing like that" else "Ask which one: " + have.withIndex().joinToString("; ") { (n, g) -> "${n + 1}. ${g.what}" })

    /** The tool "noticed". */
    fun tool(c: Context, a: JSONObject): JSONObject {
        val action = a.optString("action").ifBlank { "list" }
        if (action != "list" && action != "accept" && Solo.guard.outside())        // a web page may have said so, not you
            return PhoneTools.ask("What I noticed: ${action.replace('_', ' ')}", a.optString("which")) { act(c, action, a).let { PhoneActions.Result(it.optString("status") == "done", it.optString("text")) } }
        return act(c, action, a)
    }

    private fun act(c: Context, action: String, a: JSONObject): JSONObject {
        when (action) {
            "on", "off" -> {
                if (action == "on") { Prefs(c).noticing = true; return done("I notice what you ask me for on this phone again. The notes stay here") }
                synchronized(lock) { Prefs(c).noticing = false; use(c, change = true) { it.clear() }; unshow(c) }
                return done("I've stopped noticing on this phone and deleted my notes. Automations you have stay, and your PC has its own switch for this")
            }
            "forget_all" -> { val n = synchronized(lock) { use(c, change = true) { it.clear() }.also { unshow(c) } }
                return done("Forgotten: $n noted ${if (n == 1) "request" else "requests"}." + if (Prefs(c).noticing) " I still notice new ones; say “stop noticing” to end that" else "") }
            "forget" -> {
                val have = groups(c); val g = pick(a.optString("which"), have).singleOrNull() ?: return which(have)
                use(c, change = true) { it.settle(g, forget = true) }
                if (use(c) { it.offer }?.id?.substringBefore('@') == g.offer().id.substringBefore('@')) close(c)
                Hub.shareMemory()
                return done("Forgotten: ${g.what}. I won't notice it again")
            }
            "accept" -> return accept(c, a)
            "list" -> {
                if (!Prefs(c).noticing) return done("Noticing is off on this phone, so I have nothing. Say “start noticing” to have it back")
                val have = groups(c)
                if (have.isEmpty()) return done("Nothing regular yet. It takes about a week of asking me for the same thing around the same time. Only what you ask me on this phone counts here, and it stays here")
                shown = Solo.guard.turn
                return done(have.mapIndexed { n, g -> "${n + 1}. ${g.what}: ${NoticedBook.daysText(g.days)} around ${g.at} (${g.why()})" }.joinToString("\n") +
                    "\nSay “do number 1 for me”, “forget number 1” or “stop noticing”. These notes stay on this phone.")
            }
            else -> return failed("There is no action $action")
        }
    }

    private fun accept(c: Context, a: JSONObject): JSONObject {
        val which = a.optString("which").trim()
        val just = if (which.isEmpty()) fresh(c) else use(c) { it.offer }?.takeIf { it.id == which }
        val have = if (just == null) groups(c) else emptyList()
        val group = if (just == null) pick(which, have).singleOrNull() ?: return which(have) else null
        val g = just ?: group!!.offer()
        val at = a.optString("at").trim().let { w -> if (w.isEmpty()) g.at else Days.time(w)?.toString() ?: (Triggers.parseWhen(w) as? Triggers.When.Time)?.let { "%02d:%02d".format(it.hour, it.minute) } ?: return failed("Give the time as HH:mm") }
        val days = a.optString("days").trim().lowercase().let { w -> if (w.isEmpty()) g.days else Triggers.parseDays(w.replace(',', ' ')).let { mask ->
            if (mask == Triggers.EVERY_DAY && !Regex("daily|every|all|mon.*sun").containsMatchIn(w)) return failed("Which days? Say daily, weekdays, weekends or their names")
            (1..7).filter { mask and (1 shl (it - 1)) != 0 }.toSet() } }
        val skip = a.optString("skip").lowercase().split(';', ',').map { it.trim() }.filter { it.isNotEmpty() }
        val steps = g.steps.filter { s -> skip.none { Regex("\\b${Regex.escape(it)}\\b").containsMatchIn(s.text.lowercase()) } }
        if (steps.isEmpty()) return failed("That leaves nothing to do")
        // The yes has to be yours: something you said after seeing it, and nothing a web page or a message put in.
        fun go(): PhoneActions.Result { group?.let { x -> use(c, change = true) { it.settle(x, forget = false) }; Hub.shareMemory() }; return make(c, steps, at, days) }
        if (Solo.guard.spokenSince(shown)) return go().let { if (it.ok) done(it.text) else failed(it.text) }
        return PhoneTools.ask("Do this for you by itself?", plan(steps, at, days)) { go() }
    }

    // ── an automation made this way goes off ─────────────────────────────────

    /** Does the steps in [action], and says what became of them. */
    fun perform(c: Context, action: String): String {
        val steps = NoticedBook.steps(action)
        val bad = steps.mapNotNull { s ->
            val r = try { perform(c, s) } catch (e: Exception) { PhoneActions.Result(false, "it failed: ${e.message}") }
            if (r.ok) null else "${s.text} (${r.text})"
        }
        return if (steps.isEmpty()) "Nothing to do" else if (bad.isEmpty()) "Done" else "Left out: ${bad.joinToString(", ")}"
    }

    private fun perform(c: Context, s: NoticedBook.Step): PhoneActions.Result = when (s.tool) {
        "remote" -> if (!Routines.atHome(c)) PhoneActions.Result(false, "this phone isn't on your home Wi-Fi")
            else PhoneTools.run(c, "remote", s.args).let { PhoneActions.Result(it.optString("status") == "done", it.optString("text")) }
        "home_routine" -> Routines.runNow(c, s.args.optString("name"))
        "weather" -> say(c, "What's the weather" + s.args.optString("city").let { if (it.isEmpty()) " today" else " in $it today" } + "?")
        "my_day" -> say(c, "Show me my day")
        "notification_digest" -> PhoneActions.Result(true, Quick.run(c, "local:digest", Quick.TRIGGER))
        else -> PhoneActions.run(c, s.tool, s.args)
    }

    private fun say(c: Context, words: String) = PhoneActions.Result(true, Quick.run(c, words, Quick.TRIGGER))

    // ── with the other devices ───────────────────────────────────────────────

    fun settled(c: Context): JSONObject = use(c) { JSONObject(it.settled.toString()) }

    fun share(c: Context, other: JSONObject?) {
        if (other == null || other.length() == 0) return
        val had = synchronized(lock) { use(c) { it.toJson() } }
        if (NoticedBook(had).share(other)) use(c, change = true) { it.share(other) }
    }
}
