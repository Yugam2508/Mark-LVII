package app.jarvis.assistant

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.BlendMode
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.Typeface
import android.text.InputType
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.inputmethod.EditorInfo
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.sin

/**
 * MK LXII: the app's design system. Near-black glass, one cyan for the machine, amber for Jarvis's voice
 * and anything waiting on you, green for "done", red for "danger". Angled (chamfered) glass panels,
 * tracked monospace labels, thin numerals. Everything is drawn in code so the same pieces serve the app
 * and the assistant overlay.
 */
object Hud {
    const val BG = 0xFF02070B.toInt()
    const val CYAN = 0xFF3FE0FF.toInt()
    const val ICE = 0xFFBFF3FF.toInt()
    const val TEXT = 0xFFEAFCFF.toInt()
    const val SOFT = 0xFF8FC3D4.toInt()
    const val DIM = 0xFF4FB3CF.toInt()
    const val FAINT = 0xFF5B9DB5.toInt()
    const val AMBER = 0xFFFFB547.toInt()
    const val AMBER_SOFT = 0xFFFFE3B8.toInt()
    const val AMBER_DIM = 0xFFC99A55.toInt()
    const val GREEN = 0xFF3DFFB0.toInt()
    const val RED = 0xFFFF5A4A.toInt()

    val mono: Typeface = Typeface.MONOSPACE
    val thin: Typeface = Typeface.create("sans-serif-thin", Typeface.NORMAL)
    val light: Typeface = Typeface.create("sans-serif-light", Typeface.NORMAL)
    val regular: Typeface = Typeface.create("sans-serif", Typeface.NORMAL)

    /** 0 as first designed, 1 standard, 2 large: PROTOCOLS > Display > Text size. */
    var size = 1
        private set
    fun load(c: Context) { size = Prefs(c).textSize }

    /** The size a caption of [s] is really drawn at: the design's smallest ones are hard to read on a phone. */
    fun small(s: Float): Float = when (size) { 0 -> s; 1 -> maxOf(s * 1.15f, 11f); else -> maxOf(s * 1.35f, 12.5f) }

    /** Bigger letters need less air between them to keep their place. */
    fun track(v: Float): Float = when (size) { 0 -> v; 1 -> v * 0.4f; else -> v * 0.2f }

    /** The size, in pixels, of a caption drawn on a canvas: it follows the system's text size as far as [room] allows. */
    fun drawn(c: Context, s: Float, text: String = "", room: Float = 0f, p: Paint? = null): Float {
        val want = dp(c, small(s)) * Access.scale(c).coerceIn(1f, 1.6f)
        if (p == null || room <= 0f || text.isEmpty()) return want
        p.textSize = want
        val w = p.measureText(text)
        return if (w > room) want * room / w else want
    }

    fun dp(c: Context, v: Float) = v * c.resources.displayMetrics.density
    fun dpi(c: Context, v: Int) = (v * c.resources.displayMetrics.density).toInt()
    fun alpha(color: Int, a: Float) = Color.argb((a.coerceIn(0f, 1f) * 255).toInt(), Color.red(color), Color.green(color), Color.blue(color))
    fun mix(a: Int, b: Int, k: Float): Int {
        val t = k.coerceIn(0f, 1f)
        return Color.rgb((Color.red(a) + (Color.red(b) - Color.red(a)) * t).toInt(),
            (Color.green(a) + (Color.green(b) - Color.green(a)) * t).toInt(),
            (Color.blue(a) + (Color.blue(b) - Color.blue(a)) * t).toInt())
    }

    /** A tracked monospace caption: "BEDROOM AC", "TRANSCRIPT". */
    fun label(c: Context, text: String, color: Int = DIM, size: Float = 9f) = TextView(c).apply {
        this.text = text.uppercase(); typeface = mono; textSize = small(size); letterSpacing = track(0.25f); setTextColor(color)
        includeFontPadding = false
    }

    /** Body or display text. */
    fun text(c: Context, text: String = "", size: Float = 14f, color: Int = TEXT, face: Typeface = regular) = TextView(c).apply {
        this.text = text; textSize = if (Hud.size == 2 && size < 20f) size * 1.15f else size; typeface = face; setTextColor(color); includeFontPadding = false
        setLineSpacing(0f, 1.18f)
    }

