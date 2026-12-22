package app.jarvis.assistant

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.Shader
import android.view.View
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sin

/**
 * Jarvis's face: a sphere of light made of ~1,400 particles that breathes, ripples with the voice and
 * shimmers while it thinks, inside an instrument dial with turning amber arcs and a tilted orbit.
 * Optional leader lines run from the sphere to the readout panels placed around it ([targets]).
 *
 * Colours follow what Jarvis is doing: cyan listening, amber thinking, ice-white with molten amber
 * streaks speaking, dimmer when idle.
 */
class HoloView(context: Context, private val particles: Int = 1400, private val dial: Boolean = true) : View(context) {
    enum class State { IDLE, LISTENING, THINKING, SPEAKING }

    var state: State = State.IDLE
    /** 0..1, how loud the voice is right now. */
    var level: Float = 0f
    var label: String = ""
    /** Centres (in this view's coordinates) of the panels to draw leader lines to; amber for index 2. */
    var targets: List<FloatArray> = emptyList()

    private val pts = Geo.sphere(particles)
    private val tmp = FloatArray(3)
    private val dot = Paint().apply { style = Paint.Style.FILL }
    private val glowPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
    private val dash = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE; pathEffect = android.graphics.DashPathEffect(floatArrayOf(4f, 10f), 0f)
    }
    private var t = 0f
    private var born = 0f          // 0 → 1 as the sphere assembles when the view appears
    private var smooth = 0f

    private val ticker = Ticker(this, busy = { state != State.IDLE || born < 1f }) { dt ->
        t += drift(dt)
        born = min(1f, born + dt / 1.1f)
        val k = dt / 0.016f
        smooth += (level - smooth) * (1 - 0.8f.pow(k))
        level *= 0.93f.pow(k)
    }

    override fun onAttachedToWindow() { born = 0f; super.onAttachedToWindow() }
    override fun onVisibilityAggregated(isVisible: Boolean) { super.onVisibilityAggregated(isVisible); ticker.visible(isVisible) }

    private fun col(): Int = when (state) {
        State.THINKING -> Hud.AMBER
        State.SPEAKING -> Color.rgb(150, 235, 255)
        State.LISTENING -> Hud.CYAN
        State.IDLE -> Color.rgb(40, 170, 210)
    }

    override fun onDraw(c: Canvas) {
        if (min(width, height) < Hud.dp(context, 24f)) return         // squeezed out by large text: nothing to draw a sphere in
        val cx = width / 2f; val cy = height / 2f
        val base = min(width, height) / 2f
        val R = base * if (dial) 0.43f else 0.62f
        val lv = smooth
        val col = col()
        val d1 = Hud.dp(context, 1f)

        if (dial) {
            // instrument dial
            val rd = base * 0.86f
            line.strokeWidth = d1; line.color = Hud.alpha(Hud.CYAN, 0.3f)
            c.drawCircle(cx, cy, rd, line)
            for (i in 0 until 180) {
                val a = i / 180f * 2 * PI.toFloat() + t * 0.05f
                val major = i % 15 == 0
                val l = if (major) base * 0.055f else base * 0.02f
                line.color = Hud.alpha(Hud.CYAN, if (major) 0.7f else 0.22f)
                c.drawLine(cx + cos(a) * rd, cy + sin(a) * rd, cx + cos(a) * (rd - l), cy + sin(a) * (rd - l), line)
            }
            // turning amber arcs
            val ra = base * 0.91f
            line.color = Hud.alpha(Hud.AMBER, 0.85f); line.strokeWidth = d1 * 2f
            val s = -t * 34f
            c.drawArc(cx - ra, cy - ra, cx + ra, cy + ra, s, 40f, false, line)
            c.drawArc(cx - ra, cy - ra, cx + ra, cy + ra, s + 180f, 14f, false, line)
            // dotted inner ring
            dash.strokeWidth = d1; dash.color = Hud.alpha(Hud.CYAN, 0.45f)
            val rr = base * 0.72f
            c.save(); c.rotate(t * 17f, cx, cy); c.drawCircle(cx, cy, rr, dash); c.restore()
            // tilted orbit with a satellite
            c.save(); c.rotate(-20f, cx, cy)
            line.color = Hud.alpha(Hud.CYAN, 0.25f); line.strokeWidth = d1
            val ox = base * 0.78f; val oy = base * 0.19f
            c.drawOval(cx - ox, cy - oy, cx + ox, cy + oy, line)
            dot.color = Hud.ICE
            c.drawCircle(cx + cos(t * 0.9f) * ox, cy + sin(t * 0.9f) * oy, d1 * 2.5f, dot.also { it.isAntiAlias = true })
            c.restore()
            dot.isAntiAlias = false
        }

        // glow
        val gr = R * 1.75f
        glowPaint.shader = RadialGradient(cx, cy, gr, intArrayOf(Hud.alpha(col, 0.42f + lv * 0.3f), Hud.alpha(col, 0.08f), Hud.alpha(col, 0f)),
            floatArrayOf(0f, 0.5f, 1f), Shader.TileMode.CLAMP)
        glowPaint.blendMode = Geo.additive
        c.drawCircle(cx, cy, gr, glowPaint)

        // particles
        dot.blendMode = Geo.additive
        val ay = t * 0.35f; val ax = 0.4f
        val grow = 0.3f + 0.7f * (1 - (1 - born) * (1 - born) * (1 - born))
        val think = state == State.THINKING
        val speak = state == State.SPEAKING
        val persp = R * 4.8f
        for (i in 0 until particles) {
            val bx = pts[i * 3]; val by = pts[i * 3 + 1]; val bz = pts[i * 3 + 2]
            var d = 1 + lv * 0.24f * sin(by * 5 + t * 5) * cos(bx * 4 - t * 3.4f)
            if (think) d += 0.06f * sin(by * 14 - t * 12)
            d *= grow
            Geo.rot(bx * R * d, by * R * d, bz * R * d, ax, ay, tmp)
            val z = tmp[2]
            val pz = persp / (persp - z)
            val dep = ((z / (R * d)) + 1) / 2
            val mix = if (speak) max(0f, sin(by * 3 + t * 2)) * 0.6f else 0f
            dot.color = Hud.alpha(if (mix > 0f) Hud.mix(col, Hud.AMBER, mix) else col, 0.08f + 0.85f * dep * dep)
            val sz = d1 * (0.45f + 1.05f * dep)
            val x = cx + tmp[0] * pz; val y = cy + tmp[1] * pz
            c.drawRect(x, y, x + sz, y + sz, dot)
        }
        dot.blendMode = null

        // leader lines to the readout panels
        for ((k, tg) in targets.withIndex()) {
            val sx = if (tg[0] < cx) -1 else 1; val sy = if (tg[1] < cy) -1 else 1
            val x1 = cx + sx * R * 0.78f; val y1 = cy + sy * R * 0.78f
            val reveal = ((born * 1.6f) - k * 0.15f).coerceIn(0f, 1f)
            if (reveal <= 0f) continue
            val lc = if (k == 2) Hud.AMBER else Hud.CYAN
            line.color = Hud.alpha(lc, 0.55f); line.strokeWidth = d1 * 0.8f
            val ex = x1 + (tg[0] - x1) * min(1f, reveal * 2)
            c.drawLine(x1, y1, ex, y1, line)
            if (reveal > 0.5f) c.drawLine(tg[0], y1, tg[0], y1 + (tg[1] - y1) * ((reveal - 0.5f) * 2), line)
            dot.isAntiAlias = true; dot.color = lc
            c.drawCircle(x1, y1, d1 * 2.2f, dot); dot.isAntiAlias = false
        }
    }
}
