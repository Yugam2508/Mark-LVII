package app.jarvis.assistant

import android.app.Activity
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.view.Gravity
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.widget.FrameLayout
import android.widget.LinearLayout

/**
 * A box to type to Jarvis over whatever is on the screen, with the answer under it: the TYPE button of the
 * widget, the "Ask Jarvis" tile and the launcher shortcut. Tap beside it to close it.
 */
class AskActivity : Activity(), Hub.Listener {
    private lateinit var panel: HudPanel
    private lateinit var field: HudField
    private lateinit var reply: android.widget.TextView
    private lateinit var state: android.widget.TextView
    private var asked = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Hud.load(this)
        if (!Prefs(this).usable) {
            startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)); finish(); return
        }
        panel = HudPanel(this)
        state = Hud.label(this, "", Hud.DIM)
        panel.addView(hrow(this, Hud.label(this, "Ask Jarvis", Hud.ICE), spacer(this), state))
        field = HudField(this, "What do you need?").apply {
            imeOptions = EditorInfo.IME_ACTION_SEND
            inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            setOnEditorActionListener { _, _, _ -> send(); true }
        }
        val go = HudButton(this, "Send", Hud.CYAN, filled = true).apply { setOnClickListener { send() } }
        val row = hrow(this, field, go)
        field.layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = Hud.dpi(this@AskActivity, 8) }
        panel.addView(row, LinearLayout.LayoutParams(-1, -2).apply { topMargin = Hud.dpi(this@AskActivity, 10) })
        reply = Hud.text(this, "", 15f, Hud.TEXT).apply {
            setPadding(0, Hud.dpi(this@AskActivity, 12), 0, 0); visibility = android.view.View.GONE
            maxLines = 10; movementMethod = android.text.method.ScrollingMovementMethod()
        }
        panel.addView(reply)
        panel.isClickable = true                              // a tap on the panel itself doesn't close it
        val m = Hud.dpi(this, 14)
        val back = FrameLayout(this).apply {
            setBackgroundColor(Hud.alpha(Hud.BG, 0.55f)); setPadding(m, m, m, m); fitsSystemWindows = true
            addView(panel, FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM))
            setOnClickListener { finish() }
            contentDescription = "Close"
        }
        setContentView(back)
        window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_VISIBLE or WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
        field.requestFocus()
    }

    override fun onStart() { super.onStart(); Hub.add(this); LinkService.start(this) }
    override fun onStop() {
        Hub.remove(this); open = false
        super.onStop()
        if (!isChangingConfigurations) finish()
    }
    override fun onResume() { super.onResume(); open = true }

    private fun send() {
        val t = field.text.toString().trim().ifEmpty { return }
        field.setText("")
        asked = true
        show(if (Hub.command(this, t)) "…" else "Your PC isn't reachable. This goes to it as soon as it is.")
    }

    private fun show(text: String) { reply.visibility = android.view.View.VISIBLE; Hud.decode(reply, text) }

    override fun onEvent(event: Protocol.Event) {
        if (!asked) return
        if (event is Protocol.Event.Said && event.speaker == "jarvis") show(event.text)
        if (event is Protocol.Event.Card && event.kind != "confirm" && event.kind != "confirm_done") show(if (event.text.isNotEmpty()) "${event.title}\n${event.text}" else event.title)
    }

    override fun onConnection(connected: Boolean, detail: String) {
        val solo = Solo.active(this)
        state.text = if (solo) "ON THIS PHONE" else if (connected) "PC LINKED" else "PC AWAY"
        state.setTextColor(if (solo || connected) Hud.GREEN else Hud.AMBER)
    }

    companion object {
        /** On screen now: the answer is shown here, so it needs no notification. */
        @Volatile var open = false
            private set

        fun intent(c: Context) = Intent(c, AskActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        fun pending(c: Context, code: Int): PendingIntent = PendingIntent.getActivity(c, 5000 + code, intent(c), PendingIntent.FLAG_IMMUTABLE)
    }
}
