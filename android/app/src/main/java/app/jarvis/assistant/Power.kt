package app.jarvis.assistant

import android.content.Context
import android.os.PowerManager
import android.view.View
import java.util.concurrent.atomic.AtomicInteger

/**
 * The phone's battery, looked after in one place: how often to look for a PC that is away, how fast to draw,
 * and whether anyone can see the result. Rules that need no phone are in [PowerRules], which is unit-tested.
 */
object Power {
    private val shown = AtomicInteger()

    /** A Jarvis screen (the app or the assistant overlay) is on display right now. */
    val watching: Boolean get() = shown.get() > 0

    /** [HudShell] reports itself here as it appears and disappears. */
    fun screenShown(context: Context, visible: Boolean) {
        val n = shown.addAndGet(if (visible) 1 else -1)
        if (visible && n == 1) { Hub.watching(true); Hub.nudge(context) }
        if (!visible && n == 0) Hub.watching(false)
    }

    /** The phone's display is on (also on the lock screen). */
    fun displayOn(c: Context): Boolean = c.getSystemService(PowerManager::class.java)?.isInteractive != false

    /** Android's own Battery Saver is on. */
    fun saver(c: Context): Boolean = c.getSystemService(PowerManager::class.java)?.isPowerSaveMode == true

    fun charging(c: Context): Boolean = c.getSystemService(android.os.BatteryManager::class.java)?.isCharging == true

    /** The phone's battery in percent, or -1. */
    fun level(c: Context): Int = c.getSystemService(android.os.BatteryManager::class.java)
        ?.getIntProperty(android.os.BatteryManager.BATTERY_PROPERTY_CAPACITY)?.takeIf { it in 0..100 } ?: -1

    /** The longest wait before looking for the PC again. */
    fun retryCap(c: Context): Long = PowerRules.retryCap(watching, charging(c), Solo.ready(c), saver(c))
}

/** Plain rules, no Android types. */
object PowerRules {
    /**
     * How long to wait at most between two tries to reach a PC that is away. Short while you are looking at Jarvis;
     * long in your pocket, where [Hub.nudge] tries at once anyway when the network changes or you unlock the phone.
     */
    fun retryCap(watching: Boolean, charging: Boolean, solo: Boolean, saver: Boolean): Long = when {
        watching -> if (solo) 60_000L else 30_000L
        saver -> 15 * 60_000L
        charging -> 2 * 60_000L
        else -> 5 * 60_000L
    }

    /** Milliseconds between two drawn frames of an animation, or 0 for "as fast as the screen". */
    fun frameGap(busy: Boolean, saver: Boolean): Long = when {
        saver -> 66L                  // 15 a second
        busy -> 16L                   // 60, also on a 120 Hz screen
        else -> 33L                   // 30 while nothing is going on
    }
}

/**
 * The clock of an animated view. It runs only while the view can be seen: not in the background, not behind the
 * lock screen, not under another app. The view must pass on [View.onVisibilityAggregated] to [visible].
 *
 * [step] gets the seconds since the last frame, so an animation runs at the same speed on every screen.
 * With animations switched off in Android's accessibility settings it is called twice a second, only to keep
 * what the view shows up to date.
 */
class Ticker(private val view: View, private val busy: () -> Boolean = { true }, private val step: Ticker.(Float) -> Unit) : Runnable {
    var running = false
        private set
    private var last = 0L
    private var saver = false
    private var still = false

    /** Time for things that only drift, turn or sweep: it stands still when animations are off. */
    fun drift(dt: Float): Float = if (still) 0f else dt

    fun visible(on: Boolean) {
        if (on == running) return
        running = on
        view.removeCallbacks(this)
        if (!on) return
        last = 0L
        saver = Power.saver(view.context)
        still = !android.animation.ValueAnimator.areAnimatorsEnabled()
        view.postOnAnimation(this)
    }

    override fun run() {
        if (!running) return
        val now = android.os.SystemClock.uptimeMillis()
        val dt = when {
            last == 0L -> if (still) 2f else 0.016f          // without animations everything is in place at once
            else -> ((now - last) / 1000f).coerceIn(0f, 0.1f)
        }
        last = now
        step(dt)
        view.invalidate()
        // The next frame is drawn on the display's own beat, so ask a little early.
        if (still) view.postDelayed(this, 500L)
        else view.postOnAnimationDelayed(this, PowerRules.frameGap(busy(), saver) - 8L)
    }
}
