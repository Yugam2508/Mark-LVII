package app.jarvis.assistant

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.text.InputType
import android.widget.LinearLayout

/**
 * PHONE BRAIN: what lets Jarvis work without a PC. The Gemini key is typed or pasted once, checked with Google,
 * and kept encrypted on this phone ([SecretStore]); it is never shown again. Or the sync passphrase fetches it, with
 * Jarvis's memory, from the encrypted copy your PC keeps. [onReady] runs once a key is in place.
 */
class BrainPanel(context: Context, private val onReady: () -> Unit) : HudPanel(context) {
    private val prefs = Prefs(context)
    private val secrets = SecretStore(context)
    private val head = Hud.label(context, "", Hud.GREEN, 8f)
    private val line = Hud.text(context, "", 13f, Hud.SOFT)
    private val said = Hud.label(context, "", Hud.AMBER, 8.5f).apply { accessibilityLiveRegion = ACCESSIBILITY_LIVE_REGION_POLITE; setLineSpacing(0f, 1.4f) }
    private val hidden = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
    private val key = HudField(context, "Gemini API key").apply { inputType = hidden; importantForAutofill = IMPORTANT_FOR_AUTOFILL_NO; isSaveEnabled = false }
    private val pass = HudField(context, "Or: your PC's sync passphrase").apply { inputType = hidden; importantForAutofill = IMPORTANT_FOR_AUTOFILL_NO; isSaveEnabled = false }
    private val name = HudField(context, "What should Jarvis call you?").apply { inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_WORDS }
    private val save = HudButton(context, "Save", Hud.CYAN, filled = true)
    private val get = HudButton(context, "Get a key")
    private val remove = HudButton(context, "Remove key", Hud.RED)

    init {
        val lp = { top: Int -> LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(context, top) } }
        addView(hrow(context, Hud.label(context, "Phone brain"), spacer(context), head))
        addView(line, lp(6))
        addView(key, lp(10)); addView(pass, lp(8)); addView(name, lp(8))
        name.setText(PhoneMemory.userName(context))
        addView(hrow(context, save, spacer(context), get, remove), lp(10))
        addView(said, lp(8))
        addView(HudButton(context, "What Jarvis remembers").apply { setOnClickListener { MemoryPage.open(context) } }, lp(8))
        addView(HudButton(context, "Quizzes from your notes").apply { setOnClickListener { QuizActivity.open(context) } }, lp(8))
        addView(HudButton(context, "Practice papers").apply { setOnClickListener { PaperActivity.open(context) } }, lp(8))
        save.setOnClickListener { save() }
        get.setOnClickListener {
            try { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("https://aistudio.google.com/apikey")).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) } catch (e: Exception) { }
        }
        var sure = false
        remove.setOnClickListener {
            if (!sure) { sure = true; remove.text = "TAP AGAIN"; postDelayed({ sure = false; remove.text = "REMOVE KEY" }, 3000); return@setOnClickListener }
            secrets.set(SecretStore.GEMINI, ""); secrets.set(SecretStore.SYNC, "")
            LiveAudio.stop(); said.text = "KEY REMOVED FROM THIS PHONE"; refresh(); onReady()
        }
        refresh()
    }

    fun refresh() {
        val on = prefs.hasKey
        head.text = if (on) "◉ READY" else "○ NO KEY"; head.setTextColor(if (on) Hud.GREEN else Hud.AMBER)
        line.text = if (on) "Jarvis answers from this phone when the PC is away. The key is encrypted here and nowhere else."
            else "With your own Gemini key, Jarvis works on this phone with every PC off. It is encrypted on this phone and never leaves it except to Google."
        key.hint = if (on) "Replace the key" else "Gemini API key"
        get.visibility = if (on) GONE else VISIBLE
        remove.visibility = if (on) VISIBLE else GONE
    }

    private fun save() {
        val k = key.text.toString().trim(); val p = pass.text.toString()
        prefs.userName = name.text.toString().trim().take(40)
        when {
            k.isEmpty() && p.isEmpty() -> { said.text = if (prefs.hasKey) "SAVED" else "PASTE A KEY, OR ENTER THE SYNC PASSPHRASE"; if (prefs.hasKey) onReady(); return }
            k.isNotEmpty() && !Gemini.looksLikeKey(k) -> { said.text = "THAT ISN'T A WHOLE KEY. COPY IT AGAIN."; return }
        }
        save.isEnabled = false
        said.setTextColor(Hud.AMBER); Hud.decode(said, if (k.isNotEmpty()) "CHECKING THE KEY WITH GOOGLE…" else "OPENING THE SYNC COPY…")
        val c = context.applicationContext
        Solo.background {
            val had = prefs.hasKey; var fine = true
            val result: String = try {
                val lines = ArrayList<String>()
                if (k.isNotEmpty()) {
                    val bad = TextTalk.check(k)
                    fine = bad == null
                    lines += when { bad != null -> bad; secrets.set(SecretStore.GEMINI, k) -> "Key saved."; else -> "This phone couldn't store the key securely." }
                }
                if (p.isNotEmpty()) {
                    val r = PhoneMemory.pull(c, p, useKey = k.isEmpty())
                    fine = fine && r.ok
                    if (r.ok) secrets.set(SecretStore.SYNC, p)
                    lines += r.said
                }
                lines.joinToString(" ")
            } catch (e: Exception) { fine = false; "That didn't work. Try again." }
            post {
                save.isEnabled = true
                said.text = result.uppercase()
                val ok = prefs.hasKey && fine
                said.setTextColor(if (ok) Hud.GREEN else Hud.AMBER)
                if (ok) { key.setText(""); pass.setText(""); if (name.text.isBlank()) name.setText(PhoneMemory.userName(c)) }
                refresh()
                if (prefs.hasKey && !had) { LiveAudio.routeCheck(); onReady() }
            }
        }
    }
}
