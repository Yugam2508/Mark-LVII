package app.jarvis.assistant

import android.Manifest
import android.app.AppOpsManager
import android.app.usage.UsageEvents
import android.app.usage.UsageStatsManager
import android.content.ContentUris
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.BatteryManager
import android.os.Build
import android.os.Environment
import android.os.StatFs
import android.os.SystemClock
import android.provider.MediaStore
import org.json.JSONArray
import org.json.JSONObject
import java.util.Calendar
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * The phone's vital signs, for "how long was I on my phone today?", "how many steps today?",
 * "how's my phone's battery health?", "send me the last photo I took" and "tell me when the phone
 * is charged to 80%". Everything is read on the phone and answered to the PC (plugins/phone_vitals.py);
 * nothing is stored except the step counter's daily baseline and the charge target.
 */
object PhoneVitals {
    val abilities = listOf("screen_time", "steps", "phone_health", "photos", "photo_send", "charge_alert")

    fun run(context: Context, action: String, args: JSONObject): PhoneActions.Result = when (action) {
        "screen_time" -> screenTime(context, args.optString("app"), args.optInt("limit", 8))
        "steps" -> steps(context)
        "phone_health" -> health(context)
        "photos" -> photos(context, args.optString("kind"), args.optInt("limit", 8))
        "photo_send" -> photoSend(context, args.optString("kind"), args.optInt("index", 1), args.optInt("size", 1600))
        "charge_alert" -> chargeAlert(context, args.optInt("level", 80))
        else -> PhoneActions.Result(false, "Unknown vital: $action")
    }

    // ── screen time ────────────────────────────────────────────────────────────────────────────

