package app.jarvis.assistant

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import okhttp3.Call
import okhttp3.Callback
import okhttp3.Request
import okhttp3.Response
import java.io.File
import java.io.IOException
import java.util.concurrent.CopyOnWriteArraySet

/**
 * Over-the-air updates, so a new version never needs a cable or USB debugging.
 *
 * Every push to the repository's main branch builds a signed APK on GitHub Actions and publishes it as a
 * release tagged `android-<versionCode>` (see .github/workflows/android.yml). This checks those releases,
 * and when one is newer than the installed build it downloads the APK and hands it to Android's package
 * installer. Android shows its own "Update Jarvis?" prompt the first time; once Jarvis has installed an
 * update itself, Android 12+ lets later updates go through without asking.
 *
 * An update only installs over a build signed with the same key: see android/README.md, "Updates".
 */
object Updater {
    sealed class State {
        object Idle : State()
        object Checking : State()
        data class UpToDate(val checkedAt: Long) : State()
        data class Available(val release: Release) : State()
        data class Downloading(val release: Release, val percent: Int) : State()
        data class Installing(val release: Release) : State()
        data class Failed(val message: String, val release: Release? = null) : State()
    }

    fun interface Listener { fun onUpdate(state: State) }

    private const val CHANNEL = "updates"
    private const val NOTE_ID = 63
    private const val CHECK_EVERY_MS = 6 * 60 * 60 * 1000L
    private val main = Handler(Looper.getMainLooper())
    private val listeners = CopyOnWriteArraySet<Listener>()

    @Volatile var state: State = State.Idle
        private set

    fun add(l: Listener) { listeners.add(l); l.onUpdate(state) }
    fun remove(l: Listener) { listeners.remove(l) }

    private fun set(s: State) { state = s; main.post { listeners.forEach { it.onUpdate(s) } } }

    val installed: Int get() = BuildConfig.VERSION_CODE

