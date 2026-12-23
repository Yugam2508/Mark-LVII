package app.jarvis.assistant

import android.Manifest
import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.Gravity
import android.widget.FrameLayout
import android.widget.LinearLayout

/** Asks for the location, and only when something you asked for needs it: a first reminder at a place, or naming one. */
object PlaceAccess {
    private const val NOTE = 81

    fun needed(c: Context) = !PlaceStore.precise(c) || !TriggerEngine.backgroundLocation(c)

    /** Puts the question in front of the user; returns what to tell them. */
    fun ask(c: Context): String {
        val i = Intent(c, PlaceAccessActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        if (MainActivity.visible || AskActivity.open || Settings.canDrawOverlays(c)) try { c.startActivity(i); return "I've put the question for it on the screen." } catch (e: Exception) { }
        val nm = c.getSystemService(NotificationManager::class.java)
        nm?.createNotificationChannel(NotificationChannel("places", "Reminders at a place", NotificationManager.IMPORTANCE_DEFAULT))
        val n = Notification.Builder(c, "places").setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.AMBER).setContentTitle("Allow Location for reminders at a place")
            .setContentText("Tap to set it up").setAutoCancel(true).setContentIntent(PendingIntent.getActivity(c, 5301, i, PendingIntent.FLAG_IMMUTABLE)).build()
        try { nm?.notify(NOTE, n) } catch (e: SecurityException) { }
        return "Tap my notification to allow it."
    }

    fun answered(c: Context) { c.getSystemService(NotificationManager::class.java)?.cancel(NOTE) }
}

/** Two steps, because Android gives "all the time" only after the ordinary permission, and on a page of its own. */
class PlaceAccessActivity : Activity() {
    private lateinit var words: android.widget.TextView
    private lateinit var go: HudButton
    private var refused = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Hud.load(this)
        val panel = HudPanel(this)
        panel.addView(Hud.label(this, "Reminders at a place", Hud.ICE))
        words = Hud.text(this, "", 15f, Hud.TEXT).apply { setPadding(0, Hud.dpi(this@PlaceAccessActivity, 10), 0, Hud.dpi(this@PlaceAccessActivity, 12)) }
        panel.addView(words)
        go = HudButton(this, "Continue", Hud.CYAN, filled = true).apply { setOnClickListener { next() } }
        panel.addView(hrow(this, HudButton(this, "Not now", Hud.DIM).apply { setOnClickListener { finish() } }, spacer(this), go), LinearLayout.LayoutParams(-1, -2))
        panel.isClickable = true
        val m = Hud.dpi(this, 14)
        setContentView(FrameLayout(this).apply {
            setBackgroundColor(Hud.alpha(Hud.BG, 0.55f)); setPadding(m, m, m, m); fitsSystemWindows = true
            addView(panel, FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM))
        })
    }

    override fun onResume() {
        super.onResume()
        if (!PlaceAccess.needed(this)) {
            PlaceAccess.answered(this)
            val c = applicationContext
            Solo.background { TriggerEngine.resync(c) }              // what was waiting for the permission starts now
            android.widget.Toast.makeText(this, "Reminders at a place are ready", android.widget.Toast.LENGTH_SHORT).show()
            finish(); return
        }
        words.text = if (!PlaceStore.precise(this)) "To remind you when you get to a place or leave it, Jarvis needs this phone's precise location. It stays on this phone."
            else "One more step. Choose “Allow all the time”, so a reminder also comes while the phone is in your pocket. Android watches the place itself, which uses little battery."
    }

    private fun next() {
        val ask = if (!PlaceStore.precise(this)) arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION) else arrayOf(Manifest.permission.ACCESS_BACKGROUND_LOCATION)
        // After two refusals Android no longer shows its question, so the button goes to the app's page.
        if (refused) try { startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName"))) } catch (e: Exception) { }
        else requestPermissions(ask, 1)
    }

    override fun onRequestPermissionsResult(code: Int, names: Array<out String>, results: IntArray) {
        super.onRequestPermissionsResult(code, names, results)
        refused = names.isNotEmpty() && results.first() != android.content.pm.PackageManager.PERMISSION_GRANTED && !shouldShowRequestPermissionRationale(names[0])
        go.text = if (refused) "Open settings" else "Continue"
    }
}