    fun usageAllowed(context: Context): Boolean {
        val ops = context.getSystemService(AppOpsManager::class.java) ?: return false
        @Suppress("DEPRECATION")
        val mode = if (Build.VERSION.SDK_INT >= 29) ops.unsafeCheckOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS,
            android.os.Process.myUid(), context.packageName)
            else ops.checkOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, android.os.Process.myUid(), context.packageName)
        return mode == AppOpsManager.MODE_ALLOWED
    }

    class Usage(val total: Long, val unlocks: Int, val apps: List<Pair<String, Long>>)

    private var cached: Pair<Long, Usage>? = null

    /** Today's foreground time per app (labels, not package names), most first, and how often the phone was unlocked. */
    fun usageToday(context: Context, maxAgeMs: Long = 0): Usage? {
        if (!usageAllowed(context)) return null
        cached?.let { (t, u) -> if (System.currentTimeMillis() - t < maxAgeMs) return u }
        val usm = context.getSystemService(UsageStatsManager::class.java) ?: return null
        val start = VitalsMath.startOfDay(System.currentTimeMillis())
        val now = System.currentTimeMillis()
        // Sum foreground time from the raw resume/pause events: the aggregated stats round to whole buckets.
        val open = HashMap<String, Long>()
        val time = HashMap<String, Long>()
        var unlocks = 0
        val events = usm.queryEvents(start, now)
        val e = UsageEvents.Event()
        while (events.hasNextEvent()) {
            events.getNextEvent(e)
            when (e.eventType) {
                UsageEvents.Event.ACTIVITY_RESUMED -> open[e.packageName] = e.timeStamp
                UsageEvents.Event.ACTIVITY_PAUSED, UsageEvents.Event.ACTIVITY_STOPPED -> open.remove(e.packageName)?.let {
                    time[e.packageName] = (time[e.packageName] ?: 0L) + (e.timeStamp - it).coerceAtLeast(0)
                }
                UsageEvents.Event.KEYGUARD_HIDDEN -> unlocks++
            }
        }
        open.forEach { (pkg, t) -> time[pkg] = (time[pkg] ?: 0L) + (now - t).coerceAtLeast(0) }
        val pm = context.packageManager
        val skip = setOf(context.packageName) + launchers(context)
        val byLabel = HashMap<String, Long>()
        time.filterKeys { it !in skip }.forEach { (pkg, ms) ->
            val label = try { pm.getApplicationLabel(pm.getApplicationInfo(pkg, 0)).toString() } catch (_: Exception) { pkg }
            byLabel[label] = (byLabel[label] ?: 0L) + ms
        }
        val apps = byLabel.entries.filter { it.value >= 60_000 }.sortedByDescending { it.value }.map { it.key to it.value }
        val u = Usage(apps.sumOf { it.second }, unlocks, apps)
        cached = System.currentTimeMillis() to u
        return u
    }

    private fun launchers(context: Context): Set<String> = try {
        context.packageManager.queryIntentActivities(Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME), 0)
            .map { it.activityInfo.packageName }.toSet()
    } catch (_: Exception) { emptySet() }

    private fun screenTime(context: Context, app: String, limit: Int): PhoneActions.Result {
        val u = usageToday(context) ?: return PhoneActions.Result(false,
            "Give Jarvis usage access on the phone first: app menu, PROTOCOLS, \"Screen time\"")
        val data = JSONObject().put("total_min", u.total / 60000).put("unlocks", u.unlocks)
            .put("apps", JSONArray(u.apps.take(15).map { JSONObject().put("app", it.first).put("min", it.second / 60000) }))
        if (app.isNotBlank()) {
            val hit = u.apps.filter { it.first.contains(app, ignoreCase = true) }
            val ms = hit.sumOf { it.second }
            return PhoneActions.Result(true, if (hit.isEmpty()) "No time on ${app} today (or under a minute)"
                else "${hit.joinToString { it.first }}: ${VitalsMath.duration(ms)} today", data)
        }
        if (u.apps.isEmpty()) return PhoneActions.Result(true, "Almost no screen time today; unlocked ${u.unlocks} times", data)
        val top = u.apps.take(limit.coerceIn(1, 15)).joinToString("; ") { "${it.first} ${VitalsMath.duration(it.second)}" }
        return PhoneActions.Result(true, "Screen time today ${VitalsMath.duration(u.total)}, unlocked ${u.unlocks} times. $top", data)
    }

    // ── steps ──────────────────────────────────────────────────────────────────────────────────

    fun stepsAllowed(context: Context) = Build.VERSION.SDK_INT < 29 ||
        context.checkSelfPermission(Manifest.permission.ACTIVITY_RECOGNITION) == PackageManager.PERMISSION_GRANTED

    /** Feed one reading of the since-boot step counter into today's tally; returns today's steps. */
    fun recordSteps(context: Context, counter: Long): Long {
        val sp = context.getSharedPreferences("jarvis_vitals", Context.MODE_PRIVATE)
        val s = VitalsMath.StepState(sp.getInt("stepDay", -1), sp.getLong("stepBase", 0), sp.getLong("stepLast", -1))
        val next = VitalsMath.steps(s, counter, VitalsMath.dayKey(System.currentTimeMillis()))
        sp.edit().putInt("stepDay", next.day).putLong("stepBase", next.base).putLong("stepLast", next.last).apply()
        return next.today
    }

    /** Today's steps from the last reading, without waking the sensor (-1 = none yet today). */
    fun stepsCached(context: Context): Long {
        val sp = context.getSharedPreferences("jarvis_vitals", Context.MODE_PRIVATE)
        if (sp.getInt("stepDay", -1) != VitalsMath.dayKey(System.currentTimeMillis())) return -1
        return (sp.getLong("stepLast", 0) - sp.getLong("stepBase", 0)).coerceAtLeast(0)
    }

    private fun steps(context: Context): PhoneActions.Result {
        if (!stepsAllowed(context)) return PhoneActions.Result(false,
            "Allow \"Physical activity\" for Jarvis on the phone first: app menu, PROTOCOLS, \"Step counter\"")
        val sm = context.getSystemService(SensorManager::class.java)
        val sensor = sm?.getDefaultSensor(Sensor.TYPE_STEP_COUNTER)
            ?: return PhoneActions.Result(false, "This phone has no step counter")
        var value = -1L
        val got = CountDownLatch(1)
        val l = object : SensorEventListener {
            override fun onSensorChanged(e: SensorEvent) { value = e.values[0].toLong(); got.countDown() }
            override fun onAccuracyChanged(s: Sensor?, a: Int) {}
        }
        sm.registerListener(l, sensor, SensorManager.SENSOR_DELAY_NORMAL, android.os.Handler(android.os.Looper.getMainLooper()))
        got.await(4, TimeUnit.SECONDS)
        sm.unregisterListener(l)
        if (value < 0) return PhoneActions.Result(false, "The step counter didn't answer; try again in a moment")
        val today = recordSteps(context, value)
        val km = today * 0.75 / 1000
        return PhoneActions.Result(true, "$today steps today (about ${"%.1f".format(km)} km)" +
            if (StepWatch.firstDay(context)) " — counted since Jarvis started watching today" else "",
            JSONObject().put("steps", today).put("km", km))
    }

    /** Keeps the daily step tally right across midnight and reboots: a batched, low-power listener while the link runs. */
    object StepWatch : SensorEventListener {
        private var on = false
        private var ctx: Context? = null
        fun start(context: Context) {
            if (on || !stepsAllowed(context)) return
            val sm = context.getSystemService(SensorManager::class.java) ?: return
            val s = sm.getDefaultSensor(Sensor.TYPE_STEP_COUNTER) ?: return
            ctx = context.applicationContext
            on = sm.registerListener(this, s, SensorManager.SENSOR_DELAY_NORMAL, 10 * 60 * 1_000_000)
            val sp = context.getSharedPreferences("jarvis_vitals", Context.MODE_PRIVATE)
            if (!sp.contains("stepSince")) sp.edit().putInt("stepSince", VitalsMath.dayKey(System.currentTimeMillis())).apply()
        }
        fun stop(context: Context) {
            if (!on) return
            context.getSystemService(SensorManager::class.java)?.unregisterListener(this)
            on = false
        }
        fun firstDay(context: Context) = context.getSharedPreferences("jarvis_vitals", Context.MODE_PRIVATE)
            .getInt("stepSince", -1).let { it == -1 || it == VitalsMath.dayKey(System.currentTimeMillis()) }
        override fun onSensorChanged(e: SensorEvent) { ctx?.let { recordSteps(it, e.values[0].toLong()) } }
        override fun onAccuracyChanged(s: Sensor?, a: Int) {}
    }

    // ── health ─────────────────────────────────────────────────────────────────────────────────

    private fun health(context: Context): PhoneActions.Result {
        val b = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val bm = context.getSystemService(BatteryManager::class.java)
        val pct = bm?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY) ?: -1
        val tempC = (b?.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, Int.MIN_VALUE) ?: Int.MIN_VALUE).let { if (it == Int.MIN_VALUE) null else it / 10.0 }
        val healthName = VitalsMath.batteryHealth(b?.getIntExtra(BatteryManager.EXTRA_HEALTH, 0) ?: 0)
        val cycles = if (Build.VERSION.SDK_INT >= 34) b?.getIntExtra(BatteryManager.EXTRA_CYCLE_COUNT, -1) ?: -1 else -1
        val plugged = (b?.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) ?: 0) != 0
        val stat = StatFs(Environment.getDataDirectory().path)
        val freeGb = stat.availableBytes / 1e9
        val totalGb = stat.totalBytes / 1e9
        val mem = android.app.ActivityManager.MemoryInfo().also { context.getSystemService(android.app.ActivityManager::class.java)?.getMemoryInfo(it) }
        val upH = SystemClock.elapsedRealtime() / 3_600_000
        val parts = mutableListOf("Battery $pct%${if (plugged) " (charging)" else ""}, health $healthName")
        tempC?.let { parts += "${"%.1f".format(it)}°C" + if (it >= 42) " — hot" else "" }
        if (cycles >= 0) parts += "$cycles charge cycles"
        parts += "storage ${"%.1f".format(freeGb)} GB free of ${"%.0f".format(totalGb)} GB" + if (freeGb < 3) " — nearly full" else ""
        parts += "RAM ${mem.availMem / 1_000_000} MB free"
        parts += "up ${if (upH >= 48) "${upH / 24} days" else "$upH h"}"
        return PhoneActions.Result(true, parts.joinToString(", ") + ". " + PowerLog.words(context) + ".", JSONObject().put("battery", pct).put("health", healthName)
            .put("temp_c", tempC ?: JSONObject.NULL).put("cycles", cycles).put("storage_free_gb", freeGb).put("storage_total_gb", totalGb)
            .put("ram_free_mb", mem.availMem / 1_000_000).put("uptime_h", upH).put("charging", plugged))
    }

    // ── photos ─────────────────────────────────────────────────────────────────────────────────

    private val photoPermission = if (Build.VERSION.SDK_INT >= 33) Manifest.permission.READ_MEDIA_IMAGES else Manifest.permission.READ_EXTERNAL_STORAGE
    fun photosAllowed(context: Context) = context.checkSelfPermission(photoPermission) == PackageManager.PERMISSION_GRANTED
    fun photoPermissions(): Array<String> = arrayOf(photoPermission)

    class Photo(val id: Long, val name: String, val taken: Long, val bytes: Long, val folder: String)

    private fun latest(context: Context, kind: String, limit: Int): List<Photo> {
        val out = mutableListOf<Photo>()
        val cols = arrayOf(MediaStore.Images.Media._ID, MediaStore.Images.Media.DISPLAY_NAME, MediaStore.Images.Media.DATE_TAKEN,
            MediaStore.Images.Media.DATE_ADDED, MediaStore.Images.Media.SIZE, MediaStore.Images.Media.RELATIVE_PATH)
        context.contentResolver.query(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, cols, null, null,
            "${MediaStore.Images.Media.DATE_ADDED} DESC")?.use { c ->
            while (c.moveToNext() && out.size < limit) {
                val folder = c.getString(5) ?: ""
                if (!VitalsMath.kindMatches(kind, folder, c.getString(1) ?: "")) continue
                val taken = c.getLong(2).takeIf { it > 0 } ?: (c.getLong(3) * 1000)
                out += Photo(c.getLong(0), c.getString(1) ?: "photo.jpg", taken, c.getLong(4), folder.trimEnd('/'))
            }
        }
        return out
    }

    /** Where the newest [count] pictures are, for sending them as they are ([FileDrop]). */
    fun latestUris(context: Context, kind: String, count: Int): List<android.net.Uri> =
        latest(context, kind, count).map { ContentUris.withAppendedId(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, it.id) }

    private fun photos(context: Context, kind: String, limit: Int): PhoneActions.Result {
        if (!photosAllowed(context)) return PhoneActions.Result(false, "Allow Photos for Jarvis on the phone first: app menu, PROTOCOLS, \"Photos\"")
        val list = latest(context, kind, limit.coerceIn(1, 20))
        if (list.isEmpty()) return PhoneActions.Result(true, "No ${if (kind.isBlank()) "photos" else kind} on the phone")
        val arr = JSONArray(list.mapIndexed { i, p -> JSONObject().put("index", i + 1).put("name", p.name).put("taken", p.taken)
            .put("kb", p.bytes / 1024).put("folder", p.folder) })
        return PhoneActions.Result(true, list.mapIndexed { i, p -> "${i + 1}. ${p.name} (${VitalsMath.ago(System.currentTimeMillis() - p.taken)} ago, ${p.folder})" }
            .joinToString("; "), JSONObject().put("photos", arr))
    }

    /** One photo, scaled to fit [size] px, as a JPEG in base64 for the PC to save. */
    private fun photoSend(context: Context, kind: String, index: Int, size: Int): PhoneActions.Result {
        if (!photosAllowed(context)) return PhoneActions.Result(false, "Allow Photos for Jarvis on the phone first: app menu, PROTOCOLS, \"Photos\"")
        val p = latest(context, kind, index.coerceIn(1, 20)).getOrNull(index - 1)
            ?: return PhoneActions.Result(false, "There's no photo number $index")
        val uri = ContentUris.withAppendedId(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, p.id)
        val px = size.coerceIn(320, 2400)
        val bmp = context.contentResolver.loadThumbnail(uri, android.util.Size(px, px), null)
        val buf = java.io.ByteArrayOutputStream()
        bmp.compress(android.graphics.Bitmap.CompressFormat.JPEG, 85, buf)
        bmp.recycle()
        val b64 = android.util.Base64.encodeToString(buf.toByteArray(), android.util.Base64.NO_WRAP)
        return PhoneActions.Result(true, "${p.name}, ${buf.size() / 1024} KB", JSONObject().put("name", p.name)
            .put("taken", p.taken).put("jpeg_b64", b64))
    }

    // ── charge alert ───────────────────────────────────────────────────────────────────────────

    private fun chargeAlert(context: Context, level: Int): PhoneActions.Result {
        val sp = context.getSharedPreferences("jarvis_vitals", Context.MODE_PRIVATE)
        if (level <= 0) { sp.edit().remove("chargeTarget").apply(); return PhoneActions.Result(true, "Charge alert off") }
        val target = level.coerceIn(5, 100)
        val bm = context.getSystemService(BatteryManager::class.java)
        val pct = bm?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY) ?: -1
        if (pct >= target) return PhoneActions.Result(true, "Already at $pct%")
        sp.edit().putInt("chargeTarget", target).apply()
        ChargeWatch.start(context)
        return PhoneActions.Result(true, "I'll tell you when the phone reaches $target% (now $pct%)")
    }

    /** Watches the battery while the link runs; when it reaches the asked-for level, tells the PC once. */
    object ChargeWatch : android.content.BroadcastReceiver() {
        private var on = false
        fun start(context: Context) {
            if (on) return
            try { context.applicationContext.registerReceiver(this, IntentFilter(Intent.ACTION_BATTERY_CHANGED)); on = true } catch (_: Exception) { }
        }
        fun stop(context: Context) {
            if (!on) return
            try { context.applicationContext.unregisterReceiver(this) } catch (_: Exception) { }
            on = false
        }
        override fun onReceive(c: Context, i: Intent) {
            val sp = c.getSharedPreferences("jarvis_vitals", Context.MODE_PRIVATE)
            val target = sp.getInt("chargeTarget", 0)
            if (target <= 0) return
            val level = i.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
            val scale = i.getIntExtra(BatteryManager.EXTRA_SCALE, 100)
            if (level < 0) return
            val pct = level * 100 / scale
            if (pct >= target) {
                sp.edit().remove("chargeTarget").apply()
                Hub.sendRaw(JSONObject().put("type", "phone_event").put("event", "charged").put("level", pct).toString(), queue = true)
                Telemetry.note("POWER", "charged to $pct%")
            }
        }
    }
}

