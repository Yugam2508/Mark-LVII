package app.jarvis.assistant

import android.content.Context
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.accessibility.AccessibilityManager
import android.view.accessibility.AccessibilityNodeInfo
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import kotlin.math.max
import kotlin.math.min

/**
 * What the HUD does for the phone's own accessibility settings: large system text, a screen reader, and
 * "remove animations". The look stays; rows fold, drawn views speak, and moving parts stand still.
 */
object Access {
    /** Animations are switched off in Android's settings: nothing should drift, spin or sweep. */
    val still: Boolean get() = !android.animation.ValueAnimator.areAnimatorsEnabled()

    /** A screen reader is on: text must not scramble its way in, or it would be read out scrambled. */
    fun reader(c: Context): Boolean = c.getSystemService(AccessibilityManager::class.java)?.isTouchExplorationEnabled == true

    fun scale(c: Context): Float = c.resources.configuration.fontScale

    /** A drawn view that only decorates. */
    fun <T : View> mute(v: T): T = v.apply { importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO }

    /** Says what a tap does: "double-tap to [verb]". */
    fun verb(v: View, verb: String) {
        v.accessibilityDelegate = object : View.AccessibilityDelegate() {
            override fun onInitializeAccessibilityNodeInfo(host: View, info: AccessibilityNodeInfo) {
                super.onInitializeAccessibilityNodeInfo(host, info)
                info.addAction(AccessibilityNodeInfo.AccessibilityAction(AccessibilityNodeInfo.ACTION_CLICK, verb))
            }
        }
    }

    /** A whole row that works as one switch, so it is one stop for a screen reader and one big target. */
    fun switchRow(row: View, sw: HudToggle) {
        row.setOnClickListener { sw.performClick() }
        row.minimumHeight = Hud.dpi(row.context, 48)
        sw.layoutParams = LinearLayout.LayoutParams(Hud.dpi(row.context, 52), Hud.dpi(row.context, 32))
        sw.isClickable = false                                  // a touch on it reaches the row
        mute(sw)
        row.accessibilityDelegate = object : View.AccessibilityDelegate() {
            override fun onInitializeAccessibilityNodeInfo(host: View, info: AccessibilityNodeInfo) {
                super.onInitializeAccessibilityNodeInfo(host, info)
                info.className = "android.widget.Switch"; info.isCheckable = true
                @Suppress("DEPRECATION") info.isChecked = sw.on
            }
        }
    }

    /** The width [v] needs so that no word in it is broken. */
    fun widestWord(v: View): Int = when {
        v.visibility == View.GONE -> 0
        v is EditText -> Hud.dpi(v.context, 140)
        v is TextView -> v.paddingLeft + v.paddingRight + (v.text.split(' ', '\n').maxOfOrNull { v.paint.measureText(it) } ?: 0f).toInt() + 2
        v is ViewGroup -> v.paddingLeft + v.paddingRight + (0 until v.childCount).maxOfOrNull { widestWord(v.getChildAt(it)) }.let { it ?: 0 }
        else -> v.measuredWidth
    }
}

/** How a row of things folds when it is too wide. Plain numbers, so it can be tested. */
object RowRules {
    /** [natural] is the width it would like, [least] what it can live with, [weight] its share of what is left over. */
    class Item(val natural: Int, val least: Int, val weight: Float = 0f, val spacer: Boolean = false)

    /** Does everything fit side by side, the way a normal row shares out its width? */
    fun fits(items: List<Item>, width: Int): Boolean {
        val left = width - items.filter { it.weight <= 0f }.sumOf { it.natural }
        if (left < 0) return false
        val total = items.sumOf { it.weight.toDouble() }
        return items.none { it.weight > 0f && !it.spacer && left * it.weight / total < it.least }
    }

    /** The items on each line, by index. Spacers stay on the line they were on; no line is made only of them. */
    fun fold(items: List<Item>, width: Int, gap: Int): List<List<Int>> {
        val lines = ArrayList<MutableList<Int>>()
        var used = 0
        items.forEachIndexed { i, it ->
            if (it.spacer) { lines.lastOrNull()?.add(i); return@forEachIndexed }
            val need = min(it.least, width)
            val line = lines.lastOrNull()
            if (line == null || used + gap + need > width) { lines += mutableListOf(i); used = need }
            else { line += i; used += gap + need }
        }
        return lines
    }

    /** Buttons that share a row equally look best in even lines: four become two and two, not three and one. */
    fun even(items: List<Item>, width: Int, gap: Int): List<List<Int>> {
        val lines = fold(items, width, gap)
        for (count in lines.size..items.size) {
            val rows = items.indices.chunked((items.size + count - 1) / count)
            if (rows.all { r -> r.maxOf { items[it].least } * r.size + gap * (r.size - 1) <= width }) return rows
        }
        return lines
    }
}

