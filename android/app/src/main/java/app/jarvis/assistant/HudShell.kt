package app.jarvis.assistant

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.Shader
import android.os.BatteryManager
import android.view.View
import android.widget.FrameLayout
import android.widget.LinearLayout
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.sin

/**
 * The frame every MK screen sits in: a gridded backdrop, a status strip (mark, link, clock, phone battery),
 * the screen's title and subtitle, the content, the four-tab rail at the bottom, and a glass overlay on top
 * (corner brackets, edge rulers, scan lines, a slow scanning band).
 */
class HudShell(context: Context, private val withNav: Boolean = true, private val onTab: ((Int) -> Unit)? = null) :
    FrameLayout(context) {

    val content = FrameLayout(context)
    private val title = Hud.heading(context)
    private val sub = Hud.label(context, "", Hud.FAINT, 8f)
    private val page = Hud.label(context, "", Hud.FAINT, 9f)
    private val linkText = Hud.label(context, "", Hud.DIM, 9f)
    private val clock = Hud.label(context, "", Hud.ICE, 9f)
    private val power = Hud.label(context, "", Hud.DIM, 9f)
    private val recording = Hud.label(context, "", Hud.RED, 11f)
    private val nav = LinearLayout(context)
    private val tabs = mutableListOf<NavTab>()
    private var linked = false

    init {
        setBackgroundColor(Hud.BG)
        addView(HudBackdrop(context), LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
        val col = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
        val side = Hud.dpi(context, 20)

        // status strip
        val strip = hrow(context, linkText, spacer(context), clock, spacer(context), power)
        strip.extra = clock                                 // the phone shows the time itself
        strip.setPadding(side, Hud.dpi(context, 10), side, 0)
        col.addView(strip)
        // on every tab for as long as a lecture is being recorded: tap to stop
        recording.setPadding(side, Hud.dpi(context, 14), side, Hud.dpi(context, 10))
        recording.setOnClickListener { Lecture.stop(context) }
        col.addView(recording)
        // title row
        val titleRow = hrow(context, title, spacer(context), page)
        titleRow.extra = page                               // the tabs say where you are too
        titleRow.setPadding(side, Hud.dpi(context, 12), side, Hud.dpi(context, 6))
        col.addView(titleRow)
        col.addView(View(context).apply {
            background = android.graphics.drawable.GradientDrawable(android.graphics.drawable.GradientDrawable.Orientation.LEFT_RIGHT,
                intArrayOf(Hud.alpha(Hud.CYAN, 0.6f), Hud.alpha(Hud.CYAN, 0.04f)))
        }, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, Hud.dpi(context, 1)).apply { setMargins(side, 0, side, 0) })
        sub.setPadding(side, Hud.dpi(context, 5), side, Hud.dpi(context, 4))
        col.addView(sub)
        col.addView(content, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))

        if (withNav) {
            nav.orientation = LinearLayout.HORIZONTAL
            nav.setPadding(Hud.dpi(context, 12), Hud.dpi(context, 6), Hud.dpi(context, 12), Hud.dpi(context, 12))
            listOf("CORE" to NavTab.CORE, "COMMS" to NavTab.COMMS, "SYSTEMS" to NavTab.SYSTEMS, "PROTOCOLS" to NavTab.PROTOCOLS)
                .forEachIndexed { i, (name, glyph) ->
                    val tab = NavTab(context, name, glyph).apply { setOnClickListener { onTab?.invoke(i) } }
                    tabs += tab
                    nav.addView(tab, LinearLayout.LayoutParams(0, Hud.dpi(context, 54), 1f).apply {
                        if (i > 0) marginStart = Hud.dpi(context, 6)
                    })
                }
            col.addView(nav)
        }
        addView(col, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
        addView(HudOverlay(context, withNav), LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
        setLink(Hub.connected)
        drawClock()
    }

    fun setScreen(titleText: String, subtitle: String, index: Int) {
        Hud.decode(title, titleText, 520)
        Hud.decode(sub, subtitle.uppercase(), 700)
        page.text = if (index > 0) "0$index/04" else ""
        tabs.forEachIndexed { i, t -> t.active = i == index - 1 }
    }

    fun setSubtitle(subtitle: String) { if (sub.text.toString() != subtitle.uppercase()) sub.text = subtitle.uppercase() }

    fun setLink(ok: Boolean) {
        linked = ok
        val solo = Solo.active(context)
        val mark = Mark.short
        linkText.text = android.text.SpannableStringBuilder("$mark  ").apply {
            val start = length
            append(if (ok || solo) "◉" else "○")
            setSpan(android.text.style.ForegroundColorSpan(if (solo) Hud.CYAN else if (ok) Hud.GREEN else Hud.AMBER), start, length, 0)
            append(if (solo) " SOLO" else if (ok) " UPLINK" else " NO LINK")
        }
    }

    private val tick: Runnable = object : Runnable { override fun run() { drawClock(); postDelayed(this, 1000L - System.currentTimeMillis() % 1000L) } }
    private var onShow = false

    private fun drawClock() {
        val on = Lecture.line()
        recording.visibility = if (on.isEmpty()) GONE else VISIBLE
        if (on.isNotEmpty()) { recording.text = "● $on   ■ STOP"; recording.contentDescription = "Recording. Double tap to stop and make the notes" }
        clock.text = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date())
        val bm = context.getSystemService(BatteryManager::class.java)
        val pct = bm?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY) ?: -1
        power.text = if (pct >= 0) "PHONE ${if (bm?.isCharging == true) "⚡" else ""}$pct%" else ""
    }

    override fun onVisibilityAggregated(isVisible: Boolean) {
        super.onVisibilityAggregated(isVisible)
        if (isVisible == onShow) return
        onShow = isVisible
        removeCallbacks(tick); if (isVisible) post(tick)
        Power.screenShown(context, isVisible)
    }

    /** One tab of the bottom rail, with its own little line-drawn glyph. */
    class NavTab(context: Context, private val name: String, private val glyph: Int) : View(context) {
        var active = false
            set(v) { field = v; isSelected = v; invalidate() }        // selected: a screen reader says which tab is open
        private val p = Paint(Paint.ANTI_ALIAS_FLAG)
        private val path = Path()
        private val r = RectF()

        init { isClickable = true; contentDescription = name.lowercase(); isFocusable = true }
        override fun getAccessibilityClassName(): CharSequence = "android.widget.Button"

        override fun onDraw(c: Canvas) {
            val d = Hud.dp(context, 1f)
            r.set(d / 2, d / 2, width - d / 2, height - d / 2)
            Hud.chamfer(path, r, Hud.dp(context, 8f))
            if (active) {
                p.style = Paint.Style.FILL
                p.shader = LinearGradient(0f, 0f, 0f, height.toFloat(), Hud.alpha(Hud.CYAN, 0.2f), Hud.alpha(Hud.CYAN, 0.03f), Shader.TileMode.CLAMP)
                c.drawPath(path, p); p.shader = null
            }
            p.style = Paint.Style.STROKE; p.strokeWidth = d
            p.color = Hud.alpha(Hud.CYAN, if (active) 0.55f else 0.12f)
            c.drawPath(path, p)
            if (active) {
                p.color = Hud.alpha(Hud.CYAN, 0.3f); p.strokeWidth = d * 5
                c.drawLine(width * 0.3f, 0f, width * 0.7f, 0f, p)
                p.color = Hud.CYAN; p.strokeWidth = d * 2
                c.drawLine(width * 0.3f, d, width * 0.7f, d, p)
            }
            val ink = if (active) Hud.ICE else Hud.FAINT
            // glyph, 16dp, centred above the name
            val s = Hud.dp(context, 8f); val gx = width / 2f; val gy = height * 0.38f
            p.color = ink; p.strokeWidth = d * 1.5f; p.strokeJoin = Paint.Join.ROUND; p.strokeCap = Paint.Cap.ROUND
            path.reset()
            when (glyph) {
                CORE -> { for (k in 0..5) { val a = (k / 6.0 * Math.PI * 2 - Math.PI / 2).toFloat(); val x = gx + kotlin.math.cos(a) * s; val y = gy + kotlin.math.sin(a) * s
                    if (k == 0) path.moveTo(x, y) else path.lineTo(x, y) }; path.close(); c.drawPath(path, p); c.drawCircle(gx, gy, s * 0.3f, p) }
                COMMS -> { path.moveTo(gx - s, gy - s * 0.7f); path.lineTo(gx + s, gy - s * 0.7f); path.lineTo(gx + s, gy + s * 0.5f)
                    path.lineTo(gx - s * 0.3f, gy + s * 0.5f); path.lineTo(gx - s, gy + s); path.close(); c.drawPath(path, p) }
                SYSTEMS -> { for ((k, h) in listOf(0.6f, 1f, 0.4f, 0.8f).withIndex()) { val x = gx - s + k * s * 0.66f; c.drawLine(x, gy + s, x, gy + s - 2 * s * h, p) } }
                else -> { path.moveTo(gx, gy - s); path.lineTo(gx + s, gy - s * 0.6f); path.lineTo(gx + s, gy + s * 0.1f)
                    path.quadTo(gx + s * 0.8f, gy + s * 0.8f, gx, gy + s); path.quadTo(gx - s * 0.8f, gy + s * 0.8f, gx - s, gy + s * 0.1f)
                    path.lineTo(gx - s, gy - s * 0.6f); path.close(); c.drawPath(path, p) }
            }
            p.style = Paint.Style.FILL; p.typeface = Hud.mono; p.letterSpacing = Hud.track(0.24f)
            p.textSize = minOf(Hud.drawn(context, 7.5f, name, width - 8 * d, p), 14 * d)
            p.textAlign = Paint.Align.CENTER
            c.drawText(name, width / 2f, height * 0.82f, p)
        }

        companion object { const val CORE = 0; const val COMMS = 1; const val SYSTEMS = 2; const val PROTOCOLS = 3 }
    }
}