    /** A screen heading: thin, widely tracked, with a soft glow. */
    fun heading(c: Context, text: String = "") = TextView(c).apply {
        this.text = text; typeface = if (size == 0) thin else light; textSize = 15f; letterSpacing = if (size == 0) 0.42f else 0.3f; setTextColor(ICE)
        setShadowLayer(dp(c, 8f), 0f, 0f, alpha(CYAN, 0.6f)); includeFontPadding = false
        isAccessibilityHeading = true
    }

    private const val GLYPHS = "▮▯01#%ABCDEF<>/=+"

    /** Types [text] into [tv] the way the HUD does: resolved letters, then a few scrambling glyphs. */
    fun decode(tv: TextView, text: CharSequence, durationMs: Long = 0L, then: (() -> Unit)? = null) {
        (tv.getTag(R_TAG) as? ValueAnimator)?.cancel()
        val s = text.toString()
        if (Access.still || Access.reader(tv.context)) { tv.text = text; then?.invoke(); return }
        val ms = if (durationMs > 0) durationMs else (220L + s.length * 14L).coerceAtMost(1600L)
        val anim = ValueAnimator.ofFloat(0f, 1f).setDuration(ms)
        anim.addUpdateListener {
            val k = it.animatedValue as Float
            val n = (s.length * k).toInt()
            val sb = StringBuilder(s.substring(0, n))
            for (i in n until min(s.length, n + 5)) sb.append(if (s[i] == ' ') ' ' else GLYPHS[(i * 7 + (k * 40).toInt()) % GLYPHS.length])
            tv.text = sb
        }
        anim.addListener(object : android.animation.AnimatorListenerAdapter() {
            override fun onAnimationEnd(a: android.animation.Animator) { tv.text = text; then?.invoke() }
        })
        tv.setTag(R_TAG, anim)
        anim.start()
    }
    private const val R_TAG = 0x7f0a0fff

    /** Slide-and-fade a view in, [order] steps after the screen opens: the "boot" of each panel. */
    fun bootIn(v: View, order: Int, dy: Float = 0f, dx: Float = 0f) {
        if (Access.still) return
        v.alpha = 0f; v.translationY = dy; v.translationX = dx
        v.animate().alpha(1f).translationY(0f).translationX(0f).setStartDelay(90L + order * 110L).setDuration(420)
            .setInterpolator(android.view.animation.DecelerateInterpolator(2f)).start()
    }

    /** The angled outline every panel and control shares: corners cut at top-left and bottom-right. */
    fun chamfer(path: Path, r: RectF, cut: Float) {
        path.reset()
        path.moveTo(r.left + cut, r.top); path.lineTo(r.right, r.top); path.lineTo(r.right, r.bottom - cut)
        path.lineTo(r.right - cut, r.bottom); path.lineTo(r.left, r.bottom); path.lineTo(r.left, r.top + cut); path.close()
    }
}

/**
 * A glass panel: chamfered, a faint gradient fill, a hairline border, a lit corner and a glowing notch on top.
 * [accent] cyan for the machine, amber for something waiting on you, red for danger.
 */
open class HudPanel(context: Context, accent: Int = Hud.CYAN) : LinearLayout(context) {
    var accent: Int = accent
        set(v) { field = v; shaderFor = -1; invalidate() }
    private val path = Path()
    private val r = RectF()
    private val fill = Paint(Paint.ANTI_ALIAS_FLAG)
    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
    private var shaderFor = -1
    private val cut = Hud.dp(context, 10f)

    init {
        orientation = VERTICAL
        setWillNotDraw(false)
        val p = Hud.dpi(context, 13)
        setPadding(p, Hud.dpi(context, 11), p, Hud.dpi(context, 11))
    }

    /** The caption at the top of a panel is its heading, so a screen reader can jump from panel to panel. */
    override fun onViewAdded(child: View) {
        super.onViewAdded(child)
        if (childCount != 1) return
        ((child as? HudRow)?.getChildAt(0) ?: child).let { if (it is TextView && it !is HudButton) it.isAccessibilityHeading = true }
    }

