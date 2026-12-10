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
 * allows it, else within a few minutes) and a proximity alert for each place rule (the phone's own location
 * service, no Google Play needed). Both are lost on a restart or an update, so [BootReceiver] re-arms them.
 */
object TriggerEngine {
    private const val ACTION_FIRE = "app.jarvis.assistant.TRIGGER"
    private const val EXTRA_ID = "id"

    fun all(c: Context): List<Triggers.Rule> = Prefs(c).triggers

    fun save(c: Context, rules: List<Triggers.Rule>) {
        val old = all(c)
        old.forEach { disarm(c, it) }
        Prefs(c).triggers = rules
        armAll(c)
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
                // a place is remembered by name: the first rule for it pins it to where the phone is now
                val known = all(c).firstOrNull { it.isPlace && it.place.equals(w.place, ignoreCase = true) }
                val (lat, lon) = if (known != null) known.lat to known.lon else (here(c) ?: return null to
                    "The phone has no location right now. Allow Location for Jarvis and stand at ${w.place} to set it.")
                Triggers.Rule(id, if (w.arrive) Triggers.ARRIVE else Triggers.LEAVE, action, place = w.place, lat = lat, lon = lon)
            }
        }
        save(c, all(c) + rule)
        val warn = if (rule.isPlace && !backgroundLocation(c)) " Allow location \"all the time\" (PROTOCOLS) so it works with the screen off." else ""
        return rule to "Armed: ${Triggers.describe(rule)} → ${Triggers.describeAction(rule.action)}.$warn"
    }

    fun remove(c: Context, id: String): Boolean {
        val rules = all(c)
        if (rules.none { it.id == id }) return false
        save(c, rules.filter { it.id != id })
        return true
    }

    fun setEnabled(c: Context, id: String, on: Boolean) = save(c, all(c).map { if (it.id == id) it.copy(enabled = on) else it })

    fun armAll(c: Context) = all(c).forEach { if (it.enabled) arm(c, it) else disarm(c, it) }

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
            val lm = c.getSystemService(LocationManager::class.java) ?: return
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
        val now = System.currentTimeMillis()
        if (r.isPlace) {
            val entering = intent.getBooleanExtra(LocationManager.KEY_PROXIMITY_ENTERING, true)
            if (entering != (r.kind == Triggers.ARRIVE)) return
            if (now - Prefs(c).lastFired(r.id) < Triggers.PLACE_COOLDOWN_MS) return
        } else arm(c, r)                                   // the next one
        Prefs(c).setFired(r.id, now)
        val said = Quick.run(c, r.action, "trigger")
        note(c, r, said)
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
        try { nm.notify(7000 + (r.id.hashCode() and 0xFFF), n) } catch (e: SecurityException) { }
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
            rules.joinToString("; ") { "${it.id}: ${Triggers.describe(it).lowercase()} → ${Triggers.describeAction(it.action)}${if (it.enabled) "" else " (off)"}" },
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