/** The gridded backdrop with a deep cyan bloom where the hologram sits. Drawn once into a bitmap. */
class HudBackdrop(context: Context) : View(context) {
    private var cache: Bitmap? = null
    init { Access.mute(this) }

    override fun onSizeChanged(w: Int, h: Int, ow: Int, oh: Int) {
        cache?.recycle(); cache = null
        if (w <= 0 || h <= 0) return
        val b = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val c = Canvas(b)
        val p = Paint(Paint.ANTI_ALIAS_FLAG)
        p.shader = RadialGradient(w / 2f, h * 0.38f, h * 0.75f, intArrayOf(Color.rgb(6, 34, 49), Color.rgb(2, 9, 15), Color.BLACK),
            floatArrayOf(0f, 0.5f, 1f), Shader.TileMode.CLAMP)
        c.drawRect(0f, 0f, w.toFloat(), h.toFloat(), p); p.shader = null
        val step = Hud.dp(context, 26f)
        p.color = Hud.alpha(Hud.CYAN, 0.045f); p.strokeWidth = 1f
        var x = 0f; while (x <= w) { c.drawLine(x, 0f, x, h.toFloat(), p); x += step }
        var y = 0f; while (y <= h) { c.drawLine(0f, y, w.toFloat(), y, p); y += step }
        p.color = Hud.alpha(Hud.CYAN, 0.16f)
        val s = Hud.dp(context, 0.8f)
        x = 0f; while (x <= w) { y = 0f; while (y <= h) { c.drawRect(x - s, y - s, x + s, y + s, p); y += step }; x += step }
        cache = b
    }