/** The arithmetic behind [PhoneVitals], kept free of Android so it can be unit-tested. */
object VitalsMath {
    data class StepState(val day: Int, val base: Long, val last: Long, val today: Long = 0)

    /**
     * The step sensor counts since boot. [base] is what it read at the start of the day, so today = reading - base.
     * A new day starts from the last reading of the old one; a reboot (the counter went backwards) keeps
     * the steps already counted today.
     */
    fun steps(s: StepState, counter: Long, today: Int): StepState {
        var base = s.base
        when {
            s.last < 0 -> base = counter                                   // first reading ever
            s.day != today -> base = if (counter < s.last) 0 else s.last   // new day (and maybe a reboot overnight)
            counter < s.last -> base = s.base - s.last                     // rebooted today: carry today's count
        }
        return StepState(today, base, counter, (counter - base).coerceAtLeast(0))
    }

    fun dayKey(ms: Long): Int = Calendar.getInstance().apply { timeInMillis = ms }.let { it.get(Calendar.YEAR) * 1000 + it.get(Calendar.DAY_OF_YEAR) }

    fun startOfDay(ms: Long): Long = Calendar.getInstance().apply {
        timeInMillis = ms; set(Calendar.HOUR_OF_DAY, 0); set(Calendar.MINUTE, 0); set(Calendar.SECOND, 0); set(Calendar.MILLISECOND, 0)
    }.timeInMillis

    fun duration(ms: Long): String {
        val m = ms / 60000
        return if (m >= 60) "${m / 60} h ${m % 60} min" else "$m min"
    }

    fun ago(ms: Long): String {
        val m = ms / 60000
        return when { m < 1 -> "under a minute"; m < 60 -> "$m min"; m < 48 * 60 -> "${m / 60} h"; else -> "${m / 1440} days" }
    }

    fun batteryHealth(code: Int): String = when (code) {
        2 -> "good"; 3 -> "overheating"; 4 -> "dead"; 5 -> "over voltage"; 6 -> "failing"; 7 -> "cold"; else -> "unknown"
    }

    /** "screenshots" keeps the Screenshots folder, "camera" the DCIM camera roll; anything else keeps every image. */
    fun kindMatches(kind: String, folder: String, name: String): Boolean {
        val k = kind.lowercase().trim()
        val f = folder.lowercase()
        return when {
            k.startsWith("screenshot") -> "screenshot" in f || name.lowercase().startsWith("screenshot")
            k == "camera" || k == "photo" || k == "photos" -> f.startsWith("dcim/") && "screenshot" !in f
            else -> true
        }
    }
}
