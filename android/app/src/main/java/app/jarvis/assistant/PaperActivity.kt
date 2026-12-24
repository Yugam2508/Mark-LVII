package app.jarvis.assistant

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.MediaStore
import android.text.InputType
import android.view.View
import android.widget.HorizontalScrollView
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.io.File

/** A practice paper on screen ([Papers]): its pages, the clock, handing in, the marks, and the old ones. */
class PaperActivity : Activity() {
    private lateinit var shell: HudShell
    private lateinit var col: LinearLayout
    private lateinit var scroll: ScrollView
    private val main = Handler(Looper.getMainLooper())
    private var seen = -1
    private var clock: TextView? = null
    private var at = 0                                       // the page of the paper on screen
    private var wide = false
    private var hinting = false
    private var hint = ""
    private var asking = false
    private var typing = false
    private val fields = LinkedHashMap<String, HudField>()
    private var old: Papers.Old? = null
    private var opened = ""                                  // the question of an old paper that is unfolded
    private var kind = "paper"                               // what the camera or the file picker is for
    private var closed = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Hud.load(this)
        kind = savedInstanceState?.getString("kind") ?: "paper"; typing = savedInstanceState?.getBoolean("typing") ?: false
        shell = HudShell(this, withNav = false)
        shell.setScreen("PRACTICE PAPER", "Sit one against the clock", 0)
        val side = Hud.dpi(this, 16)
        col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(side, Hud.dpi(context, 4), side, Hud.dpi(context, 16)) }
        scroll = ScrollView(this).apply { isVerticalScrollBarEnabled = false; isFillViewport = true; addView(col) }
        shell.content.addView(scroll)
        setContentView(shell)
        shell.fitsSystemWindows = true
    }

    override fun onSaveInstanceState(out: Bundle) { super.onSaveInstanceState(out); out.putString("kind", kind); out.putBoolean("typing", typing) }

    override fun onResume() { super.onResume(); shell.setLink(Hub.connected); seen = -1; main.post(tick) }
    override fun onPause() { main.removeCallbacks(tick); saveTyped(); super.onPause() }
    override fun onDestroy() { closed = true; super.onDestroy() }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() { if (old != null) { old = null; opened = ""; draw() } else @Suppress("DEPRECATION") super.onBackPressed() }

    /** The clock, and whatever work in the background changed. */
    private val tick = object : Runnable {
        override fun run() {
            val c = this@PaperActivity
            if (Papers.last.isNotEmpty()) { old = Papers.olds(c).firstOrNull { it.id == Papers.last }; Papers.last = ""; opened = ""; typing = false; scroll.scrollTo(0, 0) }
            if (seen != Papers.version) draw()
            Papers.current(c)?.takeIf { it.stage == Papers.Stage.RUNNING }?.let { s -> val left = s.left(Papers.now()); clock?.let { it.text = PaperRules.clock(left); it.setTextColor(if (left <= 0) Hud.RED else if (left < 5 * 60_000) Hud.AMBER else Hud.TEXT) } }
            main.postDelayed(this, 500)
        }
    }

    private fun below(top: Int) = LinearLayout.LayoutParams(-1, -2).apply { topMargin = Hud.dpi(this@PaperActivity, top) }
    private fun add(v: View, top: Int = 8) = col.addView(v, below(top))
    private fun say(text: String, size: Float = 15f, colour: Int = Hud.SOFT, top: Int = 8) = add(Hud.text(this, text, size, colour), top)
    private fun button(text: String, accent: Int = Hud.CYAN, filled: Boolean = false, press: () -> Unit) = HudButton(this, text, accent, filled).apply { setOnClickListener { press() } }

    /** A button that has to be pressed twice. */
    private fun sure(text: String, press: () -> Unit): HudButton {
        var again = false
        return HudButton(this, text, Hud.RED).apply { setOnClickListener { if (again) press() else { again = true; this.text = "TAP AGAIN"; postDelayed({ again = false; this.text = text.uppercase() }, 3000) } } }
    }

    private fun draw() {
        saveTyped(); seen = Papers.version
        col.removeAllViews(); clock = null; fields.clear()
        val s = Papers.current(this)
        old?.let { marked(it); return }
        if (Papers.trouble.isNotEmpty()) say(Papers.trouble, 15f, Hud.AMBER)
        if (Papers.busy.isNotEmpty()) {
            say(Papers.busy + "…", 18f, Hud.TEXT, 20)
            if (s?.stage == Papers.Stage.DONE) say("This takes a minute or two. You can leave this page; the marks will be here.")
            if (s?.stage != Papers.Stage.RUNNING) return
        }
        when (s?.stage) {
            null, Papers.Stage.NEW -> gather(s)
            Papers.Stage.READY -> ready(s)
            Papers.Stage.RUNNING -> sit(s)
            Papers.Stage.DONE -> handIn(s)
        }
    }

    // ── getting it in ────────────────────────────────────────────────────────

    private fun gather(s: Papers.Sitting?) {
        if (!Prefs(this).hasKey) say("This needs your Gemini key: PROTOCOLS, Phone brain.", 15f, Hud.AMBER)
        val n = Papers.pages(this, "paper").size
        source("paper", "The paper", if (n == 0) "Take a photo of each page, or choose a PDF or pictures." else "$n page${if (n == 1) "" else "s"}")
        if (n > 0) {
            scheme()
            add(button("Read it", filled = true) { Papers.read(this) }, 14)
        }
        if (s != null) add(sure("Start over") { Papers.drop(this) }, 10)
        val olds = Papers.olds(this)
        if (olds.isEmpty()) return
        add(Hud.label(this, "Marked papers", Hud.DIM, 9f), 26)
        olds.forEach { o ->
            val t = o.total
            val p = HudPanel(this)
            p.addView(Hud.text(this, o.paper.title, 16f))
            p.addView(Hud.text(this, "${PaperRules.n(t.got)} of ${PaperRules.n(t.of)} · ${o.date}", 14f, Hud.SOFT), below(4))
            p.addView(hrow(this, button("Go through it") { old = o; opened = ""; scroll.scrollTo(0, 0); draw() }.apply { contentDescription = "Go through ${o.paper.title}" }, spacer(this),
                sure("Delete") { Papers.remove(this, o.id) }.apply { contentDescription = "Delete ${o.paper.title}" }), below(8))
            add(p, 10)
        }
        say("Kept on this phone only, until you delete them.", 12f)
    }

    private fun scheme() {
        val m = Papers.pages(this, "scheme").size
        source("scheme", "Mark scheme, if you have one", if (m == 0 && !Papers.current(this)?.paper?.schemePages.isNullOrEmpty()) "The answers in the paper's own file are used, unless you add another one." else if (m == 0) "Without one the marking is Jarvis's own. It is read only after you hand in." else "$m page${if (m == 1) "" else "s"}, read only after you hand in")
    }

    private fun source(what: String, title: String, line: String) {
        val p = HudPanel(this)
        p.addView(Hud.label(this, title, Hud.DIM, 9f)); p.addView(Hud.text(this, line, 14f, Hud.SOFT), below(6))
        p.addView(hrow(this, button("Take a photo") { kind = what; shoot() }.apply { contentDescription = "Take a photo: $title" }, spacer(this), button("Choose files") { kind = what; pick() }.apply { contentDescription = "Choose files: $title" }), below(10))
        if (Papers.pages(this, what).isNotEmpty()) p.addView(button("Remove the last page", Hud.RED) { Papers.removeLast(this, what) }, below(8))
        add(p, 12)
    }

    private fun shoot() {
        saveTyped()
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) { requestPermissions(arrayOf(Manifest.permission.CAMERA), CAMERA); return }
        try {
            PaperShot.file(this).delete()
            startActivityForResult(Intent(MediaStore.ACTION_IMAGE_CAPTURE).putExtra(MediaStore.EXTRA_OUTPUT, PaperShot.uri).addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION or Intent.FLAG_GRANT_READ_URI_PERMISSION), CAMERA)
        } catch (e: Exception) { Papers.trouble = "This phone has no camera app that can do that. Choose pictures instead."; draw() }
    }

    private fun pick() {
        saveTyped()
        try {
            startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).setType("*/*").addCategory(Intent.CATEGORY_OPENABLE).putExtra(Intent.EXTRA_MIME_TYPES, arrayOf("application/pdf", "image/*")).putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true), FILES)
        } catch (e: Exception) { Papers.trouble = "This phone has no file picker."; draw() }
    }

    override fun onRequestPermissionsResult(code: Int, permissions: Array<out String>, granted: IntArray) {
        if (granted.firstOrNull() == PackageManager.PERMISSION_GRANTED) shoot() else { Papers.trouble = "Taking photos needs the camera permission. You can choose pictures instead."; draw() }
    }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(code: Int, result: Int, data: Intent?) {
        if (result != RESULT_OK) return
        val uris: List<Uri> = if (code == CAMERA) listOfNotNull(PaperShot.uri.takeIf { PaperShot.file(this).length() > 0 })
            else data?.clipData?.let { clip -> (0 until clip.itemCount).mapNotNull { clip.getItemAt(it).uri } } ?: listOfNotNull(data?.data)
        Papers.add(this, kind, uris)
    }

    // ── before and during ────────────────────────────────────────────────────

    private fun ready(s: Papers.Sitting) {
        val p = s.paper ?: return
        say(p.title, 20f, Hud.TEXT)
        say("${p.questions.size} questions, ${PaperRules.n(p.total)} marks" + if (p.subject.isEmpty()) "" else " · ${p.subject}")
        p.optional.forEach { o -> say("Answer any ${o.pick} of questions ${o.from.joinToString(", ") { PaperRules.label(it) }}.") }
        PaperRules.warnings(p).forEach { say(it, 14f, Hud.AMBER) }
        add(hrow(this, Hud.text(this, "${s.minutes} minutes", 18f), spacer(this), button("−5") { Papers.setMinutes(this, s.minutes - 5) }.apply { contentDescription = "5 minutes less" }, button("+5") { Papers.setMinutes(this, s.minutes + 5) }.apply { contentDescription = "5 minutes more" }), 16)
        if (p.minutes == 0) say("No time is printed, so this is a guess from the marks.", 13f)
        add(button("Start the clock", filled = true) { at = 0; hint = ""; Papers.begin(this) }, 14)
        add(button("I have already done it") { Papers.handIn(this) }, 8)
        scheme()
        add(sure("Put it away") { Papers.drop(this) }, 12)
    }

    private fun sit(s: Papers.Sitting) {
        clock = Hud.text(this, PaperRules.clock(s.left(Papers.now())), 40f, Hud.TEXT, Hud.light).also { add(it, 0) }
        if (s.pausedAt > 0) { say("Paused", 16f, Hud.AMBER); add(button("Go on", filled = true) { Papers.pause(this, false) }, 10) }     // the questions stay hidden while the clock stands
        else {
            add(hrow(this, button("Hand in", filled = true) { Papers.handIn(this) }, spacer(this), button("Pause") { Papers.pause(this, true) }, button("Hint") { hinting = !hinting; hint = ""; draw() }), 8)
            if (hinting) hints(s)
            paper()
        }
        add(sure("Put it away unmarked") { Papers.drop(this) }, 24)
    }

    private fun hints(s: Papers.Sitting) {
        if (asking) { say("Looking for a nudge…"); return }
        if (hint.isNotEmpty()) say(hint, 16f, Hud.TEXT)
        say("A hint for which question? It is noted next to the mark.", 13f)
        s.paper!!.questions.chunked(5).forEach { row -> add(hrow(this, *row.map { q -> button(q.label) { ask(q.id) }.apply { contentDescription = "A hint for question ${q.label}" } as View }.toTypedArray()), 6) }
    }

    private fun ask(id: String) {
        asking = true; draw()
        Solo.background {
            hint = try { "${PaperRules.label(id)}: ${Papers.hint(this, id)}" } catch (e: Papers.Trouble) { e.message.orEmpty() } catch (e: Exception) { "That didn't work." }
            runOnUiThread { asking = false; if (!closed) draw() }
        }
    }

    /** One page at a time: forty at once wouldn't fit in the phone's memory. A tap makes it twice as large. */
    private fun paper() {
        val files = Papers.shown(this)
        if (files.isEmpty()) return
        at = at.coerceIn(files.indices)
        val b = try { BitmapFactory.decodeFile(files[at].path) } catch (e: Throwable) { null }
        val w = resources.displayMetrics.widthPixels - Hud.dpi(this, 32)
        if (b != null) {
            val v = ImageView(this).apply { setImageBitmap(b); scaleType = ImageView.ScaleType.FIT_XY; contentDescription = "Page ${at + 1} of the paper. Tap to make it ${if (wide) "smaller" else "larger"}"; setOnClickListener { wide = !wide; draw() } }
            val shownW = if (wide) w * 2 else w
            // The scroller lets its own child be as wide as it likes, so the size is set one level down.
            add(HorizontalScrollView(this).apply { addView(LinearLayout(context).apply { addView(v, LinearLayout.LayoutParams(shownW, (shownW.toLong() * b.height / b.width).toInt())) }) }, 14)
        }
        fun turn(by: Int) { at += by; draw() }
        add(hrow(this, *listOfNotNull(if (at > 0) button("Back") { turn(-1) } else null, spacer(this), Hud.text(this, "Page ${at + 1} of ${files.size}", 13f, Hud.SOFT), spacer(this), if (at < files.size - 1) button("Next") { turn(1) } else null).toTypedArray()), 8)
    }

    // ── handing in ───────────────────────────────────────────────────────────

    private fun handIn(s: Papers.Sitting) {
        val p = s.paper ?: return
        say(p.title, 20f, Hud.TEXT)
        if (s.began > 0) { val over = -s.left(Papers.now()); say("${Math.round(s.used(Papers.now()) / 60_000.0)} minutes" + if (over > 60_000) ", ${Math.round(over / 60_000.0)} over" else "") }
        val n = Papers.pages(this, "work").size
        source("work", "What you wrote", if (n == 0) "A photo of each page, with the question numbers on it." else "$n page${if (n == 1) "" else "s"}")
        if (!typing && s.typed.isEmpty()) add(button("Type answers instead") { typing = true; draw() }, 10)
        else {
            typing = true
            p.questions.forEach { q ->
                add(Hud.label(this, "${q.label} · ${PaperRules.n(q.marks)} mark${if (q.marks == 1.0) "" else "s"}", Hud.DIM, 9f), 14)
                add(HudField(this, "One step per line").apply { inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                    contentDescription = "Your answer to question ${q.label}"; setText(s.typed[q.id].orEmpty()); fields[q.id] = this }, 4)
            }
        }
        scheme()
        add(button("Mark it", filled = true) { saveTyped(); Papers.mark(this) }, 16)
        add(sure("Put it away unmarked") { Papers.drop(this) }, 12)
    }

    private fun saveTyped() { if (fields.isNotEmpty()) Papers.type(this, fields.mapValues { it.value.text.toString().trim() }) }

    // ── the marks ────────────────────────────────────────────────────────────

    private fun marked(o: Papers.Old) {
        val t = o.total
        say(o.paper.title, 18f, Hud.TEXT)
        add(Hud.heading(this, "${PaperRules.n(t.got)} OF ${PaperRules.n(t.of)}").apply { textSize = 24f }, 10)
        if (t.span.isNotEmpty()) say("Somewhere from ${t.span}: some marks could go either way.", 14f, Hud.AMBER)
        say((if (o.scheme) "Marked with the mark scheme." else "Jarvis's own marking, without a mark scheme.") + " The steps weren't checked by calculation, as they are on the PC." + if (o.used >= 0) " ${o.used} of ${o.minutes} minutes." else "", 13f)
        val weak = o.weak(); if (weak.isNotEmpty()) say("To go over again: ${weak.joinToString(", ")}", 15f, Hud.TEXT, 12)
        val counted = PaperRules.counted(o.paper, o.results)
        o.paper.questions.forEach { q ->
            val r = o.results.getValue(q.id); val open = opened == q.id
            val p = HudPanel(this, if (r.got >= r.marks) Hud.GREEN else if (r.low != r.high) Hud.AMBER else Hud.CYAN)
            p.addView(hrow(this, Hud.text(this, "${q.label}   ${PaperRules.n(r.got)} of ${PaperRules.n(r.marks)}", 17f), spacer(this), button(if (open) "Close" else "Look") { opened = if (open) "" else q.id; draw() }.apply { contentDescription = "${if (open) "Close" else "Look at"} question ${q.label}" }))
            fun line(s: String, colour: Int = Hud.SOFT, top: Int = 6) = p.addView(Hud.text(this, s, 14f, colour), below(top))
            when (r.status) { "blank" -> line("No answer found"); "unmarked" -> line("I couldn't mark this one", Hud.AMBER) }
            if (q.id !in counted) line("Not counted: enough others were answered")
            if (r.comment.isNotEmpty()) line(r.comment)
            r.doubts().forEach { line("Not sure of $it", Hud.AMBER) }
            o.hints[q.id]?.let { line(if (it == 1) "With a hint" else "With $it hints") }
            if (open) {
                line(q.text, Hud.TEXT, 12)
                val mine = o.answers[q.id].orEmpty(); if (mine.isNotEmpty()) line("You wrote:\n" + mine.mapIndexed { i, s -> "${i + 1}. $s" }.joinToString("\n"), top = 10)
                r.points.forEach { line("${if (it.earned) "✓" else "✗"} ${PaperRules.n(it.marks)}  ${it.what}" + (if (it.line > 0) " (line ${it.line})" else ""), if (it.earned) Hud.GREEN else Hud.RED) }
                if (r.answer.isNotEmpty()) line("${if (o.scheme) "Answer" else "Worked out twice"}: ${r.answer}", Hud.TEXT, 10)
                p.addView(Hud.label(this, "Not fair? Change it", Hud.FAINT, 8.5f), below(12))
                p.addView(hrow(this, *listOfNotNull(if (r.got > 0) button("−1") { Papers.settle(this, o, q.id, r.got - 1); draw() }.apply { contentDescription = "One mark less" } else null,
                    if (r.got < r.marks) button("+1") { Papers.settle(this, o, q.id, r.got + 1); draw() }.apply { contentDescription = "One mark more" } else null,
                    if (r.low != r.high) button("It's right") { Papers.settle(this, o, q.id, r.got); draw() } else null).toTypedArray()), below(6))
            }
            add(p, 10)
        }
        add(button("Done", filled = true) { old = null; opened = ""; scroll.scrollTo(0, 0); draw() }, 16)
    }

    companion object {
        private const val CAMERA = 1
        private const val FILES = 2
        fun intent(c: Context): Intent = Intent(c, PaperActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        fun open(c: Context) = c.startActivity(intent(c))
    }
}