    override fun onDraw(c: Canvas) {
        val w = width.toFloat(); val h = height.toFloat()
        val s = Hud.dp(context, 1f)
        r.set(s / 2, s / 2, w - s / 2, h - s / 2)
        Hud.chamfer(path, r, cut)
        if (shaderFor != height) {
            val top = when (accent) { Hud.AMBER -> Color.argb(150, 60, 34, 6); Hud.RED -> Color.argb(150, 60, 12, 8); else -> Color.argb(158, 9, 44, 62) }
            val bottom = when (accent) { Hud.AMBER -> Color.argb(205, 18, 10, 2); Hud.RED -> Color.argb(205, 20, 4, 3); else -> Color.argb(200, 2, 14, 22) }
            fill.shader = LinearGradient(0f, 0f, 0f, h, top, bottom, Shader.TileMode.CLAMP)
            shaderFor = height
        }
        c.drawPath(path, fill)
        line.strokeWidth = s; line.color = Hud.alpha(accent, 0.28f)
        c.drawPath(path, line)
        // the lit corner
        line.color = Hud.alpha(accent, 0.95f); line.strokeWidth = s * 1.3f
        c.drawLine(r.left, r.top + cut, r.left + cut, r.top, line)
        // the notch, with a soft glow under it
        val nx = w - Hud.dp(context, 36f); val nw = Hud.dp(context, 26f)
        line.color = Hud.alpha(accent, 0.25f); line.strokeWidth = s * 5f
        c.drawLine(nx, 0f, nx + nw, 0f, line)
        line.color = accent; line.strokeWidth = s * 2f
        c.drawLine(nx, s, nx + nw, s, line)
        super.onDraw(c)
    }
}

/** A row helper: children side by side, vertically centred, folding when large text needs more room. */
fun hrow(context: Context, vararg views: View) = HudRow(context).apply {
    views.forEach { addView(it) }
}

/** Fills the remaining width of a row. */
fun spacer(context: Context) = View(context).apply { layoutParams = LinearLayout.LayoutParams(0, 1, 1f) }

/** A chamfered button: outline in the accent, label in tracked mono. [filled] for the primary action. */
class HudButton(context: Context, label: String, private val accent: Int = Hud.CYAN, private val filled: Boolean = false) :
    TextView(context) {
    private val path = Path()
    private val r = RectF()
    private val p = Paint(Paint.ANTI_ALIAS_FLAG)

    init {
        text = label.uppercase(); typeface = Hud.mono; textSize = 10.5f; letterSpacing = 0.3f; gravity = Gravity.CENTER
        setTextColor(if (filled) Hud.BG else accent)
        val pad = Hud.dpi(context, 14)
        setPadding(pad, Hud.dpi(context, 12), pad, Hud.dpi(context, 12))
        isClickable = true; isFocusable = true
        minimumHeight = Hud.dpi(context, 48); minimumWidth = Hud.dpi(context, 48)          // big enough for a thumb
    }

    // Wherever a button asks for small text or wide tracking, the reader's text size decides.
    override fun setTextSize(size: Float) = super.setTextSize(Hud.small(size))
    override fun setLetterSpacing(v: Float) = super.setLetterSpacing(Hud.track(v))

    override fun onDraw(c: Canvas) {
        val s = Hud.dp(context, 1f)
        r.set(s, s, width - s, height - s)
        Hud.chamfer(path, r, Hud.dp(context, 8f))
        val down = isPressed
        p.style = Paint.Style.FILL
        p.color = if (filled) (if (down) Hud.alpha(accent, 0.75f) else accent) else Hud.alpha(accent, if (down) 0.28f else 0.1f)
        c.drawPath(path, p)
        p.style = Paint.Style.STROKE; p.strokeWidth = s; p.color = Hud.alpha(accent, if (isEnabled) 0.9f else 0.3f)
        c.drawPath(path, p)
        super.onDraw(c)
    }

    override fun drawableStateChanged() { super.drawableStateChanged(); invalidate() }
    override fun getAccessibilityClassName(): CharSequence = "android.widget.Button"
}

/** A text field in a chamfered glass frame. */
class HudField(context: Context, hint: String) : EditText(context) {
    private val path = Path()
    private val r = RectF()
    private val p = Paint(Paint.ANTI_ALIAS_FLAG)

    init {
        this.hint = hint; setHintTextColor(Hud.FAINT); setTextColor(Hud.TEXT); textSize = 15f; typeface = Hud.regular
        background = null
        val pad = Hud.dpi(context, 14)
        setPadding(pad, Hud.dpi(context, 13), pad, Hud.dpi(context, 13))
        inputType = InputType.TYPE_CLASS_TEXT; imeOptions = EditorInfo.IME_ACTION_DONE
        minimumHeight = Hud.dpi(context, 48)
    }

