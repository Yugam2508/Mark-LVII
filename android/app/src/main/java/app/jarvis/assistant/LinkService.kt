package app.jarvis.assistant

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper

/**
 * Keeps Jarvis reachable and listening while the app isn't on screen: the link to your PC (so it can ask
 * this phone to call, text or ring) and, when listening is on, the open microphone and speaker. Shows one
 * quiet notification, as Android requires, with a button to stop listening.
 */
class LinkService : Service() {
    // Tell the PC when the phone's battery runs low (Jarvis says it, or shows a card if you're busy).
    private val batteryLow = object : android.content.BroadcastReceiver() {
        override fun onReceive(c: Context, i: Intent) {
            val b = c.registerReceiver(null, android.content.IntentFilter(Intent.ACTION_BATTERY_CHANGED))
            val level = b?.getIntExtra(android.os.BatteryManager.EXTRA_LEVEL, -1) ?: -1
            val scale = b?.getIntExtra(android.os.BatteryManager.EXTRA_SCALE, 100) ?: 100
            val pct = if (level >= 0) level * 100 / scale else -1
            Hub.sendRaw(org.json.JSONObject().put("type", "phone_event").put("event", "battery_low")
                .put("level", pct).toString(), queue = true)
        }
    }
    private var watching = false

    // What is playing, for the widget and the lock screen. Asked for only while the display is on.
    private val playing: () -> Unit = { HudWidget.refresh(this); refresh(this) }
    private fun showMusic(on: Boolean) = NowPlaying.watch(this, "link", on)

