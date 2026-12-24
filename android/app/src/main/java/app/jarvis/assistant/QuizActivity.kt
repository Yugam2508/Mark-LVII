package app.jarvis.assistant

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.text.InputType
import android.view.View
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.LinearLayout
import android.widget.ScrollView
import java.time.LocalDate

/**
 * The quiz on screen ([Study]): choose a lecture or chapter, answer by typing, see the answer and where it stands. Every mark
 * can be put right with one tap, and without a network you give it yourself. A quiz that was going aloud carries on here.
 */
class QuizActivity : Activity() {
    private lateinit var shell: HudShell
    private lateinit var col: LinearLayout
    private var shown: StudyRules.Quiz? = null
    private var settled: StudyRules.Question? = null         // its answer is on screen
    private var working = false
    private var trouble = ""
    private var typed = ""
    private var closed = false
    private class Menu(val sources: List<StudyRules.Source>, val weak: StudyRules.Found, val lines: List<String>)
    private var menu: Menu? = null                           // read off the main thread: a textbook is large

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Hud.load(this)
        shell = HudShell(this, withNav = false)
        shell.setScreen("QUIZ", "From your own notes", 0)
        val side = Hud.dpi(this, 16)
        col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(side, Hud.dpi(context, 4), side, Hud.dpi(context, 16)) }
        shell.content.addView(ScrollView(this).apply { isVerticalScrollBarEnabled = false; isFillViewport = true; addView(col) })
        setContentView(shell)
        shell.fitsSystemWindows = true
    }

    override fun onResume() {
        super.onResume(); Study.onScreen = true; shell.setLink(Hub.connected)
        if (shown == null || Study.quiz.let { it != null && it !== shown }) { shown = Study.quiz?.takeIf { it.current() != null }; settled = null }
        load()
    }

    private fun load() { back { menu = Menu(Study.sources(this), Study.weak(this), Study.lines(this)) } }

    override fun onPause() { Study.onScreen = false; super.onPause() }
    override fun onDestroy() { closed = true; super.onDestroy() }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() { if (shown != null && !working) leave() else @Suppress("DEPRECATION") super.onBackPressed() }

    private fun leave() { if (Study.quiz === shown) Study.stop(); shown = null; settled = null; typed = ""; trouble = ""; load() }

    private fun below(top: Int) = LinearLayout.LayoutParams(-1, -2).apply { topMargin = Hud.dpi(this@QuizActivity, top) }
    private fun add(v: View, top: Int = 8) = col.addView(v, below(top))
    private fun button(text: String, accent: Int = Hud.CYAN, filled: Boolean = false, press: () -> Unit) = HudButton(this, text, accent, filled).apply { setOnClickListener { press() } }
    private fun back(work: () -> Unit) = Solo.background { work(); runOnUiThread { if (!closed) draw() } }

    private fun draw() {
        col.removeAllViews()
        val z = shown
        when {
            working && z == null -> add(Hud.text(this, "Writing the questions. This takes a few seconds.", 16f, Hud.SOFT), 24)
            z == null -> choose()
            settled != null -> answer(z, settled!!)
            else -> z.current()?.let { question(z, it) } ?: result(z)
        }
    }

    // ── what to be asked ─────────────────────────────────────────────────────

    private fun choose() {
        if (trouble.isNotEmpty()) add(Hud.text(this, trouble, 14f, Hud.AMBER))
        val m = menu ?: return
        m.lines.forEach { add(Hud.text(this, it, 14f, Hud.SOFT)) }
        val all = m.sources
        if (m.weak.passages.isNotEmpty()) add(button("What I'm weak at", filled = true) { begin { m.weak } }, 12)
        if (all.isEmpty()) add(Hud.text(this, "Nothing to ask from is on this phone yet. Record a lecture here (“take notes of this lecture”), or tell Jarvis on the PC “put chapter 3 on my phone”.", 15f), 12)
        all.forEach { s ->
            val p = HudPanel(this)
            p.addView(Hud.text(this, s.title, 16f))
            p.addView(Hud.label(this, if (s.lecture) "recorded on this phone" else s.file, Hud.DIM, 8.5f), below(4))
            val ask = button("Quiz me") { begin { StudyRules.Found(s.title, s.passages) } }.apply { contentDescription = "Quiz me on ${s.title}" }
            var sure = false
            p.addView(if (s.lecture) hrow(this, ask, spacer(this)) else hrow(this, ask, spacer(this), HudButton(this, "Remove", Hud.RED).apply {
                contentDescription = "Remove ${s.title} from this phone"
                setOnClickListener {
                    if (!sure) { sure = true; text = "TAP AGAIN"; postDelayed({ sure = false; text = "REMOVE" }, 3000) } else { Study.remove(context, s.id); load() }
                }
            }), below(8))
            add(p, 10)
        }
    }

    private fun begin(part: () -> StudyRules.Found) {
        if (working) return
        if (!Prefs(this).hasKey) { trouble = "This needs your Gemini key: PROTOCOLS, Phone brain."; draw(); return }
        working = true; trouble = ""; draw()
        back {
            try { shown = Study.begin(this, part(), 5) } catch (e: Study.Trouble) { trouble = e.message.orEmpty() } catch (e: Exception) { trouble = "The questions couldn't be written." }
            settled = null; typed = ""; working = false
        }
    }

    // ── asking ───────────────────────────────────────────────────────────────

    private fun head(z: StudyRules.Quiz, q: StudyRules.Question) {
        add(Hud.label(this, "${z.questions.indexOf(q) + 1} of ${z.questions.size} · ${z.title}", Hud.DIM, 9f))
        add(Hud.text(this, q.question, 21f), 10)
    }

    private fun question(z: StudyRules.Quiz, q: StudyRules.Question) {
        head(z, q)
        val box = HudField(this, "Your answer").apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES or InputType.TYPE_TEXT_FLAG_MULTI_LINE
            setText(typed); isEnabled = !working; imeOptions = EditorInfo.IME_ACTION_DONE
        }
        add(box, 16)
        if (working) { add(Hud.text(this, "Marking…", 14f, Hud.SOFT)); return }
        add(button("Check", filled = true) { check(z, q, box.text.toString()) }, 12)
        add(hrow(this, button("I don't know") { check(z, q, "") }, spacer(this), button("Skip") { typed = ""; z.skip(); draw() }), 8)
        add(button("Stop the quiz", Hud.RED) { if (z.answered == 0) leave() else { Study.stop(); while (z.current() != null) z.skip(); draw() } }, 20)
    }

    private fun check(z: StudyRules.Quiz, q: StudyRules.Question, said: String) {
        getSystemService(InputMethodManager::class.java)?.hideSoftInputFromWindow(col.windowToken, 0)
        typed = said; working = true; draw()
        back {
            val v = try { Study.judge(this, q, said) } catch (e: Exception) { "" }
            if (v.isNotEmpty()) z.mark(q, said, v, LocalDate.now().toString())
            settled = q; working = false
        }
    }

    private fun answer(z: StudyRules.Quiz, q: StudyRules.Question) {
        head(z, q)
        val v = z.verdict(q)
        add(Hud.heading(this, if (v.isEmpty()) "How was it?" else v.uppercase()).apply { setTextColor(when (v) { "right" -> Hud.GREEN; "partly", "" -> Hud.AMBER; else -> Hud.RED }) }, 14)
        if (typed.isNotBlank()) add(Hud.text(this, "You: $typed", 14f, Hud.SOFT))
        add(Hud.text(this, q.answer, 17f), 10)
        add(Hud.text(this, "“${q.quote}”\n${q.where}", 13f, Hud.SOFT), 8)
        add(Hud.label(this, if (v.isEmpty()) "Jarvis couldn't mark this one: compare, and say" else "Not fair? Change it", Hud.FAINT, 8.5f), 16)
        add(hrow(this, *listOf("right" to Hud.GREEN, "partly" to Hud.AMBER, "wrong" to Hud.RED).filter { it.first != v }.map { (name, colour) ->
            button(name.replaceFirstChar { it.uppercase() }, colour) { z.mark(q, typed, name, LocalDate.now().toString()); draw() } as View }.toTypedArray()), 6)
        if (v.isNotEmpty()) add(button(if (z.current() == null) "See the result" else "Next", filled = true) { settled = null; typed = ""; draw() }, 16)
    }

    private fun result(z: StudyRules.Quiz) {
        add(Hud.label(this, z.title, Hud.DIM, 9f))
        add(Hud.heading(this, z.score()), 10)
        val again = z.again()
        if (again.isNotEmpty()) add(Hud.text(this, "Worth reading again. These come back in a few days:", 14f, Hud.SOFT), 12)
        again.forEach { add(Hud.text(this, "${it.question.topic}: ${it.question.where}", 15f), 6) }
        add(button("Done", filled = true) { leave() }, 18)
    }

    companion object {
        fun intent(c: Context): Intent = Intent(c, QuizActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        fun open(c: Context) = c.startActivity(intent(c))
        fun start(c: Context) = PhoneActions.showQuiz(c)
    }
}