    override fun onDraw(c: Canvas) {
        val s = Hud.dp(context, 1f)
        r.set(s, s, width - s, height - s)
        Hud.chamfer(path, r, Hud.dp(context, 8f))
        p.style = Paint.Style.FILL; p.color = Color.argb(150, 4, 22, 32); c.drawPath(path, p)
        p.style = Paint.Style.STROKE; p.strokeWidth = s; p.color = Hud.alpha(Hud.CYAN, if (isFocused) 0.75f else 0.25f)
        c.drawPath(path, p)
        super.onDraw(c)
    }

    /** A hint is one line and can't fold: when it is too long for the field it gets smaller instead of losing its end. */
    override fun onSizeChanged(w: Int, h: Int, ow: Int, oh: Int) { super.onSizeChanged(w, h, ow, oh); if (w != ow) post { fitHint() } }
    private fun fitHint() {
        val said = hint?.toString() ?: return
        val room = width - paddingLeft - paddingRight
        val need = paint.measureText(said)
        hint = if (room <= 0 || need <= room) said else android.text.SpannableString(said).apply {
            setSpan(android.text.style.RelativeSizeSpan((room / need * 0.98f).coerceAtLeast(0.5f)), 0, length, 0) }
    }
}

/**
 * Press and hold to confirm: a ring fills around a core while you hold, so nothing risky is ever one
 * accidental tap. Let go early and it drains back.
 */
class HoldButton(context: Context, private val accent: Int = Hud.AMBER, private val holdMs: Long = 1100L,
                 private val onDone: () -> Unit) : View(context) {
    private val p = Paint(Paint.ANTI_ALIAS_FLAG)
    private var progress = 0f
    private var done = false
    private var anim: ValueAnimator? = null
    private var spin = 0f

    init {
        isClickable = true; contentDescription = "Press and hold to confirm"
        // With a screen reader a finger can't hold: double-tap and hold does it, which is as deliberate.
        accessibilityDelegate = object : AccessibilityDelegate() {
            override fun onInitializeAccessibilityNodeInfo(host: View, info: android.view.accessibility.AccessibilityNodeInfo) {
                super.onInitializeAccessibilityNodeInfo(host, info)
                info.className = "android.widget.Button"
                info.addAction(android.view.accessibility.AccessibilityNodeInfo.AccessibilityAction(
                    android.view.accessibility.AccessibilityNodeInfo.ACTION_LONG_CLICK, "confirm"))
            }
            override fun performAccessibilityAction(host: View, action: Int, args: android.os.Bundle?): Boolean {
                if (action != android.view.accessibility.AccessibilityNodeInfo.ACTION_LONG_CLICK) return super.performAccessibilityAction(host, action, args)
                if (!done) { anim?.cancel(); progress = 1f; done = true; invalidate(); onDone() }
                return true
            }
        }
    }

    fun reset() { anim?.cancel(); progress = 0f; done = false; invalidate() }

    override fun onTouchEvent(e: MotionEvent): Boolean {
        if (done) return true
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> { run(1f, ((1f - progress) * holdMs).toLong()); performHaptic()
                parent?.requestDisallowInterceptTouchEvent(true); return true }   // a small slip must not scroll the page instead
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> { if (!done) run(0f, (progress * 300).toLong()); if (e.actionMasked == MotionEvent.ACTION_UP) performClick(); return true }
        }
        return true
    }

    override fun performClick(): Boolean = super.performClick()

    private fun performHaptic() { performHapticFeedback(android.view.HapticFeedbackConstants.CONTEXT_CLICK) }

    private fun run(to: Float, ms: Long) {
        anim?.cancel()
        anim = ValueAnimator.ofFloat(progress, to).setDuration(ms.coerceAtLeast(1)).apply {
            addUpdateListener { progress = it.animatedValue as Float; invalidate() }
            addListener(object : android.animation.AnimatorListenerAdapter() {
                override fun onAnimationEnd(a: android.animation.Animator) {
                    if (to == 1f && progress >= 1f && !done) {
                        done = true; performHapticFeedback(android.view.HapticFeedbackConstants.CONFIRM); invalidate(); onDone()
                    }
                }
            })
            start()
        }
    }

    override fun onDraw(c: Canvas) {
        val cx = width / 2f; val cy = height / 2f; val r = min(cx, cy) - Hud.dp(context, 4f)
        val col = if (done) Hud.GREEN else accent
        p.style = Paint.Style.STROKE; p.strokeWidth = Hud.dp(context, 3f)
        p.color = Hud.alpha(accent, 0.18f); c.drawCircle(cx, cy, r, p)
        p.color = Hud.alpha(col, 0.25f); p.strokeWidth = Hud.dp(context, 7f)
        c.drawArc(cx - r, cy - r, cx + r, cy + r, -90f, 360f * progress, false, p)
        p.color = col; p.strokeWidth = Hud.dp(context, 3f)
        c.drawArc(cx - r, cy - r, cx + r, cy + r, -90f, 360f * progress, false, p)
        val still = Access.still
        if (!still) spin += 0.02f
        p.style = Paint.Style.FILL; p.color = Hud.alpha(accent, 0.45f)
        val s = Hud.dp(context, 1f)
        for (i in 0 until 24) {
            val a = i / 24f * 2 * PI.toFloat() + spin
            c.drawRect(cx + cos(a) * r * 0.7f - s, cy + sin(a) * r * 0.7f - s, cx + cos(a) * r * 0.7f + s, cy + sin(a) * r * 0.7f + s, p)
        }
        p.color = col
        c.drawCircle(cx, cy, r * 0.25f + (if (progress in 0.01f..0.99f) r * 0.06f * sin(spin * 20) else 0f), p)
        if (isAttachedToWindow && !still) postInvalidateOnAnimation()
    }
}

