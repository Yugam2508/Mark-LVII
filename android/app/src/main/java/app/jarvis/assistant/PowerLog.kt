package app.jarvis.assistant

import android.content.Context
import android.os.BatteryManager
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * How fast the battery drops while the display is off, the only time in which Jarvis works unseen. Android doesn't
 * tell an app its own share, so this compares hours in which Jarvis listened with hours in which it didn't.
 * [LinkService] reports the display and the charger; nothing runs in between.
 */
object PowerLog {
    /** One stretch with the display off and no charger. [listening] is null when that changed on the way. */
    data class Rest(val at: Long, val minutes: Int, val drop: Double, val listening: Boolean?, val tries: Int)

    private class Start(val at: Long, val level: Double, val listening: Boolean, val tries: Int)
    private var start: Start? = null

    /** How often the phone has looked for a PC since it started ([Hub] counts). */
    @Volatile var tries = 0

    private fun file(c: Context) = File(c.filesDir, "power_log.json")

    /** The level in percent; finer than whole percents where the phone counts its charge. */
    private fun level(c: Context, whole: Int, full: Double?): Double {
        val charge = c.getSystemService(BatteryManager::class.java)?.getLongProperty(BatteryManager.BATTERY_PROPERTY_CHARGE_COUNTER) ?: 0L
        return PowerStats.level(whole, charge, full)
    }

    /** The phone's full charge in microampere hours, learnt whenever the battery is well filled. */
    private fun full(c: Context): Double? = Prefs(c).fullCharge.takeIf { it > 0 }?.toDouble()

    private fun learn(c: Context, whole: Int) {
        val charge = c.getSystemService(BatteryManager::class.java)?.getLongProperty(BatteryManager.BATTERY_PROPERTY_CHARGE_COUNTER) ?: 0L
        if (whole >= 50 && charge > 500_000) Prefs(c).fullCharge = charge * 100 / whole
    }

    @Synchronized fun displayOff(c: Context) {
        start = null
        val whole = Power.level(c)
        if (whole < 0 || Power.charging(c)) return
        if (full(c) == null) learn(c, whole)
        start = Start(System.currentTimeMillis(), level(c, whole, full(c)), LiveAudio.running, tries)
    }

    /** The display came on, or a charger was plugged in. */
    @Synchronized fun ended(c: Context) {
        val s = start ?: return
        start = null
        val now = System.currentTimeMillis(); val minutes = ((now - s.at) / 60_000).toInt()
        val whole = Power.level(c)
        if (minutes < PowerStats.SHORTEST || whole < 0) return
        val rest = Rest(s.at, minutes, (s.level - level(c, whole, full(c))).coerceAtLeast(0.0), s.listening.takeIf { it == LiveAudio.running }, tries - s.tries)
        learn(c, whole)
        Solo.background { save(c, PowerStats.keep(read(c) + rest, now)) }
    }

    @Synchronized private fun save(c: Context, l: List<Rest>) {
        val a = JSONArray(l.map { JSONObject().put("at", it.at).put("min", it.minutes).put("drop", it.drop).put("listen", it.listening ?: JSONObject.NULL).put("tries", it.tries) })
        file(c).writeText(a.toString()); cached = l
    }

    private var cached: List<Rest>? = null

    @Synchronized fun read(c: Context): List<Rest> = cached ?: load(c).also { cached = it }

    private fun load(c: Context): List<Rest> = try {
        val a = JSONArray(file(c).readText())
        (0 until a.length()).map { a.getJSONObject(it) }.map { Rest(it.getLong("at"), it.getInt("min"), it.getDouble("drop"), if (it.isNull("listen")) null else it.getBoolean("listen"), it.optInt("tries")) }
    } catch (e: Exception) { emptyList() }

    fun words(c: Context): String = PowerStats.words(PowerStats.keep(read(c), System.currentTimeMillis()))
    /** For a small panel, or empty while there is too little to go by. */
    fun short(c: Context): String = PowerStats.rate(PowerStats.keep(read(c), System.currentTimeMillis()))?.let { "%.1f%% / h screen off".format(java.util.Locale.ENGLISH, it) } ?: ""
}

/** The arithmetic, no Android types: unit-tested. */
object PowerStats {
    /** Shorter rests say nothing: the level moves in steps. */
    const val SHORTEST = 20
    /** Hours of rest before a figure is given. */
    const val ENOUGH = 3.0
    private const val DAYS = 7L

    fun level(whole: Int, charge: Long, full: Double?): Double =
        if (full != null && charge > 0) (charge * 100.0 / full).takeIf { kotlin.math.abs(it - whole) < 5 } ?: whole.toDouble() else whole.toDouble()

    fun keep(l: List<PowerLog.Rest>, now: Long): List<PowerLog.Rest> = l.filter { now - it.at < DAYS * 86_400_000L }.takeLast(300)

    private fun hours(l: List<PowerLog.Rest>) = l.sumOf { it.minutes } / 60.0

    /** Percent an hour, or null while there is too little to go by. */
    fun rate(l: List<PowerLog.Rest>): Double? = hours(l).takeIf { it >= ENOUGH }?.let { h -> l.sumOf { it.drop } / h }

    private fun pct(d: Double) = "%.1f%%".format(java.util.Locale.ENGLISH, d)

    fun words(l: List<PowerLog.Rest>): String {
        val all = rate(l) ?: return "Battery use with the screen off isn't known yet: it takes ${ENOUGH.toInt()} hours of rest away from the charger"
        val on = l.filter { it.listening == true }; val off = l.filter { it.listening == false }
        val a = rate(on); val b = rate(off)
        val s = StringBuilder("With the screen off the whole phone uses ${pct(all)} an hour (last ${DAYS} days, ${hours(l).toInt()} hours)")
        if (a != null && b != null) s.append(": ${pct(a)} while Jarvis listens and ${pct(b)} while it doesn't")
        else if (a != null) s.append(", nearly all of it with Jarvis listening, so there is nothing to compare with yet")
        val tries = l.sumOf { it.tries }
        if (tries > 0) s.append(". It looked for the PC $tries times meanwhile")
        return s.toString()
    }
}
