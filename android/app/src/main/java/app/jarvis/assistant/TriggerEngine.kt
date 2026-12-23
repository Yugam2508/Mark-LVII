package app.jarvis.assistant

import android.Manifest
import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.location.LocationManager
import android.os.Build
import org.json.JSONObject
import java.time.LocalDateTime

/**
 * Arms the automation triggers ([Triggers]) with Android: an alarm for each time rule (exact when the phone
 * allows it, else within a few minutes) and a proximity alert for each place rule (the phone's own geofencing, no
 * Google Play needed: Android looks less often the farther away you are, and the app needn't be running for it).
 * Both are lost on a restart or an update, so [BootReceiver] re-arms them.
 */
object TriggerEngine {
    private const val ACTION_FIRE = "app.jarvis.assistant.TRIGGER"
    private const val EXTRA_ID = "id"

    fun all(c: Context): List<Triggers.Rule> = Prefs(c).triggers

    fun save(c: Context, rules: List<Triggers.Rule>) {
        val old = all(c)
        // Only what changed: watching a place anew makes Android report "entering" for one you are standing in.
        (old - rules.toSet()).forEach { r -> disarm(c, r); if (rules.none { it.id == r.id }) PlaceStore.drop(c, r.id) }
        Prefs(c).triggers = rules
        (rules - old.toSet()).forEach { if (it.enabled) arm(c, it) else disarm(c, it) }
        PlaceWatch.look(c)                                 // starts it, if this is the first place
    }

    /** Adds a rule from what was typed in "When" and "Do"; returns it, or a reason it couldn't. */
    fun add(c: Context, whenText: String, doText: String): Pair<Triggers.Rule?, String> {
        val w = Triggers.parseWhen(whenText) ?: return null to "Couldn't read “$whenText”. Try 07:30, weekdays 7am, arrive home or leave work."
        val action = Triggers.parseAction(doText)
        if (action.isBlank()) return null to "Say what Jarvis should do"
        val id = "t" + System.currentTimeMillis().toString(36)
        val rule = when (w) {
            is Triggers.When.Time -> Triggers.Rule(id, Triggers.TIME, action, w.hour, w.minute, w.days)
            is Triggers.When.Place -> {
                val reminder = action.startsWith(Triggers.REMIND) || action.startsWith(Triggers.REMIND_EACH)
                // a place is remembered by name: the first command for it pins it to where the phone is now. A reminder
                // waits for the name instead, because it is mostly asked for somewhere else.
                val known = if (w.place == "here") null else spot(c, w.place)
                val (lat, lon) = known ?: if (reminder && w.place != "here") 0.0 to 0.0 else {
                    if (!PlaceStore.precise(c)) return null to "I need the precise location for that. ${PlaceAccess.ask(c)} Then say it again."
                    val l = PlaceStore.now(c)?.takeIf { PlaceStore.good(it) } ?: return null to "The phone has no exact position right now. Is Location switched on? Try again by a window or outside."
                    if (w.place != "here") PlaceStore.save(c, w.place, l.latitude, l.longitude)
                    l.latitude to l.longitude
                }
                Triggers.Rule(id, if (w.arrive) Triggers.ARRIVE else Triggers.LEAVE, action, place = w.place, lat = lat, lon = lon)
            }
        }
        if (rule.isPlace && rule.placed) PlaceStore.setInside(c, id, insideNow(rule, PlaceStore.now(c, 4_000)))
        save(c, all(c) + rule)
        val warn = if (rule.isPlace && !backgroundLocation(c)) " Allow location \"all the time\" (PROTOCOLS) so it works with the screen off." else ""
        return rule to "Armed: ${Triggers.describe(rule)} → ${Triggers.describeAction(rule.action)}.$warn"
    }