    /**
     * Looks for a newer build. Without [force], at most every six hours, unless a build found earlier is still
     * waiting to be installed. The app calls this when it comes to the screen, and [LinkService] while it doesn't.
     */
    fun check(context: Context, force: Boolean = false) {
        val app = context.applicationContext
        val sp = app.getSharedPreferences("jarvis", Context.MODE_PRIVATE)
        val last = sp.getLong("updateCheckedAt", 0L)
        val before = state
        if (before is State.Checking || before is State.Downloading || before is State.Installing) return
        val recent = System.currentTimeMillis() - last in 0 until CHECK_EVERY_MS
        // Something to install (or retry) is already on the screen: leave it there until the next real check.
        if (!force && recent && (before is State.Available || before is State.Failed)) return
        if (!force && !UpdateParse.due(System.currentTimeMillis(), last, CHECK_EVERY_MS, sp.getInt("updateLatest", 0), installed)) {
            if (before is State.Idle) set(State.UpToDate(last))
            return
        }
        // A check nobody asked for that fails (no signal, say) must not hide an update that was already found.
        fun failed(message: String) = set(if (!force && before is State.Available) before else State.Failed(message))
        set(State.Checking)
        val req = Request.Builder().url("https://api.github.com/repos/${BuildConfig.UPDATE_REPO}/releases?per_page=20")
            .header("Accept", "application/vnd.github+json").header("User-Agent", "jarvis-android").build()
        Hub.client.newCall(req).enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) = failed("Couldn't reach GitHub to check for updates")
            override fun onResponse(call: Call, response: Response) {
                val body = try { response.use { it.body?.string().orEmpty() } } catch (e: IOException) {
                    failed("Lost the connection to GitHub while checking for updates"); return
                }
                if (!response.isSuccessful) { failed("GitHub answered ${response.code} while checking for updates"); return }
                val newest = UpdateParse.releases(body).maxByOrNull { it.code }
                sp.edit().putLong("updateCheckedAt", System.currentTimeMillis()).putInt("updateLatest", newest?.code ?: 0).apply()
                if (newest != null && newest.code > installed) {
                    set(State.Available(newest))
                    if (sp.getInt("updateNotified", 0) != newest.code) {       // one notification per build
                        sp.edit().putInt("updateNotified", newest.code).apply()
                        Telemetry.note("OTA", "update ready · build ${newest.code}")
                        notifyAvailable(app, newest)
                    }
                } else set(State.UpToDate(System.currentTimeMillis()))
            }
        })
    }

    /** Downloads [r] and asks Android to install it over this app. */
    fun install(context: Context, r: Release) {
        val app = context.applicationContext
        if (!app.packageManager.canRequestPackageInstalls()) {
            set(State.Failed("Allow Jarvis to install updates (the switch just opened), then tap Install again", r))
            try {
                context.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${app.packageName}"))
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            } catch (e: Exception) { }
            return
        }
        set(State.Downloading(r, 0))
        val file = File(app.cacheDir, "jarvis-update.apk")
        Hub.client.newCall(Request.Builder().url(r.apkUrl).header("User-Agent", "jarvis-android").build()).enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) = set(State.Failed("The download stopped: ${e.message ?: "no connection"}", r))
            override fun onResponse(call: Call, response: Response) {
                try {
                    val body = response.body ?: throw IOException("empty reply")
                    if (!response.isSuccessful) throw IOException("GitHub answered ${response.code}")
                    val total = body.contentLength().takeIf { it > 0 } ?: r.size
                    body.byteStream().use { input ->
                        file.outputStream().use { out ->
                            val buf = ByteArray(64 * 1024); var done = 0L; var lastPct = -1
                            while (true) {
                                val n = input.read(buf); if (n < 0) break
                                out.write(buf, 0, n); done += n
                                val pct = if (total > 0) (done * 100 / total).toInt() else 0
                                if (pct != lastPct) { lastPct = pct; set(State.Downloading(r, pct)) }
                            }
                        }
                    }
                    commit(app, file, r)
                } catch (e: Exception) {
                    set(State.Failed("The download failed: ${e.message ?: "unknown error"}", r))
                }
            }
        })
    }

    @Volatile private var installing: Release? = null      // outlives State.Installing while Android's prompt is up

    private fun commit(app: Context, apk: File, r: Release) {
        installing = r
        set(State.Installing(r))
        val installer = app.packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
            setAppPackageName(app.packageName)
            setSize(apk.length())
            // Android 12+: no prompt for updates once Jarvis is the app that installed itself.
            if (Build.VERSION.SDK_INT >= 31) setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
        }
        val id = installer.createSession(params)
        installer.openSession(id).use { session ->
            session.openWrite("jarvis.apk", 0, apk.length()).use { out -> apk.inputStream().use { it.copyTo(out) }; session.fsync(out) }
            val flags = PendingIntent.FLAG_UPDATE_CURRENT or (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0)
            val pi = PendingIntent.getBroadcast(app, 64, Intent(app, UpdateReceiver::class.java).putExtra("code", r.code), flags)
            session.commit(pi.intentSender)
        }
        Telemetry.note("OTA", "installing build ${r.code}")
    }

    internal fun result(context: Context, intent: Intent) {
        val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)
        val r = installing
        when (status) {
            PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                @Suppress("DEPRECATION")
                val confirm = if (Build.VERSION.SDK_INT >= 33) intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent::class.java)
                    else intent.getParcelableExtra(Intent.EXTRA_INTENT)
                // Android silently drops the prompt if Jarvis isn't on the screen, so keep the button usable.
                set(State.Failed("Tap Update in Android's prompt. No prompt? Tap Install again.", r))
                try { confirm?.let { context.startActivity(it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) } } catch (e: Exception) {
                    set(State.Failed("Android wants you to approve the update: open Jarvis and tap Install again", r))
                }
            }
            PackageInstaller.STATUS_SUCCESS -> { set(State.UpToDate(System.currentTimeMillis())); clearNote(context) }
            PackageInstaller.STATUS_FAILURE_CONFLICT, PackageInstaller.STATUS_FAILURE_INCOMPATIBLE -> set(State.Failed(
                "This update is signed with a different key from the Jarvis on your phone. Uninstall Jarvis once, " +
                    "install the APK from GitHub Releases, and from then on it updates itself.", r))
            PackageInstaller.STATUS_FAILURE_ABORTED -> set(State.Failed("Update cancelled", r))
            else -> set(State.Failed(intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE) ?: "The update didn't install", r))
        }
    }

    private fun notifyAvailable(context: Context, r: Release) {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "App updates", NotificationManager.IMPORTANCE_DEFAULT))
        val open = PendingIntent.getActivity(context, 65, Intent(context, MainActivity::class.java)
            .putExtra(MainActivity.EXTRA_TAB, MainActivity.TAB_PROTOCOLS)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE)
        val n = Notification.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.CYAN)
            .setContentTitle("Jarvis update ready")
            .setContentText("Build ${r.code} · tap to install")
            .setStyle(Notification.BigTextStyle().bigText(r.notes.ifBlank { "Build ${r.code} · tap to install" }.take(600)))
            .setContentIntent(open).setAutoCancel(true).build()
        try { nm.notify(NOTE_ID, n) } catch (e: SecurityException) { }
    }

    private fun clearNote(context: Context) { context.getSystemService(NotificationManager::class.java)?.cancel(NOTE_ID) }
}

/** Android reports how the install went here. */
class UpdateReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) = Updater.result(context, intent)
}