/** Five slanted bars: the HUD's on/off switch. */
class HudToggle(context: Context, on: Boolean, private val onChange: (Boolean) -> Unit) : View(context) {
    var on = on
        set(v) { field = v; invalidate() }
    private val p = Paint(Paint.ANTI_ALIAS_FLAG)
    private val path = Path()

    init {
        isClickable = true
        setOnClickListener { this.on = !this.on; performHapticFeedback(android.view.HapticFeedbackConstants.CLOCK_TICK); onChange(this.on) }
        minimumWidth = Hud.dpi(context, 52); minimumHeight = Hud.dpi(context, 48)
    }

    override fun onInitializeAccessibilityNodeInfo(info: android.view.accessibility.AccessibilityNodeInfo) {
        super.onInitializeAccessibilityNodeInfo(info)
        info.className = "android.widget.Switch"; info.isCheckable = true
        @Suppress("DEPRECATION") info.isChecked = on
    }

    override fun onDraw(c: Canvas) {
        val bw = Hud.dp(context, 7f); val gap = Hud.dp(context, 2.5f); val h = Hud.dp(context, 13f); val skew = Hud.dp(context, 3f)
        val total = 5 * bw + 4 * gap
        val x0 = width - total - Hud.dp(context, 2f); val y0 = (height - h) / 2f
        for (j in 0 until 5) {
            val x = x0 + j * (bw + gap)
            path.reset(); path.moveTo(x + skew, y0); path.lineTo(x + bw + skew, y0); path.lineTo(x + bw, y0 + h); path.lineTo(x, y0 + h); path.close()
            p.style = Paint.Style.FILL
            p.color = if (on) Hud.alpha(Hud.CYAN, 0.35f + j * 0.15f) else Hud.alpha(Hud.CYAN, 0.1f)
            c.drawPath(path, p)
            if (!on) { p.style = Paint.Style.STROKE; p.strokeWidth = Hud.dp(context, 1f); p.color = Hud.alpha(Hud.FAINT, 0.9f); c.drawPath(path, p) }   // off is hollow, not hidden
        }
    }

    override fun onMeasure(w: Int, h: Int) = setMeasuredDimension(resolveSize(Hud.dpi(context, 52), w), resolveSize(Hud.dpi(context, 48), h))
}

/** Little helpers shared by the drawing views. */
internal object Geo {
    fun rot(x0: Float, y0: Float, z0: Float, ax: Float, ay: Float, out: FloatArray) {
        var c = cos(ay); var s = sin(ay)
        val x = x0 * c + z0 * s; var z = -x0 * s + z0 * c
        c = cos(ax); s = sin(ax)
        val y = y0 * c - z * s; z = y0 * s + z * c
        out[0] = x; out[1] = y; out[2] = z
    }

    /** Evenly spread points on a sphere (a Fibonacci lattice). */
    fun sphere(n: Int): FloatArray {
        val a = FloatArray(n * 3)
        for (i in 0 until n) {
            val y = 1 - 2 * (i + 0.5f) / n; val r = kotlin.math.sqrt(1 - y * y); val th = i * 2.39996f
            a[i * 3] = cos(th) * r; a[i * 3 + 1] = y; a[i * 3 + 2] = sin(th) * r
        }
        return a
    }

    val additive: BlendMode = BlendMode.PLUS
}