    /** Where a named place is: saved with "this is home", or from a rule that uses it. Older versions kept it in Jarvis's memory. */
    fun spot(c: Context, place: String): Pair<Double, Double>? = PlaceStore.get(c, place)?.let { it.lat to it.lon }
        ?: all(c).firstOrNull { it.isPlace && it.placed && Places.key(it.place) == Places.key(place) }?.let { it.lat to it.lon }
        ?: PhoneMemory.use(c) { b -> b.all().firstOrNull { it.key == "place_" + place.lowercase().replace(Regex("[^a-z0-9]+"), "_").trim('_') } }?.let { Triggers.position(it.value) }

    /** "When I get home, remind me to…". One for a place without a position is kept until you name the place on the spot. */
    fun remindAt(c: Context, whenText: String, what: String, each: Boolean = false): PhoneActions.Result {
        val w = Triggers.parseWhen(whenText) as? Triggers.When.Place ?: return PhoneActions.Result(false, "Say it as “arrive home” or “leave work”")
        val action = (if (each) Triggers.REMIND_EACH else Triggers.REMIND) + what
        // Asked twice, by you or by a PC that didn't hear the answer: it is still one reminder.
        reminders(c).firstOrNull { w.place != "here" && it.enabled && it.kind == (if (w.arrive) Triggers.ARRIVE else Triggers.LEAVE) && Places.key(it.place) == Places.key(w.place) && it.action.equals(action, true) }
            ?.let { return PhoneActions.Result(true, "That reminder is set already: ${Places.line(it)}.", JSONObject().put("id", it.id).put("again", true)) }
        val (rule, said) = add(c, whenText, action)
        if (rule == null) return PhoneActions.Result(false, said)
        val out = StringBuilder("I'll remind you ${if (each) "each time" else "when"} you ")
            .append(if (!w.arrive) "leave ${Places.where(w.place)}" else if (w.place == "home") "get home" else "get to ${w.place}").append(": $what.")
        if (!rule.placed) out.append(" I don't know where ${w.place} is yet, so when you're there, say “this is ${w.place}”.".let { if (Places.rule("this is ${w.place}") == null) it.replace("this is", "remember this place as") else it })
        else if (w.arrive && PlaceStore.inside(c, rule.id) == true) out.append(" You're there now, so it counts from the next time.")
        if (PlaceAccess.needed(c)) out.append(" It needs Location, all the time. ${PlaceAccess.ask(c)}")
        return PhoneActions.Result(true, out.toString(), JSONObject().put("id", rule.id))
    }

    /** [name] was pinned to a position: every rule for it moves along. [there]: the phone is in it now. Returns how many reminders had been waiting for it. */
    fun placed(c: Context, name: String, lat: Double, lon: Double, there: Boolean?): Int {
        val rules = all(c)
        val mine = rules.filter { it.isPlace && Places.key(it.place) == Places.key(name) }
        mine.forEach { PlaceStore.setInside(c, it.id, there) }
        save(c, rules.map { if (it in mine) it.copy(lat = lat, lon = lon) else it })
        return mine.count { !it.placed }
    }

    private fun insideNow(r: Triggers.Rule, l: android.location.Location?): Boolean? =
        if (l == null || System.currentTimeMillis() - l.time > 5 * 60_000L) null else Places.inside(Places.metres(l.latitude, l.longitude, r.lat, r.lon), l.accuracy, r.radius)

    /**
     * Watches every place again after a restart, an update or a new permission, and catches up on what was crossed
     * meanwhile: a reminder for leaving comes late rather than never. Not for the main thread.
     */
    fun resync(c: Context) {
        val rules = all(c).filter { it.isPlace && it.enabled && it.placed }
        if (rules.isEmpty()) return
        val l = PlaceStore.now(c, 6_000)
        rules.forEach { r ->
            if (PlaceStore.inside(c, r.id) == true && insideNow(r, l) == false) {
                PlaceStore.setInside(c, r.id, false)
                if (r.kind == Triggers.LEAVE && Places.isReminder(r)) remind(c, r)
            }
        }
        all(c).forEach { r -> if (r.isPlace && r.enabled) arm(c, r) }
    }