    override fun onDraw(c: Canvas) { cache?.let { c.drawBitmap(it, 0f, 0f, null) } }
}

/**
 * The glass on top of everything: scan lines and a vignette (cached), corner brackets, edge rulers with a
 * drifting amber marker, a slow scanning band and a light that runs along the tab rail.
 */
class HudOverlay(context: Context, private val withNav: Boolean) : View(context) {
    private var glass: Bitmap? = null
    private val p = Paint(Paint.ANTI_ALIAS_FLAG)
    private val tri = Path()
    private var t = 0f
    private var born = 0f

    init { isClickable = false; isFocusable = false; importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO }

    private val ticker = Ticker(this, busy = { false }) { dt -> t += drift(dt); born = kotlin.math.min(1f, born + dt * 1.5f) }

    override fun onAttachedToWindow() { born = 0f; super.onAttachedToWindow() }
    override fun onVisibilityAggregated(isVisible: Boolean) { super.onVisibilityAggregated(isVisible); ticker.visible(isVisible) }

    override fun onSizeChanged(w: Int, h: Int, ow: Int, oh: Int) {
        glass?.recycle(); glass = null
        if (w <= 0 || h <= 0) return
        val b = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val c = Canvas(b)
        val q = Paint()
        q.color = Color.argb(34, 0, 0, 0)
        val step = Hud.dp(context, 3f).coerceAtLeast(3f)
        var y = 0f; while (y < h) { c.drawRect(0f, y, w.toFloat(), y + step / 3f, q); y += step }
        q.shader = RadialGradient(w / 2f, h / 2f, h * 0.75f, intArrayOf(Color.TRANSPARENT, Color.TRANSPARENT, Color.argb(140, 0, 0, 0)),
            floatArrayOf(0f, 0.47f, 1f), Shader.TileMode.CLAMP)
        c.drawRect(0f, 0f, w.toFloat(), h.toFloat(), q)
        glass = b
    }

