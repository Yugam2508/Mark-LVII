package app.jarvis.assistant

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneId

/**
 * Home while travelling. Keeps [WorldTime.home] in step with the app's settings, and when the phone's clock moves to
 * another time zone (BootReceiver hears it) puts up one quiet note with the time here and at home. Coming back to home
 * time replaces it with a short "back on ... time".
 *
 * Home starts as the time zone the phone is on when this version first runs; "my home is ..." changes it.
 */
object TravelNote {
    private const val CHANNEL = "travel"
    private const val NOTE_ID = 7311
    @Volatile private var attached = false

    /** Loads the home time zone, choosing the current one the first time. Cheap after the first call. */
    fun attach(c: Context) {
        if (attached) return
        attached = true
        val p = Prefs(c)
        if (p.homeZone.isEmpty()) {
            val z = ZoneId.systemDefault().id
            p.homeZone = z; p.homeName = WorldTime.nameFor(z)
        }
        WorldTime.home = load(p)
    }

    private fun load(p: Prefs): WorldTime.Place? = try {
        ZoneId.of(p.homeZone); WorldTime.Place(p.homeName.ifEmpty { WorldTime.nameFor(p.homeZone) }, p.homeZone)
    } catch (e: Exception) { null }

    fun home(c: Context): WorldTime.Place? { attach(c); return WorldTime.home }

    /** Saves a new home and reads it back. */
    fun setHome(c: Context, place: WorldTime.Place): Boolean {
        val p = Prefs(c)
        p.homeZone = place.zone; p.homeName = place.name; p.travelZone = ""
        WorldTime.home = load(p)
        return WorldTime.home?.zone == place.zone
    }

    /** What to tell the user now that the phone is on [here]: null when nothing (already told, or still at home). */
    fun decide(home: WorldTime.Place?, here: ZoneId, told: String, now: Instant): Pair<String, String>? {
        if (home == null) return null
        val local = LocalDateTime.ofInstant(now, here)
        if (WorldTime.difference(now, home.id, here) == 0) {
            return if (told.isEmpty()) null else "Back on ${home.name} time" to WorldTime.atHome(local, here, home)
        }
        if (here.id == told) return null
        return "On ${WorldTime.nameFor(here.id)} time" to "${WorldTime.nowWithHome(local, here, home)} Ask \"what time is it at home?\" any time."
    }

    /** The phone's time zone changed. */
    fun onZoneChanged(c: Context) {
        try {
            attach(c)
            val p = Prefs(c)
            val here = ZoneId.systemDefault()
            val home = WorldTime.home
            val (title, text) = decide(home, here, p.travelZone, Instant.now()) ?: return
            p.travelZone = if (home != null && WorldTime.difference(Instant.now(), home.id, here) == 0) "" else here.id
            show(c, title, text)
        } catch (e: Exception) { }
    }

    private fun show(c: Context, title: String, text: String) {
        val nm = c.getSystemService(NotificationManager::class.java) ?: return
        if (!nm.areNotificationsEnabled()) return
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "Travel and time zones", NotificationManager.IMPORTANCE_DEFAULT).apply { setSound(null, null) })
        val open = PendingIntent.getActivity(c, 73, Intent(c, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE)
        val n = Notification.Builder(c, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.CYAN)
            .setContentTitle(title).setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setContentIntent(open).setAutoCancel(true).build()
        try { nm.notify(NOTE_ID, n) } catch (e: SecurityException) { }
    }
}
