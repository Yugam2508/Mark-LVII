package app.jarvis.assistant

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/**
 * The interpreter's screen, for a phone lying between two people: the far half is upside down, so each reads their own
 * side the right way up, in their own language where the letters tell the two apart. Before it runs, this is where the
 * other person's language is chosen; with a PC linked the choice goes to the PC, which then does the interpreting.
 */
class InterpreterActivity : Activity() {
    private var theirs: LinearLayout? = null
    private var mine: LinearLayout? = null
    private var shownFor = ""
    private val changed: () -> Unit = { draw() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Hud.load(this)
        window.statusBarColor = Hud.BG; window.navigationBarColor = Hud.BG
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        build()
    }

    override fun onNewIntent(intent: Intent) { super.onNewIntent(intent); setIntent(intent); build() }
    override fun onStart() { super.onStart(); Interpreter.listeners += changed; if ((mine != null) != Interpreter.active) build() else draw() }
    override fun onStop() { Interpreter.listeners -= changed; super.onStop() }

    private fun build() { if (Interpreter.active) talking() else choosing() }

    private fun column() = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL; setBackgroundColor(Hud.BG)
        val p = Hud.dpi(this@InterpreterActivity, 16); setPadding(p, p, p, p)
    }

    /** The bars of the system replace the padding of what they push aside, so that is a frame of its own. */
    private fun show(page: View) = setContentView(FrameLayout(this).apply { setBackgroundColor(Hud.BG); fitsSystemWindows = true; addView(page) })

    private fun wide(top: Int = 0) = LinearLayout.LayoutParams(-1, -2).apply { topMargin = Hud.dpi(this@InterpreterActivity, top) }

    // ── choosing a language ──────────────────────────────────────────────────

    private fun choosing() {
        mine = null; theirs = null
        val col = column()
        col.addView(Hud.heading(this, "INTERPRETER"))
        val note = Hud.text(this, "Which language does the other person speak? Jarvis then says everything in the other language, both ways, until you say stop.", 14f, Hud.SOFT)
        col.addView(note, wide(8))
        val list = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val before = Interpreter.recent(this)
        (before + InterpreterRules.LANGUAGES.filter { it != "English" && it !in before }).forEachIndexed { i, name ->
            list.addView(HudButton(this, name, Hud.CYAN, filled = i == 0 && before.isNotEmpty()).apply {
                contentDescription = "Interpret between English and $name"
                setOnClickListener { begin(name, note) }
            }, wide(8))
        }
        col.addView(ScrollView(this).apply { addView(list) }, LinearLayout.LayoutParams(-1, 0, 1f).apply { topMargin = Hud.dpi(this@InterpreterActivity, 8) })
        show(col)
    }

    private fun begin(name: String, note: TextView) {
        if (!Solo.active(this)) {
            if (Hub.send("Interpret between English and $name")) finish()
            else note.text = "Your PC isn't reachable. With a Gemini key in PROTOCOLS, this phone can interpret by itself."
            return
        }
        val r = Interpreter.start(this, "English", name)
        if (r.ok) build() else { note.text = r.text; note.setTextColor(Hud.AMBER) }
    }

    // ── while it runs ────────────────────────────────────────────────────────

    private fun talking() {
        val col = column()
        val far = half(); val near = half()
        val lp = { LinearLayout.LayoutParams(-1, 0, 1f) }
        (far.parent as View).rotation = 180f
        col.addView(far.parent as View, lp())
        val names = Hud.label(this, "${Interpreter.a} ⇄ ${Interpreter.b}", Hud.ICE, 11f)
        val stop = HudButton(this, "Stop", Hud.RED, filled = true).apply { contentDescription = "Stop interpreting"; setOnClickListener { Interpreter.stop() } }
        col.addView(hrow(this, names, spacer(this), stop), wide(8).apply { bottomMargin = Hud.dpi(this@InterpreterActivity, 8) })
        col.addView(near.parent as View, lp())
        theirs = far; mine = near; shownFor = "${Interpreter.a} ${Interpreter.b}"
        show(col)
        draw()
    }

    private fun half(): LinearLayout = LinearLayout(this).also { l ->
        l.orientation = LinearLayout.VERTICAL
        ScrollView(this).apply { isVerticalScrollBarEnabled = false; addView(l) }
    }

    private fun draw() {
        val far = theirs; val near = mine
        if (!Interpreter.active) { if (near != null) finish(); return }
        if (far == null || near == null) { build(); return }
        val a = Interpreter.a; val b = Interpreter.b
        if (shownFor != "$a $b") { build(); return }
        val lines = Interpreter.shown().take(8).map { InterpreterRules.halves(it.said, it.translated, a, b) }
        fill(near, lines.map { it.first }, "Listening to both of you. Say “stop” to end.")
        fill(far, lines.map { it.second }, b)
    }

    private fun fill(half: LinearLayout, lines: List<String>, empty: String) {
        val show = lines.filter { it.isNotBlank() }.ifEmpty { listOf(empty) }
        while (half.childCount > show.size) half.removeViewAt(half.childCount - 1)
        while (half.childCount < show.size) half.addView(Hud.text(this, "", 18f).apply { gravity = Gravity.START }, wide(if (half.childCount == 0) 0 else 14))
        show.forEachIndexed { i, s ->
            (half.getChildAt(i) as TextView).apply {
                textSize = if (i == 0) 28f else 18f
                setTextColor(if (i == 0) Hud.TEXT else Hud.SOFT)
                if (text.toString() != s) text = s
            }
        }
        (half.parent as ScrollView).scrollTo(0, 0)
    }

    companion object {
        fun open(c: Context) = try { c.startActivity(Intent(c, InterpreterActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)) } catch (e: Exception) { }

        /** Android lets an app open a page only while one of its own is on the screen. Otherwise the voice does without. */
        fun show(c: Context) { if (MainActivity.visible || AskActivity.open) open(c) }
    }
}
