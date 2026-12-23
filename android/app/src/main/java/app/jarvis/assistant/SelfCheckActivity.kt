package app.jarvis.assistant

import android.app.Activity
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.os.Build
import android.os.Bundle
import android.view.View
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Toast

/** The self-check's own page: opened from PROTOCOLS, or by saying "check yourself" ([SelfCheck.open]). */
class SelfCheckActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Hud.load(this)
        val shell = HudShell(this, withNav = false)
        shell.fitsSystemWindows = true
        shell.setScreen("SELF-CHECK", "What works on this phone", 0)
        val panel = SelfCheckPanel(this) { finish() }
        shell.content.addView(panel)
        setContentView(shell)
        panel.begin()
    }
}

/** Trying things, then a question at a time, then the list and the report to copy. */
class SelfCheckPanel(private val activity: Activity, private val close: () -> Unit = {}) : ScrollView(activity) {
    private val col = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
    private var list: Checklist? = null
    private var gone = false

    init {
        isVerticalScrollBarEnabled = false
        val side = Hud.dpi(activity, 16)
        col.setPadding(side, Hud.dpi(activity, 8), side, Hud.dpi(activity, 24))
        addView(col)
    }

    override fun onDetachedFromWindow() { gone = true; Announcer.stop(); super.onDetachedFromWindow() }

    fun begin() {
        list = null
        busy("Trying everything on this phone. You'll hear a short beep; please stay quiet for a moment.")
        work { val f = SelfCheck.probe(activity, onScreen = true); show(Checklist(f.rows, SelfCheck.questions(activity, f))) }
    }

    private fun work(body: () -> Unit) = Thread { try { body() } catch (e: Exception) { activity.runOnUiThread { if (!gone) list?.let { draw(it) } } } }.start()

    /** The next question, after what it is about has happened, or the result. */
    fun show(l: Checklist) {
        val q = l.question
        if (q != null) { activity.runOnUiThread { if (!gone) busy("One moment.") }; if (!gone) SelfCheck.before(activity, q.key) }
        activity.runOnUiThread { if (!gone) draw(l) }
    }

    private fun lp(top: Int, w: Int = LinearLayout.LayoutParams.MATCH_PARENT) = LinearLayout.LayoutParams(w, LinearLayout.LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(activity, top) }

    private fun busy(text: String) {
        col.removeAllViews()
        col.addView(HudPanel(activity).apply {
            addView(Hud.text(activity, text, 16f, Hud.TEXT).apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE })
        }, lp(8))
    }

    fun draw(l: Checklist) {
        list = l
        col.removeAllViews()
        val q = l.question
        if (q != null) question(l, q) else result(l)
        scrollTo(0, 0)
    }

    private fun question(l: Checklist, q: CheckQuestion) {
        val p = HudPanel(activity, Hud.AMBER)
        p.addView(Hud.label(activity, if (l.left == 1) "Last question" else "${l.left} questions left", Hud.AMBER))
        p.addView(Hud.text(activity, q.text, 19f, Hud.TEXT).apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }, lp(12))
        val answers = hrow(activity)
        listOf("Yes" to "yes", "No" to "no", "Skip" to "skip").forEachIndexed { i, (label, a) ->
            answers.addView(HudButton(activity, label, Hud.AMBER, filled = i == 0).apply { minimumHeight = Hud.dpi(activity, 48); setOnClickListener { answer(l, q, a) } },
                LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { if (i > 0) marginStart = Hud.dpi(activity, 8) })
        }
        p.addView(answers, lp(18))
        if (q.key in setOf("beep", "voice", "note")) p.addView(HudButton(activity, "Do it again").apply { setOnClickListener { work { show(l) } } }, lp(10, LinearLayout.LayoutParams.WRAP_CONTENT))
        col.addView(p, lp(8))
    }

    private fun answer(l: Checklist, q: CheckQuestion, a: String) {
        if (l.question !== q) return                        // pressed twice
        if (q.key == "ac" && a == "yes") { busy("Sending."); work { SelfCheck.sendAc(activity, l); show(l) }; return }
        l.answer(a)
        work { show(l) }
    }

    private fun result(l: Checklist) {
        val head = HudPanel(activity)
        head.addView(Hud.text(activity, l.headline(), 18f, Hud.TEXT).apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE })
        head.addView(HudButton(activity, "Copy the report", filled = true).apply { setOnClickListener { copy(l) } }, lp(14))
        head.addView(Hud.label(activity, "The report has no names, keys or addresses in it", Hud.FAINT, 8f), lp(6))
        val more = hrow(activity, HudButton(activity, "Check again").apply { setOnClickListener { begin() } }, spacer(activity), HudButton(activity, "Close").apply { setOnClickListener { close() } })
        head.addView(more, lp(10))
        col.addView(head, lp(8))
        for ((status, title) in Checklist.HEADS) {
            val rows = l.rows.filter { it.status == status }
            if (rows.isEmpty()) continue
            val colour = when (status) { CheckRow.BROKEN -> Hud.RED; CheckRow.LOOK -> Hud.AMBER; CheckRow.WORKS -> Hud.GREEN; else -> Hud.DIM }
            val p = HudPanel(activity, colour)
            p.addView(Hud.label(activity, "$title · ${rows.size}", colour))
            rows.forEach { r -> p.addView(LinearLayout(activity).apply {
                orientation = LinearLayout.VERTICAL
                addView(Hud.text(activity, r.name, 14f, Hud.TEXT))
                if (r.share.isNotEmpty()) addView(Hud.text(activity, r.share.replaceFirstChar { it.uppercase() }, 12f, Hud.SOFT))
                if (r.fix.isNotEmpty() && status != CheckRow.WORKS) addView(Hud.text(activity, r.fix, 12f, colour))
                isFocusable = true                              // one stop for a screen reader
            }, lp(10)) }
            col.addView(p, lp(10))
        }
    }

    private fun copy(l: Checklist) {
        activity.getSystemService(ClipboardManager::class.java)?.setPrimaryClip(ClipData.newPlainText("Jarvis self-check", l.report(SelfCheck.version, Build.VERSION.RELEASE)))
        if (Build.VERSION.SDK_INT < 33) Toast.makeText(activity, "Copied", Toast.LENGTH_SHORT).show()     // newer ones say so themselves
    }
}