    override fun onDraw(c: Canvas) {
        val w = width.toFloat(); val h = height.toFloat(); val d = Hud.dp(context, 1f)
        glass?.let { c.drawBitmap(it, 0f, 0f, null) }
        // scanning band
        val sy = (t * Hud.dp(context, 90f)) % (h + Hud.dp(context, 200f)) - Hud.dp(context, 100f)
        p.style = Paint.Style.FILL
        p.shader = LinearGradient(0f, sy - Hud.dp(context, 40f), 0f, sy, Color.TRANSPARENT, Hud.alpha(Hud.CYAN, 0.07f), Shader.TileMode.CLAMP)
        c.drawRect(0f, sy - Hud.dp(context, 40f), w, sy, p); p.shader = null
        p.color = Hud.alpha(Hud.CYAN, 0.22f); c.drawRect(0f, sy, w, sy + d * 0.6f, p)
        // corner brackets
        p.style = Paint.Style.STROKE; p.strokeWidth = d * 1.5f; p.color = Hud.alpha(Hud.CYAN, 0.85f)
        val L = Hud.dp(context, 24f) * born; val i = Hud.dp(context, 6f)
        for ((x, y, sx, sy2) in listOf(Quad(i, i, 1f, 1f), Quad(w - i, i, -1f, 1f), Quad(i, h - i, 1f, -1f), Quad(w - i, h - i, -1f, -1f))) {
            c.drawLine(x, y, x + sx * L, y, p); c.drawLine(x, y, x, y + sy2 * L, p)
        }
        // edge rulers
        p.strokeWidth = d
        val top = h * 0.13f; val bottom = h * 0.86f; val tick = Hud.dp(context, 8f)
        for (side in 0..1) {
            val x = if (side == 0) Hud.dp(context, 4f) else w - Hud.dp(context, 4f)
            val dir = if (side == 0) 1f else -1f
            var y = top; var k = 0
            while (y < bottom) {
                val major = k % 8 == 0
                p.color = Hud.alpha(Hud.CYAN, if (major) 0.5f else 0.18f)
                c.drawLine(x, y, x + dir * (if (major) 7 * d else 3 * d), y, p)
                y += tick; k++
            }
            val my = (top + bottom) / 2 + sin(t * 0.9f + side * 2f) * (bottom - top) / 2.2f
            tri.reset(); tri.moveTo(x + dir * 9 * d, my); tri.lineTo(x + dir * 15 * d, my - 4 * d); tri.lineTo(x + dir * 15 * d, my + 4 * d); tri.close()
            p.style = Paint.Style.FILL; p.color = Hud.alpha(Hud.AMBER, 0.9f); c.drawPath(tri, p); p.style = Paint.Style.STROKE
        }
        // a light running along the tab rail
        if (withNav) {
            val ny = h - Hud.dp(context, 68f)
            val nx = Hud.dp(context, 14f) + ((t * 0.35f) % 1f) * (w - Hud.dp(context, 28f))
            p.style = Paint.Style.FILL
            p.shader = LinearGradient(nx - 40 * d, 0f, nx + 40 * d, 0f, intArrayOf(Color.TRANSPARENT, Hud.alpha(Hud.CYAN, 0.8f), Color.TRANSPARENT), null, Shader.TileMode.CLAMP)
            c.drawRect(nx - 40 * d, ny, nx + 40 * d, ny + d, p); p.shader = null
        }
    }

    private data class Quad(val a: Float, val b: Float, val c: Float, val d: Float)
}

/** A small turning geodesic (subdivided icosahedron) wireframe: Jarvis's avatar beside its answers. */
class LatticeView(context: Context) : View(context) {
    private val verts: FloatArray
    private val edges: IntArray
    private val tmpA = FloatArray(3)
    private val tmpB = FloatArray(3)
    private val p = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
    private val g = Paint(Paint.ANTI_ALIAS_FLAG)
    private var t = 0f
    var level = 0f