    // The display came on: draw what changed while it was off. Unlocked: look for the PC now if it was away.
    private val display = object : android.content.BroadcastReceiver() {
        override fun onReceive(c: Context, i: Intent) {
            when (i.action) {
                Intent.ACTION_SCREEN_OFF -> { showMusic(false); PowerLog.displayOff(c) }
                Intent.ACTION_POWER_CONNECTED -> PowerLog.ended(c)
                Intent.ACTION_SCREEN_ON -> { PowerLog.ended(c); showMusic(true); HudWidget.refresh(c); refresh(c); Hub.nudge(c); PlaceWatch.look(c) }
                Intent.ACTION_USER_PRESENT -> { Hub.nudge(c); SoloVoice.unlocked(); LiveAudio.tellLock() }
            }
        }
    }
    private val torch = object : android.hardware.camera2.CameraManager.TorchCallback() {
        override fun onTorchModeChanged(cameraId: String, enabled: Boolean) {
            if (Quick.torchOn != enabled) { Quick.torchOn = enabled; HudWidget.refresh(this@LinkService) }
        }
    }
    // Another network (home Wi-Fi, mobile data after a tunnel): the PC may be reachable from here.
    private val network = object : android.net.ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: android.net.Network) {
            Hub.nudge(this@LinkService); Lecture.goOn(this@LinkService)
            handler.postDelayed({ GoOffer.check(applicationContext) }, 5000)      // out of the door with headphones on
        }
    }

    // Looks for a new build of the app while it isn't on the screen (the Updater decides if a check is due).
    private val handler = Handler(Looper.getMainLooper())
    private val updateTick = object : Runnable {
        override fun run() { Updater.check(this@LinkService); handler.postDelayed(this, 60 * 60 * 1000L) }
    }

    private var micNote = false
    private var lastNote = ""

    override fun onCreate() {
        super.onCreate()
        instance = this
        try { TravelNote.attach(this) } catch (e: Exception) { }
        try { GoOffer.attach(applicationContext); GoMode.restore(applicationContext) } catch (e: Exception) { }
        try { Focus.restore(applicationContext) } catch (e: Exception) { }
        try {
            registerReceiver(batteryLow, android.content.IntentFilter(Intent.ACTION_BATTERY_LOW))
            watching = true
            registerReceiver(display, android.content.IntentFilter(Intent.ACTION_SCREEN_ON).apply { addAction(Intent.ACTION_SCREEN_OFF); addAction(Intent.ACTION_POWER_CONNECTED); addAction(Intent.ACTION_USER_PRESENT) })
            NowPlaying.listeners += playing
            showMusic(Power.displayOn(this))
            getSystemService(android.net.ConnectivityManager::class.java)?.registerDefaultNetworkCallback(network)
            getSystemService(android.hardware.camera2.CameraManager::class.java)?.registerTorchCallback(torch, handler)
        } catch (e: Exception) { }
        PhoneVitals.StepWatch.start(this)   // keeps today's step tally right across midnight
        PhoneVitals.ChargeWatch.start(this) // "tell me when the phone is at 80%"
        try { Routines.arm(this) } catch (e: Exception) { }
        Lecture.goOn(this)             // a recording Android cut short, notes that still wait for Gemini
        PlaceWatch.start(this)         // reminders at a place, sooner than Android would notice
        HomeWatch.start(this)          // home Wi-Fi joined / left -> home routines on the PC
        handler.postDelayed(updateTick, 60 * 1000L)
    }

    override fun onDestroy() {
        if (instance === this) instance = null
        try { GoOffer.detach(applicationContext) } catch (e: Exception) { }
        handler.removeCallbacks(updateTick)
        NowPlaying.listeners -= playing; showMusic(false)
        if (watching) {
            try { unregisterReceiver(batteryLow) } catch (e: Exception) { }
            try { unregisterReceiver(display) } catch (e: Exception) { }
            try { getSystemService(android.hardware.camera2.CameraManager::class.java)?.unregisterTorchCallback(torch) } catch (e: Exception) { }
            try { getSystemService(android.net.ConnectivityManager::class.java)?.unregisterNetworkCallback(network) } catch (e: Exception) { }
        }
        PlaceWatch.stop(this)
        PhoneVitals.StepWatch.stop(this)
        PhoneVitals.ChargeWatch.stop(this)
        super.onDestroy()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP_LISTEN) {
            Prefs(this).openMic = false
            LiveAudio.stop()
        }
        if (intent?.action == ACTION_MUTE) {
            LiveAudio.muted = !LiveAudio.muted
        }
        // Whether the microphone stays part of this service. Mute keeps it (the mic is only paused);
        // only "Stop listening" drops it.
        val listen = when (intent?.action) {
            ACTION_STOP_LISTEN -> Lecture.active
            ACTION_MUTE -> LiveAudio.running || Lecture.active
            else -> (intent?.getBooleanExtra(EXTRA_LISTEN, false) == true && (Prefs(this).openMic || Interpreter.active)) || LiveAudio.running || Lecture.active
        }
        val canMic = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        val micOn = startForegroundCompat(listen && canMic)
        Hub.connect(this)
        if (micOn) LiveAudio.start(this)
        return START_STICKY
    }

    /**
     * The always-there notification, which doubles as Jarvis's lock-screen controls: the last thing Jarvis said
     * (or the PC's missions), an Ask box to type a command without unlocking into the app, and Mute / Stop while
     * listening — or Talk and Focus when not.
     */
    private fun buildNote(mic: Boolean, heard: String = ""): Notification {
        Lecture.sign(this, CHANNEL)?.let { return it }
        val stop = PendingIntent.getService(this, 1, Intent(this, LinkService::class.java).setAction(ACTION_STOP_LISTEN),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val mute = PendingIntent.getService(this, 2, Intent(this, LinkService::class.java).setAction(ACTION_MUTE),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val open = PendingIntent.getActivity(this, 4, Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE)
        val prefs = Prefs(this)
        val waiting = mic && prefs.wakeWord && !(LiveAudio.solo && !LiveAudio.wakeAvailable)
        val body = noteBody(heard)
        val b = Notification.Builder(this, CHANNEL)
            .setContentTitle(when {
                !mic -> if (Solo.active(this)) "Jarvis · on this phone" else if (Hub.connected) "Jarvis · linked to your PC" else "Jarvis · link down, retrying"
                LiveAudio.muted -> "Jarvis is muted"
                waiting -> "Jarvis — say “Hey Jarvis”"
                else -> "Jarvis is listening"
            } + if (prefs.pcSpeakers && mic) " · desk mic" else "")
            .setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.CYAN)
            .setContentIntent(open)
            .setVisibility(Notification.VISIBILITY_PUBLIC)       // the controls work on the lock screen
            .setOnlyAlertOnce(true)
            .setOngoing(true)
        if (body.isNotEmpty()) b.setContentText(body).setStyle(Notification.BigTextStyle().bigText(body))
        b.addAction(Quick.askAction(this, "link"))
        val song = onPc()
        if (song != null) b.setSubText("♪ ${song.words()}".take(80))
        if (mic) {
            b.addAction(Notification.Action.Builder(null, if (LiveAudio.muted) "Unmute" else "Mute", mute).build())
            b.addAction(Notification.Action.Builder(null, "Stop", stop).build())
        } else {
            b.addAction(Notification.Action.Builder(null, "Talk", Quick.talk(this, 10)).build())
            if (song != null) b.addAction(Notification.Action.Builder(null, if (song.playing) "Pause PC" else "Play PC", Quick.pending(this, 51, "local:music", "Music")).build())
            else b.addAction(Notification.Action.Builder(null, if (Focus.now(this) != null) "Stop focus" else "Focus 60", Quick.pending(this, 50, "local:focus", "Focus 60")).build())
        }
        if (prefs.privateLock) b.setVisibility(Notification.VISIBILITY_PRIVATE).setPublicVersion(
            Notification.Builder(this, CHANNEL).setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.CYAN)
                .setContentTitle(if (mic) "Jarvis is listening" else "Jarvis").setOngoing(true).build())
        return b.build()
    }

    /** What the PC plays, when that is what the button would act on. The phone's own players already have lock-screen controls. */
    private fun onPc(): NowPlaying.Track? = NowPlaying.current?.takeIf { it.where == NowPlaying.PC }

    /** What the notification says under its title: what you just asked, else Jarvis's last line, else missions. */
    private fun noteBody(heard: String): String {
        if (heard.isNotBlank()) return "You: $heard"
        val last = Hub.history.lastOrNull { it.speaker == "jarvis" }?.text
        if (!last.isNullOrBlank()) return last.take(240)
        return Telemetry.pc?.missions.orEmpty().joinToString(" · ")
    }

    /** Runs as a foreground service; true when it could include the microphone. */
    private fun startForegroundCompat(mic: Boolean): Boolean {
        val nm = getSystemService(NotificationManager::class.java)
        nm?.createNotificationChannel(NotificationChannel(CHANNEL, "Jarvis controls", NotificationManager.IMPORTANCE_LOW).apply {
            lockscreenVisibility = Notification.VISIBILITY_PUBLIC; setShowBadge(false) })
        val note = buildNote(mic)
        try {
            when {
                Build.VERSION.SDK_INT >= 34 -> startForeground(1, note, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE or
                    (if (mic) ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE else 0))
                Build.VERSION.SDK_INT >= 30 && mic -> startForeground(1, note, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
                else -> startForeground(1, note)
            }
            micNote = mic
            try { nm?.deleteNotificationChannel("link") } catch (e: Exception) { }   // the old, silent-only channel
            return mic
        } catch (e: Exception) {
            // Android refused a microphone service (started from the background, or after a reboot):
            // stay linked without the mic; opening the app turns listening back on.
            return try {
                micNote = false
                val linkOnly = Notification.Builder(this, CHANNEL).setContentTitle(if (Solo.active(this)) "Jarvis · on this phone" else "Jarvis is linked to your PC")
                    .setContentText("Open Jarvis to start listening").setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.CYAN)
                    .setOngoing(true).build()
                if (Build.VERSION.SDK_INT >= 34) startForeground(1, linkOnly, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
                else startForeground(1, linkOnly)
                false
            } catch (e2: Exception) {
                stopSelf()
                false
            }
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    /** Post the notification again when what it shows changed (or always, with [force]). */
    fun repost(force: Boolean, heard: String) {
        val mic = micNote && LiveAudio.running
        val key = "$mic|${LiveAudio.muted}|${LiveAudio.wakeAvailable}|${Hub.connected}|${Solo.active(this)}|${Prefs(this).pcSpeakers}|${Prefs(this).privateLock}|${onPc()?.let { it.words() + it.playing }}|${noteBody(heard)}"
        if (!force && key == lastNote) return
        lastNote = key
        try { getSystemService(NotificationManager::class.java)?.notify(1, buildNote(mic, heard)) } catch (e: SecurityException) { }
    }

    companion object {
        private const val CHANNEL = "hud"
        @Volatile private var instance: LinkService? = null

        /** Bring the lock-screen controls up to date (new reply, link up or down, desk mic). */
        fun refresh(context: Context, force: Boolean = false, heard: String = "") {
            instance?.let { s -> Handler(Looper.getMainLooper()).post { s.repost(force, heard) } }
        }

        private const val ACTION_STOP_LISTEN = "app.jarvis.assistant.STOP_LISTEN"
        private const val ACTION_MUTE = "app.jarvis.assistant.MUTE"
        /** For the widget's STOP button. */
        fun stopListening(c: Context): PendingIntent = PendingIntent.getForegroundService(c, 1, Intent(c, LinkService::class.java).setAction(ACTION_STOP_LISTEN),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

        private const val EXTRA_LISTEN = "listen"

        /** Start (or update) the link; `listen` also opens the microphone. */
        fun start(context: Context, listen: Boolean = false) {
            if (!Prefs(context).usable) return
            context.startForegroundService(Intent(context, LinkService::class.java).putExtra(EXTRA_LISTEN, listen))
        }
    }
}
