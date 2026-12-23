package app.jarvis.assistant

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.view.View
import android.widget.LinearLayout
import android.widget.ScrollView
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/** What the memory page finds and says about an entry: the PC's MEMORY panel (memory/browse.py) by the same rules. No Android types. */
object MemoryRules {
    private val LABELS = mapOf("core_self" to "how Jarvis should be", "core_user" to "essentials", "identity" to "about you", "preferences" to "preferences",
        "projects" to "projects", "relationships" to "people", "wishes" to "plans", "notes" to "notes")
    private val SPLIT = Regex("[^\\p{L}\\p{N}]+")
    private val DAY = DateTimeFormatter.ofPattern("d MMM yyyy", Locale.ENGLISH)
    private val CLOCK = DateTimeFormatter.ofPattern("HH:mm", Locale.ENGLISH)

    fun label(e: MemoryBook.Entry) = LABELS[e.category] ?: e.category
    fun title(e: MemoryBook.Entry) = e.key.replace('_', ' ').trim().replaceFirstChar { it.uppercase() }

    /** Newest first. With a search, only entries that have every word of it, whole or begun, in the name, the value, an older value or the category. */
    fun find(all: List<MemoryBook.Entry>, search: String): List<MemoryBook.Entry> {
        val want = words(search)
        return all.filter { e ->
            val hay = words(listOf(e.key, e.value, label(e), e.category).plus(e.earlier.map { it.value }).joinToString(" "))
            want.all { w -> hay.any { it.startsWith(w) || (w.any { c -> c.code > 127 } && w in it) } }
        }.sortedWith(compareByDescending<MemoryBook.Entry> { it.updated }.thenByDescending { it.at }.thenBy { it.key })
    }

    private fun words(s: String) = s.lowercase().split(SPLIT).filter { it.isNotEmpty() }

    fun day(iso: String): String = try { LocalDate.parse(iso.take(10)).format(DAY) } catch (e: Exception) { "" }

    /** "Picked up from a conversation, 3 Dec 2026 at 09:14". */
    fun origin(e: MemoryBook.Entry, zone: ZoneId = ZoneId.systemDefault()): String {
        val how = when (e.source) { "auto" -> "Picked up from a conversation"; "phone" -> "You told the phone"; else -> "You told Jarvis" }
        val at = if (e.at > 0) Instant.ofEpochSecond(e.at).atZone(zone) else null
        val time = if (at != null && at.toLocalDate().toString() == e.updated.take(10)) " at " + at.format(CLOCK) else ""
        return how + (day(e.updated).takeIf { it.isNotEmpty() }?.let { ", $it$time" } ?: "")
    }
}

/**
 * WHAT JARVIS REMEMBERS: search it, see where a fact came from and what it was before, correct it or forget it. Works
 * with every PC off, on the phone's own copy ([PhoneMemory]). A change waits here for the next PC that links up, and that
 * PC's encrypted sync takes it to the others. Opened from PROTOCOLS > Phone brain, or by asking for it.
 */
class MemoryPage : Activity() {
    private lateinit var shell: HudShell
    private lateinit var field: HudField
    private lateinit var note: android.widget.TextView
    private lateinit var list: LinearLayout
    private lateinit var scroll: ScrollView
    private var limit = STEP
    private var open = ""                              // the unfolded entry, "category/key"
    private var mode = Mode.LOOK
    private var typed: HudField? = null
    private var drawn = -1