/**
 * A row that folds onto more lines when large text no longer fits side by side, instead of cutting words or
 * pushing the last button off the screen. While everything fits it is a plain horizontal [LinearLayout].
 * An [extra] view (a page number, a sequence number) is left out rather than given a line of its own.
 */
class HudRow(context: Context) : LinearLayout(context) {
    var extra: View? = null
    private var folded: List<List<View>>? = null
    private val gap = Hud.dpi(context, 8)

    init { orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }

    private fun isSpacer(v: View) = v.javaClass == View::class.java && v.background == null

    override fun onMeasure(widthSpec: Int, heightSpec: Int) {
        folded = null
        if (MeasureSpec.getMode(widthSpec) == MeasureSpec.UNSPECIFIED) return super.onMeasure(widthSpec, heightSpec)
        extra?.visibility = VISIBLE
        val width = MeasureSpec.getSize(widthSpec) - paddingLeft - paddingRight
        val free = MeasureSpec.makeMeasureSpec(0, MeasureSpec.UNSPECIFIED)
        fun shown() = (0 until childCount).map { getChildAt(it) }.filter { it.visibility != GONE }
        fun item(v: View, margins: Boolean = true): RowRules.Item {
            val lp = v.layoutParams as LayoutParams
            val side = if (margins) lp.leftMargin + lp.rightMargin else 0
            if (isSpacer(v)) return RowRules.Item(max(lp.width, 0) + side, 0, lp.weight, spacer = true)
            v.measure(if (lp.width > 0) MeasureSpec.makeMeasureSpec(lp.width, MeasureSpec.EXACTLY) else free, free)
            val natural = v.measuredWidth + side
            val least = when {
                lp.weight <= 0f || v is HudButton -> natural
                v is EditText -> Access.widestWord(v) + side
                else -> max(Access.widestWord(v) + side, min(natural, width / 2))     // a column of words needs room to read
            }
            return RowRules.Item(natural, least, lp.weight)
        }
        var views = shown()
        var items = views.map { item(it) }
        if (!RowRules.fits(items, width) && extra != null) {
            extra?.visibility = GONE
            views = shown(); items = views.map { item(it) }
        }
        if (RowRules.fits(items, width)) return super.onMeasure(widthSpec, heightSpec)

        // On more than one line the gap does what the margins did, so that every line starts at the edge.
        items = views.map { item(it, margins = false) }
        val alike = views.all { it is HudButton && (it.layoutParams as LayoutParams).weight > 0f }
        val lines = if (alike) RowRules.even(items, width, gap) else RowRules.fold(items, width, gap)
        var h = paddingTop + paddingBottom + gap * (lines.size - 1)
        for (line in lines) {
            val real = line.filter { !items[it].spacer }
            val left = width - gap * (real.size - 1) - real.sumOf { min(items[it].least, width) }
            val share = real.sumOf { items[it].weight.toDouble() }
            for (i in real) {
                val lp = views[i].layoutParams as LayoutParams
                val more = if (items[i].weight > 0f) (max(left, 0) * items[i].weight / share).toInt() else 0
                val w = if (alike) (width - gap * (real.size - 1)) / real.size else min(items[i].least, width) + more
                views[i].measure(MeasureSpec.makeMeasureSpec(w, MeasureSpec.EXACTLY),
                    if (lp.height > 0) MeasureSpec.makeMeasureSpec(lp.height, MeasureSpec.EXACTLY) else free)
            }
            h += real.maxOf { views[it].measuredHeight }
        }
        folded = lines.map { l -> l.map { views[it] } }
        setMeasuredDimension(MeasureSpec.getSize(widthSpec), h)
    }

    override fun onLayout(changed: Boolean, l: Int, t: Int, r: Int, b: Int) {
        val lines = folded ?: return super.onLayout(changed, l, t, r, b)
        var y = paddingTop
        for (line in lines) {
            val real = line.filter { !isSpacer(it) }
            val used = real.sumOf { it.measuredWidth } + gap * (real.size - 1)
            val springs = line.count { isSpacer(it) && (it.layoutParams as LayoutParams).weight > 0f && it !== line.last() }
            val push = if (springs > 0) max(0, r - l - paddingLeft - paddingRight - used) / springs else 0
            val lineH = real.maxOf { it.measuredHeight }
            var x = paddingLeft
            for (v in line) {
                val lp = v.layoutParams as LayoutParams
                if (isSpacer(v)) { v.layout(x, y, x, y); if (lp.weight > 0f && v !== line.last()) x += push; continue }
                val top = if (gravity and Gravity.VERTICAL_GRAVITY_MASK == Gravity.TOP) y else y + (lineH - v.measuredHeight) / 2
                v.layout(x, top, x + v.measuredWidth, top + v.measuredHeight)
                x += v.measuredWidth + gap
            }
            y += lineH + gap
        }
    }
}