    init {
        val f = ((1 + Math.sqrt(5.0)) / 2).toFloat()
        val v = mutableListOf(floatArrayOf(-1f, f, 0f), floatArrayOf(1f, f, 0f), floatArrayOf(-1f, -f, 0f), floatArrayOf(1f, -f, 0f),
            floatArrayOf(0f, -1f, f), floatArrayOf(0f, 1f, f), floatArrayOf(0f, -1f, -f), floatArrayOf(0f, 1f, -f),
            floatArrayOf(f, 0f, -1f), floatArrayOf(f, 0f, 1f), floatArrayOf(-f, 0f, -1f), floatArrayOf(-f, 0f, 1f))
        val faces = arrayOf(intArrayOf(0, 11, 5), intArrayOf(0, 5, 1), intArrayOf(0, 1, 7), intArrayOf(0, 7, 10), intArrayOf(0, 10, 11),
            intArrayOf(1, 5, 9), intArrayOf(5, 11, 4), intArrayOf(11, 10, 2), intArrayOf(10, 7, 6), intArrayOf(7, 1, 8),
            intArrayOf(3, 9, 4), intArrayOf(3, 4, 2), intArrayOf(3, 2, 6), intArrayOf(3, 6, 8), intArrayOf(3, 8, 9),
            intArrayOf(4, 9, 5), intArrayOf(2, 4, 11), intArrayOf(6, 2, 10), intArrayOf(8, 6, 7), intArrayOf(9, 8, 1))
        val e = linkedSetOf<Long>()
        for (fc in faces) for (k in 0..2) { val a = fc[k]; val b = fc[(k + 1) % 3]; e += (minOf(a, b).toLong() shl 16) or maxOf(a, b).toLong() }
        verts = FloatArray(v.size * 3)
        v.forEachIndexed { i, a -> val l = kotlin.math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2]); verts[i * 3] = a[0] / l; verts[i * 3 + 1] = a[1] / l; verts[i * 3 + 2] = a[2] / l }
        edges = IntArray(e.size * 2)
        e.forEachIndexed { i, k -> edges[i * 2] = (k shr 16).toInt(); edges[i * 2 + 1] = (k and 0xFFFF).toInt() }
    }

    private val ticker = Ticker(this, busy = { level > 0.05f }) { dt -> t += drift(dt); level *= Math.pow(0.94, dt / 0.016).toFloat() }
    override fun onVisibilityAggregated(isVisible: Boolean) { super.onVisibilityAggregated(isVisible); ticker.visible(isVisible) }

    override fun onDraw(c: Canvas) {
        val cx = width / 2f; val cy = height / 2f; val R = kotlin.math.min(cx, cy) * 0.62f; val d = Hud.dp(context, 1f)
        g.shader = RadialGradient(cx, cy, R * 1.6f, Hud.alpha(Hud.AMBER, 0.5f + level * 0.3f), Color.TRANSPARENT, Shader.TileMode.CLAMP)
        c.drawCircle(cx, cy, R * 1.6f, g)
        for (i in 0 until edges.size / 2) {
            val a = edges[i * 2]; val b = edges[i * 2 + 1]
            val da = 1 + level * 0.2f * kotlin.math.max(0f, sin(a * 1.7f + t * 6)); val db = 1 + level * 0.2f * kotlin.math.max(0f, sin(b * 1.7f + t * 6))
            Geo.rot(verts[a * 3] * R * da, verts[a * 3 + 1] * R * da, verts[a * 3 + 2] * R * da, t * 0.4f, t * 0.55f, tmpA)
            Geo.rot(verts[b * 3] * R * db, verts[b * 3 + 1] * R * db, verts[b * 3 + 2] * R * db, t * 0.4f, t * 0.55f, tmpB)
            val dep = ((tmpA[2] + tmpB[2]) / 2 / R + 1) / 2
            p.color = Hud.alpha(Hud.mix(Hud.CYAN, Hud.AMBER, dep), 0.2f + 0.7f * dep); p.strokeWidth = d * 0.9f
            c.drawLine(cx + tmpA[0], cy + tmpA[1], cx + tmpB[0], cy + tmpB[1], p)
        }
        p.color = Hud.alpha(Hud.CYAN, 0.4f); p.strokeWidth = d
        val rr = R + 9 * d
        c.drawArc(cx - rr, cy - rr, cx + rr, cy + rr, t * 57f, 258f, false, p)
    }
}

/** The app's Mark, from the build: "MK·LXIII" and "Mark LXIII". */
object Mark {
    val name: String get() = BuildConfig.VERSION_NAME.substringBefore(" ·").ifBlank { "Mark" }
    val short: String get() = "MK·" + name.removePrefix("Mark ").trim()
    val build: Int get() = BuildConfig.VERSION_CODE % 1000
}