    private enum class Mode { LOOK, CORRECT, FORGET }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Hud.load(this)
        shell = HudShell(this, withNav = false)
        shell.setScreen("MEMORY", "What Jarvis remembers", 0)
        val side = Hud.dpi(this, 16)
        field = HudField(this, "Search").apply {
            setText(savedInstanceState?.getString(EXTRA_SEARCH) ?: intent?.getStringExtra(EXTRA_SEARCH).orEmpty())
            imeOptions = android.view.inputmethod.EditorInfo.IME_ACTION_SEARCH
            addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
                override fun onTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
                override fun afterTextChanged(s: Editable?) { limit = STEP; open = ""; mode = Mode.LOOK; draw() }
            })
        }
        note = Hud.text(this, "", 13f, Hud.SOFT)
        list = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        scroll = ScrollView(this).apply { isVerticalScrollBarEnabled = false; isFillViewport = true; addView(list) }
        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(side, Hud.dpi(context, 4), side, Hud.dpi(context, 8))
            addView(field, below(4)); addView(note, below(8))
            addView(scroll, LinearLayout.LayoutParams(-1, 0, 1f).apply { topMargin = Hud.dpi(context, 6) })
        }
        shell.content.addView(col)
        setContentView(shell)
        shell.fitsSystemWindows = true
        PhoneMemory.refreshIfStale(this)
        draw()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent); setIntent(intent)
        field.setText(intent.getStringExtra(EXTRA_SEARCH).orEmpty())
    }

    override fun onSaveInstanceState(out: Bundle) { super.onSaveInstanceState(out); out.putString(EXTRA_SEARCH, field.text.toString()) }

    // A PC can send news while the page is open. It waits while something is being typed or asked here.
    private val watch = object : Runnable { override fun run() { if (drawn != PhoneMemory.version && mode == Mode.LOOK) draw(); shell.setLink(Hub.connected); field.postDelayed(this, 1500) } }
    override fun onResume() { super.onResume(); field.post(watch) }
    override fun onPause() { field.removeCallbacks(watch); super.onPause() }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        when {
            mode != Mode.LOOK -> { mode = Mode.LOOK; draw() }
            open.isNotEmpty() -> { open = ""; draw() }
            else -> @Suppress("DEPRECATION") super.onBackPressed()
        }
    }

    private fun below(top: Int) = LinearLayout.LayoutParams(-1, -2).apply { topMargin = Hud.dpi(this@MemoryPage, top) }

    private fun draw() {
        val seen = PhoneMemory.version
        val (all, waiting) = PhoneMemory.use(this) { it.all() to it.waiting }
        val hits = MemoryRules.find(all, field.text.toString())
        drawn = seen
        shell.setSubtitle(if (hits.size == all.size) "${all.size} things" else "${hits.size} of ${all.size} things")
        note.text = when {
            all.isEmpty() -> "Nothing here yet. What you tell Jarvis on this phone appears here. The rest comes from your PC when it is linked, or from the sync copy with the passphrase (PROTOCOLS, Phone brain)."
            hits.isEmpty() -> "Nothing about that."
            waiting > 0 -> "${if (waiting == 1) "1 change waits" else "$waiting changes wait"} for your PC, and goes over when the two link up."
                .replace("wait for your PC, and goes", "wait for your PC, and go")
            else -> "Tap one to see where it came from, correct it or forget it."
        }
        typed = null
        val y = scroll.scrollY
        list.removeAllViews()
        hits.take(limit).forEach { list.addView(row(it), below(8)) }
        if (hits.size > limit) list.addView(HudButton(this, "Show more").apply { setOnClickListener { limit += STEP; draw() } }, below(10))
        scroll.post { scroll.scrollTo(0, y) }
        typed?.let { t -> t.requestFocus(); t.setSelection(t.text.length)
            t.post { getSystemService(android.view.inputmethod.InputMethodManager::class.java)?.showSoftInput(t, 0) } }
    }

    private fun row(e: MemoryBook.Entry): View {
        val id = "${e.category}/${e.key}"
        val on = id == open
        val p = HudPanel(this, if (on && mode == Mode.FORGET) Hud.RED else Hud.CYAN)
        val head = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            minimumHeight = Hud.dpi(context, 44)
            addView(Hud.label(context, MemoryRules.title(e) + " · " + MemoryRules.label(e) + if (e.waiting) " · waiting" else "", if (e.waiting) Hud.AMBER else Hud.DIM, 8.5f))
            addView(Hud.text(context, e.value, 15f), below(5))
            isClickable = true; isFocusable = true
            contentDescription = "${MemoryRules.title(e)}: ${e.value}"
            Access.verb(this, if (on) "close" else "open")
            setOnClickListener { open = if (on) "" else id; mode = Mode.LOOK; draw() }
        }
        p.addView(head)
        if (!on) return p
        p.addView(Hud.text(this, MemoryRules.origin(e), 13f, Hud.SOFT), below(8))
        when (mode) {
            Mode.LOOK -> look(p, e)
            Mode.CORRECT -> correct(p, e)
            Mode.FORGET -> forget(p, e)
        }
        return p
    }

    private fun look(p: HudPanel, e: MemoryBook.Entry) {
        if (e.earlier.isNotEmpty()) p.addView(Hud.label(this, "Before that", Hud.FAINT, 8f), below(10))
        e.earlier.forEach { w ->
            val text = Hud.text(this, w.value + MemoryRules.day(w.until).let { if (it.isEmpty()) "" else " (until $it)" }, 13.5f, Hud.SOFT)
            var sure = false
            val drop = HudButton(this, "Forget", Hud.RED).apply {
                contentDescription = "Forget the older value ${w.value}"
                setOnClickListener {
                    if (!sure) { sure = true; this.text = "TAP AGAIN"; postDelayed({ sure = false; this.text = "FORGET" }, 3000) }
                    else change { it.forgetEarlier(e, w.value) }
                }
            }
            p.addView(hrow(this, text, drop), below(4))
            text.layoutParams = LinearLayout.LayoutParams(0, -2, 1f)
        }
        p.addView(hrow(this, HudButton(this, "Correct").apply { setOnClickListener { mode = Mode.CORRECT; draw() } }, spacer(this),
            HudButton(this, "Forget this", Hud.RED).apply { setOnClickListener { mode = Mode.FORGET; draw() } }), below(12))
    }

    private fun correct(p: HudPanel, e: MemoryBook.Entry) {
        val box = HudField(this, "The right value").apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES or InputType.TYPE_TEXT_FLAG_MULTI_LINE
            filters = arrayOf(android.text.InputFilter.LengthFilter(MemoryBook.MAX_VALUE))
            setText(e.value)
        }
        typed = box
        fun save(wrong: Boolean) {
            val v = box.text.toString()
            if (v.isBlank() || v.trim() == e.value) { box.error = "Type the new value first"; return }
            change { it.correct(e, v, wrong, LocalDate.now().toString()) }
        }
        p.addView(box, below(10))
        p.addView(HudButton(this, "It changed: keep the old one as history", Hud.CYAN, filled = true).apply { setOnClickListener { save(false) } }, below(10))
        p.addView(HudButton(this, "It was wrong: drop the old one").apply { setOnClickListener { save(true) } }, below(8))
        p.addView(HudButton(this, "Cancel", Hud.FAINT).apply { setOnClickListener { mode = Mode.LOOK; draw() } }, below(8))
    }

    private fun forget(p: HudPanel, e: MemoryBook.Entry) {
        p.addView(Hud.text(this, "Jarvis won't learn it again by itself. This can't be undone.", 13f, Hud.AMBER_SOFT), below(8))
        p.addView(HudButton(this, "Forget it", Hud.RED, filled = true).apply { setOnClickListener { change { it.forget(e) } } }, below(10))
        p.addView(HudButton(this, "And your PC's conversations about it", Hud.RED).apply { setOnClickListener { change { it.forget(e, lines = true) } } }, below(8))
        p.addView(HudButton(this, "Keep it").apply { setOnClickListener { mode = Mode.LOOK; draw() } }, below(8))
    }

    private fun change(what: (MemoryBook) -> Unit) {
        try { PhoneMemory.use(this, change = true, body = what) } catch (e: java.io.IOException) {
            android.widget.Toast.makeText(this, "The phone couldn't save that. Is its storage full?", android.widget.Toast.LENGTH_LONG).show()
        }
        getSystemService(android.view.inputmethod.InputMethodManager::class.java)?.hideSoftInputFromWindow(field.windowToken, 0)
        Hub.shareMemory()
        mode = Mode.LOOK
        draw()
    }

    companion object {
        private const val EXTRA_SEARCH = "search"
        private const val STEP = 40
        fun intent(c: Context, search: String = ""): Intent = Intent(c, MemoryPage::class.java).putExtra(EXTRA_SEARCH, search).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        fun open(c: Context) = c.startActivity(intent(c))
    }
}