    /** The reminders at a place, for "my reminders". */
    fun reminders(c: Context): List<Triggers.Rule> = all(c).filter { Places.isReminder(it) }

    fun remove(c: Context, id: String): Boolean {
        val rules = all(c)
        if (rules.none { it.id == id }) return false
        save(c, rules.filter { it.id != id })
        return true
    }

    fun setEnabled(c: Context, id: String, on: Boolean) = save(c, all(c).map { if (it.id == id) it.copy(enabled = on) else it })

    /** [places] false leaves the places to [resync], which first looks where the phone is. */
    fun armAll(c: Context, places: Boolean = true) = all(c).filter { places || !it.isPlace }.forEach { if (it.enabled) arm(c, it) else disarm(c, it) }

    private fun pending(c: Context, r: Triggers.Rule, mutable: Boolean): PendingIntent =
        PendingIntent.getBroadcast(c, 6000 + (r.id.hashCode() and 0xFFFF), Intent(c, TriggerReceiver::class.java)
            .setAction(ACTION_FIRE).putExtra(EXTRA_ID, r.id),
            (if (mutable) PendingIntent.FLAG_MUTABLE else PendingIntent.FLAG_IMMUTABLE) or PendingIntent.FLAG_UPDATE_CURRENT)

    private fun arm(c: Context, r: Triggers.Rule) {
        if (r.kind == Triggers.TIME) {
            val am = c.getSystemService(AlarmManager::class.java) ?: return
            val at = Triggers.nextFire(r, LocalDateTime.now())
            val pi = pending(c, r, false)
            try {
                if (Build.VERSION.SDK_INT < 31 || am.canScheduleExactAlarms()) am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi)
                else am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi)
            } catch (e: SecurityException) {
                am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi)
            }
        } else {
            if (c.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED) return
            if (!r.placed) return
            val lm = c.getSystemService(LocationManager::class.java) ?: return
            PlaceStore.watching(c, r.id)
            try {
                // the system adds "entering" to the intent, so this one has to be mutable
                lm.addProximityAlert(r.lat, r.lon, r.radius, -1, pending(c, r, true))
            } catch (e: Exception) { }
        }
    }

    private fun disarm(c: Context, r: Triggers.Rule) {
        try {
            if (r.kind == Triggers.TIME) c.getSystemService(AlarmManager::class.java)?.cancel(pending(c, r, false))
            else c.getSystemService(LocationManager::class.java)?.removeProximityAlert(pending(c, r, true))
        } catch (e: Exception) { }
    }

    /** The trigger went off (alarm, or crossing a place's circle). */
    fun fire(c: Context, intent: Intent) {
        val id = intent.getStringExtra(EXTRA_ID) ?: return
        val r = all(c).firstOrNull { it.id == id } ?: return
        if (!r.enabled) return
        if (r.isPlace) { crossed(c, r, intent.getBooleanExtra(LocationManager.KEY_PROXIMITY_ENTERING, true)); return }
        arm(c, r)                                          // the next one
        run(c, r)
    }

    /** [PlaceWatch] looked: the phone is in the place of [r], or not. The first look only tells which. */
    fun seen(c: Context, r: Triggers.Rule, inside: Boolean) {
        when (PlaceStore.inside(c, r.id)) { null -> PlaceStore.setInside(c, r.id, inside); inside -> Unit; else -> crossed(c, r, inside) }
    }

    /** Android and [PlaceWatch] may both notice the same crossing: only the first counts. */
    private fun crossed(c: Context, r: Triggers.Rule, entering: Boolean) {
        val now = System.currentTimeMillis()
        val fires = synchronized(this) {
            val x = Places.crossing(r.kind == Triggers.ARRIVE, entering, PlaceStore.inside(c, r.id), now - PlaceStore.watchedSince(c, r.id))
            PlaceStore.setInside(c, r.id, x.inside)
            x.fires && now - Prefs(c).lastFired(r.id) >= Triggers.PLACE_COOLDOWN_MS && all(c).any { it.id == r.id }.also { if (it) Prefs(c).setFired(r.id, now) }
        }
        if (fires) run(c, r)
    }

    private fun run(c: Context, r: Triggers.Rule) {
        Prefs(c).setFired(r.id, System.currentTimeMillis())
        if (Places.isReminder(r)) { remind(c, r); return }
        val said = if (r.action.startsWith(NoticedBook.DO)) Noticed.perform(c, r.action) else Quick.run(c, r.action, Quick.TRIGGER)
        note(c, r, said)
    }

    private fun remind(c: Context, r: Triggers.Rule) {
        if (r.action.startsWith(Triggers.REMIND)) remove(c, r.id)
        Reminders.show(c, Reminders.Item(r.id.hashCode() and 0xFFF or 0x4000, Places.what(r).orEmpty(), LocalDateTime.now()), late = false)
    }

    private fun note(c: Context, r: Triggers.Rule, said: String) {
        if (r.action == "local:digest") return                // the digest is its own notification
        val nm = c.getSystemService(NotificationManager::class.java) ?: return
        nm.createNotificationChannel(NotificationChannel("triggers", "Automation triggers", NotificationManager.IMPORTANCE_LOW))
        val n = Notification.Builder(c, "triggers")
            .setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.AMBER)
            .setContentTitle("PROTOCOL ENGAGED · ${Triggers.describe(r)}")
            .setContentText("${Triggers.describeAction(r.action)} · $said")
            .setAutoCancel(true)
            .setTimeoutAfter(10 * 60_000L)
            .build()
        // Not among the numbers of the routines.
        try { nm.notify(60_000 + (r.id.hashCode() and 0xFFF), n) } catch (e: SecurityException) { }
    }

    /** The phone's latest known position. */
    fun here(c: Context): Pair<Double, Double>? {
        if (c.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED &&
            c.checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) != PackageManager.PERMISSION_GRANTED) return null
        val lm = c.getSystemService(LocationManager::class.java) ?: return null
        val best = try { lm.getProviders(true).mapNotNull { lm.getLastKnownLocation(it) }.maxByOrNull { it.time } } catch (e: SecurityException) { null }
        return best?.let { it.latitude to it.longitude }
    }

    fun backgroundLocation(c: Context) =
        c.checkSelfPermission(Manifest.permission.ACCESS_BACKGROUND_LOCATION) == PackageManager.PERMISSION_GRANTED

    fun exactAlarms(c: Context) = Build.VERSION.SDK_INT < 31 || c.getSystemService(AlarmManager::class.java)?.canScheduleExactAlarms() == true

    // ── for the PC: "when I get home, turn the AC on" said to Jarvis on the PC ──────────────────

    fun pcList(c: Context): PhoneActions.Result {
        val rules = all(c)
        return PhoneActions.Result(true, if (rules.isEmpty()) "No phone triggers yet" else
            rules.joinToString("; ") { "${it.id}: ${Triggers.describe(it).lowercase()}${if (it.isPlace && !it.placed) " (place not known yet)" else ""} → ${Triggers.describeAction(it.action)}${if (it.enabled) "" else " (off)"}" },
            JSONObject().put("triggers", Triggers.listJson(rules)))
    }

    fun pcAdd(c: Context, whenText: String, doText: String): PhoneActions.Result {
        val (rule, said) = add(c, whenText, doText)
        return PhoneActions.Result(rule != null, said, rule?.let { JSONObject().put("id", it.id) })
    }

    fun pcRemove(c: Context, id: String): PhoneActions.Result =
        if (remove(c, id)) PhoneActions.Result(true, "Trigger $id removed") else PhoneActions.Result(false, "No trigger $id")
}

class TriggerReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val done = goAsync()
        Thread {
            try { TriggerEngine.fire(context.applicationContext, intent) } finally { done.finish() }
        }.start()
    }
}
