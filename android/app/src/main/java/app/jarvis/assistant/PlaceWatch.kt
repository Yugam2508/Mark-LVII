package app.jarvis.assistant

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorManager
import android.hardware.TriggerEvent
import android.hardware.TriggerEventListener
import android.os.SystemClock

/**
 * Android's own watch over a place ([TriggerEngine]) may look only once in half an hour while nothing else on the phone
 * asks for the location (its "proximity alert" limit), which is late for "when I leave work". So while there is a place
 * to watch, Jarvis also looks when something says you may have come or gone: the phone joined or left a Wi-Fi, the
 * display came on, or Android's motion sensor, which sleeps until you really move, woke up. One look is one position,
 * mostly from Wi-Fi and phone masts. On the same Wi-Fi as at the last look, or lying still, it doesn't look at all.
 */
object PlaceWatch {
    /** At most this often, except after a change of Wi-Fi. */
    const val EVERY_MS = 4 * 60_000L
    private const val HALF_HOUR = 30 * 60_000L

    /** How long the next look can wait: nobody covers more than 30 metres a second to the nearest edge of a place. */
    fun rest(metresToEdge: Double): Long = (metresToEdge / 30 * 1000).toLong().coerceIn(EVERY_MS, HALF_HOUR)

    /** On the Wi-Fi on which you were last seen to be here, you still are. */
    fun still(wifi: String, before: String?): Boolean = wifi.isNotEmpty() && wifi == before

    private var on = false
    private var sensing = false
    private var nextAt = 0L                       // on the clock that counts from the phone's start
    private var lookedAt = -30_000L
    private var wifi: String? = null              // at the last look
    private val looking = java.util.concurrent.atomic.AtomicBoolean()

    fun start(c: Context) { on = true; look(c) }

    fun stop(c: Context) {
        on = false; sensing = false
        c.getSystemService(SensorManager::class.java)?.let { m -> try { m.cancelTriggerSensor(moved(c.applicationContext), sensor(m)) } catch (e: Exception) { } }
    }

    private fun rules(c: Context) = TriggerEngine.all(c).filter { it.isPlace && it.enabled && it.placed }

    private fun sensor(m: SensorManager): Sensor? = m.getDefaultSensor(Sensor.TYPE_SIGNIFICANT_MOTION)

    private var listener: TriggerEventListener? = null
    private fun moved(c: Context): TriggerEventListener = listener ?: object : TriggerEventListener() {
        override fun onTrigger(e: TriggerEvent?) { sensing = false; look(c) }        // it tells once, then has to be asked again
    }.also { listener = it }

    private fun sense(c: Context) {
        if (!on || sensing || rules(c).isEmpty()) return
        val m = c.getSystemService(SensorManager::class.java) ?: return
        sensing = try { m.requestTriggerSensor(moved(c.applicationContext), sensor(m) ?: return) } catch (e: Exception) { false }
    }

    /** Looks where the phone is, if it is time to. [changed]: another Wi-Fi, or none any more. */
    fun look(context: Context, changed: Boolean = false) {
        val c = context.applicationContext
        if (!on || rules(c).isEmpty() || !TriggerEngine.backgroundLocation(c)) return
        val now = SystemClock.elapsedRealtime()
        // A weak Wi-Fi comes and goes many times a minute.
        if (now < if (changed) minOf(nextAt, lookedAt + 30_000L) else nextAt) { sense(c); return }
        if (!looking.compareAndSet(false, true)) return
        lookedAt = now; nextAt = now + EVERY_MS
        Solo.background {
            try { seen(c, HomeWatch.address(c)) } finally { looking.set(false); sense(c) }
        }
    }

    private fun seen(c: Context, wifiNow: String) {
        if (still(wifiNow, wifi)) return
        val l = PlaceStore.now(c, 8_000)?.takeIf { PlaceStore.good(it) } ?: return
        wifi = wifiNow
        val edge = rules(c).minOfOrNull { r ->
            val m = Places.metres(l.latitude, l.longitude, r.lat, r.lon)
            Places.inside(m, l.accuracy, r.radius)?.let { TriggerEngine.seen(c, r, it) }
            kotlin.math.abs(m - r.radius)
        } ?: return
        nextAt = SystemClock.elapsedRealtime() + rest(edge)
    }
}
